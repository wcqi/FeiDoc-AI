# FeiDoc AI — 支持按部门隔离的企业知识库助手

基于自研 RAG 引擎、FastAPI 后端管理台、Vue 3 前端与飞书长连接机器人构建的企业级知识库助手，核心保证**部门级数据隔离（检索前过滤 / Pre-filtering）**。

## 技术栈

| 模块 | 技术选型 |
| :--- | :--- |
| **后端 & AI 引擎** | Python 3.11 + FastAPI + SQLAlchemy 2.0 + Pydantic v2 + Alembic |
| **关系型数据库** | PostgreSQL 16（用户、部门、文档元数据、权限关系、问答审计日志） |
| **向量与混合检索** | Qdrant（Dense + Sparse/BM25 混合检索 + Payload `allowed_depts` 检索前过滤） |
| **缓存与异步任务** | Redis 7 + Celery（文档异步解析、切分、向量化与权限同步） |
| **大模型接入** | 兼容 OpenAI API 协议（通过 `.env` 切换 DeepSeek / 通义千问 / 本地 Ollama） |
| **前端管理台** | Vue 3 + TypeScript + Vite + Element Plus + Pinia |
| **飞书接入层** | 飞书官方 SDK `lark-oapi`（WebSocket 长连接模式，无需公网回调域名） |

---

## 一、完整项目目录结构（前后端分离）

