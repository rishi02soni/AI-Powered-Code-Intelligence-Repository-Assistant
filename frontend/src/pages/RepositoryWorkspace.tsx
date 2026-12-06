import { ArrowLeft, ArrowUpRight, ChevronRight, CircleAlert, Code2, GitBranch, GitCommitHorizontal, GitFork, Network, RefreshCw, ScanLine, Upload } from 'lucide-react'
import { lazy, Suspense, useCallback, useEffect, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import AssistantPane from '../components/workspace/AssistantPane'
import FileExplorer from '../components/workspace/FileExplorer'
import { workspaceApi, type CodeSymbol, type FileDependency, type IndexJob, type SourceDocument, type SourceFile, type SourceLocation, type Structure, type WorkspaceRepository } from '../services/workspace'
import '../components/workspace/workspace.css'

const SourcePane = lazy(() => import('../components/workspace/SourcePane'))
const ArchitecturePane = lazy(() => import('../components/workspace/ArchitecturePane'))

type WorkspaceTab = 'explore' | 'architecture' | 'review'

interface WorkspaceProps {
  repositoryId: string
  initialTab?: WorkspaceTab
}

const tabs = [
  { id: 'explore', label: 'Code', icon: Code2 },
  { id: 'architecture', label: 'Architecture', icon: Network },
  { id: 'review', label: 'Code review', icon: ScanLine },
] as const

const emptyFiles: SourceFile[] = []

function defaultFile(files: SourceFile[]) {
  return files.find((file) => /(^|\/)(main|app)\.(py|ts|js|java)$/i.test(file.path))
    ?? files.find((file) => /(^|\/)readme\.md$/i.test(file.path))
    ?? files[0]
}

function isBusy(status: string | null | undefined) {
  return status === 'queued' || status === 'processing' || status === 'running' || status === 'pending'
}

function message(error: unknown) {
  return error instanceof Error ? error.message : 'Something went wrong. Try again.'
}

function WorkspaceLoading({ label }: { label: string }) {
  return <div className="workspace-empty"><span className="workspace-spinner" /><p>{label}</p></div>
}

function Workspace({ repositoryId, initialTab = 'explore' }: WorkspaceProps) {
  const [query, setQuery] = useSearchParams()
  const requestTab = query.get('tab')
  const tab: WorkspaceTab = requestTab === 'architecture' || requestTab === 'review' || requestTab === 'explore' ? requestTab : initialTab
  const [repository, setRepository] = useState<WorkspaceRepository>()
  const [job, setJob] = useState<IndexJob | null>()
  const [structure, setStructure] = useState<Structure>()
  const [selected, setSelected] = useState<SourceLocation>()
  const [document, setDocument] = useState<SourceDocument>()
  const [symbols, setSymbols] = useState<CodeSymbol[]>([])
  const [dependencies, setDependencies] = useState<FileDependency[]>([])
  const [pinnedSha, setPinnedSha] = useState<string>()
  const [workspaceError, setWorkspaceError] = useState('')
  const [structureError, setStructureError] = useState('')
  const [sourceError, setSourceError] = useState('')
  const [indexError, setIndexError] = useState('')
  const [refreshKey, setRefreshKey] = useState(0)
  const [indexRequested, setIndexRequested] = useState(false)

  const currentSha = repository?.indexed_commit_sha ?? undefined
  const commitSha = pinnedSha ?? currentSha
  const status = job?.status ?? repository?.index_status
  const indexing = indexRequested || isBusy(status)
  const source = document?.path === selected?.path && document?.commit_sha === commitSha ? document : undefined
  const displayedStructure = structure?.commit_sha === commitSha ? structure : undefined

  function selectTab(next: WorkspaceTab) {
    setQuery((previous) => {
      const params = new URLSearchParams(previous)
      params.set('tab', next)
      return params
    })
  }

  const navigateSource = useCallback((location: SourceLocation) => {
    if (location.commit_sha) setPinnedSha(location.commit_sha === currentSha ? undefined : location.commit_sha)
    setSelected(location)
    if (tab === 'architecture') {
      setQuery((previous) => {
        const params = new URLSearchParams(previous)
        params.set('tab', 'explore')
        return params
      })
    }
  }, [currentSha, setQuery, tab])

  useEffect(() => {
    const controller = new AbortController()
    let timer: number | undefined

    async function checkRepository() {
      const [details, currentJob] = await Promise.allSettled([
        workspaceApi.repository(repositoryId, controller.signal),
        workspaceApi.indexStatus(repositoryId, controller.signal),
      ])
      if (controller.signal.aborted) return
      if (details.status === 'fulfilled') {
        setRepository(details.value)
        setWorkspaceError('')
      } else {
        setWorkspaceError(message(details.reason))
      }
      if (currentJob.status === 'fulfilled') setJob(currentJob.value)
      const observedStatus = currentJob.status === 'fulfilled' && currentJob.value
        ? currentJob.value.status
        : details.status === 'fulfilled' ? details.value.index_status : undefined
      if (isBusy(observedStatus)) timer = window.setTimeout(() => void checkRepository(), 1800)
    }

    void checkRepository()
    return () => {
      controller.abort()
      window.clearTimeout(timer)
    }
  }, [repositoryId, refreshKey])

  useEffect(() => {
    setStructureError('')
    if (!commitSha) return
    const controller = new AbortController()
    workspaceApi.structure(repositoryId, commitSha, controller.signal).then((next) => {
      if (controller.signal.aborted) return
      setStructure(next)
      setSelected((current) => {
        if (current && (current.commit_sha === commitSha || next.files.some((file) => file.path === current.path))) return current
        const file = defaultFile(next.files)
        return file ? { path: file.path } : undefined
      })
    }).catch((error: unknown) => {
      if (!controller.signal.aborted) setStructureError(message(error))
    })
    return () => controller.abort()
  }, [repositoryId, commitSha])

  const selectedPath = selected?.path
  useEffect(() => {
    setDocument(undefined)
    setSourceError('')
    setSymbols([])
    setDependencies([])
    if (!selectedPath || !commitSha) return
    const controller = new AbortController()

    void workspaceApi.file(repositoryId, selectedPath, commitSha, controller.signal)
      .then((data) => { if (!controller.signal.aborted) setDocument(data) })
      .catch((error: unknown) => {
        if (!controller.signal.aborted) setSourceError(message(error))
      })
    void workspaceApi.symbols(repositoryId, selectedPath, commitSha, controller.signal)
      .then((data) => { if (!controller.signal.aborted) setSymbols(data.items) })
      .catch(() => undefined)
    void workspaceApi.dependencies(repositoryId, selectedPath, commitSha, controller.signal)
      .then((data) => { if (!controller.signal.aborted) setDependencies(data.items) })
      .catch(() => undefined)

    return () => controller.abort()
  }, [repositoryId, selectedPath, commitSha])

  async function reindex(file?: File) {
    setIndexRequested(true)
    setIndexError('')
    try {
      const result = await workspaceApi.index(repositoryId, file)
      setJob(result)
      setRefreshKey((previous) => previous + 1)
    } catch (error) {
      setIndexError(message(error))
    } finally {
      setIndexRequested(false)
    }
  }

  if (!repository) {
    return <main className="workspace-shell workspace-shell-loading">
      {workspaceError ? <div className="workspace-empty" role="alert"><CircleAlert size={27} /><h2>Unable to open repository</h2><p>{workspaceError}</p><Link to="/"><ArrowLeft size={15} /> Dashboard</Link></div>
        : <WorkspaceLoading label="Loading repository…" />}
    </main>
  }

  const branchLabel = repository.default_branch ?? 'Snapshot'
  const isGithub = repository.source_type === 'github'
  const headerStatus = indexing ? (status === 'queued' ? 'Queued' : 'Indexing') : status === 'failed' ? 'Index failed' : currentSha ? 'Indexed' : 'Awaiting index'
  const githubUrl = isGithub && repository.source_url?.startsWith('https://github.com/') ? repository.source_url : undefined

  return (
    <main className="workspace-shell">
      <header className="workspace-header">
        <div className="workspace-heading">
          <Link className="workspace-back" to="/" aria-label="Back to dashboard" title="Back to dashboard"><ArrowLeft size={17} /></Link>
          <div className="workspace-repo-mark"><GitFork size={19} /></div>
          <div className="workspace-heading-text">
            <div className="workspace-breadcrumb"><Link to="/">Repositories</Link><ChevronRight size={13} /><span>{repository.name}</span></div>
            <h1>{repository.name}</h1>
          </div>
        </div>
        <div className="workspace-header-actions">
          <span className={`workspace-index-badge${indexing ? ' is-indexing' : status === 'failed' ? ' is-failed' : ''}`}><i aria-hidden />{headerStatus}</span>
          {(isGithub || repository.source_type === 'demo') && <button className="workspace-header-button" type="button" disabled={indexing} onClick={() => void reindex()}><RefreshCw size={14} /><span>Reindex</span></button>}
          {repository.source_type === 'zip' && <label className="workspace-header-button workspace-upload-button">
            <Upload size={14} /><span>Update ZIP</span>
            <input className="workspace-visually-hidden" type="file" disabled={indexing} accept=".zip,application/zip" aria-label="Upload replacement ZIP" onChange={(event) => {
              const file = event.currentTarget.files?.[0]
              if (file) void reindex(file)
              event.currentTarget.value = ''
            }} />
          </label>}
          {githubUrl && <a className="workspace-header-button" href={githubUrl} target="_blank" rel="noreferrer"><ArrowUpRight size={15} /><span>GitHub</span></a>}
        </div>
      </header>
      <div className="workspace-toolbar">
        <nav aria-label="Repository views" className="workspace-view-tabs">
          {tabs.map(({ id, label, icon: Icon }) => (
            <button type="button" key={id} aria-current={tab === id ? 'page' : undefined} onClick={() => selectTab(id)}><Icon size={16} />{label}</button>
          ))}
        </nav>
        <div className="workspace-toolbar-context">
          <span><GitBranch size={14} />{branchLabel}</span>
          {commitSha && <span title={commitSha}><GitCommitHorizontal size={14} /><code>{commitSha.slice(0, 7)}</code></span>}
        </div>
      </div>
      {pinnedSha && pinnedSha !== currentSha && <div className="workspace-banner">
        <span><GitCommitHorizontal size={16} /> Viewing commit <code>{pinnedSha.slice(0, 7)}</code></span>
        {currentSha && <button type="button" onClick={() => setPinnedSha(undefined)}>Return to latest</button>}
      </div>}
      {(workspaceError || structureError || indexError || job?.error && status === 'failed') && <p className="workspace-banner workspace-banner-error" role="alert">
        <CircleAlert size={16} /> {workspaceError || structureError || indexError || job?.error}
      </p>}
      <div className={`workspace-grid${tab === 'architecture' ? ' workspace-grid-architecture' : ''}`}>
        {tab !== 'architecture' && <FileExplorer
          repositoryId={repositoryId}
          branch={repository.default_branch}
          commitSha={commitSha}
          files={displayedStructure?.files ?? emptyFiles}
          activePath={selectedPath}
          symbols={symbols}
          onNavigate={navigateSource}
        />}
        {tab === 'architecture'
          ? <Suspense fallback={<WorkspaceLoading label="Opening architecture view…" />}>
              <ArchitecturePane repositoryId={repositoryId} commitSha={commitSha} onNavigate={navigateSource} />
            </Suspense>
          : <Suspense fallback={<WorkspaceLoading label="Opening source viewer…" />}>
              <SourcePane
                source={source}
                location={selected}
                dependencies={dependencies}
                loading={Boolean(commitSha && !sourceError && (!displayedStructure && !structureError || selectedPath && !source))}
                error={sourceError}
                onNavigate={navigateSource}
              />
            </Suspense>}
        <AssistantPane repositoryId={repositoryId} repositoryName={repository.name} activePath={selectedPath} commitSha={commitSha}
          initialMode={tab === 'review' ? 'review' : 'ask'} onNavigate={navigateSource} />
      </div>
    </main>
  )
}

export default function RepositoryWorkspace(props: WorkspaceProps) {
  return <Workspace key={props.repositoryId} {...props} />
}
