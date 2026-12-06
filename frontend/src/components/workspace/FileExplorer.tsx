import { Braces, ChevronDown, ChevronRight, FileCode2, FileText, Folder, FolderOpen, Search, X } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import type { CodeSymbol, SourceFile, SourceLocation, SourceSearch } from '../../services/workspace'
import { workspaceApi } from '../../services/workspace'

interface ExplorerProps {
  repositoryId: string
  branch: string | null
  commitSha?: string
  files: SourceFile[]
  activePath?: string
  symbols: CodeSymbol[]
  onNavigate: (source: SourceLocation) => void
}

interface TreeNode {
  label: string
  path: string
  file?: SourceFile
  children: Map<string, TreeNode>
}

function buildTree(files: SourceFile[]) {
  const root = new Map<string, TreeNode>()
  files.forEach((file) => {
    const parts = file.path.split('/')
    let children = root
    parts.forEach((part, index) => {
      let node = children.get(part)
      if (!node) {
        node = {
          label: part,
          path: parts.slice(0, index + 1).join('/'),
          children: new Map(),
        }
        children.set(part, node)
      }
      if (index === parts.length - 1) node.file = file
      children = node.children
    })
  })
  return root
}

function TreeItems({
  nodes,
  depth = 0,
  expanded,
  activePath,
  onToggle,
  onNavigate,
}: {
  nodes: Map<string, TreeNode>
  depth?: number
  expanded: Set<string>
  activePath?: string
  onToggle: (path: string) => void
  onNavigate: (source: SourceLocation) => void
}) {
  const children = [...nodes.values()].sort((a, b) => Number(Boolean(a.file)) - Number(Boolean(b.file)) || a.label.localeCompare(b.label))
  return (
    <ul className="workspace-tree-list">
      {children.map((node) => {
        const open = expanded.has(node.path)
        const rowStyle = { paddingInlineStart: 10 + depth * 14 }
        if (node.file) {
          const isText = /\.(md|txt|rst)$/i.test(node.path)
          const Icon = isText ? FileText : FileCode2
          return (
            <li key={node.path}>
              <button
                type="button"
                className="workspace-tree-row"
                style={rowStyle}
                aria-current={activePath === node.path ? 'true' : undefined}
                title={node.path}
                onClick={() => onNavigate({ path: node.path })}
              >
                <span className="workspace-tree-spacer" aria-hidden />
                <Icon size={14} className={isText ? 'workspace-icon-text' : 'workspace-icon-code'} />
                <span>{node.label}</span>
              </button>
            </li>
          )
        }
        return (
          <li key={node.path}>
            <button type="button" className="workspace-tree-row" style={rowStyle} aria-expanded={open} onClick={() => onToggle(node.path)}>
              {open ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
              {open ? <FolderOpen size={15} className="workspace-icon-folder" /> : <Folder size={15} className="workspace-icon-folder" />}
              <span>{node.label}</span>
            </button>
            {open && (
              <TreeItems {...{ nodes: node.children, depth: depth + 1, expanded, activePath, onToggle, onNavigate }} />
            )}
          </li>
        )
      })}
    </ul>
  )
}

export default function FileExplorer({ repositoryId, branch, commitSha, files, activePath, symbols, onNavigate }: ExplorerProps) {
  const [query, setQuery] = useState('')
  const [expanded, setExpanded] = useState<Set<string>>(new Set())
  const [search, setSearch] = useState<SourceSearch>()
  const [searchError, setSearchError] = useState('')
  const [showSymbols, setShowSymbols] = useState(true)
  const tree = useMemo(() => buildTree(files), [files])
  const term = query.trim()
  const pathMatches = useMemo(
    () => (term ? files.filter((file) => file.path.toLowerCase().includes(term.toLowerCase())).slice(0, 18) : []),
    [term, files],
  )

  useEffect(() => {
    if (!activePath) return
    const parts = activePath.split('/')
    setExpanded((current) => {
      const next = new Set(current)
      for (let index = 1; index < parts.length; index += 1) {
        next.add(parts.slice(0, index).join('/'))
      }
      return next
    })
  }, [activePath])

  useEffect(() => {
    setSearch(undefined)
    setSearchError('')
    if (!term || !commitSha) return
    const controller = new AbortController()
    const timeout = window.setTimeout(() => {
      workspaceApi.search(repositoryId, term, commitSha, controller.signal)
        .then((result) => { if (!controller.signal.aborted) setSearch(result) })
        .catch((error: Error) => {
          if (!controller.signal.aborted) setSearchError(error.message)
        })
    }, 240)
    return () => {
      window.clearTimeout(timeout)
      controller.abort()
    }
  }, [repositoryId, term, commitSha])

  function toggleFolder(path: string) {
    setExpanded((current) => {
      const next = new Set(current)
      if (next.has(path)) next.delete(path)
      else next.add(path)
      return next
    })
  }

  return (
    <aside className="workspace-explorer" aria-label="Repository explorer">
      <div className="workspace-section-header">
        <span>Explorer</span>
        {branch && <span className="workspace-branch-name" title={branch}>{branch}</span>}
      </div>
      <div className="workspace-search-wrap">
        <label className="workspace-search">
          <Search size={14} aria-hidden />
          <input
            type="search"
            placeholder="Search files and code"
            aria-label="Search files and code"
            maxLength={120}
            value={query}
            onChange={(event) => setQuery(event.target.value)}
          />
          {query && (
            <button type="button" className="workspace-icon-button" aria-label="Clear search" onClick={() => setQuery('')}>
              <X size={14} />
            </button>
          )}
        </label>
      </div>
      <div className="workspace-tree-scroll">
        {term ? (
          <div className="workspace-search-results" aria-live="polite">
            {pathMatches.length > 0 && <h3>Files</h3>}
            {pathMatches.map((file) => (
              <button type="button" key={file.path} className="workspace-search-result" onClick={() => onNavigate({ path: file.path })}>
                <FileCode2 size={13} />
                <span>{file.path}</span>
              </button>
            ))}
            <h3>Source matches</h3>
            {search?.items.map((match) => (
              <button
                type="button"
                key={`${match.path}:${match.line}`}
                className="workspace-search-result"
                onClick={() => onNavigate({ path: match.path, start_line: match.line })}
              >
                <Search size={12} />
                <span><strong>{match.path}:{match.line}</strong><small>{match.text.trim()}</small></span>
              </button>
            ))}
            {commitSha && !search && !searchError && <p>Searching indexed source…</p>}
            {!commitSha && <p>Source search is available after indexing.</p>}
            {searchError && <p role="alert">{searchError}</p>}
            {search?.items.length === 0 && <p>No source matches in the files searched.</p>}
            {search?.truncated && <p>Results were capped. Refine your search to find more matches.</p>}
          </div>
        ) : (
          files.length > 0
            ? <TreeItems nodes={tree} expanded={expanded} activePath={activePath} onToggle={toggleFolder} onNavigate={onNavigate} />
            : <p className="workspace-tree-empty">Indexed files will appear here.</p>
        )}
      </div>
      {activePath && (
        <div className="workspace-outline">
          <button type="button" className="workspace-section-header workspace-outline-toggle" aria-expanded={showSymbols} onClick={() => setShowSymbols(!showSymbols)}>
            <span>{showSymbols ? <ChevronDown size={14} /> : <ChevronRight size={14} />} Outline</span>
            <span className="workspace-outline-count">{symbols.length}</span>
          </button>
          {showSymbols && <div className="workspace-outline-items">
            {symbols.length === 0 && <p>No indexed symbols in this file.</p>}
            {symbols.map((symbol) => (
              <button
                key={symbol.id}
                className="workspace-symbol-row"
                type="button"
                title={symbol.signature || symbol.qualified_name}
                onClick={() => onNavigate({ path: symbol.path, start_line: symbol.start_line, end_line: symbol.end_line })}
              >
                <Braces size={13} aria-hidden />
                <span>{symbol.name}</span>
                <small>{symbol.start_line}</small>
              </button>
            ))}
          </div>}
        </div>
      )}
    </aside>
  )
}
