import { useEffect, useState, type FormEvent } from 'react'
import {
  explainMemoryError, memoryActions, memoryCategories, memoryDraftFromTurn, memorySources,
  type MemoryCategory, type MemoryDraft, type MemoryRecord, type MemoryTurnSource,
} from '../state/personalMemory'
import { ActionDrawer } from './ActionDrawer'

export type ProjectOption = { id: string; title: string }

export function ProjectChoices({ projects }: { projects: ProjectOption[] }) {
  return projects.map(project => (
    <option key={project.id} value={project.id}>{project.title}</option>
  ))
}

function localDateTime(value: string | null | undefined) {
  if (!value) return ''
  const date = new Date(value)
  const local = new Date(date.getTime() - date.getTimezoneOffset() * 60000)
  return local.toISOString().slice(0, 16)
}

export function PersonalMemoryRecord({
  record, source, projects, onClose, onSaved, onOpenConversation,
}: {
  record?: MemoryRecord
  source?: MemoryTurnSource
  projects: ProjectOption[]
  onClose: () => void
  onSaved: () => void
  onOpenConversation?: (id: string) => void
}) {
  const extracted = source?.userText ? memoryDraftFromTurn(source.userText) : undefined
  const [body, setBody] = useState(record?.text ?? extracted?.text ?? '')
  const [category, setCategory] = useState<MemoryCategory>(record?.category ?? extracted?.category ?? 'fact')
  const [topic, setTopic] = useState(record?.topic ?? '')
  const [projectId, setProjectId] = useState(record?.projectId ?? source?.projectId ?? '')
  const [expires, setExpires] = useState(localDateTime(record?.expiresAt))
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [confirmDelete, setConfirmDelete] = useState(false)

  const needsScope = Boolean(source && source.projectId === undefined)
  const [scopeLoaded, setScopeLoaded] = useState(!needsScope)

  useEffect(() => {
    if (!source || !needsScope) return
    const controller = new AbortController()
    void memoryActions.getConversationControls(source.conversationId, controller.signal).then(
      controls => {
        if (controller.signal.aborted) return
        setProjectId(controls.projectId ?? '')
        setScopeLoaded(true)
      },
      caught => { if (!controller.signal.aborted) setError(explainMemoryError(caught)) },
    )
    return () => controller.abort()
  }, [needsScope, source])

  async function mutate(operation: () => Promise<unknown>) {
    setBusy(true)
    setError('')
    try {
      await operation()
      onSaved()
    } catch (caught) {
      setError(explainMemoryError(caught))
    } finally {
      setBusy(false)
    }
  }

  function save(event: FormEvent) {
    event.preventDefault()
    if (!scopeLoaded) return
    const draft: MemoryDraft = {
      text: body.trim(),
      category,
      topic: topic.trim() || null,
      projectId: projectId || null,
      conversationId: source?.conversationId,
      turnId: source?.turnId,
      expiresAt: expires
        ? (expires === localDateTime(record?.expiresAt) ? record?.expiresAt ?? null : new Date(expires).toISOString())
        : null,
    }
    if (draft.text) void mutate(() => record ? memoryActions.correct(record, draft) : memoryActions.create(draft))
  }

  return (
    <ActionDrawer open title={record ? memoryCategories[record.category] : 'Add memory'} onClose={() => { if (!busy) onClose() }}>
      <div className="personal-memory-form">
        {record && (
          <dl>
            <div><dt>Source</dt><dd>{memorySources[record.source]}</dd></div>
            <div><dt>Project</dt><dd>{projects.find(project => project.id === record.projectId)?.title ?? record.projectId ?? 'Workspace'}</dd></div>
            <div><dt>Updated</dt><dd>{new Date(record.updatedAt).toLocaleString()}</dd></div>
            {record.supersedesId && <div><dt>Corrects</dt><dd>{record.supersedesId}</dd></div>}
          </dl>
        )}
        {source && <p>Source conversation · {source.title}</p>}
        {extracted?.text && <p>Review the excerpt and choose what to save.</p>}
        {record && record.source !== 'user_provided' && (
          <p>This memory may be uncertain. Review its source conversation before relying on it.</p>
        )}
        {!scopeLoaded && !error && <p role="status">Loading conversation project…</p>}
        {record?.conversationId && onOpenConversation && (
          <button type="button" className="secondary" onClick={() => { if (record.conversationId) onOpenConversation(record.conversationId) }}>
            Open source conversation
          </button>
        )}
        {record?.status === 'suggested' || record?.status === 'superseded' ? (
          <>
            <p className="personal-memory-text">{record.text}</p>
            {record.status === 'suggested' && (
              <button type="button" className="primary" disabled={busy} onClick={() => void mutate(() => memoryActions.approve(record))}>
                Approve memory
              </button>
            )}
          </>
        ) : (
          <form className="personal-memory-form" onSubmit={save}>
            <label>Memory<textarea value={body} onChange={event => setBody(event.target.value)} required maxLength={1600} rows={6} /></label>
            {!record && (
              <>
                <label>Category
                  <select value={category} onChange={event => setCategory(event.target.value as MemoryCategory)}>
                    {Object.entries(memoryCategories).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
                  </select>
                </label>
                <label>Topic
                  <input value={topic} onChange={event => setTopic(event.target.value)} maxLength={100} />
                </label>
                <label>Project
                  <select value={projectId} required={category === 'project_note'} disabled={Boolean(source)} onChange={event => setProjectId(event.target.value)}>
                    <option value="">Workspace</option>
                    {projectId && !projects.some(project => project.id === projectId) && (
                      <option value={projectId}>{projectId}</option>
                    )}
                    <ProjectChoices projects={projects} />
                  </select>
                </label>
              </>
            )}
            <label>Expires<input type="datetime-local" value={expires} onChange={event => setExpires(event.target.value)} /></label>
            <button className="primary" disabled={busy || !scopeLoaded || !body.trim()}>{record ? 'Save correction' : 'Save memory'}</button>
          </form>
        )}
        {record && (confirmDelete ? (
          <div className="personal-memory-actions">
            <button type="button" className="emergency" disabled={busy} onClick={() => void mutate(() => memoryActions.remove(record))}>Confirm deletion</button>
            <button type="button" className="secondary" disabled={busy} onClick={() => setConfirmDelete(false)}>Keep memory</button>
          </div>
        ) : (
          <button type="button" className="secondary" disabled={busy} onClick={() => setConfirmDelete(true)}>Delete memory</button>
        ))}
        {error && <p role="alert">{error}</p>}
      </div>
    </ActionDrawer>
  )
}
