import type { DashboardSummary, GitHubImport, IndexJob, Paginated, Repository, Session, User } from '../types/api'

const sessionKey = 'codeatlas.session'

export class ApiError extends Error {
  constructor(readonly status: number, message: string) {
    super(message)
    this.name = 'ApiError'
  }
}

export function savedSession(): Session | null {
  const raw = sessionStorage.getItem(sessionKey)
  if (!raw) return null
  try {
    const decoded = JSON.parse(raw) as Session
    return decoded.access_token && decoded.user?.id ? decoded : null
  } catch {
    return null
  }
}

export function saveSession(session: Session | null) {
  if (session) {
    sessionStorage.setItem(sessionKey, JSON.stringify(session))
  } else {
    sessionStorage.removeItem(sessionKey)
  }
}

export function authHeaders(): Record<string, string> {
  const session = savedSession()
  return session ? { Authorization: `Bearer ${session.access_token}` } : {}
}

function validationMessages(details: unknown): string | undefined {
  if (!Array.isArray(details)) return undefined
  const messages = details.flatMap((issue: unknown) => {
    if (!issue || typeof issue !== 'object') return []
    const message = 'message' in issue ? issue.message : 'msg' in issue ? issue.msg : undefined
    if (typeof message !== 'string') return []
    const field = 'field' in issue && typeof issue.field === 'string' ? issue.field.split('.').at(-1) : undefined
    return [field && field !== 'body' ? `${field.replaceAll('_', ' ')} — ${message}` : message]
  })
  return messages.length ? [...new Set(messages)].join('. ') : undefined
}

export function errorDetail(body: unknown): string | undefined {
  if (!body || typeof body !== 'object') return undefined
  if ('error' in body && body.error && typeof body.error === 'object') {
    const { error } = body
    const details = 'details' in error ? validationMessages(error.details) : undefined
    if (details) return details
    if ('message' in error && typeof error.message === 'string') return error.message
  }
  const detail = 'detail' in body ? body.detail : 'message' in body ? body.message : undefined
  if (typeof detail === 'string') return detail
  if (detail && typeof detail === 'object' && 'message' in detail && typeof detail.message === 'string') {
    return detail.message
  }
  return validationMessages(detail)
}

export async function apiFetch<T>(path: string, options: RequestInit = {}): Promise<T> {
  const url = path.startsWith('/api/') ? path : `/api${path}`
  const headers = new Headers(authHeaders())
  new Headers(options.headers).forEach((value, name) => headers.set(name, value))
  if (typeof options.body === 'string' && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }
  if (!headers.has('Accept')) headers.set('Accept', 'application/json')

  let response: Response
  try {
    response = await fetch(url, { ...options, headers })
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') throw error
    throw new ApiError(0, 'Could not reach CodeAtlas. Check the connection and try again.')
  }

  if (!response.ok) {
    const body: unknown = await response.json().catch(() => null)
    if (response.status === 401 && headers.has('Authorization')) {
      saveSession(null)
      window.dispatchEvent(new CustomEvent('codeatlas:session-expired'))
    }
    throw new ApiError(response.status, errorDetail(body) ?? `The request failed (HTTP ${response.status}).`)
  }
  if (response.status === 204) return undefined as T
  return response.json() as Promise<T>
}

function post<T>(path: string, body?: unknown) {
  return apiFetch<T>(path, { method: 'POST', body: body === undefined ? undefined : JSON.stringify(body) })
}

let demoRequest: Promise<Session> | undefined

export const api = {
  login: (input: { email: string; password: string }) => post<Session>('/auth/login', input),
  register: (input: { name?: string; email: string; password: string }) => post<Session>('/auth/register', input),
  demo: () => {
    demoRequest ??= post<Session>('/auth/demo').finally(() => { demoRequest = undefined })
    return demoRequest
  },
  me: () => apiFetch<User>('/auth/me'),
  dashboard: (signal?: AbortSignal) => apiFetch<DashboardSummary>('/dashboard', { signal }),
  repositories: (limit = 20, offset = 0, signal?: AbortSignal) =>
    apiFetch<Paginated<Repository>>(`/repositories?limit=${limit}&offset=${offset}`, { signal }),
  repository: (id: string) => apiFetch<Repository>(`/repositories/${id}`),
  importGitHub: (input: GitHubImport) => post<Repository>('/repositories', input),
  importZip: (file: File, name?: string) => {
    const body = new FormData()
    body.append('file', file)
    if (name) body.append('name', name)
    return apiFetch<Repository>('/repositories', { method: 'POST', body })
  },
  deleteRepository: (id: string) => apiFetch<void>(`/repositories/${id}`, { method: 'DELETE' }),
  reindex: (id: string) => post<IndexJob>(`/repositories/${id}/index`),
  replaceArchive: (id: string, file: File) => {
    const body = new FormData()
    body.append('file', file)
    return apiFetch<IndexJob>(`/repositories/${id}/index`, { method: 'POST', body })
  },
}
