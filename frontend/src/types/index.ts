export interface DepartmentBrief {
  id: number
  name: string
  code: string
}

export interface UserMe {
  id: number
  username: string
  email: string | null
  full_name: string
  role: 'super_admin' | 'dept_admin' | 'member'
  feishu_open_id: string | null
  is_active: boolean
  last_login_at: string | null
  departments: DepartmentBrief[]
  dept_ids: number[]
}

export interface LoginPayload {
  username: string
  password: string
}

export interface TokenResponse {
  access_token: string
  token_type: string
  expires_in: number
  user: UserMe
}

export interface Paginated<T> {
  items: T[]
  total: number
  page: number
  page_size: number
}

export interface DepartmentItem {
  id: number
  name: string
  code: string
  parent_id: number | null
  path: string
  feishu_dept_id: string | null
  description: string | null
  sort_order: number
  is_active: boolean
  created_at: string
  updated_at: string
  children?: DepartmentItem[]
}

export interface UserItem {
  id: number
  username: string
  email: string | null
  full_name: string
  role: 'super_admin' | 'dept_admin' | 'member'
  feishu_open_id: string | null
  feishu_union_id: string | null
  is_active: boolean
  last_login_at: string | null
  created_at: string
  updated_at: string
  departments: DepartmentBrief[]
  dept_ids: number[]
}

export interface DocumentItem {
  id: number
  title: string
  file_name: string
  file_ext: string
  file_size: number
  file_hash: string
  uploader_id: number | null
  uploader_name: string | null
  status: 'pending' | 'processing' | 'completed' | 'failed'
  celery_task_id: string | null
  chunk_count: number
  error_message: string | null
  qdrant_collection: string
  permission_version: number
  departments: DepartmentBrief[]
  allowed_dept_ids: number[]
  created_at: string
  updated_at: string
}

export interface RetrievedChunkMeta {
  chunk_id: string
  doc_id?: string | number | null
  title: string
  score: number
  page_number?: number | null
  allowed_depts: (number | string)[]
  snippet?: string
}

export interface QALogItem {
  id: number
  trace_id: string
  user_id: number | null
  username: string | null
  source: 'web' | 'feishu'
  feishu_chat_id: string | null
  feishu_message_id: string | null
  question: string
  answer: string | null
  queried_dept_ids: number[]
  retrieved_chunks: RetrievedChunkMeta[]
  model_name: string
  prompt_tokens: number
  completion_tokens: number
  latency_ms: number
  status: 'success' | 'no_hit' | 'unauthorized' | 'error'
  error_message: string | null
  feedback: 1 | -1 | null
  created_at: string
}

export interface DashboardStats {
  total_documents: number
  completed_documents: number
  processing_documents: number
  failed_documents: number
  total_departments: number
  total_users: number
  total_qa_logs: number
  web_qa_count: number
  feishu_qa_count: number
  recent_qa_logs: Array<{
    id: number
    trace_id: string
    user_id: number | null
    username: string | null
    source: string
    question: string
    status: string
    latency_ms: number
    created_at: string
  }>
}
