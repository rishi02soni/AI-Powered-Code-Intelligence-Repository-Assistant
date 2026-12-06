import {
  Activity, ArrowDownToLine, ArrowLeft, ArrowRight, ArrowUpRight, Braces, CircleAlert, FileCode2,
  FolderGit2, GitCommitHorizontal, Layers3, MessageSquareCode, Plus, ScanLine,
} from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { ImportDialog } from '../components/ImportDialog'
import { RemoveDialog } from '../components/RemoveDialog'
import { RepositoryCard } from '../components/RepositoryCard'
import { StatusBadge } from '../components/StatusBadge'
import { WorkspaceMap } from '../components/WorkspaceMap'
import { useDashboardData } from '../hooks/useDashboardData'
import { useRepositoryImport } from '../layouts/AppShell'
import { api } from '../services/api'
import type { DashboardSummary, IndexJob, Repository } from '../types/api'
import { formatNumber, timeAgo } from '../utils/format'

function DashboardHero({ sample, onImport }: { sample: Repository | undefined; onImport: () => void }) {
  return (
    <section className="dashboard-hero" aria-labelledby="hero-title">
      <WorkspaceMap />
      <div className="hero-content">
        <div className="hero-label"><ScanLine size={15} /> Repository intelligence</div>
        <h2 id="hero-title">Your codebase, mapped.</h2>
        <p>Explore source, trace dependencies, and get answers grounded in the code you ship.</p>
        <div className="hero-actions">
          <button type="button" className="button button-primary" onClick={onImport}><Plus size={16} /> Import repository</button>
          {sample && <Link className="button button-quiet" to={`/repositories/${sample.id}`}>Open sample <ArrowUpRight size={16} /></Link>}
        </div>
      </div>
    </section>
  )
}

function Metrics({ summary, loading }: { summary: DashboardSummary | null; loading: boolean }) {
  const items = [
    { label: 'Repositories', value: summary?.repository_count, icon: FolderGit2, detail: summary ? `${formatNumber(summary.completed_count)} indexed` : '' },
    { label: 'Indexed files', value: summary?.file_count, icon: FileCode2, detail: 'Across repositories' },
    { label: 'Code chunks', value: summary?.chunk_count, icon: Layers3, detail: 'Available for retrieval' },
    { label: 'AI requests', value: summary?.query_count, icon: MessageSquareCode, detail: summary?.query_count ? `${formatNumber(summary.input_tokens + summary.output_tokens)} tokens` : 'Across conversations' },
  ]

  return (
    <div className="metric-grid" aria-label="Workspace usage">
      {items.map(({ label, value, icon: Icon, detail }) => (
        <div className="metric-card" key={label}>
          <div className="metric-label"><Icon size={16} strokeWidth={1.8} /><span>{label}</span></div>
          <strong>{loading ? <span className="metric-skeleton" /> : value === undefined ? '—' : formatNumber(value)}</strong>
          <span className="metric-detail">{detail}</span>
        </div>
      ))}
    </div>
  )
}

function ActivityFeed({ jobs, loading }: { jobs: IndexJob[]; loading: boolean }) {
  return (
    <section className="activity-panel" aria-labelledby="activity-title">
      <div className="section-heading">
        <div><h2 id="activity-title">Recent activity</h2><p>Latest indexing jobs</p></div>
        <Activity className="section-icon" size={17} />
      </div>
      <div className="activity-list">
        {loading && <div className="activity-empty">Loading indexing activity…</div>}
        {!loading && jobs.length === 0 && <div className="activity-empty"><Activity size={20} /> Indexing activity will appear here.</div>}
        {jobs.slice(0, 5).map((job) => (
          <Link to={`/repositories/${job.repository_id}`} key={job.id} className="activity-row">
            <span className={`activity-row-icon activity-${job.status}`}><GitCommitHorizontal size={19} /></span>
            <span className="activity-copy"><strong>{job.repository_name || 'Repository index'}</strong><span>{timeAgo(job.finished_at ?? job.started_at ?? job.created_at)}</span></span>
            <StatusBadge status={job.status} />
          </Link>
        ))}
      </div>
    </section>
  )
}

const pageSize = 12

