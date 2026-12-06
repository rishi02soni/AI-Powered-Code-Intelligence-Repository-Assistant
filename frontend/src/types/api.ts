export interface User {
  id: string
  email: string
  name: string | null
}

export interface Session {
  access_token: string
  token_type: string
  user: User
}

export type IndexStatus = 'queued' | 'processing' | 'completed' | 'failed'

export interface Repository {
  id: string
  name: string
  source_type: 'github' | 'zip' | 'demo'
  source_url: string | null
  default_branch: string | null
  indexed_commit_sha: string | null
  indexed_at: string | null
  created_at: string
  updated_at: string
  index_status: IndexStatus | null
  file_count: number
  chunk_count: number
}

export interface IndexJob {
  id: string
  repository_id: string
  repository_name?: string
  status: IndexStatus
  branch: string | null
  commit_sha: string | null
  error: string | null
  stats: Record<string, unknown> | null
  created_at: string
  started_at: string | null
  finished_at: string | null
}

export interface DashboardSummary {
  repository_count: number
  file_count: number
  chunk_count: number
  indexing_count: number
  completed_count: number
  query_count: number
  input_tokens: number
  output_tokens: number
  recent_jobs: IndexJob[]
}

export interface Paginated<T> {
  items: T[]
  total: number
  limit: number
  offset: number
}

export interface GitHubImport {
  url: string
  name?: string
  branch?: string
  github_token?: string
}
