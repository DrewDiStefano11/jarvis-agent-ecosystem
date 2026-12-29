import { useEffect, useState, type FormEvent } from 'react'
import {
  explainMemoryError, memoryActions, memorySources, type MemoryRecord, type RecallControls,
} from '../state/personalMemory'

export function MemoryRecallPreview({ conversationId }: { conversationId?: string }) {
  const [expanded, setExpanded] = useState(false)
  const [controls, setControls] = useState<RecallControls | null>(null)
  const [items, setItems] = useState<MemoryRecord[] | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    if (!expanded || conversationId) return
    const controller = new AbortController()
    void memoryActions.getControls(controller.signal).then(
      value => { if (!controller.signal.aborted) setControls(value) },
      caught => { if (!controller.signal.aborted) setError(explainMemoryError(caught)) },
    )
    return () => controller.abort()
  }, [expanded, conversationId])

  async function toggle(recallEnabled: boolean) {
    setBusy(true)
    setItems(null)
    setError('')
    try {
      setControls(await memoryActions.setControls({ recallEnabled }))
    } catch (caught) {
      setError(explainMemoryError(caught))
    } finally {
      setBusy(false)
    }
  }

  async function preview(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const query = String(new FormData(event.currentTarget).get('query') ?? '').trim()
    if (!query) return
    setBusy(true)
    setItems(null)
    setError('')
    try {
      setItems(await memoryActions.preview(query, conversationId))
    } catch (caught) {
      setError(explainMemoryError(caught))
    } finally {
      setBusy(false)
    }
  }

  return (
    <details className={conversationId ? undefined : 'panel'} onToggle={event => setExpanded(event.currentTarget.open)}>
      <summary>Preview memory for a message</summary>
      <div className="personal-memory-form">
        <p>Review saved matches locally. Automatic recall applies a smaller limit and omits saved instructions.</p>
        {!conversationId && controls && (
          <label className="personal-memory-check">
            <input type="checkbox" checked={controls.recallEnabled} disabled={busy} onChange={event => void toggle(event.target.checked)} />
            Allow saved memory in local replies
          </label>
        )}
        <form className="personal-memory-filters" onSubmit={event => void preview(event)}>
          <label>Message text<input name="query" maxLength={160} required /></label>
          <button className="secondary" disabled={busy || (!conversationId && !controls?.recallEnabled)}>Preview context</button>
        </form>
        {items && (items.length ? (
          <ul className="personal-memory-results">
            {items.map(item => (
              <li key={item.id}><p className="personal-memory-text">{item.text}</p><small>{memorySources[item.source]} · {item.projectId ?? 'Workspace'}</small></li>
            ))}
          </ul>
        ) : <p>No memory selected. Check that recall is enabled and try a relevant keyword.</p>)}
        {error && <p role="alert">{error}</p>}
      </div>
    </details>
  )
}
