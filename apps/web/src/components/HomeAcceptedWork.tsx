import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useAppStore } from '../state/AppStore'
import { useAcceptedWork } from '../state/useAcceptedWork'
import { ActionDrawer } from './ActionDrawer'
import '../styles/personal-memory.css'

export function HomeAcceptedWork({ conversationId, actorId, revision, refreshing, onClose }: {
  conversationId: string
  actorId: string
  revision: number
  refreshing: boolean
  onClose: () => void
}) {
  const { results, tasks } = useAppStore()
  const { selection, answer, busy, checking, error, save, ask } = useAcceptedWork(conversationId, actorId, revision, refreshing)
  const selected = selection?.references.map(reference => reference.artifactId) ?? []
  const scopeByTask = new Map(tasks.map(task => [task.id, task.projectId ?? null]))
  const candidates = selection && !checking ? results.artifacts.filter(artifact =>
    scopeByTask.get(artifact.taskId) === selection.projectId || selected.includes(artifact.id),
  ) : []
  // A validated saved reference may fall outside the bounded Library list.
  const options = checking ? [] : [
    ...candidates.map(artifact => ({ id: artifact.id, name: artifact.name })),
    ...selected.filter(id => !candidates.some(artifact => artifact.id === id)).map(id => ({ id, name: id })),
  ]

  return (
    <ActionDrawer open title="Accepted work" onClose={onClose}>
      <div hidden={checking}>
        <form className="personal-memory-form"
          onSubmit={event => {
            event.preventDefault()
            const values = new FormData(event.currentTarget).getAll('artifacts').map(String)
            void save(values)
          }}>
          {selection && (
            <ArtifactSelection key={JSON.stringify(selection)} selected={selected} options={options}
              checking={checking} busy={busy} />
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
      </div>
      {(busy || checking) && <p role="status">Working with accepted results…</p>}
      {!checking && error && <p role="alert">{error}</p>}
      {!checking && answer && (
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

function ArtifactSelection({ selected, options, checking, busy }: {
  selected: string[]
  options: { id: string; name: string }[]
  checking: boolean
  busy: boolean
}) {
  const [draft, setDraft] = useState(selected)
  const available = draft.filter(id => options.some(option => option.id === id))
  if (!checking && available.length !== draft.length) setDraft(available)

  return (
    <label>Accepted results from this conversation’s project
      <select multiple name="artifacts" value={available} disabled={busy || checking}
        onChange={event => setDraft(Array.from(event.currentTarget.selectedOptions, option => option.value))}>
        {options.map(option => <option key={option.id} value={option.id}>{option.name}</option>)}
      </select>
    </label>
  )
}
