const numbers = new Intl.NumberFormat()
const relative = new Intl.RelativeTimeFormat(undefined, { numeric: 'auto' })

export function formatNumber(value: number) {
  return numbers.format(value)
}

export function timeAgo(timestamp: string | null) {
  if (!timestamp) return '—'
  const seconds = Math.round((Date.parse(timestamp) - Date.now()) / 1000)
  if (!Number.isFinite(seconds)) return '—'
  if (Math.abs(seconds) < 45) return 'just now'
  if (Math.abs(seconds) < 3600) return relative.format(Math.round(seconds / 60), 'minute')
  if (Math.abs(seconds) < 86400) return relative.format(Math.round(seconds / 3600), 'hour')
  if (Math.abs(seconds) < 604800) return relative.format(Math.round(seconds / 86400), 'day')
  return new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric' }).format(new Date(timestamp))
}

export function initials(name: string) {
  return name.trim().split(/\s+/).slice(0, 2).map((part) => part.charAt(0).toUpperCase()).join('')
}

export function displayName(user: { name?: string | null; email: string }) {
  return user.name?.trim() || user.email.split('@')[0]
}

export function isDemoAccount(email: string) {
  return email.startsWith('demo-') && email.endsWith('@codeatlas.example')
}
