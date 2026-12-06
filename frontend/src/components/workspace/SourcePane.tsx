import Editor, { loader, type BeforeMount, type OnMount } from '@monaco-editor/react'
import { Braces, Check, ChevronRight, Copy, FileCode2, GitCommitHorizontal, Network } from 'lucide-react'
import type { editor } from 'monaco-editor'
import * as monaco from 'monaco-editor/esm/vs/editor/editor.api'
import 'monaco-editor/esm/vs/basic-languages/python/python.contribution.js'
import 'monaco-editor/esm/vs/basic-languages/java/java.contribution.js'
import 'monaco-editor/esm/vs/basic-languages/javascript/javascript.contribution.js'
import 'monaco-editor/esm/vs/basic-languages/typescript/typescript.contribution.js'
import 'monaco-editor/esm/vs/basic-languages/go/go.contribution.js'
import 'monaco-editor/esm/vs/basic-languages/rust/rust.contribution.js'
import 'monaco-editor/esm/vs/basic-languages/markdown/markdown.contribution.js'
import 'monaco-editor/esm/vs/basic-languages/yaml/yaml.contribution.js'
import 'monaco-editor/esm/vs/basic-languages/sql/sql.contribution.js'
import EditorWorker from 'monaco-editor/esm/vs/editor/editor.worker?worker'
import { useEffect, useState } from 'react'
import type { FileDependency, SourceDocument, SourceLocation } from '../../services/workspace'

self.MonacoEnvironment = { getWorker: () => new EditorWorker() }
loader.config({ monaco })

interface SourcePaneProps {
  source?: SourceDocument
  location?: SourceLocation
  dependencies: FileDependency[]
  loading: boolean
  error?: string
  onNavigate: (source: SourceLocation) => void
}

const installTheme: BeforeMount = (api) => {
  api.editor.defineTheme('codeatlas', {
    base: 'vs-dark',
    inherit: true,
    colors: {
      'editor.background': '#111316',
      'editor.foreground': '#d4d8df',
      'editorGutter.background': '#111316',
      'editorLineNumber.foreground': '#676d76',
      'editorLineNumber.activeForeground': '#c6f36b',
      'editor.lineHighlightBackground': '#1c2119',
      'editor.selectionBackground': '#3a4934',
      'editorCursor.foreground': '#c6f36b',
      'editorIndentGuide.background1': '#262b31',
      'editorIndentGuide.activeBackground1': '#434c55',
    },
    rules: [
      { token: 'comment', foreground: '7f8792', fontStyle: 'italic' },
      { token: 'keyword', foreground: 'c0a4f6' },
      { token: 'string', foreground: 'b6d88e' },
      { token: 'number', foreground: 'efbd8a' },
      { token: 'type', foreground: '80c9e7' },
    ],
  })
}

function editorLanguage(language: string, path: string) {
  if (/\.json$/i.test(path)) return 'javascript'
  if (/\.(tsx|jsx)$/i.test(path)) return path.endsWith('tsx') ? 'typescript' : 'javascript'
  const names: Record<string, string> = {
    js: 'javascript', ts: 'typescript', py: 'python', yml: 'yaml', md: 'markdown', text: 'plaintext',
  }
  return names[language.toLowerCase()] ?? language.toLowerCase()
}

