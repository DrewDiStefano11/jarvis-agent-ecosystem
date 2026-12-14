import { useState, useEffect } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { ActionDrawer } from '../components/ActionDrawer'
import { AgentAvatar } from '../components/AgentAvatar'
import { NavIcon } from '../components/NavIcon'
import { SelectMenu } from '../components/SelectMenu'
import { Status } from '../components/Status'
import { TaskCreateForm } from '../components/TaskCreateForm'
import { useAppStore } from '../state/AppStore'
import { isSeededGoal } from '../state/goalProvenance'
import { projectGroups } from '../state/projects'
import '../styles/projects.css'

const PRIORITY_KEY = 'jarvis.project.priorities.v1'

const priorityOptions = [
  { value: 'High (50% target)', label: 'High · 50% target', description: 'Policy preference for active focus', icon: 'sparkles' },
  { value: 'Standard (policy preference)', label: 'Standard policy', description: 'Balanced default scheduling preference', icon: 'sliders' },
  { value: 'Maintenance (20% target)', label: 'Maintenance · 20%', description: 'Background fixes & upkeep only', icon: 'tasks' },
  { value: 'Paused', label: 'Paused', description: 'Hold proactive admission preference', icon: 'warning' },
]

const statusFilterOptions = [
  { value: 'all', label: 'All statuses', icon: 'tasks' },
  { value: 'active', label: 'Active & queued', icon: 'activity' },
  { value: 'attention', label: 'Needs attention', icon: 'warning' },
  { value: 'completed', label: 'Completed', icon: 'approvals' },
]

const sortOptions = [
  { value: 'updated', label: 'Recently updated', icon: 'planning' },
  { value: 'priority', label: 'Priority level', icon: 'sparkles' },
  { value: 'title', label: 'Title A–Z', icon: 'file' },
]

const priorityRank: Record<string, number> = { urgent: 0, high: 1, medium: 2, low: 3 }
const priorityGlyph: Record<string, string> = { urgent: '↑', high: '↑', medium: '=', low: '↓' }

function CompletionRing({ pct }: { pct: number }) {
  const safePct = Number.isFinite(pct) ? Math.max(0, Math.min(100, pct)) : 0
  return (
    <div className="projects-completion-ring" title={`${safePct}% tasks completed`}>
      <svg viewBox="0 0 36 36" aria-hidden="true">
        <circle cx="18" cy="18" r="14" fill="none" stroke="rgba(255,255,255,0.09)" strokeWidth="3.2" />
        <circle
          cx="18"
          cy="18"
          r="14"
          fill="none"
          stroke="url(#jarvisProjectRing)"
          strokeWidth="3.2"
          strokeLinecap="round"
          pathLength="100"
          strokeDasharray={`${safePct} 100`}
          transform="rotate(-90 18 18)"
        />
        <defs>
          <linearGradient id="jarvisProjectRing" x1="0%" y1="0%" x2="100%" y2="100%">
            <stop offset="0%" stopColor="#a78bfa" />
            <stop offset="100%" stopColor="#34d399" />
          </linearGradient>
        </defs>
      </svg>
      <span>{safePct}%</span>
    </div>
  )
}

function readPriorityPrefs(): Record<string, string> {
  try {
    const raw: unknown = JSON.parse(localStorage.getItem(PRIORITY_KEY) ?? '{}')
    return raw && typeof raw === 'object' ? (raw as Record<string, string>) : {}
  } catch {
    return {}
  }
}