```text
FeiDoc-AI/
├── .env.example                      # 环境变量模板（数据库/Redis/Qdrant/LLM/飞书密钥）
├── .gitignore                        # Git 忽略规则（排除 .env、缓存、上传文件等）
├── docker-compose.yml                # 基础设施编排（PostgreSQL 16 + Qdrant + Redis 7）
├── README.md                         # 项目说明与架构总览
├── docs/                             # 架构与设计文档
│   └── database-design.md            # 核心数据库表结构设计与权限隔离说明
│
├── backend/                          # Python 后端、自研 RAG 引擎、Celery Worker 与飞书接入
│   ├── pyproject.toml                # 依赖与构建配置（FastAPI/SQLAlchemy/Qdrant/Celery/lark-oapi）
│   ├── Dockerfile                    # 后端服务镜像
│   ├── alembic.ini                   # Alembic 数据库迁移配置
│   ├── alembic/                      # 数据库版本迁移脚本
│   │   ├── env.py
│   │   └── versions/
│   ├── app/
│   │   ├── main.py                   # FastAPI 应用入口（路由挂载、异常处理、生命周期）
│   │   ├── core/                     # 核心基础设施
│   │   │   ├── config.py             # Pydantic Settings（强类型读取 .env）
│   │   │   ├── security.py           # JWT 签发与校验、密码哈希（bcrypt/argon2）
│   │   │   ├── exceptions.py         # 全局业务异常定义与统一错误响应
│   │   │   └── logging.py            # 结构化日志配置（含 trace_id）
│   │   ├── db/                       # 数据库连接管理
│   │   │   ├── base.py               # SQLAlchemy DeclarativeBase 与公共 Mixin
│   │   │   └── session.py            # 异步引擎（FastAPI）与同步引擎（Celery/Alembic）
│   │   ├── models/                   # SQLAlchemy ORM 实体模型
│   │   │   ├── user.py               # User & UserDepartment 模型
│   │   │   ├── department.py         # Department 树形部门模型
│   │   │   ├── document.py           # Document & DocumentDepartment 模型
│   │   │   └── qa_log.py             # QALog 问答审计日志模型
│   │   ├── schemas/                  # Pydantic v2 请求/响应模型（严格类型约束）
│   │   │   ├── common.py             # 统一响应包装、分页参数
│   │   │   ├── auth.py               # 登录、Token、当前用户信息
│   │   │   ├── user.py               # 用户 CRUD 与部门绑定 DTO
│   │   │   ├── department.py         # 部门树 CRUD DTO
│   │   │   ├── document.py           # 文档上传、状态、部门权限分配 DTO
│   │   │   └── chat.py               # 问答请求、引用溯源、日志查询 DTO
│   │   ├── api/                      # HTTP API 路由层
│   │   │   ├── deps.py               # 依赖注入（当前登录态、RBAC 角色校验、用户 dept_ids 解析）
│   │   │   └── v1/
│   │   │       ├── router.py         # v1 路由聚合
│   │   │       ├── health.py         # 健康检查（PG / Qdrant / Redis）
│   │   │       ├── auth.py           # 登录 / 个人权限信息
│   │   │       ├── users.py          # 用户管理与部门分配
│   │   │       ├── departments.py    # 部门树管理
│   │   │       ├── documents.py      # 文档上传、列表、详情、删除、权限更新
│   │   │       └── chat.py           # 知识库问答（Web Playground）与问答日志审计
│   │   ├── services/                 # 业务服务层（编排 ORM 与 RAG/Worker）
│   │   │   ├── auth_service.py
│   │   │   ├── user_service.py
│   │   │   ├── department_service.py
│   │   │   ├── document_service.py
│   │   │   └── qa_service.py
│   │   ├── rag/                      # 自研 RAG 引擎（核心隔离域）
│   │   │   ├── parser/               # 多格式文档解析器
│   │   │   │   ├── base.py
│   │   │   │   ├── pdf_parser.py
│   │   │   │   ├── docx_parser.py
│   │   │   │   ├── markdown_parser.py
│   │   │   │   └── factory.py
│   │   │   ├── chunker/              # 文本分块（保留标题层级、页码、chunk 索引）
│   │   │   │   └── text_splitter.py
│   │   │   ├── embedder/             # OpenAI 兼容向量化客户端
│   │   │   │   └── openai_embedder.py
│   │   │   ├── retriever/            # 检索与混合排序层（强制 Pre-filtering）
│   │   │   │   ├── qdrant_store.py   # Qdrant Collection/Payload 索引 & allowed_depts 过滤检索
│   │   │   │   ├── bm25_retriever.py # 中文分词 BM25 稀疏检索（同源 allowed_depts 预过滤）
│   │   │   │   └── hybrid_retriever.py # Dense + BM25 RRF 融合检索
│   │   │   ├── llm/                  # OpenAI 兼容大模型客户端与提示词模板
│   │   │   │   ├── client.py
│   │   │   │   └── prompts.py
│   │   │   └── pipeline.py           # RAG 端到端编排（权限校验 -> 混合检索 -> 引用生成）
│   │   ├── worker/                   # Celery 异步任务层
│   │   │   ├── celery_app.py         # Celery 实例与队列配置
│   │   │   └── tasks/
│   │   │       ├── document_tasks.py # 文档异步解析 -> 分块 -> 向量化 -> 写入 Qdrant
│   │   │       └── permission_tasks.py # 文档部门权限变更 -> 同步更新 Qdrant Payload
│   │   └── feishu/                   # 飞书 WebSocket 长连接接入层
│   │       ├── bot_runner.py         # lark-oapi WSClient 启动入口
│   │       ├── user_resolver.py      # 飞书 open_id -> 系统用户与所属 dept_ids 映射
│   │       ├── message_handler.py    # 接收消息 -> 调用 RAG Pipeline -> 回写审计日志
│   │       └── card_builder.py       # 飞书交互式消息卡片构建（含引用来源与权限提示）
│   └── tests/                        # 自动化测试
│       ├── unit/
│       └── integration/
│           └── test_dept_isolation.py # 部门权限检索前过滤红线测试
│
└── frontend/                         # Vue 3 + TypeScript + Element Plus 管理台
    ├── package.json
    ├── tsconfig.json
    ├── vite.config.ts
    ├── index.html
    └── src/
        ├── main.ts
        ├── App.vue
        ├── api/                      # Axios 封装与接口模块
        │   ├── request.ts            # 拦截器、Token 注入、统一错误提示
        │   ├── auth.ts
        │   ├── user.ts
        │   ├── department.ts
        │   ├── document.ts
        │   └── chat.ts
        ├── types/                    # TypeScript 接口类型定义
        │   ├── auth.ts
        │   ├── org.ts
        │   ├── document.ts
        │   └── chat.ts
        ├── stores/                   # Pinia 状态管理
        │   ├── auth.ts
        │   └── app.ts
        ├── router/                   # 路由表与权限守卫
        │   └── index.ts
        ├── layouts/                  # 管理台主布局（侧边栏、顶栏）
        │   └── AdminLayout.vue
        └── views/                    # 业务页面
            ├── login/
            │   └── LoginView.vue
            ├── dashboard/
            │   └── DashboardView.vue # 文档/问答统计概览
            ├── documents/
            │   └── DocumentListView.vue # 上传、解析状态轮询、部门可见范围设置
            ├── organization/
            │   ├── DepartmentView.vue   # 部门树管理
            │   └── UserView.vue         # 用户管理与部门绑定、飞书 open_id 绑定
            ├── chat/
            │   └── ChatPlaygroundView.vue # 在线问答测试台与引用 Chunk 溯源预览
            └── logs/
                └── QaLogView.vue        # 问答审计日志（查看命中部门快照与引用详情）
```

---

## 二、基础设施快速启动（Step 1）

```bash
# 1. 复制环境变量模板
cp .env.example .env

# 2. 启动 PostgreSQL 16、Qdrant、Redis 7
docker compose up -d

# 3. 检查容器健康状态
docker compose ps
```

详细表结构与权限隔离设计见：[docs/database-design.md](docs/database-design.md)。
