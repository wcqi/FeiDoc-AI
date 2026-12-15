# FeiDoc AI — 支持按部门隔离的企业知识库助手

基于自研 RAG 引擎、FastAPI 后端、Celery 异步任务与 Qdrant 向量数据库构建的企业级知识库助手，核心保证**部门级数据隔离（检索前过滤 / Pre-filtering）**，支持多格式文档异步入库、混合检索（Dense + BM25 + RRF）与 SSE 流式引用问答。

---

## 一、核心特性与当前进度

| 阶段 | 模块 | 状态 | 核心能力 |
| :--- | :--- | :---: | :--- |
| **基础设施** | Docker Compose & 数据库设计 | 已完成 | PostgreSQL 16 + Qdrant v1.12.5 + Redis 7 编排；完整 RBAC/部门隔离表结构设计 |
| **阶段 1** | 文档上传与异步入库链路 | 已完成 | PDF / Word (`.docx`) / Markdown / TXT 解析（保留页码与标题元数据）、边界感知分块（500 字 + 100 字重叠）、OpenAI 兼容 Embedding、Qdrant 权限 Payload 入库、FastAPI 上传接口 + Celery Worker、`test_ingest.py` 独立验证脚本 |
| **阶段 2** | 部门隔离混合检索与流式问答 | 已完成 | Dense + BM25 + RRF 混合检索（双路强制 `allowed_depts` Pre-filtering）、可选 Reranker 权限边界校验、SSE 流式回答与引用文档溯源（`/api/chat/stream`）、部门隔离红线单测 |
| **阶段 3+** | 认证权限持久化 / 管理台 / 飞书机器人 | 规划中 | PostgreSQL ORM + JWT/RBAC、Vue 3 管理后台、飞书 WebSocket 长连接机器人 |

---

## 二、技术栈

| 模块 | 技术选型 |
| :--- | :--- |
| **后端 & AI 引擎** | Python 3.11+ / FastAPI / Pydantic v2 / PyMuPDF / python-docx |
| **关系型数据库** | PostgreSQL 16（用户、部门、文档元数据、权限关系、问答审计日志） |
| **向量与混合检索** | Qdrant（Dense 向量 + BM25 混合检索 + `allowed_depts` 检索前过滤） |
| **缓存与异步任务** | Redis 7 + Celery（文档异步解析、切分、向量化与入库） |
| **大模型与向量接口** | 兼容 OpenAI API 协议（通过 `.env` 无缝切换 DeepSeek / 通义千问 DashScope / 本地 Ollama） |
| **前端管理台（规划）** | Vue 3 + TypeScript + Vite + Element Plus + Pinia |
| **飞书接入层（规划）** | 飞书官方 SDK `lark-oapi`（WebSocket 长连接模式） |

---

## 三、快速开始

### 1. 环境配置与基础设施启动

```bash
# 1. 复制环境变量模板，并填入你的 Embedding / LLM API Key
cp .env.example .env

# 2. 启动 PostgreSQL 16、Qdrant、Redis 7
docker compose up -d

# 3. 检查容器健康状态
docker compose ps
```

`.env` 中关键配置项（兼容 DeepSeek / 通义千问 / Ollama）：

- **Qdrant**：`QDRANT_HOST`、`QDRANT_HTTP_PORT`、`QDRANT_API_KEY`、`QDRANT_COLLECTION`
- **Embedding**：`EMBEDDING_BASE_URL`、`EMBEDDING_API_KEY`、`EMBEDDING_MODEL`、`EMBEDDING_DIM`
- **LLM**：`LLM_BASE_URL`、`LLM_API_KEY`、`LLM_MODEL`、`LLM_TEMPERATURE`、`LLM_MAX_TOKENS`
- **Celery / Redis**：`CELERY_BROKER_URL`、`CELERY_RESULT_BACKEND`

### 2. 安装后端依赖

推荐使用 `uv`（或标准 `venv` + `pip`）在 `backend/` 目录下安装 Python 3.11/3.12 环境：

```bash
cd backend
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -e ".[dev]"
```

Windows PowerShell 示例：

```powershell
cd backend
uv venv --python 3.12 .venv
uv pip install --python .venv\Scripts\python.exe -e ".[dev]"
```

---

## 四、本地文档入库验证（`test_ingest.py`）

项目根目录提供独立测试脚本 [`test_ingest.py`](test_ingest.py)，可直接传入本地 PDF / DOCX / MD / TXT 与指定部门列表，自动执行 **解析 → 分块 → 向量化 → 写入 Qdrant → 回查 Payload 与部门隔离校验**。

### 1. 连接真实 Qdrant + Embedding API 测试

```bash
# Linux / macOS
./backend/.venv/bin/python test_ingest.py /path/to/sample.pdf --allowed-depts dept_rd

# Windows PowerShell
.\backend\.venv\Scripts\python.exe test_ingest.py "D:\path\to\sample.pdf" --allowed-depts dept_rd
```

附加可选参数：

