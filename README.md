# FeiDoc AI — 支持按部门隔离的企业知识库助手

基于自研 RAG 引擎、FastAPI 后端、PostgreSQL 16、Qdrant 向量库、Redis + Celery 异步队列、Vue 3 管理台与飞书 `lark-oapi` WebSocket 长连接机器人构建的企业级知识库助手，核心保证**严格的部门级数据隔离（检索前过滤 / Pre-filtering）**。

---

## 一、核心能力与模块总览

| 模块 | 状态 | 核心能力 |
| :--- | :---: | :--- |
| **基础设施 & 数据库** | 已完成 | Docker Compose（PostgreSQL 16 + Qdrant v1.12.5 + Redis 7）；6 张核心表 SQLAlchemy 2.0 ORM、Alembic 初始迁移与 `seed.py` 初始化脚本 |
| **认证、组织与文档管理 API** | 已完成 | JWT 登录鉴权与 RBAC（`super_admin`/`dept_admin`/`member`）；树形部门 CRUD、用户多部门与飞书 `open_id` 绑定、文档上传/权限变更递增 `permission_version`/软删除、问答审计日志与赞踩反馈、仪表盘统计 |
| **文档异步入库 & 权限同步** | 已完成 | PDF/DOCX/MD/TXT 解析、边界感知重叠分块、OpenAI 兼容 Embedding、Celery 异步入库并回写 PG 状态、文档权限变更/删除异步同步 Qdrant Payload |
| **部门隔离混合检索 & 流式问答** | 已完成 | Dense + BM25 + RRF 混合检索（双路强制 `allowed_depts` Pre-filtering，空部门直接 fail-closed）；支持 `.env` 切换 DeepSeek / 通义千问 / 本地 Ollama；SSE 流式输出、引用溯源与问答审计落库 |
| **飞书机器人接入层** | 已完成 | 飞书官方 SDK `lark-oapi` WebSocket 长连接模式（无需公网回调域名）；按 `feishu_open_id` 解析 PG 部门权限、消息幂等去重、交互式卡片回复与审计记录 |
| **Vue 3 管理台前端** | 已完成 | Vue 3 + TypeScript + Vite + Element Plus + Pinia；包含登录、仪表盘、知识库 SSE 问答台、文档上传与权限调整、部门树管理、用户与飞书绑定、问答审计日志抽屉 |

---

## 二、技术栈

- **后端与 AI 引擎**：Python 3.11+ / FastAPI / SQLAlchemy 2.0 / Alembic / Pydantic v2 / PyMuPDF / python-docx
- **关系型数据库**：PostgreSQL 16
- **向量与检索引擎**：Qdrant（Payload `allowed_depts` Pre-filtering + Dense/BM25 混合检索）
- **缓存与异步队列**：Redis 7 + Celery
- **模型接入**：兼容 OpenAI API 协议（通过 `.env` 切换 DeepSeek / 通义千问 / 本地 Ollama）
- **前端管理台**：Vue 3 + TypeScript + Vite + Element Plus + Pinia
- **飞书接入**：`lark-oapi`（WebSocket 长连接模式）

---

## 三、完整启动指南

### 1. 配置环境变量并启动基础设施

```bash
cp .env.example .env
# 按需填入 LLM_BASE_URL / LLM_API_KEY / LLM_MODEL、EMBEDDING_* 及 FEISHU_APP_ID / FEISHU_APP_SECRET

docker compose up -d
docker compose ps
```

### 2. 初始化后端环境、数据库迁移与默认管理员

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"

# 执行 PostgreSQL 数据库迁移
.\.venv\Scripts\alembic.exe upgrade head

# 创建默认顶级部门 (HQ) 与超级管理员账号 (默认 admin / Admin@123456，可在 .env 修改)
.\.venv\Scripts\python.exe -m app.db.seed
```

### 3. 启动后端服务、Celery Worker 与飞书机器人

```powershell
# 终端 1：启动 FastAPI 服务 (http://127.0.0.1:8000/docs)
cd backend
.\.venv\Scripts\uvicorn.exe app.main:app --reload

# 终端 2：启动 Celery Worker（Windows 建议添加 --pool=solo）
cd backend
.\.venv\Scripts\celery.exe -A app.worker.celery_app worker --loglevel=info --pool=solo

# 终端 3（可选）：启动飞书 WebSocket 长连接机器人
cd backend
.\.venv\Scripts\python.exe -m app.feishu.bot_runner
```

### 4. 启动 Vue 3 管理台前端

```bash
cd frontend
npm install
npm run dev    # 默认访问 http://localhost:5173（自动代理 /api 至 127.0.0.1:8000）
```

生产构建：

```bash
cd frontend
npm run build
```

---

## 四、核心接口一览

| 方法 | 路径 | 说明 |
| :--- | :--- | :--- |
| `GET` | `/api/v1/health` | 健康检查 |
| `POST` | `/api/v1/auth/login` | 用户名密码登录获取 JWT |
| `GET` | `/api/v1/auth/me` | 获取当前登录用户信息与所属部门 |
| `GET/POST` | `/api/v1/departments` | 获取部门列表/部门树、创建部门 |
| `PUT/DELETE` | `/api/v1/departments/{id}` | 更新/删除部门 |
| `GET/POST` | `/api/v1/users` | 分页查询用户、创建用户并绑定部门与 `feishu_open_id` |
| `PUT/DELETE` | `/api/v1/users/{id}` | 更新用户信息/部门绑定/飞书绑定、删除用户 |
| `GET/POST` | `/api/v1/documents` | 部门隔离分页查询文档、上传文档并触发 Celery 异步向量化 |
| `PUT` | `/api/v1/documents/{id}/permissions` | 修改文档授权部门，递增 `permission_version` 并异步同步 Qdrant |
| `DELETE` | `/api/v1/documents/{id}` | 软删除文档并异步清理 Qdrant 向量 |
| `POST` | `/api/v1/documents/upload` | 阶段 1 独立入库接口（兼容 `test_ingest.py` 与直传测试） |
| `GET` | `/api/v1/documents/tasks/{task_id}` | 查询 Celery 文档解析任务状态 |
| `POST` | `/api/chat/stream` | SSE 流式知识库问答（JWT 服务端解析部门、双路预过滤、引用溯源、落库审计） |
| `GET` | `/api/v1/qa-logs` | 查询 Web 与飞书问答审计日志（含 `queried_dept_ids` 与召回明细） |
| `POST` | `/api/v1/qa-logs/{id}/feedback` | 提交问答赞/踩反馈 |
| `GET` | `/api/v1/dashboard/stats` | 管理台统计概览 |

---

## 五、测试与质量验证

```powershell
# 后端代码规范检查 + 全量单元/集成测试（含部门隔离红线与飞书去重隔离测试）
cd backend
.\.venv\Scripts\ruff.exe check app tests
.\.venv\Scripts\pytest.exe tests -v

# 离线快速验证文档入库链路（无需 Docker / API Key）
cd ..
.\backend\.venv\Scripts\python.exe test_ingest.py README.md --allowed-depts dept_rd --mock-embedding --in-memory-qdrant

# 前端 TypeScript 严格校验与 Vite 生产构建
cd frontend
npm run build
```

详细表结构与权限隔离架构见：[docs/database-design.md](docs/database-design.md)。
