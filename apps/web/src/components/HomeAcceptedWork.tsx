import { Link } from 'react-router-dom'
import { useAppStore } from '../state/AppStore'
import { useAcceptedWork } from '../state/useAcceptedWork'
import { ActionDrawer } from './ActionDrawer'
import '../styles/personal-memory.css'

export function HomeAcceptedWork({ conversationId, actorId, onClose }: {
  conversationId: string
  actorId: string
  onClose: () => void
}) {
  const { results, tasks } = useAppStore()
  const { selection, answer, busy, error, save, ask } = useAcceptedWork(conversationId, actorId)
  const selected = selection?.references.map(reference => reference.artifactId) ?? []
  const scopeByTask = new Map(tasks.map(task => [task.id, task.projectId ?? null]))
  const candidates = selection ? results.artifacts.filter(artifact =>
    scopeByTask.get(artifact.taskId) === selection.projectId || selected.includes(artifact.id),
  ) : []

  return (
    <ActionDrawer open title="Accepted work" onClose={onClose}>
      <form key={selected.join(',')} className="personal-memory-form"
        onSubmit={event => {
          event.preventDefault()
          const values = new FormData(event.currentTarget).getAll('artifacts').map(String)
          void save(values)
        }}>
        {selection && (
          <label>Accepted results from this conversation’s project
            <select multiple name="artifacts" defaultValue={selected} disabled={busy}>
              {candidates.map(artifact => <option key={artifact.id} value={artifact.id}>{artifact.name}</option>)}
              {selected.filter(id => !candidates.some(artifact => artifact.id === id)).map(id => (
                <option key={id} value={id}>{id}</option>
              ))}
            </select>
          </label>
        )}
        {selection && <button type="submit" className="primary" disabled={busy}>Save selection</button>}
        <button type="button" className="secondary" disabled={busy}
          onClick={() => void save([])}>Clear saved selection</button>
      </form>
      {selection && selected.length > 0 && (
        <form className="personal-memory-form" onSubmit={event => {
          event.preventDefault()
          const text = String(new FormData(event.currentTarget).get('question') ?? '').trim()
          if (text) void ask(text)
        }}>
          <label>Question about selected work
            <textarea name="question" maxLength={2000} required disabled={busy} />
          </label>
          <p className="muted">Uses the local model. The answer is visible in this panel until you close it.</p>
          <button className="primary" disabled={busy}>Ask about saved selection</button>
        </form>
      )}
      {busy && <p role="status">Working with accepted results…</p>}
      {error && <p role="alert">{error}</p>}
      {answer && (
        <section aria-label="Accepted work answer" className="personal-memory-form">
          <p className="muted">{answer.model}</p>
          <p className="personal-memory-text">{answer.reply}</p>
          <ul className="personal-memory-results">
            {answer.references.map(reference => (
              <li key={reference.artifactId}>
                <Link to={'/library?artifact=' + encodeURIComponent(reference.artifactId)} onClick={onClose}>
                  {candidates.find(artifact => artifact.id === reference.artifactId)?.name ?? reference.artifactId}
                </Link>
                <small className="muted">{reference.artifactId} · {reference.resultHash.slice(0, 12)}</small>
              </li>
            ))}
          </ul>
        </section>
      )}
    </ActionDrawer>
  )
}
