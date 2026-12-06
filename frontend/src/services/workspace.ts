import { apiFetch, authHeaders, errorDetail, saveSession } from './api'

export interface WorkspaceRepository {
  id: string
  name: string
  source_type: string
  source_url: string | null
  default_branch: string | null
  indexed_commit_sha: string | null
  indexed_at: string | null
  created_at: string
  index_status: string | null
  file_count: number
}

export interface SourceFile {
  path: string
  language: string
  line_count: number
}

export interface SourceDocument extends SourceFile {
  content: string
  commit_sha: string
}

export interface Structure {
  files: SourceFile[]
  languages: { name: string; files: number }[]
  commit_sha: string | null
}

export interface CodeSymbol {
  id: string
  path: string
  name: string
  qualified_name: string
  kind: string
  start_line: number
  end_line: number
  signature: string | null
  parent_name: string | null
}

export interface FileDependency {
  id: string
  path: string
  target: string
  target_path: string | null
  kind: string
  start_line: number
}

export interface SearchMatch {
  path: string
  line: number
  text: string
}

export interface SourceSearch {
  items: SearchMatch[]
  truncated: boolean
}

export interface Architecture {
  commit_sha: string | null
  nodes: { id: string; label: string; kind: string; path: string; start_line: number }[]
  edges: { id: string; source: string; target: string; kind: string }[]
  truncated: boolean
}

export interface SourceLocation {
  path: string
  start_line?: number
  end_line?: number
  commit_sha?: string
}

export interface Citation extends SourceLocation {
  id: number | string
  start_line: number
  end_line: number
  commit_sha: string
  symbol?: string | null
  preview?: string | null
}

export interface IndexJob {
  id: string
  status: string
  branch: string | null
  commit_sha: string | null
  error: string | null
}

export interface ConversationSummary {
  id: string
  repository_id: string
  title: string
  created_at: string
  updated_at: string
}

export interface ConversationMessage {
  id: string
  role: 'user' | 'assistant'
  content: string
  citations?: Citation[]
  commit_sha?: string | null
  mode?: AnswerMode
  provider?: string
}

export interface Conversation extends ConversationSummary {
  messages: ConversationMessage[]
}

export type AssistantMode = 'ask' | 'analyze' | 'review' | 'test'
type AnswerMode = 'understand' | 'search' | 'analyze' | 'review' | 'test'

interface AssistantRequest {
  repository_id: string
  question: string
  conversation_id?: string
  path?: string
  commit_sha?: string
}

export interface AssistantAnswer {
  conversation_id: string
  message_id: string
  mode: AnswerMode
  answer: string
  citations: Citation[]
  followups: string[]
  commit_sha: string
  verified: boolean
  provider: string
}

interface Page<T> {
  items: T[]
  total: number
}

function repoPath(id: string, subpath = '', params?: Record<string, string | undefined>) {
  const query = new URLSearchParams()
  Object.entries(params ?? {}).forEach(([key, value]) => {
    if (value !== undefined) query.set(key, value)
  })
  const search = query.toString()
  return `/repositories/${encodeURIComponent(id)}${subpath}${search ? `?${search}` : ''}`
}