export function Projects() {
  const store = useAppStore()
  const { tasks, goals, agents, approvals, artifacts, auditEvents, selectTask, selectAgent } = store
  const [params, setParams] = useSearchParams()
  const navigate = useNavigate()
  const [filter, setFilter] = useState('')
  const [creating, setCreating] = useState<string | null>(null)
  const [confirmed, setConfirmed] = useState(false)
  const [notice, setNotice] = useState('')
  const [viewTab, setViewTab] = useState<'overview' | 'tasks' | 'roadmap' | 'conversations'>('overview')
  const [taskLayout, setTaskLayout] = useState<'list' | 'board'>('list')
  const [taskSearch, setTaskSearch] = useState('')
  const [taskStatusFilter, setTaskStatusFilter] = useState('all')
  const [taskSort, setTaskSort] = useState('updated')
  const [priorities, setPriorities] = useState<Record<string, string>>(readPriorityPrefs)

  const { refresh } = goals
  useEffect(() => { void refresh() }, [refresh])

  const groups = projectGroups(tasks)
  const paramId = params.get('id')
  const showDirectory = paramId === '__all__'
  const id = showDirectory ? '' : (paramId ?? groups.keys().next().value ?? '')
  const records = groups.get(id) ?? []
  const ids = new Set(records.map(task => task.id))
  const matches = [...groups].filter(([key]) => (key || 'Unassigned').toLowerCase().includes(filter.trim().toLowerCase()))

  const done = records.filter(task => task.status === 'completed').length
  const pending = approvals.filter(item => ids.has(item.taskId) && item.status === 'pending')
  const waiting = new Set(pending.map(item => item.taskId))
  const blocked = records.filter(task => waiting.has(task.id) || task.blockedBy.length ||
    ['failed', 'revision_requested', 'under_review', 'waiting_for_approval'].includes(task.status))
  const active = records.filter(task => !['completed', 'failed', 'cancelled'].includes(task.status) && !blocked.some(b => b.id === task.id))
  const completedList = records.filter(task => task.status === 'completed')
  const conversations = goals.items.filter(goal => ids.has(goal.taskId))
  const history = auditEvents.filter(event => event.taskId && ids.has(event.taskId))
    .sort((a, b) => Date.parse(b.timestamp) - Date.parse(a.timestamp)).slice(0, 8)
  const files = artifacts.filter(file => ids.has(file.taskId))
  const assignedAgentList = agents.filter(agent => records.some(task => task.assignedAgentIds.includes(agent.id)))
  const stale = store.connection !== 'connected' || store.error || store.resyncRequired

  const projectHealth = blocked.some(t => t.status === 'failed' || t.blockedBy.length > 0)
    ? { label: 'Blocked', dot: 'blocked' }
    : blocked.length > 0 || pending.length > 0
      ? { label: 'Needs attention', dot: 'attention' }
      : { label: 'On track', dot: 'on-track' }

  const choose = (key: string) => { setParams({ id: key }); setViewTab('overview'); setNotice('') }
  const setProjectPriority = (projectKey: string, value: string) => {
    const next = { ...priorities, [projectKey || 'unassigned']: value }
    setPriorities(next)
    try { localStorage.setItem(PRIORITY_KEY, JSON.stringify(next)) } catch { /* Optional UI preference. */ }
  }
  const currentPref = priorities[id || 'unassigned'] ?? 'Standard (policy preference)'

  const needle = taskSearch.trim().toLowerCase()
  const filteredTasks = records
    .filter(task => {
      if (taskStatusFilter === 'completed' && task.status !== 'completed') return false
      if (taskStatusFilter === 'attention' && !blocked.some(b => b.id === task.id)) return false
      if (taskStatusFilter === 'active' && ['completed', 'failed', 'cancelled'].includes(task.status)) return false
      if (!needle) return true
      return [task.title, task.id, task.statusMessage, task.description].join(' ').toLowerCase().includes(needle)
    })
    .slice()
    .sort((a, b) => {
      if (taskSort === 'title') return a.title.localeCompare(b.title)
      if (taskSort === 'priority') return (priorityRank[a.priority] ?? 9) - (priorityRank[b.priority] ?? 9)
      return b.updatedAt.localeCompare(a.updatedAt)
    })

  const openProjectAsk = () => {
    window.dispatchEvent(new CustomEvent('jarvis:ask'))
  }

  return (
    <div className="projects-studio">
      <aside className="projects-rail" aria-label="Project list">
        <input
          type="search"
          placeholder="Filter projects…"
          aria-label="Filter projects"
          value={filter}
          onChange={e => setFilter(e.target.value)}
        />
        <div className="projects-rail-list">
          <button
            type="button"
            className="projects-rail-item"
            aria-current={showDirectory ? 'true' : undefined}
            onClick={() => setParams({ id: '__all__' })}
          >
            <span className="projects-rail-row">
              <span className="projects-rail-name"><NavIcon name="distribution" /><span>All Projects</span></span>
              <span className="projects-rail-count">{tasks.length}</span>
            </span>
          </button>

          {matches.map(([key, items]) => {
            const itemDone = items.filter(t => t.status === 'completed').length
            const pct = items.length ? Math.round((itemDone / items.length) * 100) : 0
            const hasBlocked = items.some(t => t.status === 'failed' || t.blockedBy.length > 0)
            const hasAttention = items.some(t => ['under_review', 'waiting_for_approval', 'revision_requested'].includes(t.status))
            const dotClass = hasBlocked ? 'blocked' : hasAttention ? 'attention' : 'on-track'
            return (
              <button
                key={key}
                type="button"
                className="projects-rail-item"
                aria-current={!showDirectory && id === key ? 'true' : undefined}
                onClick={() => choose(key)}
              >
                <span className="projects-rail-row">
                  <span className="projects-rail-name">
                    <NavIcon name="folder" />
                    <span>{key || <em>Unassigned</em>}</span>
                  </span>
                  <span className="projects-rail-count">
                    <span className={`health-dot ${dotClass}`} aria-hidden="true" />
                    {items.length}
                  </span>
                </span>
                <span className="projects-mini-bar" aria-hidden="true">
                  <span style={{ width: `${pct}%` }} />
                </span>
              </button>
            )
          })}
          {!matches.length && <p className="muted" style={{ fontSize: '0.8rem', padding: '8px' }}>{groups.size ? 'No matching projects.' : 'Create a task with a project ID to start.'}</p>}
        </div>
      </aside>

      <div className="projects-main">
        {notice && <p className="callout success" role="status">{notice}</p>}

        {showDirectory ? (
          <>
            <header className="projects-studio-header">
              <div className="projects-studio-title">
                <span className="projects-studio-icon"><NavIcon name="distribution" /></span>
                <div>
                  <span className="eyebrow">Workspace directory</span>
                  <h1>All Projects</h1>
                </div>
              </div>
              <div className="projects-studio-actions">
                <button
                  type="button"
                  className="primary"
                  disabled={Boolean(stale || import.meta.env?.VITE_SHOWCASE)}
                  onClick={() => { setConfirmed(false); setCreating('') }}
                >
                  <NavIcon name="plus" />New task
                </button>
              </div>
            </header>
            <div className="projects-directory-grid">
              {[...groups].map(([key, items]) => {
                const itemDone = items.filter(t => t.status === 'completed').length
                const itemBlocked = items.filter(t => t.blockedBy.length > 0 || ['failed', 'under_review', 'waiting_for_approval'].includes(t.status)).length
                const pct = items.length ? Math.round((itemDone / items.length) * 100) : 0
                return (
                  <button key={key} type="button" className="projects-directory-card" onClick={() => choose(key)}>
                    <div className="projects-rail-row">
                      <span className="projects-rail-name"><NavIcon name="folder" /><span>{key || 'Unassigned'}</span></span>
                      <span className="projects-tab-count">{items.length} tasks</span>
                    </div>
                    <div className="projects-mini-bar"><span style={{ width: `${pct}%` }} /></div>
                    <div className="projects-rail-row" style={{ fontSize: '0.76rem', color: 'var(--muted)' }}>
                      <span>{itemDone} / {items.length} completed</span>
                      <span>{itemBlocked} need attention</span>
                    </div>
                  </button>
                )
              })}
            </div>
          </>
        ) : !records.length ? (
          <div className="empty"><p role="status">No tasks in this selection.</p></div>
        ) : (
          <>
            <header className="projects-studio-header">
              <div className="projects-studio-title">
                <span className="projects-studio-icon"><NavIcon name="folder" /></span>
                <h1>{id || 'Unassigned tasks'}</h1>
                <CompletionRing pct={records.length ? Math.round((done / records.length) * 100) : 0} />
                <span className={`status status-${projectHealth.dot === 'on-track' ? 'completed' : projectHealth.dot === 'attention' ? 'paused' : 'failed'}`}>
                  {projectHealth.label}
                </span>
              </div>
              <div className="projects-studio-actions">
                <SelectMenu
                  ariaLabel="Project priority preference"
                  value={currentPref}
                  options={priorityOptions}
                  align="right"
                  onChange={value => setProjectPriority(id, value)}
                />
                <button type="button" className="secondary" onClick={openProjectAsk}>
                  <NavIcon name="sparkles" />Ask Jarvis
                </button>
                <button
                  type="button"
                  className="primary"
                  disabled={Boolean(stale || import.meta.env?.VITE_SHOWCASE)}
                  onClick={() => { setConfirmed(false); setCreating(groups.has(id) ? id : '') }}
                >
                  <NavIcon name="plus" />New task
                </button>
              </div>
            </header>

            <nav className="projects-subnav" aria-label="Project sections">
              <button type="button" aria-pressed={viewTab === 'overview'} onClick={() => setViewTab('overview')}>
                Overview
              </button>
              <button type="button" aria-pressed={viewTab === 'tasks'} onClick={() => setViewTab('tasks')}>
                Tasks <span className="projects-tab-count">{records.length}</span>
              </button>
              <button type="button" aria-pressed={viewTab === 'roadmap'} onClick={() => setViewTab('roadmap')}>
                Roadmap
              </button>
              <button type="button" aria-pressed={viewTab === 'conversations'} onClick={() => setViewTab('conversations')}>
                Conversations &amp; Artifacts <span className="projects-tab-count">{conversations.length + files.length}</span>
              </button>
              {id === 'business-lab' && <Link to="/lab" style={{ marginLeft: 'auto', fontSize: '0.82rem' }}>Open Business Lab →</Link>}
            </nav>

            <div className="projects-kpi-strip" aria-label="Project metrics">
              <div className="projects-kpi-card kpi-done">
                <span>Completed</span>
                <strong>{done}</strong>
                <small>of {records.length} recorded tasks</small>
              </div>
              <div className="projects-kpi-card kpi-active">
                <span>Active &amp; Queued</span>
                <strong>{active.length}</strong>
                <small>In execution or draft queue</small>
              </div>
              <div className="projects-kpi-card kpi-blocked">
                <span>Blockers &amp; Review</span>
                <strong>{blocked.length}</strong>
                <small>{blocked.length ? 'Requires attention' : 'Clear'}</small>
              </div>
              <div className="projects-kpi-card kpi-approvals">
                <span>Pending Approvals</span>
                <strong>{pending.length}</strong>
                <small>{pending.length ? <Link to="/approvals">Review in Approvals →</Link> : 'No pending gates'}</small>
              </div>
            </div>

            {viewTab === 'overview' && (
              <div className="projects-overview-grid">
                <section className="projects-panel" aria-label="Tasks and milestones">
                  <div className="projects-panel-head">
                    <h3>Tasks &amp; Milestones</h3>
                    <button type="button" className="link-button" onClick={() => setViewTab('tasks')}>Open full view →</button>
                  </div>
                  <div className="projects-tasks-toolbar">
                    <input type="search" placeholder="Search tasks…" aria-label="Search project tasks" value={taskSearch} onChange={e => setTaskSearch(e.target.value)} />
                    <SelectMenu ariaLabel="Filter project tasks" value={taskStatusFilter} options={statusFilterOptions} onChange={setTaskStatusFilter} />
                  </div>
                  <div className="projects-table-wrap">
                    <table className="projects-table">
                      <thead><tr><th>Task</th><th>Status</th><th>Priority</th><th>Agents</th></tr></thead>
                      <tbody>
                        {filteredTasks.map(task => (
                          <tr key={task.id}>
                            <td>
                              <button type="button" className="projects-task-btn" onClick={() => selectTask(task.id)}>{task.title}</button>
                              {isSeededGoal(task.id) && <small className="muted" style={{ display: 'block', fontSize: '0.7rem' }}>Demo</small>}
                              {task.blockedBy.length > 0 && <small className="muted" style={{ display: 'block', fontSize: '0.7rem' }}>Blocked by {task.blockedBy.length}</small>}
                            </td>
                            <td><Status value={task.status} /></td>
                            <td>
                              <span className={`priority-badge priority-${task.priority}`}>
                                <span aria-hidden="true">{priorityGlyph[task.priority] ?? '='}</span>
                                {task.priority}
                              </span>
                            </td>
                            <td>
                              {task.assignedAgentIds.length ? task.assignedAgentIds.map(agentId => {
                                const agent = agents.find(item => item.id === agentId)
                                return agent
                                  ? (
                                    <button key={agentId} type="button" className="projects-agent-pill" onClick={() => selectAgent(agentId)}>
                                      <AgentAvatar id={agentId} name={agent.name} size="xs" />
                                      {agent.name}
                                    </button>
                                  )
                                  : <span key={agentId}>{agentId}</span>
                              }) : '—'}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                    {!filteredTasks.length && <p className="muted" style={{ fontSize: '0.82rem' }}>No tasks match these filters.</p>}
                  </div>
                </section>

                <div className="projects-context-col">
                  <section className="projects-panel" aria-label="Assigned agents">
                    <div className="projects-panel-head"><h3>Assigned Agents</h3><Link to="/agents" style={{ fontSize: '0.76rem' }}>All agents →</Link></div>
                    {!assignedAgentList.length && <p className="muted" style={{ margin: 0, fontSize: '0.8rem' }}>No agents assigned in loaded records.</p>}
                    {assignedAgentList.map(agent => (
                      <button key={agent.id} type="button" className="projects-agent-row" onClick={() => selectAgent(agent.id)}>
                        <span className="projects-agent-identity">
                          <AgentAvatar id={agent.id} name={agent.name} size="sm" active={!['idle', 'offline', 'completed'].includes(agent.status)} />
                          <span><strong>{agent.name}</strong><small>{agent.role}</small></span>
                        </span>
                        <Status value={agent.status} />
                      </button>
                    ))}
                  </section>

                  <section className="projects-panel" aria-label="Recent activity">
                    <div className="projects-panel-head"><h3>Recent Activity</h3><Link to="/audit" style={{ fontSize: '0.76rem' }}>Audit →</Link></div>
                    {!history.length && <p className="muted" style={{ margin: 0, fontSize: '0.8rem' }}>No linked events in loaded history.</p>}
                    <div className="projects-activity-timeline">
                      {history.map(event => (
                        <button key={event.id} type="button" className="projects-activity-row" onClick={() => selectTask(event.taskId!)}>
                          <span className="timeline-dot" aria-hidden="true" />
                          <span><strong>{event.summary}</strong><small>{new Date(event.timestamp).toLocaleString()}</small></span>
                        </button>
                      ))}
                    </div>
                  </section>
                </div>
              </div>
            )}

            {viewTab === 'tasks' && (
              <section className="projects-panel" aria-label="Project task management">
                <div className="projects-tasks-toolbar">
                  <input type="search" placeholder="Search tasks…" aria-label="Search project tasks" value={taskSearch} onChange={e => setTaskSearch(e.target.value)} />
                  <SelectMenu ariaLabel="Filter project tasks" value={taskStatusFilter} options={statusFilterOptions} onChange={setTaskStatusFilter} />
                  <SelectMenu ariaLabel="Sort project tasks" value={taskSort} options={sortOptions} onChange={setTaskSort} />
                  <div className="task-layout-switch" role="group" aria-label="Project task layout">
                    <button type="button" aria-pressed={taskLayout === 'list'} onClick={() => setTaskLayout('list')}>List</button>
                    <button type="button" aria-pressed={taskLayout === 'board'} onClick={() => setTaskLayout('board')}>Board</button>
                  </div>
                </div>

                {taskLayout === 'board' ? (
                  <div className="projects-board">
                    {[
                      { key: 'queued', title: 'Queued & Planning', items: filteredTasks.filter(t => ['queued', 'planning', 'assigned'].includes(t.status)) },
                      { key: 'active', title: 'In Progress', items: filteredTasks.filter(t => ['in_progress', 'retrying', 'waiting'].includes(t.status)) },
                      { key: 'review', title: 'Review & Blocked', items: filteredTasks.filter(t => ['waiting_for_approval', 'under_review', 'revision_requested', 'paused', 'failed'].includes(t.status)) },
                      { key: 'done', title: 'Completed', items: filteredTasks.filter(t => ['completed', 'cancelled'].includes(t.status)) },
                    ].map(col => (
                      <div className="projects-board-col" key={col.key}>
                        <header><span>{col.title}</span><span>{col.items.length}</span></header>
                        {!col.items.length && <p className="muted" style={{ fontSize: '0.78rem', margin: 0 }}>Empty</p>}
                        {col.items.map(task => (
                          <button key={task.id} type="button" className="projects-board-card" onClick={() => selectTask(task.id)}>
                            <strong>{task.title}</strong>
                            <div className="projects-rail-row">
                              <Status value={task.status} />
                              <span className={`priority-badge priority-${task.priority}`}>
                                <span aria-hidden="true">{priorityGlyph[task.priority] ?? '='}</span>
                                {task.priority}
                              </span>
                            </div>
                          </button>
                        ))}
                      </div>
                    ))}
                  </div>
                ) : (
                  <div className="projects-table-wrap">
                    <table className="projects-table">
                      <thead><tr><th>Task</th><th>Status</th><th>Priority</th><th>Updated</th><th>Agents</th></tr></thead>
                      <tbody>
                        {filteredTasks.map(task => (
                          <tr key={task.id}>
                            <td><button type="button" className="projects-task-btn" onClick={() => selectTask(task.id)}>{task.title}</button></td>
                            <td><Status value={task.status} /></td>
                            <td>
                              <span className={`priority-badge priority-${task.priority}`}>
                                <span aria-hidden="true">{priorityGlyph[task.priority] ?? '='}</span>
                                {task.priority}
                              </span>
                            </td>
                            <td><time className="muted" dateTime={task.updatedAt}>{new Date(task.updatedAt).toLocaleDateString()}</time></td>
                            <td>{task.assignedAgentIds.join(', ') || '—'}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </section>
            )}

            {viewTab === 'roadmap' && (
              <div className="projects-roadmap-shell" aria-label="Project roadmap">
                <div className="roadmap-progress-strip">
                  <div className="roadmap-progress-head">
                    <strong>Milestone Distribution</strong>
                    <span>{completedList.length} confirmed · {active.length} active · {blocked.length} review/blocked</span>
                  </div>
                  <div className="roadmap-progress-bar" aria-hidden="true">
                    <span className="seg-done" style={{ width: `${records.length ? (completedList.length / records.length) * 100 : 0}%` }} />
                    <span className="seg-active" style={{ width: `${records.length ? (active.length / records.length) * 100 : 0}%` }} />
                    <span className="seg-blocked" style={{ width: `${records.length ? (blocked.length / records.length) * 100 : 0}%` }} />
                  </div>
                </div>
                <div className="project-roadmap">
                <div className="roadmap-column">
                  <h3>Confirmed completed ({completedList.length})</h3>
                  {!completedList.length ? <p className="muted">No completed tasks recorded yet.</p> : completedList.map(task => (
                    <button key={task.id} className="roadmap-item" onClick={() => selectTask(task.id)}>
                      <strong>{task.title}</strong>
                      <small>{task.completedAt ? new Date(task.completedAt).toLocaleDateString() : 'Completed'}</small>
                    </button>
                  ))}
                </div>
                <div className="roadmap-column">
                  <h3>Active &amp; queued ({active.length})</h3>
                  {!active.length ? <p className="muted">No active or queued items.</p> : active.map(task => (
                    <button key={task.id} className="roadmap-item" onClick={() => selectTask(task.id)}>
                      <strong>{task.title}</strong>
                      <small>{task.status.replaceAll('_', ' ')}</small>
                    </button>
                  ))}
                </div>
                <div className="roadmap-column">
                  <h3>Blockers &amp; review ({blocked.length})</h3>
                  {!blocked.length ? <p className="muted">No blockers recorded.</p> : blocked.map(task => (
                    <button key={task.id} className="roadmap-item roadmap-blocked" onClick={() => selectTask(task.id)}>
                      <strong>{task.title}</strong>
                      <small>{task.status.replaceAll('_', ' ')}</small>
                    </button>
                  ))}
                </div>
                </div>
              </div>
            )}

            {viewTab === 'conversations' && (
              <div className="projects-overview-grid">
                <section className="projects-panel">
                  <h3>Recent conversations ({conversations.length})</h3>
                  {goals.historyError
                    ? <p role="alert">{goals.historyError}</p>
                    : !conversations.length && <p className="muted" style={{ margin: 0 }}>No matches in the latest 30 conversations.</p>}
                  {conversations.map(goal => (
                    <button key={goal.id} type="button" className="projects-activity-row" onClick={() => { void goals.open(goal.id); navigate('/') }}>
                      <span><strong>{goal.title}</strong><small>{new Date(goal.createdAt).toLocaleString()}</small></span>
                      <NavIcon name="next" />
                    </button>
                  ))}
                </section>
                <section className="projects-panel">
                  <h3>Artifacts ({files.length})</h3>
                  {!files.length && <p className="muted" style={{ margin: 0 }}>No artifacts recorded for this project yet.</p>}
                  {files.map(file => (
                    <button key={file.id} type="button" className="projects-activity-row" onClick={() => selectTask(file.taskId)}>
                      <span><strong>{file.name}</strong><small>{file.summary}</small></span>
                      <NavIcon name="next" />
                    </button>
                  ))}
                  <details style={{ marginTop: 8, fontSize: '0.78rem', color: 'var(--muted)' }}>
                    <summary>Project details &amp; policy boundary</summary>
                    <p style={{ margin: '8px 0 0' }}>
                      Priority preference ({currentPref}) is stored locally as a policy preference and does not guarantee compute share.
                      Tasks are grouped strictly by each task&apos;s native <code>projectId</code>.
                    </p>
                  </details>
                </section>
              </div>
            )}
          </>
        )}
      </div>

      <ActionDrawer open={creating !== null} title="New project task" onClose={() => setCreating(null)}>
        {creating !== null && (
          <fieldset disabled={Boolean(stale)}>
            <p>Use an existing project ID or enter a new one. Leave blank for unassigned work.</p>
            <label>
              Project ID
              <input disabled={confirmed} list="known-projects" value={creating} maxLength={120} onChange={event => setCreating(event.target.value)} />
            </label>
            <datalist id="known-projects">{[...groups.keys()].filter(Boolean).map(key => <option key={key} value={key} />)}</datalist>
            {creating && !/^[A-Za-z0-9][A-Za-z0-9._:-]{0,119}$/.test(creating) ? (
              <p role="alert">Start with a letter or number. Use letters, numbers, periods, underscores, colons or hyphens.</p>
            ) : !confirmed ? (
              <button type="button" className="primary" onClick={() => setConfirmed(true)}>Continue</button>
            ) : (
              <TaskCreateForm
                projectId={creating || undefined}
                onCreated={(task, warning) => {
                  setCreating(null); setFilter(''); choose(task.projectId ?? ''); setNotice(warning || 'Task created and queued.')
                }}
              />
            )}
          </fieldset>
        )}
      </ActionDrawer>
    </div>
  )
}
