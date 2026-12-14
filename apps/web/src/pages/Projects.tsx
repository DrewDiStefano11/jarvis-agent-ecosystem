import { useEffect, useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { ActionDrawer } from '../components/ActionDrawer'
import { NavIcon } from '../components/NavIcon'
import { Status } from '../components/Status'
import { TaskCreateForm } from '../components/TaskCreateForm'
import { useAppStore } from '../state/AppStore'
import { isSeededGoal } from '../state/goalProvenance'
import { projectGroups } from '../state/projects'
import '../styles/projects.css'

export function Projects() {
  const store = useAppStore()
  const { tasks, goals, agents, approvals, artifacts, auditEvents, selectTask } = store
  const [params, setParams] = useSearchParams()
  const navigate = useNavigate()
  const [filter, setFilter] = useState('')
  const [creating, setCreating] = useState<string | null>(null)
  const [confirmed, setConfirmed] = useState(false)
  const [notice, setNotice] = useState('')
  const [attention, setAttention] = useState(false)
  const { refresh } = goals
  useEffect(() => { void refresh() }, [refresh])

  const groups = projectGroups(tasks)
  const id = params.get('id') ?? groups.keys().next().value ?? ''
  const records = groups.get(id) ?? []
  const ids = new Set(records.map(task => task.id))
  const matches = [...groups].filter(([key]) => (key || 'Unassigned').toLowerCase().includes(filter.trim().toLowerCase()))
  const done = records.filter(task => task.status === 'completed').length
  const pending = approvals.filter(item => ids.has(item.taskId) && item.status === 'pending')
  const waiting = new Set(pending.map(item => item.taskId))
  const blocked = records.filter(task => waiting.has(task.id) || task.blockedBy.length ||
    ['failed', 'revision_requested', 'under_review', 'waiting_for_approval'].includes(task.status))
  const conversations = goals.items.filter(goal => ids.has(goal.taskId))
  const history = auditEvents.filter(event => event.taskId && ids.has(event.taskId))
    .sort((a,b) => Date.parse(b.timestamp) - Date.parse(a.timestamp)).slice(0, 6)
  const files = artifacts.filter(file => ids.has(file.taskId))
  const stale = store.connection !== 'connected' || store.error || store.resyncRequired
  const choose = (key: string) => { setParams({ id: key }); setAttention(false); setNotice('') }
  return <div className="project-workspace">
    <header className="page-title">
      <div><h1>Projects</h1><p>Work grouped by the project ID on each task. Records can include simulations.</p></div>
      <button className="primary" disabled={Boolean(stale || import.meta.env.VITE_SHOWCASE)}
        onClick={() => { setConfirmed(false); setCreating(groups.has(id) ? id : '') }}><NavIcon name="plus"/>New task</button>
    </header>
    {notice && <p role="status">{notice}</p>}
    <div className="project-layout">
      <aside aria-label="Project list">
        <input type="search" placeholder="Filter projects…" aria-label="Filter projects" value={filter} onChange={e => setFilter(e.target.value)}/>
        {matches.map(([key, items]) => <button key={key} aria-current={id === key} onClick={() => choose(key)}>
          <span>{key || <em>Unassigned</em>}</span><small>{items.length}</small>
        </button>)}
        {!matches.length && <p>{groups.size ? 'No matching projects.' : 'Create a task with a project ID to start.'}</p>}
      </aside>
      {!records.length ? <p role="status">No tasks in this selection.</p> : <div className="project-view">
        <section className="project-work">
          <h2><NavIcon name="folder"/>{id || 'Unassigned tasks'}</h2>
          <div className="project-progress">
            <progress aria-label="Completed tasks" max={records.length} value={done}/>
            <span>{done} / {records.length} completed</span>
          </div>
          <div className="project-tools">
            <button aria-pressed={!attention} onClick={() => setAttention(false)}>All tasks · {records.length}</button>
            <button aria-pressed={attention} onClick={() => setAttention(true)}>Needs attention · {blocked.length}</button>
            {pending.length > 0 && <Link to="/approvals">{pending.length} pending approvals</Link>}
            {id === 'business-lab' && <Link to="/lab">Business Lab</Link>}
          </div>
          <div className="project-table" tabIndex={0} role="region" aria-label="Project tasks">
            <table>
              <thead><tr><th>Task</th><th>Status</th><th>Priority</th><th>Assigned agents</th></tr></thead>
              <tbody>{(attention ? blocked : records).map(task => <tr key={task.id}>
                <td><button onClick={() => selectTask(task.id)}>{task.title}</button>
                  {isSeededGoal(task.id) && <small>Demo</small>}
                  {task.blockedBy.length > 0 && <small>Blocked by {task.blockedBy.length} dependencies</small>}
                </td>
                <td><Status value={task.status}/></td>
                <td className={'priority-' + task.priority}>{task.priority}</td>
                <td>{task.assignedAgentIds.length ? task.assignedAgentIds.map(agentId => {
                  const agent = agents.find(item => item.id === agentId)
                  return agent ? <button key={agentId} onClick={() => store.selectAgent(agentId)}>{agent.name}</button> : <span key={agentId}>{agentId}</span>
                }) : '—'}</td>
              </tr>)}</tbody>
            </table>
            {attention && !blocked.length && <p>No tasks need attention.</p>}
          </div>
        </section>
        <section><h3>Recent conversations</h3>
          {goals.historyError ? <p role="alert">{goals.historyError}</p> : !conversations.length && <p>{goals.loading ? 'Loading…' : 'No matches in the latest 30 conversations.'}</p>}
          {conversations.map(goal => <button key={goal.id} onClick={() => { void goals.open(goal.id); navigate('/') }}>{goal.title}</button>)}
          {files.length > 0 && <><h3>Artifacts</h3>{files.map(file => <button key={file.id} onClick={() => selectTask(file.taskId)}>{file.name}</button>)}</>}
        </section>
        <section><h3>Recent activity</h3>
          {!history.length && <p>No linked events in loaded history.</p>}
          {history.map(event => <button key={event.id} onClick={() => selectTask(event.taskId!)}>
            {event.summary}<small>{new Date(event.timestamp).toLocaleString()}</small>
          </button>)}
        </section>
      </div>}
    </div>
    <ActionDrawer open={creating !== null} title="New project task" onClose={() => setCreating(null)}>
      {creating !== null && <fieldset disabled={Boolean(stale)}>
        <p>Use an existing project ID or enter a new one. Leave blank for unassigned work.</p>
        <label>Project ID<input disabled={confirmed} list="known-projects" value={creating} maxLength={120} onChange={event => setCreating(event.target.value)}/></label>
        <datalist id="known-projects">{[...groups.keys()].filter(Boolean).map(key => <option key={key} value={key}/>)}</datalist>
        {creating && !/^[A-Za-z0-9][A-Za-z0-9._:-]{0,119}$/.test(creating)
          ? <p role="alert">Start with a letter or number. Use letters, numbers, periods, underscores, colons or hyphens.</p>
          : !confirmed ? <button type="button" className="primary" onClick={() => setConfirmed(true)}>Continue</button>
          : <TaskCreateForm projectId={creating || undefined} onCreated={(task, warning) => {
            setCreating(null); setFilter(''); choose(task.projectId ?? ''); setNotice(warning || 'Task created and queued.')
          }}/>}
      </fieldset>}
    </ActionDrawer>
  </div>
}
