import { useCallback, useEffect, useState } from 'react'
import { api } from '../services/api'
import type { DashboardSummary, Repository } from '../types/api'

export function useDashboardData(limit: number, offset: number, includeSummary: boolean) {
  const [repositories, setRepositories] = useState<Repository[]>([])
  const [summary, setSummary] = useState<DashboardSummary | null>(null)
  const [total, setTotal] = useState(0)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [revision, setRevision] = useState(0)

  const refresh = useCallback(() => setRevision((current) => current + 1), [])

  useEffect(() => {
    const controller = new AbortController()
    let timer: number | undefined

    async function load() {
      try {
        const [result, dashboard] = await Promise.all([
          api.repositories(limit, offset, controller.signal),
          includeSummary ? api.dashboard(controller.signal) : Promise.resolve(null),
        ])
        if (controller.signal.aborted) return
        setRepositories(result.items)
        setTotal(result.total)
        setSummary(dashboard)
        setError('')
        const hasActiveJobs = dashboard
          ? dashboard.indexing_count > 0
          : result.items.some((item) => item.index_status === 'processing' || item.index_status === 'queued')
        if (hasActiveJobs) timer = window.setTimeout(load, 2500)
      } catch (cause) {
        if (controller.signal.aborted) return
        setError(cause instanceof Error ? cause.message : 'Unable to load the workspace.')
      } finally {
        if (!controller.signal.aborted) setLoading(false)
      }
    }

    void load()
    return () => {
      controller.abort()
      if (timer !== undefined) window.clearTimeout(timer)
    }
  }, [includeSummary, limit, offset, revision])

  return { repositories, summary, total, loading, error, refresh }
}
