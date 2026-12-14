# 核心数据库表结构设计（PostgreSQL 16）

## 1. 设计原则与权限隔离协同

1. **强部门级隔离（检索前过滤 / Pre-filtering）**：
   - PostgreSQL 中的 `user_departments` 与 `document_departments` 是权限关系的**唯一事实来源（Source of Truth）**。
   - 当 Celery Worker 对文档分块并写入 Qdrant 时，必须从 `document_departments` 读取该文档授权的部门 ID 列表，作为整数数组写入每个 Chunk 的 Payload：`allowed_depts: [1, 3]`，并在 Qdrant 上为 `allowed_depts` 建立 Payload 索引。
   - 任何检索请求（Web 端或飞书机器人）必须先通过 PG（或带短时失效策略的 Redis 缓存）解析当前用户的 `user_dept_ids`，然后：
     - **向量检索**：在 Qdrant 查询条件中强制注入 `Filter(must=[FieldCondition(key="allowed_depts", match=MatchAny(any=user_dept_ids))])`；若 `user_dept_ids` 为空，直接拦截返回空召回，绝不放行请求。
     - **BM25 全文/稀疏检索**：同样基于 Qdrant Sparse Vector + 同一份 `Filter`，或在 BM25 检索前先限定允许的 `doc_id` 集合，确保向量路与关键词路均满足 Pre-filtering。
2. **权限变更一致性**：
   - `documents.permission_version` 记录文档权限版本号；每次修改 `document_departments` 时版本号自增，并触发 Celery 异步任务通过 Qdrant `set_payload` 更新该 `document_id` 下全部 Chunks 的 `allowed_depts`。
3. **时间与审计**：
   - 所有业务表采用 `BIGINT GENERATED ALWAYS AS IDENTITY` 主键（与 Qdrant Payload 中整型的 `allowed_depts`、`document_id` 高效对齐），时间字段统一使用 `TIMESTAMPTZ`。

---

## 2. 实体关系图（ER Diagram）

```mermaid
erDiagram
    users ||--o{ user_departments : "belongs to"
    departments ||--o{ user_departments : "contains"
    departments ||--o{ departments : "parent_id"
    users ||--o{ documents : "uploads"
    documents ||--o{ document_departments : "authorized to"
    departments ||--o{ document_departments : "can access"
    users ||--o{ qa_logs : "asks"

    users {
        bigint id PK
        varchar username UK
        varchar email UK
        varchar password_hash
        varchar full_name
        varchar role
        varchar feishu_open_id UK
        varchar feishu_union_id UK
        boolean is_active
        timestamptz last_login_at
        timestamptz created_at
        timestamptz updated_at
    }

    departments {
        bigint id PK
        varchar name
        varchar code UK
        bigint parent_id FK
        varchar path
        varchar feishu_dept_id UK
        text description
        int sort_order
        boolean is_active
        timestamptz created_at
        timestamptz updated_at
    }

    user_departments {
        bigint id PK
        bigint user_id FK
        bigint department_id FK
        boolean is_primary
        varchar role_in_dept
        timestamptz created_at
    }

    documents {
        bigint id PK
        varchar title
        varchar file_name
        varchar file_ext
        bigint file_size
        varchar file_hash
        varchar storage_path
        bigint uploader_id FK
        varchar status
        varchar celery_task_id
        int chunk_count
        text error_message
        varchar qdrant_collection
        int permission_version
        boolean is_deleted
        timestamptz created_at
        timestamptz updated_at
    }

    document_departments {
        bigint id PK
        bigint document_id FK
        bigint department_id FK
        bigint granted_by FK
        timestamptz created_at
    }

    qa_logs {
        bigint id PK
        varchar trace_id UK
        bigint user_id FK
        varchar source
        varchar feishu_chat_id
        varchar feishu_message_id
        text question
        text answer
        jsonb queried_dept_ids
        jsonb retrieved_chunks
        varchar model_name
        int prompt_tokens
        int completion_tokens
        int latency_ms
        varchar status
        text error_message
        smallint feedback
        timestamptz created_at
    }
```

