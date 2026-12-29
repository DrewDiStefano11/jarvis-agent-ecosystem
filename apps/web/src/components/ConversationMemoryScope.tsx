import { useEffect, useState, type FormEvent } from 'react'
import { Link } from 'react-router-dom'
import {
  explainMemoryError, memoryActions, type ConversationControls, type RecallControls, type SavedConversationSummary,
} from '../state/personalMemory'
import { MemoryRecallPreview } from './MemoryRecallPreview'
import { ActionDrawer } from './ActionDrawer'
import { ProjectChoices, type ProjectOption } from './PersonalMemoryRecord'
import '../styles/personal-memory.css'

export function ConversationMemoryScope({
  id, projects, onClose, onSaved,
}: {
  id: string
  projects: ProjectOption[]
  onClose: () => void
  onSaved: () => void
}) {
  const [controls, setControls] = useState<ConversationControls | null>(null)
  const [workspace, setWorkspace] = useState<RecallControls | null>(null)
  const [summary, setSummary] = useState<SavedConversationSummary | null>(null)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    const controller = new AbortController()
    void Promise.all([
      memoryActions.getConversationControls(id, controller.signal),
      memoryActions.getSummary(id, controller.signal),
      memoryActions.getControls(controller.signal),
    ]).then(
      ([value, saved, workspaceControls]) => {
        if (controller.signal.aborted) return
        setControls(value)
        setSummary(saved)
        setWorkspace(workspaceControls)
      },
      caught => { if (!controller.signal.aborted) setError(explainMemoryError(caught)) },
    )
    return () => controller.abort()
  }, [id])

  async function save(event: FormEvent) {
    event.preventDefault()
    if (!controls) return
    setSaving(true)
    setError('')
    try {
      await memoryActions.setConversationControls(id, controls)
      onSaved()
    } catch (caught) {
      setError(explainMemoryError(caught))
    } finally {
      setSaving(false)
    }
  }

  async function updateSummary(remove = false) {
    setSaving(true)
    setError('')
    try {
      if (remove) {
        await memoryActions.deleteSummary(id)
        setSummary(null)
      } else {
        setSummary(await memoryActions.saveSummary(id))
      }
    } catch (caught) {
      setError(explainMemoryError(caught))
    } finally {
      setSaving(false)
    }
  }

  return (
    <ActionDrawer open title="Conversation memory" onClose={() => { if (!saving) onClose() }}>
      {controls ? (
        <form className="personal-memory-form" onSubmit={save}>
          <label>Project
            <select value={controls.projectId ?? ''} onChange={event => setControls({ ...controls, projectId: event.target.value || null })}>
              <option value="">Workspace</option>
              {controls.projectId && !projects.some(project => project.id === controls.projectId) && (
                <option value={controls.projectId}>{controls.projectId}</option>
              )}
              <ProjectChoices projects={projects} />
            </select>
          </label>
          <label className="personal-memory-check">
            <input type="checkbox" checked={controls.recallEnabled} onChange={event => setControls({ ...controls, recallEnabled: event.target.checked })} />
            Use saved memory in local replies
          </label>
          <p className="muted">
            {!workspace?.recallEnabled ? 'Workspace recall is off.' : 'Saved memories are available to eligible local replies only.'}{' '}
            <Link to="/memory/personal">Manage personal memory</Link>
          </p>
          <button className="primary" disabled={saving}>Save conversation settings</button>
        </form>
      ) : !error && <p role="status">Loading conversation project…</p>}
      {controls && <MemoryRecallPreview conversationId={id} />}
      {controls && (
        <section className="personal-memory-form" aria-label="Saved summary">
          <h3>Saved summary</h3>
          {summary && (
            <>
              <p>{summary.excerpts.length} excerpts from {summary.completedTurns} completed exchanges.{summary.stale && ' New exchanges are available.'}</p>
              <ul className="personal-memory-results">
                {summary.excerpts.map(item => (
                  <li key={item.turnId} className="personal-memory-text">
                    <span><strong>You</strong> {item.userExcerpt}</span>
                    <span><strong>Jarvis</strong> {item.assistantExcerpt}</span>
                  </li>
                ))}
              </ul>
            </>
          )}
          <div className="personal-memory-actions">
            <button className="secondary" disabled={saving} onClick={() => void updateSummary()}>
              {summary ? 'Refresh summary' : 'Save recent excerpts'}
            </button>
            {summary && <button className="secondary" disabled={saving} onClick={() => void updateSummary(true)}>Delete summary</button>}
          </div>
        </section>
      )}
      {error && <p role="alert">{error}</p>}
    </ActionDrawer>
  )
}
