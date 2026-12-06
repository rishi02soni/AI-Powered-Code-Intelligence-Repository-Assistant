import { Orbit } from 'lucide-react'
import { Link } from 'react-router-dom'

export function Brand({ compact = false }: { compact?: boolean }) {
  return (
    <Link className="brand" to="/" aria-label="CodeAtlas overview">
      <span className="brand-mark"><Orbit size={21} strokeWidth={2.1} /></span>
      {!compact && <span>Code<span className="brand-secondary">Atlas</span></span>}
    </Link>
  )
}