---

## 3. 核心表结构详细定义

### 3.1 `users`（用户表）

存储系统账号及飞书身份绑定信息。

| 字段名 | 类型 | 约束 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| `id` | `BIGINT` | `PK, GENERATED ALWAYS AS IDENTITY` | - | 用户主键 ID |
| `username` | `VARCHAR(64)` | `UNIQUE, NOT NULL` | - | 登录用户名 |
| `email` | `VARCHAR(128)` | `UNIQUE, NULL` | `NULL` | 邮箱 |
| `password_hash` | `VARCHAR(255)` | `NOT NULL` | - | 密码哈希（bcrypt/argon2） |
| `full_name` | `VARCHAR(64)` | `NOT NULL` | `''` | 姓名/展示名称 |
| `role` | `VARCHAR(20)` | `NOT NULL` | `'member'` | 系统角色：`super_admin` / `dept_admin` / `member` |
| `feishu_open_id` | `VARCHAR(64)` | `UNIQUE, NULL` | `NULL` | 飞书应用内用户唯一标识（用于 Bot 身份映射） |
| `feishu_union_id` | `VARCHAR(64)` | `UNIQUE, NULL` | `NULL` | 飞书企业统一用户标识（可选） |
| `is_active` | `BOOLEAN` | `NOT NULL` | `TRUE` | 是否启用（禁用后禁止登录和问答） |
| `last_login_at` | `TIMESTAMPTZ` | `NULL` | `NULL` | 最近登录时间 |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL` | `NOW()` | 创建时间 |
| `updated_at` | `TIMESTAMPTZ` | `NOT NULL` | `NOW()` | 更新时间 |

- **索引**：`uk_users_username`、`uk_users_email`、`uk_users_feishu_open_id`、`idx_users_is_active`。

---

### 3.2 `departments`（部门表）

支持企业树形组织架构，并可与飞书部门 ID 对齐。

| 字段名 | 类型 | 约束 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| `id` | `BIGINT` | `PK, GENERATED ALWAYS AS IDENTITY` | - | 部门主键 ID（写入 Qdrant `allowed_depts`） |
| `name` | `VARCHAR(100)` | `NOT NULL` | - | 部门名称 |
| `code` | `VARCHAR(64)` | `UNIQUE, NOT NULL` | - | 部门编码（如 `ENG`, `HR`, `FIN`） |
| `parent_id` | `BIGINT` | `FK -> departments(id) ON DELETE SET NULL` | `NULL` | 上级部门 ID（顶级部门为 `NULL`） |
| `path` | `VARCHAR(512)` | `NOT NULL` | `'/'` | 物化路径（如 `/1/4/`），便于快速查询子部门 |
| `feishu_dept_id` | `VARCHAR(64)` | `UNIQUE, NULL` | `NULL` | 飞书开放平台部门 ID（可选同步） |
| `description` | `TEXT` | `NULL` | `NULL` | 部门描述 |
| `sort_order` | `INTEGER` | `NOT NULL` | `0` | 排序权重 |
| `is_active` | `BOOLEAN` | `NOT NULL` | `TRUE` | 是否启用 |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL` | `NOW()` | 创建时间 |
| `updated_at` | `TIMESTAMPTZ` | `NOT NULL` | `NOW()` | 更新时间 |

- **索引**：`uk_departments_code`、`uk_departments_feishu_dept_id`、`idx_departments_parent_id`、`idx_departments_path`。

---

### 3.3 `user_departments`（用户-部门关联表）

支持一个用户隶属多个部门（如跨部门项目负责人、兼职多部门顾问）。