export function Dashboard({ listOnly = false }: { listOnly?: boolean }) {
  const [page, setPage] = useState(0)
  const [deleting, setDeleting] = useState<Repository | null>(null)
  const [replacing, setReplacing] = useState<Repository | null>(null)
  const [pending, setPending] = useState(false)
  const [actionError, setActionError] = useState('')
  const [feedback, setFeedback] = useState('')
  const openImport = useRepositoryImport()
  const { repositories, summary, loading, error, total, refresh } = useDashboardData(
    listOnly ? pageSize : 4,
    listOnly ? page * pageSize : 0,
    !listOnly,
  )
  const sample = repositories.find((repository) => repository.source_type === 'demo')

  async function reindex(repository: Repository) {
    setActionError('')
    setFeedback('')
    if (repository.source_type === 'zip') {
      setReplacing(repository)
      return
    }
    try {
      await api.reindex(repository.id)
      setFeedback(`Indexing queued for ${repository.name}.`)
      refresh()
    } catch (cause) {
      setActionError(cause instanceof Error ? cause.message : 'Could not queue the index.')
    }
  }

  async function remove() {
    if (!deleting) return
    setPending(true)
    try {
      await api.deleteRepository(deleting.id)
      setFeedback(`Removed ${deleting.name}.`)
      setDeleting(null)
      if (page > 0 && repositories.length === 1) setPage((current) => current - 1)
      refresh()
    } catch (cause) {
      setActionError(cause instanceof Error ? cause.message : 'Could not remove the repository.')
    } finally {
      setPending(false)
    }
  }

  return (
    <main className="dashboard page-container">
      <div className="page-heading">
        <div>
          <h1>{listOnly ? 'Repositories' : 'Overview'}</h1>
          <p>{listOnly ? 'Browse and manage repositories in this workspace.' : 'Monitor your repositories, indexing jobs, and usage.'}</p>
        </div>
        {!listOnly && summary && summary.indexing_count > 0 && (
          <span className="live-status"><span /> {summary.indexing_count} indexing</span>
        )}
      </div>
      {!listOnly && <DashboardHero sample={sample} onImport={openImport} />}
      {!listOnly && <Metrics summary={summary} loading={loading} />}

      {error && <div className="inline-notice inline-error" role="alert"><CircleAlert size={17} /><span>{error}</span><button type="button" className="text-button" onClick={refresh}>Retry</button></div>}
      {actionError && !deleting && <div className="inline-notice inline-error" role="alert"><CircleAlert size={17} /><span>{actionError}</span><button type="button" className="text-button" onClick={() => setActionError('')}>Dismiss</button></div>}
      {feedback && <div className="inline-notice" role="status"><Activity size={17} /><span>{feedback}</span><button type="button" className="text-button" onClick={() => setFeedback('')}>Dismiss</button></div>}

      <div className={`dashboard-lower${listOnly ? ' dashboard-lower-full' : ''}`}>
        <section aria-labelledby="repositories-title">
          {!listOnly && (
            <div className="section-heading">
              <div><h2 id="repositories-title">Repositories</h2><p>Open a repository to explore its code.</p></div>
              {total > 0 && <Link className="text-button see-all" to="/repositories">View all <ArrowRight size={15} /></Link>}
            </div>
          )}
          {listOnly && <h2 className="sr-only" id="repositories-title">Repository list</h2>}
          <div className="repo-grid">
            {loading && <div className="repository-placeholder" aria-label="Loading repositories"><Braces size={24} /><span>Loading repositories…</span></div>}
            {repositories.map((repository) => (
              <RepositoryCard
                repository={repository}
                key={repository.id}
                onReindex={() => void reindex(repository)}
                onRemove={() => { setActionError(''); setDeleting(repository) }}
              />
            ))}
            {!loading && (!listOnly || repositories.length === 0) && (
              <button type="button" className="repository-add" onClick={openImport}>
                <span className="repository-add-icon"><ArrowDownToLine size={20} /></span>
                <strong>{repositories.length ? 'Add a repository' : 'Import your first repository'}</strong>
                <span>Connect GitHub or upload a ZIP</span>
              </button>
            )}
          </div>
          {listOnly && total > pageSize && (
            <div className="pagination">
              <button type="button" className="button button-secondary" disabled={page === 0} onClick={() => setPage((current) => current - 1)}><ArrowLeft size={15} /> Previous</button>
              <span>{page * pageSize + 1}–{Math.min(total, (page + 1) * pageSize)} of {total}</span>
              <button type="button" className="button button-secondary" disabled={(page + 1) * pageSize >= total} onClick={() => setPage((current) => current + 1)}>Next <ArrowRight size={15} /></button>
            </div>
          )}
        </section>
        {!listOnly && <ActivityFeed jobs={summary?.recent_jobs ?? []} loading={loading} />}
      </div>
      {deleting && (
        <RemoveDialog
          repository={deleting}
          pending={pending}
          error={actionError}
          onClose={() => { setDeleting(null); setActionError('') }}
          onRemove={() => void remove()}
        />
      )}
      {replacing && (
        <ImportDialog
          replacement={replacing}
          onClose={() => setReplacing(null)}
          onImport={(repository) => {
            setReplacing(null)
            setFeedback(`Indexing queued for ${repository.name}.`)
            refresh()
          }}
        />
      )}
    </main>
  )
}
