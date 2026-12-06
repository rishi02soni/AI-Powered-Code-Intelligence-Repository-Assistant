import { LoaderCircle, Trash2, X } from 'lucide-react'
import { useEffect, useRef } from 'react'
import type { Repository } from '../types/api'

export function RemoveDialog({ repository, pending, error, onClose, onRemove }: {
  repository: Repository
  pending: boolean
  error: string
  onClose: () => void
  onRemove: () => void
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const element = dialog.current
    element?.showModal()
    return () => element?.close()
  }, [])

  return (
    <dialog ref={dialog} className="modal remove-dialog" aria-labelledby="remove-title" onCancel={(event) => { event.preventDefault(); if (!pending) onClose() }}>
      <div className="modal-content">
        <div className="modal-heading">
          <span className="modal-icon modal-icon-danger"><Trash2 size={21} /></span>
          <button type="button" className="icon-button" disabled={pending} aria-label="Close remove dialog" onClick={onClose}><X size={18} /></button>
        </div>
        <h2 id="remove-title">Remove repository?</h2>
        <p>This permanently removes <strong>{repository.name}</strong>, its index, and its conversations from this workspace.</p>
        {error && <p className="form-error" role="alert">{error}</p>}
        <div className="modal-actions">
          <button type="button" className="button button-secondary" disabled={pending} onClick={onClose}>Cancel</button>
          <button type="button" className="button button-danger" disabled={pending} onClick={onRemove}>
            {pending && <LoaderCircle size={16} className="spin" />}
            {pending ? 'Removing…' : 'Remove repository'}
          </button>
        </div>
      </div>
    </dialog>
  )
}