| 字段名 | 类型 | 约束 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| `id` | `BIGINT` | `PK, GENERATED ALWAYS AS IDENTITY` | - | 关联记录 ID |
| `user_id` | `BIGINT` | `NOT NULL, FK -> users(id) ON DELETE CASCADE` | - | 用户 ID |
| `department_id` | `BIGINT` | `NOT NULL, FK -> departments(id) ON DELETE CASCADE` | - | 部门 ID |
| `is_primary` | `BOOLEAN` | `NOT NULL` | `FALSE` | 是否为主部门 |
| `role_in_dept` | `VARCHAR(32)` | `NOT NULL` | `'member'` | 部门内角色：`manager` / `member` |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL` | `NOW()` | 关联创建时间 |

- **唯一约束**：`UNIQUE (user_id, department_id)`。
- **索引**：`idx_user_departments_user_id`、`idx_user_departments_department_id`。

---

### 3.4 `documents`（文档表）

记录上传的原始文档元数据、Celery 异步处理状态及向量同步版本。

| 字段名 | 类型 | 约束 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| `id` | `BIGINT` | `PK, GENERATED ALWAYS AS IDENTITY` | - | 文档主键 ID |
| `title` | `VARCHAR(255)` | `NOT NULL` | - | 文档展示标题 |
| `file_name` | `VARCHAR(255)` | `NOT NULL` | - | 原始文件名 |
| `file_ext` | `VARCHAR(16)` | `NOT NULL` | - | 扩展名：`pdf` / `docx` / `md` / `txt` |
| `file_size` | `BIGINT` | `NOT NULL` | - | 文件字节数 |
| `file_hash` | `VARCHAR(64)` | `NOT NULL` | - | 文件 SHA-256 哈希（用于去重与变更校验） |
| `storage_path` | `VARCHAR(512)` | `NOT NULL` | - | 本地/对象存储路径 |
| `uploader_id` | `BIGINT` | `NULL, FK -> users(id) ON DELETE SET NULL` | `NULL` | 上传者用户 ID |
| `status` | `VARCHAR(24)` | `NOT NULL` | `'pending'` | 状态：`pending` / `processing` / `completed` / `failed` |
| `celery_task_id` | `VARCHAR(64)` | `NULL` | `NULL` | 异步解析任务 ID |
| `chunk_count` | `INTEGER` | `NOT NULL` | `0` | 切分后写入 Qdrant 的 Chunk 数量 |
| `error_message` | `TEXT` | `NULL` | `NULL` | 解析/向量化失败原因 |
| `qdrant_collection` | `VARCHAR(64)` | `NOT NULL` | `'feidoc_chunks'` | 所属 Qdrant Collection 名称 |
| `permission_version` | `INTEGER` | `NOT NULL` | `1` | 权限版本号（每次改权限 +1，用于校验同步一致性） |
| `is_deleted` | `BOOLEAN` | `NOT NULL` | `FALSE` | 软删除标记 |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL` | `NOW()` | 上传时间 |
| `updated_at` | `TIMESTAMPTZ` | `NOT NULL` | `NOW()` | 更新时间 |

- **索引**：`idx_documents_status`、`idx_documents_file_hash`、`idx_documents_uploader_id`、`idx_documents_is_deleted`。

---

### 3.5 `document_departments`（文档-部门权限表）

定义每篇文档允许哪些部门检索；直接决定写入 Qdrant Chunk Payload 的 `allowed_depts`。

