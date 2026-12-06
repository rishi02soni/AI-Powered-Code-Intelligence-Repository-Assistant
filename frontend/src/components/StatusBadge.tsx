import { CircleCheck, CircleX, Clock3, LoaderCircle } from 'lucide-react'
import type { IndexStatus } from '../types/api'

const statuses = {
  completed: { label: 'Indexed', icon: CircleCheck },
  queued: { label: 'Queued', icon: Clock3 },
  processing: { label: 'Indexing', icon: LoaderCircle },
  failed: { label: 'Index failed', icon: CircleX },
} as const

export function StatusBadge({ status }: { status: IndexStatus | null }) {
  if (!status) return <span className="status-badge status-idle"><Clock3 size={13} /> Awaiting index</span>
  const { label, icon: Icon } = statuses[status]
  return <span className={`status-badge status-${status}`}><Icon size={13} /> {label}</span>
}
