import { useEffect, useRef, useState } from 'react'
import { documentFormats, documentsApi, documentStatuses, type DocumentPage } from '../api/documents'
import { documentError } from '../state/useDocuments'
import type { useConversationState } from '../state/useConversationState'
import { projectTitle } from '../state/projectVisual'
import { NavIcon } from './NavIcon'

type Chat = ReturnType<typeof useConversationState>

export function HomeDocumentAttachments({ chat, projects, disabled }: {
  chat: Chat; projects: string[]; disabled: boolean
}) {
  const { documents } = chat
  const { scope, visible, uploads } = documents
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const [offset, setOffset] = useState(0)
  const [results, setResults] = useState<DocumentPage | null>(null)
  const [error, setError] = useState('')
  const input = useRef<HTMLInputElement>(null)
  const locked = disabled || documents.busy
  const unavailable = chat.selected?.documentsUnavailable

  useEffect(() => {
    if (!open) return
    const controller = new AbortController()
    const timer = window.setTimeout(() => {
      void documentsApi.list(scope, { q: query, offset: String(offset) }, controller.signal).then(value => {
        if (!controller.signal.aborted) { setResults(value); setError('') }
      }).catch(caught => {
        if (!controller.signal.aborted) { setResults(null); setError(documentError(caught)) }
      })
    }, 180)
    return () => { controller.abort(); window.clearTimeout(timer) }
  }, [open, scope, query, offset])

  function resetResults() {
    setResults(null)
    setOffset(0)
    setError('')
  }

  return <div className="home-document-attachments">
    <div className="home-document-controls">
      <input type="file" ref={input} multiple hidden disabled={locked || unavailable}
        accept={documentFormats.map(format => '.' + format).join(',')}
        onChange={event => {
          documents.stage(Array.from(event.target.files ?? []))
          event.target.value = ''
        }} />
      <button type="button" className="compose-attach-btn" disabled={locked || unavailable}
        onClick={() => input.current?.click()}>
        <NavIcon name="paperclip" /> Attach files
      </button>
      <button type="button" className="link-button" disabled={locked || unavailable} aria-expanded={open}
        onClick={() => { resetResults(); setOpen(value => !value) }}>Choose from Library</button>
      <label>
        Document project
        <select value={scope} disabled={locked || unavailable || Boolean(visible.length || uploads.length)}
          onChange={event => { resetResults(); documents.setProject(event.target.value) }}>
          <option value="">Personal workspace</option>
          {scope && !projects.includes(scope) && <option value={scope}>{projectTitle(scope)}</option>}
          {projects.map(project => <option key={project} value={project}>{projectTitle(project)}</option>)}
        </select>
      </label>
      {chat.selected && (documents.changed || unavailable) &&
        <button type="button" className="secondary" disabled={locked || Boolean(uploads.length || visible.length > 6)}
          onClick={() => void chat.saveDocuments()}>{unavailable ? 'Clear unavailable links' : 'Save attachments'}</button>}
    </div>
    {unavailable && <p role="alert">The linked documents are unavailable in their original project.</p>}
    {documents.error && <p role="alert">{documents.error}</p>}
    {Boolean(visible.length || uploads.length) && <ul className="home-document-list" aria-label="Attachments">
      {uploads.map(item => <li key={item.id}>
        <span>{item.file.name} · {item.error ? 'Upload failed' : `Uploading ${item.progress}%`}</span>
        {item.error && <>
          <span role="alert">{item.error}</span>
          <button type="button" className="link-button" disabled={locked} onClick={() => documents.retryUpload(item)}>Retry upload</button>
        </>}
        <button type="button" className="link-button" disabled={locked} aria-label={`Remove ${item.file.name}`}
          onClick={() => documents.remove(item.id)}>Remove</button>
      </li>)}
      {visible.map(item => <li key={item.id}>
        <span>{item.name} · {item.format.toUpperCase()} · {documentStatuses[item.status]}</span>
        {item.issue && <small>{item.issue}</small>}
        {(item.status === 'pending' || item.status === 'failed') && <button type="button" className="link-button"
          disabled={locked} onClick={() => documents.retryProcessing(item)}>
          {item.status === 'failed' ? 'Retry processing' : 'Process file'}
        </button>}
        <button type="button" className="link-button" disabled={locked} aria-label={`Remove ${item.name}`}
          onClick={() => { resetResults(); documents.remove(item.id) }}>Remove</button>
      </li>)}
    </ul>}
    {open && <div className="home-document-picker" aria-label="Library documents">
      <label>Search documents
        <input type="search" maxLength={120} value={query}
          onChange={event => { resetResults(); setQuery(event.target.value) }} />
      </label>
      {error && <p role="alert">{error}</p>}
      {!results && !error && <p role="status">Loading Library documents…</p>}
      {results && <>
        {results.documents.length === 0 && <p>No documents in this scope match your search.</p>}
        <ul className="home-document-list">
          {results.documents.map(item => <li key={item.id}>
            <span>{item.name} · {item.format.toUpperCase()} · {documentStatuses[item.status]}</span>
            <button type="button" className="link-button" disabled={locked || visible.some(row => row.id === item.id)}
              onClick={() => { documents.add(item); setOpen(false) }} aria-label={`Attach ${item.name}`}>Attach</button>
          </li>)}
        </ul>
        <button type="button" className="link-button" disabled={!offset}
          onClick={() => { setResults(null); setOffset(offset - 30) }}>Previous files</button>
        <button type="button" className="link-button" disabled={!results.more || offset + 30 > 250}
          onClick={() => { setResults(null); setOffset(offset + 30) }}>More files</button>
      </>}
    </div>}
  </div>
}
