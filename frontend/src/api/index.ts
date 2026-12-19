import request, { getStoredToken } from '@/api/request'
import type {
  DashboardStats,
  DepartmentItem,
  DocumentItem,
  LoginPayload,
  Paginated,
  QALogItem,
  RetrievedChunkMeta,
  TokenResponse,
  UserItem,
  UserMe,
} from '@/types'

// --- Auth ---
export const authApi = {
  login: (data: LoginPayload): Promise<TokenResponse> => request.post('/auth/login', data),
  me: (): Promise<UserMe> => request.get('/auth/me'),
}

// --- Dashboard ---
export const dashboardApi = {
  stats: (): Promise<DashboardStats> => request.get('/dashboard/stats'),
}

// --- Departments ---
export const departmentApi = {
  list: (params?: { tree?: boolean; include_inactive?: boolean }): Promise<DepartmentItem[]> =>
    request.get('/departments', { params }),
  create: (data: {
    name: string
    code: string
    parent_id?: number | null
    feishu_dept_id?: string | null
    description?: string | null
    sort_order?: number
  }): Promise<DepartmentItem> => request.post('/departments', data),
  update: (
    id: number,
    data: {
      name?: string
      code?: string
      parent_id?: number | null
      feishu_dept_id?: string | null
      description?: string | null
      sort_order?: number
      is_active?: boolean
    },
  ): Promise<DepartmentItem> => request.put(`/departments/${id}`, data),
  remove: (id: number): Promise<{ message: string }> => request.delete(`/departments/${id}`),
}

// --- Users ---
export const userApi = {
  list: (params: {
    page?: number
    page_size?: number
    keyword?: string
    department_id?: number
  }): Promise<Paginated<UserItem>> => request.get('/users', { params }),
  create: (data: {
    username: string
    password: string
    email?: string | null
    full_name?: string
    role: string
    feishu_open_id?: string | null
    department_ids: number[]
    is_active?: boolean
  }): Promise<UserItem> => request.post('/users', data),
  update: (
    id: number,
    data: {
      email?: string | null
      full_name?: string
      role?: string
      password?: string
      feishu_open_id?: string | null
      department_ids?: number[]
      is_active?: boolean
    },
  ): Promise<UserItem> => request.put(`/users/${id}`, data),
  remove: (id: number): Promise<{ message: string }> => request.delete(`/users/${id}`),
}

// --- Documents ---
export const documentApi = {
  list: (params: {
    page?: number
    page_size?: number
    keyword?: string
    status?: string
    department_id?: number
  }): Promise<Paginated<DocumentItem>> => request.get('/documents', { params }),
  upload: (file: File, departmentIds: number[], title?: string): Promise<DocumentItem> => {
    const form = new FormData()
    form.append('file', file)
    form.append('department_ids', JSON.stringify(departmentIds))
    if (title?.trim()) {
      form.append('title', title.trim())
    }
    return request.post('/documents', form, {
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: 120000,
    })
  },
  updatePermissions: (
    id: number,
    departmentIds: number[],
  ): Promise<{ document_id: number; permission_version: number; allowed_dept_ids: number[] }> =>
    request.put(`/documents/${id}/permissions`, { department_ids: departmentIds }),
  remove: (id: number): Promise<{ message: string }> => request.delete(`/documents/${id}`),
}

// --- QA Logs & SSE Chat ---
export const qaApi = {
  logs: (params: {
    page?: number
    page_size?: number
    source?: string
    status?: string
    keyword?: string
  }): Promise<Paginated<QALogItem>> => request.get('/qa-logs', { params }),
  feedback: (logId: number, feedback: 1 | -1): Promise<QALogItem> =>
    request.post(`/qa-logs/${logId}/feedback`, { feedback }),
}

export interface ChatStreamCallbacks {
  onToken: (text: string) => void
  onDone: (meta: {
    sources: string[]
    chunks?: RetrievedChunkMeta[]
    trace_id?: string
    log_id?: number | null
  }) => void
  onError: (message: string) => void
}

export async function streamChatQuestion(
  question: string,
  callbacks: ChatStreamCallbacks,
  signal?: AbortSignal,
): Promise<void> {
  const token = getStoredToken()
  const resp = await fetch('/api/chat/stream', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: JSON.stringify({ question }),
    signal,
  })

  if (!resp.ok || !resp.body) {
    callbacks.onError(`请求失败 (HTTP ${resp.status})`)
    return
  }

  const reader = resp.body.getReader()
  const decoder = new TextDecoder('utf-8')
  let buffer = ''
  let currentEvent = 'message'

  while (true) {
    const { done, value } = await reader.read()
    if (done) break
    buffer += decoder.decode(value, { stream: true })
    const lines = buffer.split(/\r?\n/)
    buffer = lines.pop() ?? ''

    for (const rawLine of lines) {
      const line = rawLine.trim()
      if (!line) {
        currentEvent = 'message'
        continue
      }
      if (line.startsWith('event:')) {
        currentEvent = line.slice(6).trim()
      } else if (line.startsWith('data:')) {
        const payloadStr = line.slice(5).trim()
        try {
          const payload = JSON.parse(payloadStr)
          if (currentEvent === 'token' && typeof payload.text === 'string') {
            callbacks.onToken(payload.text)
          } else if (currentEvent === 'done') {
            callbacks.onDone(payload)
          } else if (currentEvent === 'error') {
            callbacks.onError(payload.message || '问答服务异常')
          }
        } catch {
          // Ignore malformed keepalive chunks
        }
      }
    }
  }
}