| 字段名 | 类型 | 约束 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| `id` | `BIGINT` | `PK, GENERATED ALWAYS AS IDENTITY` | - | 权限记录 ID |
| `document_id` | `BIGINT` | `NOT NULL, FK -> documents(id) ON DELETE CASCADE` | - | 文档 ID |
| `department_id` | `BIGINT` | `NOT NULL, FK -> departments(id) ON DELETE CASCADE` | - | 被授权部门 ID |
| `granted_by` | `BIGINT` | `NULL, FK -> users(id) ON DELETE SET NULL` | `NULL` | 授权操作人 ID |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL` | `NOW()` | 授权时间 |

- **唯一约束**：`UNIQUE (document_id, department_id)`。
- **索引**：`idx_document_departments_document_id`、`idx_document_departments_department_id`。

---

### 3.6 `qa_logs`（问答日志表）

记录 Web 与飞书渠道的所有问答审计信息，保留检索前过滤使用的部门快照与命中 Chunk 明细，便于安全审计与效果调优。

| 字段名 | 类型 | 约束 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| `id` | `BIGINT` | `PK, GENERATED ALWAYS AS IDENTITY` | - | 日志主键 ID |
| `trace_id` | `VARCHAR(64)` | `UNIQUE, NOT NULL` | - | 全链路追踪 ID（UUID） |
| `user_id` | `BIGINT` | `NULL, FK -> users(id) ON DELETE SET NULL` | `NULL` | 提问用户 ID |
| `source` | `VARCHAR(20)` | `NOT NULL` | `'web'` | 渠道来源：`web` / `feishu` |
| `feishu_chat_id` | `VARCHAR(64)` | `NULL` | `NULL` | 飞书会话/群聊 ID |
| `feishu_message_id` | `VARCHAR(64)` | `NULL` | `NULL` | 飞书触发消息 ID（用于防重与回复引用） |
| `question` | `TEXT` | `NOT NULL` | - | 用户原始提问 |
| `answer` | `TEXT` | `NULL` | `NULL` | 模型最终回复 |
| `queried_dept_ids` | `JSONB` | `NOT NULL` | `'[]'::jsonb` | 本次检索强制使用的 `allowed_depts` 过滤快照 |
| `retrieved_chunks` | `JSONB` | `NOT NULL` | `'[]'::jsonb` | 召回片段明细：`[{chunk_id, doc_id, title, score, allowed_depts}]` |
| `model_name` | `VARCHAR(64)` | `NOT NULL` | `''` | 实际调用的大模型标识 |
| `prompt_tokens` | `INTEGER` | `NOT NULL` | `0` | 输入 Token 数 |
| `completion_tokens` | `INTEGER` | `NOT NULL` | `0` | 输出 Token 数 |
| `latency_ms` | `INTEGER` | `NOT NULL` | `0` | 端到端耗时（毫秒） |
| `status` | `VARCHAR(20)` | `NOT NULL` | `'success'` | 结果状态：`success` / `no_hit` / `unauthorized` / `error` |
| `error_message` | `TEXT` | `NULL` | `NULL` | 异常信息（若有） |
| `feedback` | `SMALLINT` | `NULL` | `NULL` | 用户反馈：`1`（赞）/ `-1`（踩）/ `NULL` |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL` | `NOW()` | 提问时间 |

- **索引**：`uk_qa_logs_trace_id`、`idx_qa_logs_user_id`、`idx_qa_logs_source`、`idx_qa_logs_created_at`、`idx_qa_logs_feishu_message_id`。

---

## 4. Qdrant Chunk Payload 结构约定（与 PG 对齐）

每条写入 Qdrant Collection `feidoc_chunks` 的 Point 结构如下：

```json
{
  "id": "uuid-v4",
  "vector": {
    "dense": [0.012, -0.034, "..."],
    "sparse": { "indices": [12, 88], "values": [1.42, 0.85] }
  },
  "payload": {
    "document_id": 42,
    "document_title": "2026年研发部架构规范.pdf",
    "chunk_index": 3,
    "content": "分块正文内容...",
    "page_number": 5,
    "permission_version": 1,
    "allowed_depts": [2, 5]
  }
}
```

- **强制索引**：Collection 初始化时必须调用 `create_payload_index` 为 `allowed_depts`（`PayloadSchemaType.INTEGER`）和 `document_id`（`PayloadSchemaType.INTEGER`）建立索引，保障高并发下的检索前过滤性能。
