const API_BASE_URL = '/api'
import type { AgentResponse, ChatRequest } from '../chat/contracts'
import { mockChatEnabled } from '../chat/mock-mode'

export class ApiError extends Error {
  constructor(
    public status: number,
    public data: unknown
  ) {
    super('API request failed')
    this.name = 'ApiError'
  }
}

export async function apiRequest<T>(
  path: string,
  options: RequestInit = {},
  workspaceCode?: string,
): Promise<T> {
  if (mockChatEnabled) {
    if (path === '/documents' && (!options.method || options.method === 'GET')) return [] as T
    throw new Error('Document mutations are disabled in chat mock mode')
  }
  if (workspaceCode !== undefined) {
    const headers = new Headers(options.headers)
    headers.set('X-Workspace-Code', workspaceCode)
    options = { ...options, headers }
  }
  const response = await fetch(`${API_BASE_URL}${path}`, options)

  const body = await response.text()
  const data: unknown = body ? JSON.parse(body) : null

  if (!response.ok) {
    throw new ApiError(response.status, data)
  }

  return data as T
}

const previewWorkspaces = new Set(['demo'])

export async function workspaceExists(code: string): Promise<boolean> {
  if (mockChatEnabled) return previewWorkspaces.has(code)
  const result = await apiRequest<{ exists: boolean }>('/workspaces/current', {}, code)
  if (typeof result?.exists !== 'boolean') throw new Error('Invalid workspace lookup response')
  return result.exists
}

export async function createWorkspace(code: string): Promise<void> {
  if (mockChatEnabled) {
    previewWorkspaces.add(code)
    return
  }
  const result = await apiRequest<{ exists: boolean }>('/workspaces/current', { method: 'POST' }, code)
  if (result?.exists !== true) throw new Error('Invalid workspace creation response')
}

// ========================================
// C1：Documents 文件列表接口
// 对应 Issue #8 的 GET /api/documents
// ========================================

// 定义后端返回的 PDF 文件信息格式
export type ApiDocument = {
  country?: 'CN' | 'KR' | null
  document_id: string           // 文件唯一 ID，删除文件时使用
  filename: string              // PDF 文件名
  status: 'READY' | 'PROCESSING' | 'FAILED'  // 文件处理状态
  error_message: string | null  // 处理失败原因，正常时为 null
  page_count: number | null     // PDF 页数，尚未处理完成时可能为 null
  uploaded_at: string           // 文件上传时间
}

// 获取后端的真实文件列表
export function getDocuments(workspaceCode?: string): Promise<ApiDocument[]> {
  // GET 请求，最终访问 /api/documents
  return apiRequest<ApiDocument[]>('/documents', {
    method: 'GET',
  }, workspaceCode)
}

// ========================================
// C1：上传 PDF 文件接口
// POST /api/documents
// ========================================

// 把用户选择的 PDF 文件发送给后端
export function uploadDocument(file: File, workspaceCode?: string): Promise<ApiDocument> {
  const formData = new FormData()
  formData.append('file', file)

  return apiRequest<ApiDocument>('/documents', {
    method: 'POST',
    body: formData,
  }, workspaceCode)
}

// ========================================
// C1：删除 PDF 文件接口
// DELETE /api/documents/{id}
// ========================================

// 使用后端返回的 document_id 删除真实文件
export function deleteDocument(document_id: string, workspaceCode?: string): Promise<unknown> {
  return apiRequest<unknown>(
    `/documents/${encodeURIComponent(document_id)}`,
    {
      method: 'DELETE',
    },
    workspaceCode,
  )
}

// ========================================
// 统一处理后端 HTTP 400 / 500 错误
// 保留后端返回的 JSON 内容
// ========================================

export function getApiErrorData(error: unknown): unknown {
  if (error instanceof ApiError) {
    return error.data
  }

  return null
}

// 判断后端是否返回了 C5 格式的 SYSTEM_ERROR
export function isSystemErrorResponse(
  data: unknown
): data is {
  status: 'SYSTEM_ERROR'
  answer: null
  citations: unknown[]
  message: string
} {
  if (typeof data !== 'object' || data === null) {
    return false
  }

  const value = data as Record<string, unknown>

  return (
    value.status === 'SYSTEM_ERROR' &&
    value.answer === null &&
    Array.isArray(value.citations) &&
    typeof value.message === 'string'
  )
}

 // ========================================
 // C5：Chat 真实问答接口
 // POST /api/chat
 // ========================================

export type ApiChatCitation = {
  evidence_id: string
  filename: string
  page: number
  quote: string
}

export type ApiChatResponse = AgentResponse

export async function sendChatMessage(payload: ChatRequest, signal?: AbortSignal, workspaceCode?: string): Promise<ApiChatResponse> {
  if (mockChatEnabled) {
    const { sendMockChat } = await import('../mocks/chat-transport')
    return sendMockChat(payload, signal ?? new AbortController().signal, document.documentElement.lang === 'ko-KR')
  }
  return apiRequest<ApiChatResponse>('/chat', {
    method: 'POST',
    signal,
    headers: {
      'Content-Type': 'application/json',
    },
    body: JSON.stringify(payload),
  }, workspaceCode)
}

export type ChatSessionSummary = { session_id: string; title?: string; updated_at?: string }
export type ChatExecution = {
  execution_status: string
  retryable: boolean
  response: ApiChatResponse | null
}
export type ChatSessionDetail = ChatSessionSummary & {
  questions: {
    question_id: string
    message: string
    clarification?: AgentResponse['clarification']
    conditions?: Record<string, string>
  }[]
}

function sessionPath(sessionId: string) {
  return `/chat/sessions/${encodeURIComponent(sessionId)}`
}

function questionPath(sessionId: string, questionId: string) {
  return `${sessionPath(sessionId)}/questions/${encodeURIComponent(questionId)}`
}

export async function getChatSessions(workspaceCode?: string): Promise<ChatSessionSummary[]> {
  try {
    const { sessions } = await apiRequest<{ sessions: ChatSessionSummary[] }>('/chat/sessions', undefined, workspaceCode)
    return sessions
  } catch (error) {
    // Single mode does not register the saved-session endpoints.
    if (error instanceof ApiError && error.status === 404) return []
    throw error
  }
}
export const getChatSession = (sessionId: string, workspaceCode?: string) =>
  apiRequest<ChatSessionDetail>(sessionPath(sessionId), undefined, workspaceCode)
export const getChatExecution = (sessionId: string, questionId: string, workspaceCode?: string) =>
  apiRequest<ChatExecution>(`${questionPath(sessionId, questionId)}/execution`, undefined, workspaceCode)
export const cancelChatExecution = (sessionId: string, questionId: string, workspaceCode?: string) =>
  apiRequest<ChatExecution>(`${questionPath(sessionId, questionId)}/cancel`, { method: 'POST' }, workspaceCode)
export const deleteChatSession = (sessionId: string, workspaceCode?: string) =>
  apiRequest<void>(sessionPath(sessionId), { method: 'DELETE' }, workspaceCode)
