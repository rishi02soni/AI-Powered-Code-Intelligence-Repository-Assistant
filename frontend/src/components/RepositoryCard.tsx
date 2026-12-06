import {
  Archive, ArrowUpRight, Boxes, FileCode2, GitBranch, Github, Layers3, MoreHorizontal, RefreshCw, Trash2,
} from 'lucide-react'
import { useRef } from 'react'
import { Link } from 'react-router-dom'
import type { Repository } from '../types/api'
import { formatNumber, timeAgo } from '../utils/format'
import { StatusBadge } from './StatusBadge'

interface RepositoryCardProps {
  repository: Repository
  onReindex: () => void
  onRemove: () => void
}

export function RepositoryCard({ repository, onReindex, onRemove }: RepositoryCardProps) {
  const actions = useRef<HTMLDetailsElement>(null)
  const source = repository.source_type
  const SourceIcon = source === 'github' ? Github : source === 'zip' ? Archive : Boxes
  const url = `/repositories/${repository.id}`
  const processing = repository.index_status === 'queued' || repository.index_status === 'processing'

  function handleAction(action: () => void) {
    if (actions.current) actions.current.open = false
    action()
  }

  return (
    <article className="repository-card">
      <div className="repo-card-top">
        <div className={`source-icon source-${source}`}><SourceIcon size={19} strokeWidth={1.8} /></div>
        <StatusBadge status={repository.index_status} />
        <details className="repo-actions" ref={actions}>
          <summary aria-label={`Actions for ${repository.name}`} title="Repository actions"><MoreHorizontal size={19} /></summary>
          <div className="repo-actions-menu">
            <Link to={`${url}?tab=architecture`}><GitBranch size={15} /> Architecture</Link>
            <button type="button" onClick={() => handleAction(onReindex)} disabled={processing}><RefreshCw size={15} /> {source === 'zip' ? 'Replace archive' : 'Reindex'}</button>
            <button type="button" className="danger-text" onClick={() => handleAction(onRemove)}><Trash2 size={15} /> Remove repository</button>
          </div>
        </details>
      </div>
      <Link className="repo-card-link" to={url}>
        <div className="repo-card-title">
          <h3>{repository.name}</h3>
          <ArrowUpRight size={16} />
        </div>
        <div className="repo-card-meta">
          <span><GitBranch size={13} /> {repository.default_branch || 'main'}</span>
          {source === 'demo' && <span className="repo-meta-divider" />}
          {source === 'demo' && <span>Sample repository</span>}
        </div>
      </Link>
      <div className="repo-card-foot">
        <span title="Indexed files"><FileCode2 size={14} /> {formatNumber(repository.file_count)} files</span>
        <span title="Indexed chunks"><Layers3 size={14} /> {formatNumber(repository.chunk_count)} chunks</span>
        <time dateTime={repository.indexed_at ?? undefined}>{timeAgo(repository.indexed_at)}</time>
      </div>
    </article>
  )
}
