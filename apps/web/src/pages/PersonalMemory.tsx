import { useEffect, useState, type FormEvent } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { ConversationMemoryScope } from '../components/ConversationMemoryScope'
import { MemoryRecallPreview } from '../components/MemoryRecallPreview'
import { PersonalMemoryRecord, ProjectChoices } from '../components/PersonalMemoryRecord'
import { useAppStore } from '../state/AppStore'
import { memoryCategories, memorySources, usePersonalMemory, type ConversationMatch, type MemoryRecord } from '../state/personalMemory'
import { projectTitle } from '../state/projectVisual'
import '../styles/personal-memory.css'

type Drawer = { kind: 'memory'; record?: MemoryRecord; source?: ConversationMatch } | { kind: 'conversation'; id: string }

function filters(event: FormEvent<HTMLFormElement>) {
  event.preventDefault()
  return Object.fromEntries(
    [...new FormData(event.currentTarget)].map(([name, value]) => [name, String(value).trim()]),
  )
}

function dateStart(value: string) {
  return value ? new Date(`${value}T00:00:00`).toISOString() : ''
}

export function PersonalMemory() {
  const { tasks = [], goals, chat } = useAppStore()
  const navigate = useNavigate()
  const { records, conversations } = usePersonalMemory()
  const [drawer, setDrawer] = useState<Drawer | null>(null)
  const [searched, setSearched] = useState(false)
  const [opening, setOpening] = useState(false)
  const projectIds = [...new Set(tasks.flatMap(task => task.projectId ? [task.projectId] : []))].sort()
  const projects = projectIds.map(id => ({ id, title: projectTitle(id) }))
  const searchRecords = records.search

  useEffect(() => { void searchRecords() }, [searchRecords])

  async function openConversation(id: string) {
    if (!chat || chat.busy || opening || goals.busy || goals.pending) return
    setOpening(true)
    try {
      goals.newConversation()
      await chat.open(id)
      navigate('/')
    } finally {
      setOpening(false)
    }
  }

  function searchMemory(event: FormEvent<HTMLFormElement>) {
    const input = filters(event)
    const project = input.projectId ?? ''
    const scope = project === 'global' ? 'global' : 'all'
    void records.search({
      ...input, scope, projectId: project.startsWith('project:') ? project.slice(8) : '',
      updatedAfter: dateStart(input.updatedAfter ?? ''),
    })
  }

  return (
    <div className="page personal-memory">
      <header className="page-header">
        <div><h1>Personal memory</h1><Link to="/memory">Workspace memory</Link></div>
        <button className="primary" onClick={() => setDrawer({ kind: 'memory' })}>Add memory</button>
      </header>
      <section className="panel personal-memory-form" aria-label="Saved memories">
        <form className="personal-memory-filters" onSubmit={searchMemory}>
          <label>Search memories<input name="query" type="search" maxLength={160} /></label>
          <label>Project<select name="projectId">
            <option value="">All projects and workspace</option><option value="global">Workspace only</option>
            {projects.map(project => <option key={project.id} value={`project:${project.id}`}>{project.title}</option>)}
          </select></label>
          <label>Category<select name="category">
            <option value="">All categories</option>
            {Object.entries(memoryCategories).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select></label>
          <label>Source<select name="source">
            <option value="">All sources</option>
            {Object.entries(memorySources).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select></label>
          <label>Status<select name="status">
            <option value="active">Saved</option><option value="suggested">Suggestions</option><option value="superseded">Corrected records</option>
          </select></label>
          <label>Updated since<input name="updatedAfter" type="date" /></label>
          <button className="secondary">Search</button>
        </form>
        {records.loading && <p role="status">Searching memories…</p>}
        {records.error && <p role="alert">{records.error}</p>}
        {!records.loading && !records.error && !records.items.length && <p>No matching memories.</p>}
        <ul className="personal-memory-results">
          {records.items.map(record => (
            <li key={record.id}>
              <button className="secondary" aria-haspopup="dialog" onClick={() => setDrawer({ kind: 'memory', record })}>
                <strong>{record.topic ?? record.text.slice(0, 100)}</strong>
                <small>{memoryCategories[record.category]} · {record.projectId ? projectTitle(record.projectId) : 'Workspace'} · {memorySources[record.source]}</small>
              </button>
            </li>
          ))}
        </ul>
      </section>
      <MemoryRecallPreview />
      <section className="panel personal-memory-form" aria-labelledby="saved-conversations-heading">
        <h2 id="saved-conversations-heading">Search conversations</h2>
        <form className="personal-memory-filters" onSubmit={event => {
          const input = filters(event)
          if (!input.query) return
          setSearched(true)
          void conversations.search(input)
        }}>
          <label>Search saved conversations<input name="query" type="search" required maxLength={160} /></label>
          <label>Conversation project<select name="projectId"><option value="">All projects and workspace</option><ProjectChoices projects={projects} /></select></label>
          <button className="secondary">Find conversations</button>
        </form>
        {conversations.loading && <p role="status">Searching conversations…</p>}
        {conversations.error && <p role="alert">{conversations.error}</p>}
        {searched && !conversations.loading && !conversations.error && !conversations.items.length && <p>No matching conversations.</p>}
        <ul className="personal-memory-results">
          {conversations.items.map(match => (
            <li key={match.conversationId}>
              <strong>{match.title}</strong>
              <p className="personal-memory-text">{match.excerpt}</p>
              <small>{match.projectId ? projectTitle(match.projectId) : 'Workspace'} · {new Date(match.observedAt).toLocaleString()}</small>
              <div className="personal-memory-actions">
                <button className="secondary" disabled={opening || chat?.busy || goals.busy || Boolean(goals.pending)} onClick={() => void openConversation(match.conversationId)}>Open conversation</button>
                <button className="secondary" aria-haspopup="dialog" onClick={() => setDrawer({ kind: 'conversation', id: match.conversationId })}>Project and summary</button>
                <button className="secondary" aria-haspopup="dialog" onClick={() => setDrawer({ kind: 'memory', source: match })}>Add linked memory</button>
              </div>
            </li>
          ))}
        </ul>
      </section>
      {drawer?.kind === 'memory' && (
        <PersonalMemoryRecord
          key={drawer.record?.id ?? 'new'}
          record={drawer.record} source={drawer.source} projects={projects} onClose={() => setDrawer(null)}
          onSaved={() => { setDrawer(null); void records.search() }}
          onOpenConversation={id => void openConversation(id)}
        />
      )}
      {drawer?.kind === 'conversation' && (
        <ConversationMemoryScope
          key={drawer.id} id={drawer.id} projects={projects} onClose={() => setDrawer(null)}
          onSaved={() => { setDrawer(null); void conversations.search() }}
        />
      )}
    </div>
  )
}
