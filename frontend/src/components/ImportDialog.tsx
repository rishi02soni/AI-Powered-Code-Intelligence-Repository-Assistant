import { ArrowDownToLine, ArrowRight, Github, GitBranch, LoaderCircle, LockKeyhole, Upload, X } from 'lucide-react'
import { useEffect, useRef, useState, type FormEvent } from 'react'
import { api } from '../services/api'
import type { Repository } from '../types/api'

interface ImportDialogProps {
  replacement?: Repository
  onClose: () => void
  onImport: (repository: Repository) => void
}

export function ImportDialog({ replacement, onClose, onImport }: ImportDialogProps) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [method, setMethod] = useState<'github' | 'zip'>(replacement ? 'zip' : 'github')
  const [file, setFile] = useState<File | null>(null)
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    const element = dialog.current
    if (!element) return
    element.showModal()
    return () => element.close()
  }, [])

  function selectMethod(next: 'github' | 'zip') {
    setMethod(next)
    if (next !== method) setFile(null)
    setError('')
  }

  async function importRepository(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (pending) return
    const data = new FormData(event.currentTarget)
    const name = String(data.get('name') ?? '').trim() || undefined
    setError('')
    setPending(true)
    try {
      if (replacement && file) {
        await api.replaceArchive(replacement.id, file)
        onImport(replacement)
        return
      }
      const repository = method === 'github'
        ? await api.importGitHub({
            url: String(data.get('url') ?? '').trim(),
            name,
            branch: String(data.get('branch') ?? '').trim() || undefined,
            github_token: String(data.get('github_token') ?? '').trim() || undefined,
          })
        : file ? await api.importZip(file, name) : null
      if (repository) onImport(repository)
      else setError('Choose a ZIP archive to continue.')
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Import failed. Try again.')
    } finally {
      setPending(false)
    }
  }

  return (
    <dialog
      ref={dialog}
      className="modal import-dialog"
      aria-labelledby="import-title"
      onCancel={(event) => { event.preventDefault(); if (!pending) onClose() }}
      onClick={(event) => { if (event.target === event.currentTarget && !pending) onClose() }}
    >
      <div className="modal-content">
        <div className="modal-heading">
          <span className="modal-icon"><ArrowDownToLine size={22} /></span>
          <button type="button" className="icon-button" aria-label="Close import dialog" disabled={pending} onClick={onClose}><X size={19} /></button>
        </div>
        <h2 id="import-title">{replacement ? 'Replace ZIP archive' : 'Import repository'}</h2>
        <p>{replacement ? `Upload a new archive for ${replacement.name} to index its changed files.` : 'Connect a GitHub repository or upload a ZIP archive to start indexing.'}</p>
        {!replacement && (
          <div className="method-switch" aria-label="Import source">
            <button type="button" aria-pressed={method === 'github'} onClick={() => selectMethod('github')} disabled={pending}><Github size={16} /> GitHub</button>
            <button type="button" aria-pressed={method === 'zip'} onClick={() => selectMethod('zip')} disabled={pending}><Upload size={16} /> ZIP upload</button>
          </div>
        )}
        <form className="form-stack" onSubmit={importRepository} key={method}>
          {method === 'github' ? (
            <>
              <label className="field">GitHub URL<input name="url" type="url" required placeholder="https://github.com/owner/repository" autoComplete="off" /></label>
              <label className="field">Branch <span className="field-hint">Optional</span><input name="branch" placeholder="Default branch" autoComplete="off" /></label>
              <details className="private-import">
                <summary><LockKeyhole size={14} /> Private repository access</summary>
                <label className="field">
                  GitHub access token
                  <input name="github_token" type="password" autoComplete="off" placeholder="Fine-grained access token" />
                  <span className="field-help">Grant read access to Contents and Metadata for this repository.</span>
                </label>
              </details>
            </>
          ) : (
            <label className="archive-drop">
              <Upload size={21} />
              <strong>{file?.name ?? 'Choose a ZIP archive'}</strong>
              <span>{file ? `${Math.max(1, Math.round(file.size / 1024))} KB` : 'Browse files on your device'}</span>
              <input name="file" type="file" accept=".zip,application/zip" required onChange={(event) => setFile(event.currentTarget.files?.[0] ?? null)} />
            </label>
          )}
          {!replacement && <label className="field">Display name <span className="field-hint">Optional</span><input name="name" maxLength={150} placeholder="Repository name" autoComplete="off" /></label>}
          {error && <p className="form-error" role="alert">{error}</p>}
          <div className="modal-actions">
            <button type="button" className="button button-secondary" disabled={pending} onClick={onClose}>Cancel</button>
            <button type="submit" className="button button-primary" disabled={pending}>
              {pending ? <LoaderCircle className="spin" size={16} /> : <GitBranch size={16} />}
              {pending ? 'Uploading…' : replacement ? 'Replace and index' : 'Import and index'}
              {!pending && <ArrowRight size={16} />}
            </button>
          </div>
        </form>
      </div>
    </dialog>
  )
}
