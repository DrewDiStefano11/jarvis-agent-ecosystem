import { useEffect, useRef, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { request } from '../api/client'
import { documentFormats, documentsApi, type DocumentStatus, type Evidence, type LibraryDocument } from '../api/documents'
import { useAppStore } from '../state/AppStore'
import { documentError, useDocuments } from '../state/useDocuments'
import { projectTitle } from '../state/projectVisual'
import type { ConversationSummary } from '../state/useConversationState'
import '../styles/documents.css'

const statuses: Record<DocumentStatus, string> = {
  pending: 'Awaiting processing', processing: 'Processing', ready: 'Ready', partial: 'Partial extraction', failed: 'Processing failed',
}

function fileSize(bytes: number) {
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MiB`
  return bytes >= 1024 ? `${(bytes / 1024).toFixed(1)} KiB` : `${bytes} B`
}

function location(source: Evidence) {
  const place = source.location
  return [
    place.page && `Page ${place.page}`,
    place.section,
    place.worksheet && `Worksheet ${place.worksheet}`,
    place.cells ?? (place.rowStart && `Row ${place.rowStart}`),
  ].filter(Boolean).join(' · ') || `Passage ${source.segment}`
}

function saveFile(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob)
  const link = window.document.createElement('a')
  link.href = url
  link.download = name
  link.click()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}

function DocumentPreview({ id, project, index, close, navigate }: {
  id: string; project: string; index: number; close: () => void; navigate: (index: number) => void
}) {
  const [item, setItem] = useState<LibraryDocument | null>(null)
  const [source, setSource] = useState<Evidence | null>(null)
  const [error, setError] = useState('')
  const closeButton = useRef<HTMLButtonElement>(null)
  useEffect(() => { closeButton.current?.focus() }, [id, index])
  useEffect(() => {
    const controller = new AbortController()
    void documentsApi.get(id, project, controller.signal).then(async value => {
      if (controller.signal.aborted) return
      setItem(value)
      if (value.segments) {
        const result = await documentsApi.section(id, index, project, controller.signal)
        if (!controller.signal.aborted) setSource(result)
      }
    }).catch(error => {
      if (!controller.signal.aborted) setError(documentError(error))
    })
    return () => controller.abort()
  }, [id, project, index])
  return (
    <aside className="document-inspector" aria-label="Document preview">
      <header>
        <h2>{item?.name ?? 'Document preview'}</h2>
        <button type="button" ref={closeButton} onClick={close}>Close preview</button>
      </header>
      {error && <p role="alert">{error}</p>}
      {!item && !error && <p role="status">Loading preview…</p>}
      {item && <>
        <p>{item.format.toUpperCase()} · {fileSize(item.size)} · {statuses[item.status]}</p>
        {item.issue && <p>{item.issue}</p>}
        {source && <><h3>{location(source)}</h3><pre>{source.text}</pre></>}
        {!!item.segments && <nav aria-label="Passages">
          <button type="button" disabled={index <= 1} onClick={() => navigate(index - 1)}>Previous</button>
          <span>{index} of {item.segments}</span>
          <button type="button" disabled={index >= item.segments} onClick={() => navigate(index + 1)}>Next</button>
        </nav>}
      </>}
    </aside>
  )
}

function DocumentWorkspace({ project, conversation }: { project: string; conversation: string }) {
  const state = useDocuments(project, conversation)
  const { list, listError, filters, setFilters, selected, answer, busy, asking } = state
  const [question, setQuestion] = useState('')
  const [preview, setPreview] = useState<{ id: string; index: number } | null>(null)
  const [confirm, setConfirm] = useState<string | null>(null)
  const [downloadError, setDownloadError] = useState('')
  const [linkedTo, setLinkedTo] = useState('')
  const locked = busy || asking

  const open = (id: string, index = 1) => setPreview({ id, index })
  async function download(item: LibraryDocument) {
    setDownloadError('')
    try { saveFile(await documentsApi.original(item, project), item.name) }
    catch (error) { setDownloadError(documentError(error)) }
  }

  return (
    <div className="document-workspace">
      <section aria-label="Upload documents" className="document-card">
        <h2>Upload files</h2>
        <div className="document-drop" onDragOver={event => event.preventDefault()} onDrop={event => {
          event.preventDefault()
          if (!locked) state.stage(Array.from(event.dataTransfer.files))
        }}>
          <label htmlFor="document-picker">Drop files here or choose files</label>
          <input id="document-picker" type="file" multiple disabled={locked}
            accept={documentFormats.map(format => '.' + format).join(',')}
            onChange={event => {
              state.stage(Array.from(event.currentTarget.files ?? []))
              event.currentTarget.value = ''
            }}
          />
          <small>PDF, DOCX, XLSX, CSV, TXT, Markdown and JSON. Up to 12 MiB each.</small>
        </div>
        {!!state.drafts.length && <>
          <ul aria-label="Files queued for upload" className="document-chips">
            {state.drafts.map(item => <li key={item.id}>
              <span>{item.file.name} · {fileSize(item.file.size)}</span>
              {item.progress !== null && <progress aria-label={`Uploading ${item.file.name}`} max={100} value={item.progress} />}
              {item.error && <span role="alert">{item.error}</span>}
              <button type="button" disabled={locked} onClick={() => state.removeDraft(item.id)}
                aria-label={`Remove ${item.file.name} from upload`}>Remove</button>
            </li>)}
          </ul>
          <button className="primary" type="button" disabled={locked} onClick={() => void state.upload()}>Upload and process</button>
        </>}
        {state.progress && <p role="status">{state.progress}</p>}
      </section>

      <section aria-label="Browse documents" className="document-card">
        <h2>Files</h2>
        <div className="document-toolbar">
          <label>Search files
            <input type="search" value={filters.q} maxLength={120}
              onChange={event => setFilters({ ...filters, q: event.target.value, offset: 0 })} />
          </label>
          <label>Format
            <select value={filters.format} onChange={event => setFilters({ ...filters, format: event.target.value, offset: 0 })}>
              <option value="">All formats</option>
              {documentFormats.map(format => <option key={format} value={format}>{format.toUpperCase()}</option>)}
            </select>
          </label>
          {conversation && <label><input type="checkbox" checked={filters.linked}
            onChange={event => setFilters({ ...filters, linked: event.target.checked, offset: 0 })} /> Linked to this conversation only</label>}
          <button className="secondary" type="button" onClick={state.refresh}>Refresh files</button>
        </div>
        {listError && <p role="alert">{listError}</p>}
        {!list && !listError && <p role="status">Loading files…</p>}
        {list?.documents.length === 0 && <p>No documents match this view.</p>}
        <ul className="document-files">
          {list?.documents.map(item => <li key={item.id}>
            <div>
              <label>
                <input type="checkbox" checked={selected.some(document => document.id === item.id)}
                  disabled={locked || !['ready', 'partial'].includes(item.status)} onChange={() => state.toggle(item)} />
                <strong>{item.name}</strong>
              </label>
              <p>{item.format.toUpperCase()} · {fileSize(item.size)} · {statuses[item.status]}</p>
              {item.issue && <p>{item.issue}</p>}
            </div>
            <div className="document-actions">
              <button type="button" onClick={() => open(item.id)}>Preview</button>
              <button type="button" disabled={locked} onClick={() => void download(item)}>Download</button>
              {['pending', 'failed'].includes(item.status) && <button type="button" disabled={locked}
                onClick={() => void state.process(item)}>{item.status === 'failed' ? 'Retry' : 'Process'}</button>}
              {confirm === item.id ? <>
                <button type="button" disabled={locked} onClick={async () => {
                  if (await state.remove(item)) {
                    setConfirm(null)
                    if (preview?.id === item.id) setPreview(null)
                  }
                }}>Delete permanently</button>
                <button type="button" onClick={() => setConfirm(null)}>Cancel</button>
              </> : <button type="button" disabled={locked} onClick={() => setConfirm(item.id)}>Delete</button>}
            </div>
          </li>)}
        </ul>
        {(filters.offset > 0 || list?.more) && <nav className="document-actions" aria-label="Files pages">
          <button type="button" disabled={!filters.offset}
            onClick={() => setFilters({ ...filters, offset: filters.offset - 30 })}>Previous files</button>
          <button type="button" disabled={!list?.more}
            onClick={() => setFilters({ ...filters, offset: filters.offset + 30 })}>Next files</button>
        </nav>}
        {downloadError && <p role="alert">{downloadError}</p>}
      </section>

      <section aria-label="Ask about documents" className="document-card">
        <h2>Ask about files</h2>
        <p>Select up to six processed files to search, summarize or compare.</p>
        <ul aria-label="Selected files" className="document-chips">
          {selected.map(item => <li key={item.id}>
            {item.name}
            <button type="button" disabled={locked} onClick={() => state.toggle(item)} aria-label={`Deselect ${item.name}`}>Remove</button>
          </li>)}
        </ul>
        {conversation && <div className="document-actions document-link-actions">
          <button type="button" className="secondary" disabled={locked || !selected.length}
            onClick={async () => {
              setLinkedTo('')
              if (await state.attach()) setLinkedTo(conversation)
            }}>Link selected files</button>
          {linkedTo === conversation && <span role="status">Files linked to this conversation.</span>}
        </div>}
        <form onSubmit={event => { event.preventDefault(); void state.ask(question, 'answer') }}>
          <label htmlFor="document-question">Question</label>
          <textarea id="document-question" value={question} onChange={event => setQuestion(event.target.value)}
            placeholder="What are the main differences between these files?" maxLength={2000} disabled={asking} />
          <div className="document-actions">
            <button type="submit" className="primary" disabled={locked || !selected.length || !question.trim()}>Ask local model</button>
            <button type="button" disabled={locked || !selected.length || !question.trim()}
              onClick={() => void state.ask(question, 'evidence')}>Find passages</button>
          </div>
        </form>
        {asking && <p role="status">Reviewing selected documents…</p>}
        {state.issues.map((issue, index) => <p role="alert" key={index}>{issue}</p>)}
        {answer && <div className="document-answer">
          {answer.model && <p>Answered by {answer.model}</p>}
          {answer.warnings.length > 0 && <ul>{answer.warnings.map((warning, index) => <li key={index}>{warning}</li>)}</ul>}
          {answer.blocks.map((block, index) => <div key={index}>
            <p className="document-answer-text">{block.text}</p>
            <div className="document-actions">{block.citations.map(citation => {
              const source = answer.evidence[citation - 1]
              if (!source) return null
              return <button type="button" key={citation} onClick={() => open(source.documentId, source.segment)}>
                {source.fileName} · {location(source)}
              </button>
            })}</div>
          </div>)}
          {!!answer.evidence.length && <details open={!answer.blocks.length}>
            <summary>Source passages</summary>
            {answer.evidence.map(source => <article key={source.documentId + ':' + source.segment}>
              <button type="button" onClick={() => open(source.documentId, source.segment)}>{source.fileName} · {location(source)}</button>
              <pre>{source.text}</pre>
            </article>)}
          </details>}
          <button type="button" onClick={() => saveFile(new Blob(
            [JSON.stringify(answer, null, 2)], { type: 'application/json' },
          ), 'document-analysis.json')}>Export analysis</button>
        </div>}
      </section>

      {preview && <DocumentPreview key={preview.id + ':' + preview.index} project={project} {...preview}
        close={() => setPreview(null)} navigate={index => open(preview.id, index)} />}
    </div>
  )
}

export function Documents() {
  const { tasks } = useAppStore()
  const [params, setParams] = useSearchParams()
  const project = params.get('project') ?? ''
  const conversation = params.get('conversation') ?? ''
  const projects = [...new Set(tasks.flatMap(task => task.projectId ? [task.projectId] : []))]
  const [conversations, setConversations] = useState<ConversationSummary[]>([])
  const [conversationError, setConversationError] = useState('')
  const showcase = Boolean(import.meta.env.VITE_SHOWCASE)
  useEffect(() => {
    if (showcase) return
    const controller = new AbortController()
    void request<ConversationSummary[]>('/api/conversations', { signal: controller.signal }).then(items => {
      if (!controller.signal.aborted) setConversations(items)
    }).catch(error => {
      if (!controller.signal.aborted) setConversationError(documentError(error))
    })
    return () => controller.abort()
  }, [showcase])

  function select(key: string, value: string) {
    const next = new URLSearchParams(params)
    if (value) next.set(key, value)
    else next.delete(key)
    setParams(next)
  }

  return <div className="documents-page">
    <header className="document-page-header">
      <div><Link to="/library">Library</Link><h1>Documents</h1></div>
      {!showcase && <div className="document-toolbar">
        <label>Project
          <select value={project} onChange={event => select('project', event.target.value)}>
            <option value="">Personal workspace</option>
            {project && !projects.includes(project) && <option value={project}>{projectTitle(project)}</option>}
            {projects.map(key => <option key={key} value={key}>{projectTitle(key)}</option>)}
          </select>
        </label>
        <label>Link selected files to
          <select value={conversation} onChange={event => select('conversation', event.target.value)}>
            <option value="">No conversation</option>
            {conversation && !conversations.some(item => item.id === conversation) && <option value={conversation}>Selected conversation</option>}
            {conversations.map(item => <option key={item.id} value={item.id}>{item.title}</option>)}
          </select>
        </label>
      </div>}
    </header>
    {conversationError && <p role="alert">Saved conversations unavailable. {conversationError}</p>}
    {showcase ? <p>Document storage is available in the local operator workspace.</p> :
      <DocumentWorkspace key={project} project={project} conversation={conversation} />}
  </div>
}