export default function SourcePane({ source, location, dependencies, loading, error, onNavigate }: SourcePaneProps) {
  const [activeEditor, setActiveEditor] = useState<editor.IStandaloneCodeEditor>()
  const [showDependencies, setShowDependencies] = useState(false)
  const [copied, setCopied] = useState(false)
  const [copyError, setCopyError] = useState('')
  const path = source?.path ?? location?.path
  const pathParts = path?.split('/') ?? []
  const filename = pathParts.at(-1)

  useEffect(() => {
    if (!activeEditor || !source || !location?.start_line) return
    const model = activeEditor.getModel()
    if (!model || model.isDisposed()) return
    const startLine = Math.max(1, Math.min(location.start_line, model.getLineCount()))
    const endLine = Math.max(startLine, Math.min(location.end_line ?? startLine, model.getLineCount()))
    const decoration = activeEditor.createDecorationsCollection([{
      range: new monaco.Range(startLine, 1, endLine, 1),
      options: { isWholeLine: true, className: 'workspace-code-highlight', linesDecorationsClassName: 'workspace-code-highlight-gutter' },
    }])
    activeEditor.setPosition({ lineNumber: startLine, column: 1 })
    activeEditor.revealLineInCenter(startLine, monaco.editor.ScrollType.Immediate)
    return () => decoration.clear()
  }, [activeEditor, source, location])

  useEffect(() => {
    setCopied(false)
    setCopyError('')
  }, [source?.path, source?.commit_sha])

  const onMount: OnMount = (instance) => setActiveEditor(instance)

  async function copySource() {
    if (!source) return
    try {
      await navigator.clipboard.writeText(source.content)
      setCopied(true)
      setCopyError('')
    } catch {
      setCopyError('Clipboard access is unavailable.')
    }
  }

  return (
    <section className="workspace-source" aria-label="Source viewer">
      <div className="workspace-source-tabs">
        {filename ? <div className="workspace-source-tab"><FileCode2 size={15} /><span>{filename}</span></div> : <span className="workspace-source-tab"><FileCode2 size={15} /> Source</span>}
        {source && <button type="button" className="workspace-icon-button" title={copied ? 'Source copied' : 'Copy source'} aria-label={copied ? 'Source copied' : 'Copy source'} onClick={copySource}>
          {copied ? <Check size={15} /> : <Copy size={15} />}
        </button>}
      </div>
      {path && <div className="workspace-path-bar" aria-label="File path">
        {pathParts.map((part, index) => <span key={pathParts.slice(0, index + 1).join('/')}>{index > 0 && <ChevronRight size={12} />}{part}</span>)}
      </div>}
      {copyError && <p className="workspace-inline-error" role="alert">{copyError}</p>}
      <div className="workspace-editor-body">
        {loading ? <div className="workspace-empty"><span className="workspace-spinner" /> <p>Loading source…</p></div>
          : error ? <div className="workspace-empty" role="alert"><FileCode2 size={26} /><p>{error}</p></div>
          : !source ? <div className="workspace-empty"><Braces size={30} /><h3>Inspect source code</h3><p>Choose a file from Explorer.</p></div>
          : <Editor
              key={`${source.commit_sha}/${source.path}`}
              height="100%"
              language={editorLanguage(source.language, source.path)}
              value={source.content}
              theme="codeatlas"
              beforeMount={installTheme}
              onMount={onMount}
              loading={<div className="workspace-empty"><span className="workspace-spinner" /> <p>Opening editor…</p></div>}
              options={{
                readOnly: true,
                domReadOnly: true,
                ariaLabel: `Source for ${source.path}`,
                fontFamily: "'JetBrains Mono', Consolas, monospace",
                fontSize: 13,
                lineHeight: 22,
                padding: { top: 12 },
                minimap: { enabled: false },
                renderWhitespace: 'selection',
                scrollBeyondLastLine: false,
                overviewRulerLanes: 0,
                folding: true,
                automaticLayout: true,
              }}
            />}
      </div>
      {source && <>
        <div className="workspace-source-status">
          <button className="workspace-status-link" type="button" aria-expanded={showDependencies} onClick={() => setShowDependencies(!showDependencies)}>
            <Network size={13} /> Dependencies <strong>{dependencies.length}</strong>
          </button>
          <span className="workspace-source-status-right">
            <span>{source.language}</span><span>·</span><span>{source.line_count} lines</span>
            <span className="workspace-source-sha" title={source.commit_sha}><GitCommitHorizontal size={13} />{source.commit_sha.slice(0, 7)}</span>
          </span>
        </div>
        {showDependencies && <div className="workspace-source-dependencies">
          {dependencies.length === 0 && <p>No dependencies indexed for this file.</p>}
          {dependencies.map((dependency) => (
            <div className="workspace-dependency-row" key={dependency.id}>
              <Network size={13} />
              {dependency.target_path ? <button type="button" onClick={() => onNavigate({ path: dependency.target_path! })}>{dependency.target}</button> : <span>{dependency.target}</span>}
              <button type="button" className="workspace-status-link" onClick={() => onNavigate({ path: dependency.path, start_line: dependency.start_line })} title="Go to dependency source">
                Line {dependency.start_line}
              </button>
            </div>
          ))}
        </div>}
      </>}
    </section>
  )
}