export const workspaceApi = {
  repository: (id: string, signal?: AbortSignal) => apiFetch<WorkspaceRepository>(repoPath(id), { signal }),
  structure: (id: string, sha?: string, signal?: AbortSignal) =>
    apiFetch<Structure>(repoPath(id, '/structure', { commit_sha: sha }), { signal }),
  file: (id: string, path: string, sha?: string, signal?: AbortSignal) =>
    apiFetch<SourceDocument>(repoPath(id, '/file', { path, commit_sha: sha }), { signal }),
  symbols: (id: string, path: string, sha?: string, signal?: AbortSignal) =>
    apiFetch<Page<CodeSymbol>>(repoPath(id, '/symbols', { path, commit_sha: sha, limit: '100' }), { signal }),
  dependencies: (id: string, path: string, sha?: string, signal?: AbortSignal) =>
    apiFetch<Page<FileDependency>>(repoPath(id, '/dependencies', { path, commit_sha: sha, limit: '100' }), { signal }),
  architecture: (id: string, sha?: string, signal?: AbortSignal) =>
    apiFetch<Architecture>(repoPath(id, '/architecture', { commit_sha: sha }), { signal }),
  search: (id: string, q: string, sha?: string, signal?: AbortSignal) =>
    apiFetch<SourceSearch>(repoPath(id, '/search', { q, commit_sha: sha }), { signal }),
  index: (id: string, file?: File) => {
    const body = file ? new FormData() : undefined
    if (file) body?.set('file', file)
    return apiFetch<IndexJob>(repoPath(id, '/index'), { method: 'POST', body })
  },
  indexStatus: (id: string, signal?: AbortSignal) => apiFetch<IndexJob | null>(repoPath(id, '/index-status'), { signal }),
  conversations: (id: string, signal?: AbortSignal) =>
    apiFetch<ConversationSummary[]>(`/conversations?repository_id=${encodeURIComponent(id)}&limit=50`, { signal }),
  conversation: (id: string, signal?: AbortSignal) =>
    apiFetch<Conversation>(`/conversations/${encodeURIComponent(id)}`, { signal }),
}

const assistantEndpoints: Record<AssistantMode, string> = {
  ask: 'chat',
  analyze: 'analyze',
  review: 'review',
  test: 'generate-tests',
}

export async function streamAssistant(
  mode: AssistantMode,
  request: AssistantRequest,
  onDelta: (text: string) => void,
  signal: AbortSignal,
  onConversation?: (id: string) => void,
): Promise<AssistantAnswer> {
  const headers = new Headers(authHeaders())
  headers.set('Content-Type', 'application/json')
  headers.set('Accept', 'text/event-stream')
  const response = await fetch(`/api/${assistantEndpoints[mode]}`, {
    method: 'POST',
    headers,
    body: JSON.stringify({ ...request, stream: true }),
    signal,
  })
  if (!response.ok) {
    const body = await response.json().catch(() => null)
    if (response.status === 401 && headers.has('Authorization')) {
      saveSession(null)
      window.dispatchEvent(new CustomEvent('codeatlas:session-expired'))
    }
    throw new Error(errorDetail(body) ?? `The assistant request failed (${response.status}).`)
  }
  if (!response.body) throw new Error('The assistant returned an empty response.')
  if (!response.headers.get('content-type')?.includes('text/event-stream')) {
    return response.json() as Promise<AssistantAnswer>
  }

  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  let answer: AssistantAnswer | undefined

  function processEvent(event: string) {
    const lines = event.split(/\r?\n/)
    const name = lines.find((line) => line.startsWith('event:'))?.slice(6).trim()
    const content = lines
      .filter((line) => line.startsWith('data:'))
      .map((line) => line.slice(5).trimStart())
      .join('\n')
    if (!content) return
    const data = JSON.parse(content)
    if (name === 'meta' && typeof data.conversation_id === 'string') onConversation?.(data.conversation_id)
    if (name === 'delta' && typeof data.text === 'string') onDelta(data.text)
    if (name === 'error') throw new Error(errorDetail(data) ?? 'The assistant request failed.')
    if (name === 'done') answer = data as AssistantAnswer
  }

  try {
    while (!answer) {
      const { value, done } = await reader.read()
      buffer += decoder.decode(value, { stream: !done })
      const events = buffer.split(/\r?\n\r?\n/)
      buffer = events.pop() ?? ''
      events.forEach(processEvent)
      if (done) {
        if (buffer) processEvent(buffer)
        break
      }
    }
  } finally {
    await reader.cancel().catch(() => undefined)
    reader.releaseLock()
  }
  if (!answer) throw new Error('The assistant connection ended before the answer was complete.')
  return answer
}