- `--allowed-depts dept_rd dept_arch`：授权多个部门
- `--doc-id custom_doc_001`：自定义文档 ID
- `--chunk-size 500 --chunk-overlap 100`：调整分块长度与重叠字数
- `--verify-query "检索关键词"`：入库后额外执行一次带部门过滤的向量检索验证

### 2. 离线快速冒烟测试（无需 API Key 与 Docker）

```bash
./backend/.venv/bin/python test_ingest.py /path/to/sample.pdf --allowed-depts dept_rd --mock-embedding --in-memory-qdrant
```

写入 Qdrant 的每条 Chunk Payload 均包含以下必选权限与元数据字段：

```json
{
  "doc_id": "doc_2296eb510da5",
  "filename": "架构规范.pdf",
  "chunk_index": 0,
  "text": "分块正文内容...",
  "allowed_depts": ["dept_rd"],
  "page_number": 1,
  "heading": "系统架构概述",
  "heading_path": ["系统架构概述"],
  "char_count": 486
}
```

---

## 五、启动服务与核心 API

### 启动 FastAPI 与 Celery Worker

```powershell
# 终端 1：启动 FastAPI 服务
cd backend
.\.venv\Scripts\uvicorn.exe app.main:app --reload

# 终端 2：启动 Celery Worker（Windows 建议添加 --pool=solo）
cd backend
.\.venv\Scripts\celery.exe -A app.worker.celery_app worker --loglevel=info --pool=solo
```

服务启动后可访问交互式 API 文档：`http://127.0.0.1:8000/docs`。

### 主要接口一览

| 方法 | 路径 | 说明 |
| :--- | :--- | :--- |
| `GET` | `/api/v1/health` | 服务健康检查 |
| `POST` | `/api/v1/documents/upload` | 上传文档（`multipart/form-data`，含 `file`、`allowed_depts`、可选 `doc_id`），落盘并投递 Celery 异步入库任务 |
| `GET` | `/api/v1/documents/tasks/{task_id}` | 查询异步解析与入库任务状态 |
| `POST` | `/api/chat/stream` | SSE 流式问答接口（需通过服务端认证中间件/`auth_resolver` 注入用户与部门列表，绝不信任请求体中的部门参数；无授权结果时返回“未找到相关资料或您无权查看”） |

上传接口调用示例：

```bash
curl -X POST "http://127.0.0.1:8000/api/v1/documents/upload" \
  -F "file=@./sample.pdf" \
  -F 'allowed_depts=["dept_rd"]'
```

---

## 六、运行自动化测试与代码检查

```bash
# 运行全部单元测试（文档解析、分块边界、入库 Payload 校验、部门隔离红线、上传接口与流式问答）
./backend/.venv/bin/pytest backend/tests -v

# 代码规范检查
./backend/.venv/bin/ruff check backend/app backend/tests test_ingest.py
```

---

## 七、项目目录结构

### 当前已实现目录

```text
FeiDoc-AI/
├── .env.example                              # 环境变量模板
├── .gitignore                                # Git 忽略规则
├── docker-compose.yml                        # PostgreSQL 16 + Qdrant + Redis 7
├── README.md                                 # 项目说明与使用指南
├── test_ingest.py                            # 阶段 1 本地入库验证脚本
├── docs/
│   └── database-design.md                    # 核心数据库表结构与权限隔离设计
└── backend/
    ├── pyproject.toml                        # Python 依赖与 pytest/ruff 配置
    ├── README.md                             # 阶段 2 问答引擎说明
    ├── app/
    │   ├── main.py                           # FastAPI 应用入口（挂载文档入库与流式问答路由）
    │   ├── core/
    │   │   └── config.py                     # Pydantic Settings 强类型配置
    │   ├── schemas/
    │   │   └── document.py                   # 文档上传与任务状态 Schema
    │   ├── api/
    │   │   ├── chat.py                       # SSE 流式问答路由（/api/chat/stream）
    │   │   └── v1/
    │   │       ├── router.py                 # v1 路由聚合
    │   │       └── documents.py              # 文档上传与异步任务查询路由
    │   ├── rag/
    │   │   ├── parser/                       # PDF / DOCX / Markdown / TXT 解析器
    │   │   ├── chunker/                      # 边界感知重叠分块器
    │   │   ├── embedder/                     # OpenAI 兼容 Embedding 客户端
    │   │   ├── retriever/                    # Qdrant 向量存储与权限过滤封装
    │   │   └── ingest.py                     # 端到端入库编排流水线
    │   ├── services/
    │   │   ├── llm.py                        # OpenAI 兼容异步流式问答客户端
    │   │   └── rag/
    │   │       ├── embeddings.py             # 查询向量化适配器
    │   │       └── retriever.py              # Dense + BM25 + RRF 部门隔离混合检索器
    │   └── worker/
    │       ├── celery_app.py                 # Celery 实例配置
    │       └── tasks/
    │           └── document_tasks.py         # 文档异步入库 Celery Task
    └── tests/
        ├── test_dept_isolation.py            # 部门权限隔离与流式问答红线测试
        └── unit/
            └── test_ingestion_pipeline.py    # 解析/分块/入库/上传链路单元测试
```

详细表结构与权限隔离架构见：[docs/database-design.md](docs/database-design.md)。
