import { useEffect, useId, useMemo, useState, type CSSProperties } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { motion } from 'motion/react'
import { Activity, Compass, FolderKanban, Hexagon, TrendingUp, Zap, type LucideIcon } from 'lucide-react'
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

interface ProjectVisual {
  color: string
  glow: string
  softBg: string
  icon: LucideIcon
}

const KNOWN_PROJECT_VISUALS: Record<string, ProjectVisual> = {
  'jarvis-platform': {
    color: '#a78bfa',
    glow: 'rgba(139, 92, 246, 0.48)',
    softBg: 'rgba(139, 92, 246, 0.16)',
    icon: Hexagon,
  },
  'fitcore-app': {
    color: '#34d399',
    glow: 'rgba(16, 185, 129, 0.44)',
    softBg: 'rgba(16, 185, 129, 0.15)',
    icon: Activity,
  },
  'business-lab': {
    color: '#fbbf24',
    glow: 'rgba(245, 158, 11, 0.45)',
    softBg: 'rgba(245, 158, 11, 0.16)',
    icon: TrendingUp,
  },
  'electrical-ops': {
    color: '#22d3ee',
    glow: 'rgba(6, 182, 212, 0.44)',
    softBg: 'rgba(6, 182, 212, 0.15)',
    icon: Zap,
  },
  research: {
    color: '#38bdf8',
    glow: 'rgba(56, 189, 248, 0.44)',
    softBg: 'rgba(56, 189, 248, 0.15)',
    icon: Compass,
  },
}

const FALLBACK_PROJECT_VISUALS = Object.values(KNOWN_PROJECT_VISUALS)

function projectVisual(key: string): ProjectVisual {
  const norm = key.trim().toLowerCase()
  if (norm && KNOWN_PROJECT_VISUALS[norm]) return KNOWN_PROJECT_VISUALS[norm]
  let hash = 0
  for (let i = 0; i < norm.length; i += 1) hash = (hash * 31 + norm.charCodeAt(i)) >>> 0
  const base = FALLBACK_PROJECT_VISUALS[hash % FALLBACK_PROJECT_VISUALS.length]!
  return { ...base, icon: FolderKanban }
}

function ProjectRing({
  pct,
  color,
  size = 72,
  label,
}: {
  pct: number
  color: string
  size?: number
  label?: string
}) {
  const uid = useId().replace(/[^a-zA-Z0-9_-]/g, '')
  const safePct = Number.isFinite(pct) ? Math.max(0, Math.min(100, pct)) : 0
  return (
    <div className="capsule-ring-wrap" style={{ width: size, height: size }} title={label ?? `${safePct}% completed`}>
      <svg viewBox="0 0 72 72" aria-hidden="true">
        <defs>
          <linearGradient id={`${uid}-ring`} x1="0%" y1="0%" x2="100%" y2="100%">
            <stop offset="0%" stopColor={color} />
            <stop offset="100%" stopColor="#c4b5fd" />
          </linearGradient>
        </defs>
        <circle cx="36" cy="36" r="29" fill="none" stroke="rgba(255,255,255,0.08)" strokeWidth="5" />
        <circle
          cx="36"
          cy="36"
          r="29"
          fill="none"
          stroke={`url(#${uid}-ring)`}
          strokeWidth="5"
          strokeLinecap="round"
          pathLength="100"
          strokeDasharray={`${safePct} 100`}
          transform="rotate(-90 36 36)"
        />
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
  const [viewTab, setViewTab] = useState<'roadmap' | 'tasks' | 'board' | 'conversations'>('roadmap')
  const [taskSearch, setTaskSearch] = useState('')
  const [taskStatusFilter, setTaskStatusFilter] = useState('all')
  const [taskSort, setTaskSort] = useState('updated')
  const [priorities, setPriorities] = useState<Record<string, string>>(readPriorityPrefs)

  const { refresh } = goals
  useEffect(() => { void refresh() }, [refresh])

  const groups = useMemo(() => projectGroups(tasks), [tasks])
  const paramId = params.get('id')
  const showDirectory = paramId === '__all__'
  const id = showDirectory ? '' : (paramId ?? (groups.has('business-lab') ? 'business-lab' : groups.keys().next().value) ?? '')
  const records = useMemo(() => groups.get(id) ?? [], [groups, id])
  const ids = useMemo(() => new Set(records.map(task => task.id)), [records])
  const matches = useMemo(
    () => [...groups].filter(([key]) => (key || 'Unassigned').toLowerCase().includes(filter.trim().toLowerCase())),
    [groups, filter],
  )

  const totalPendingApprovals = approvals.filter(a => a.status === 'pending').length
  const totalBlockedTasks = tasks.filter(t => t.status === 'failed' || t.blockedBy.length > 0).length

  const done = records.filter(task => task.status === 'completed').length
  const pctDone = records.length ? Math.round((done / records.length) * 100) : 0
  const pending = approvals.filter(item => ids.has(item.taskId) && item.status === 'pending')
  const waiting = new Set(pending.map(item => item.taskId))
  const blocked = records.filter(task =>
    waiting.has(task.id) ||
    task.blockedBy.length > 0 ||
    ['failed', 'revision_requested', 'under_review', 'waiting_for_approval'].includes(task.status),
  )
  const queuedList = records.filter(task => ['queued', 'planning', 'assigned'].includes(task.status) && !blocked.some(b => b.id === task.id))
  const buildList = records.filter(task => ['in_progress', 'retrying', 'waiting'].includes(task.status) && !blocked.some(b => b.id === task.id))
  const completedList = records.filter(task => task.status === 'completed')
  const conversations = goals.items.filter(goal => ids.has(goal.taskId))
  const history = auditEvents
    .filter(event => event.taskId && ids.has(event.taskId))
    .sort((a, b) => Date.parse(b.timestamp) - Date.parse(a.timestamp))
    .slice(0, 6)
  const files = artifacts.filter(file => ids.has(file.taskId))
  const assignedAgentList = agents.filter(agent => records.some(task => task.assignedAgentIds.includes(agent.id)))
  const stale = store.connection !== 'connected' || store.error || store.resyncRequired

  const projectHealth = blocked.some(t => t.status === 'failed' || t.blockedBy.length > 0)
    ? { label: 'Blocked', tone: 'blocked' }
    : blocked.length > 0 || pending.length > 0
      ? { label: 'Needs attention', tone: 'attention' }
      : { label: 'On track', tone: 'on-track' }

  const activeVisual = projectVisual(id)
  const ActiveGlyph = activeVisual.icon

  const choose = (key: string) => {
    setParams({ id: key })
    setViewTab('roadmap')
    setNotice('')
  }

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

  const orbitPlanets = useMemo(() => {
    const list = matches.slice(0, 6)
    const count = Math.max(list.length, 1)
    return list.map(([key, items], idx) => {
      const t = count === 1 ? 0.5 : idx / (count - 1)
      const archOffset = Math.round(Math.pow((t - 0.5) * 2, 2) * 32)
      const itemDone = items.filter(task => task.status === 'completed').length
      const pct = items.length ? Math.round((itemDone / items.length) * 100) : 0
      const hasBlocked = items.some(task => task.status === 'failed' || task.blockedBy.length > 0)
      const hasAttention = items.some(task => ['under_review', 'waiting_for_approval', 'revision_requested'].includes(task.status))
      const dotClass = hasBlocked ? 'blocked' : hasAttention ? 'attention' : 'on-track'
      return { key, items, pct, dotClass, archOffset, visual: projectVisual(key) }
    })
  }, [matches])

  return (
    <div
      className="projects-studio projects-constellation-page"
      style={{
        '--project-color': activeVisual.color,
        '--project-glow': activeVisual.glow,
        '--project-soft': activeVisual.softBg,
      } as CSSProperties}
    >
      <header className="projects-top-bar">
        <div className="projects-top-title">
          <h1>Projects</h1>
          <span className="projects-subtitle-pill">Portfolio Constellation</span>
          <div className="projects-portfolio-summary">
            <span><strong>{groups.size}</strong> projects</span>
            <span aria-hidden="true">·</span>
            <span><strong>{tasks.length}</strong> tasks</span>
            {totalBlockedTasks > 0 && (
              <span className="portfolio-flag flag-blocked">{totalBlockedTasks} blocked</span>
            )}
            {totalPendingApprovals > 0 && (
              <Link to="/approvals" className="portfolio-flag flag-approval">{totalPendingApprovals} awaiting you</Link>
            )}
          </div>
        </div>

        <div className="projects-top-actions">
          <input
            type="search"
            className="projects-filter-input"
            placeholder="Filter projects…"
            aria-label="Filter projects"
            value={filter}
            onChange={e => setFilter(e.target.value)}
          />
          <div className="projects-mode-switch" role="group" aria-label="Projects view mode">
            <button
              type="button"
              aria-pressed={!showDirectory}
              onClick={() => setParams(id ? { id } : {})}
            >
              Constellation
            </button>
            <button
              type="button"
              aria-pressed={showDirectory}
              onClick={() => setParams({ id: '__all__' })}
            >
              Directory
            </button>
          </div>
          <button
            type="button"
            className="primary projects-new-btn"
            disabled={Boolean(stale || import.meta.env?.VITE_SHOWCASE)}
            onClick={() => { setConfirmed(false); setCreating(groups.has(id) ? id : '') }}
          >
            <NavIcon name="plus" />New task
          </button>
        </div>
      </header>

      {notice && <p className="callout success" role="status" style={{ margin: 0 }}>{notice}</p>}

      {showDirectory ? (
        <section className="projects-directory-grid" aria-label="All projects directory">
          {matches.map(([key, items]) => {
            const itemDone = items.filter(t => t.status === 'completed').length
            const itemBlocked = items.filter(t => t.blockedBy.length > 0 || ['failed', 'under_review', 'waiting_for_approval'].includes(t.status)).length
            const pct = items.length ? Math.round((itemDone / items.length) * 100) : 0
            const vis = projectVisual(key)
            const Glyph = vis.icon
            const crew = agents.filter(a => items.some(t => t.assignedAgentIds.includes(a.id))).slice(0, 4)
            return (
              <button
                key={key}
                type="button"
                className="projects-directory-card"
                style={{ '--card-color': vis.color, '--card-glow': vis.glow } as CSSProperties}
                onClick={() => choose(key)}
              >
                <div className="directory-card-head">
                  <span className="directory-glyph" aria-hidden="true"><Glyph size={18} /></span>
                  <div className="directory-title">
                    <strong>{key || 'Unassigned'}</strong>
                    <span>{items.length} tasks · {itemDone} completed</span>
                  </div>
                  <ProjectRing pct={pct} color={vis.color} size={46} />
                </div>
                <div className="directory-card-foot">
                  <div className="directory-crew">
                    {crew.map(agent => <AgentAvatar key={agent.id} id={agent.id} name={agent.name} size="xs" />)}
                  </div>
                  <span className={itemBlocked ? 'directory-flag-warn' : 'directory-flag-ok'}>
                    {itemBlocked ? `${itemBlocked} need attention` : 'On track'}
                  </span>
                </div>
              </button>
            )
          })}
          {!matches.length && <p className="muted">No matching projects.</p>}
        </section>
      ) : !records.length ? (
        <div className="empty"><p role="status">No tasks in this selection.</p></div>
      ) : (
        <>
          {/* Portfolio Orbit Constellation */}
          <section className="projects-orbit-stage" aria-label="Project list">
            <svg className="projects-orbit-backdrop" viewBox="0 0 1120 196" preserveAspectRatio="none" aria-hidden="true">
              <defs>
                <linearGradient id="projOrbitHorizon" x1="0%" y1="0%" x2="100%" y2="0%">
                  <stop offset="0%" stopColor="#6366f1" stopOpacity="0" />
                  <stop offset="25%" stopColor={activeVisual.color} stopOpacity="0.4" />
                  <stop offset="50%" stopColor={activeVisual.color} stopOpacity="0.72" />
                  <stop offset="75%" stopColor="#38bdf8" stopOpacity="0.4" />
                  <stop offset="100%" stopColor="#6366f1" stopOpacity="0" />
                </linearGradient>
              </defs>
              <path d="M 30 132 Q 560 44 1090 132" fill="none" stroke="url(#projOrbitHorizon)" strokeWidth="1.6" />
              <path d="M 110 118 Q 360 36 560 84 T 1010 118" fill="none" stroke="rgba(255,255,255,0.12)" strokeWidth="1" strokeDasharray="4 6" />
              <path d="M 150 138 Q 420 170 680 96 T 980 134" fill="none" stroke="rgba(167,139,250,0.16)" strokeWidth="1" strokeDasharray="3 7" />
            </svg>

            <div className="projects-orbit-planets">
              {orbitPlanets.map(planet => {
                const isSelected = planet.key === id
                const Glyph = planet.visual.icon
                const ringSize = isSelected ? 86 : 70
                return (
                  <button
                    key={planet.key}
                    type="button"
                    className={`orbit-planet${isSelected ? ' is-selected' : ''}`}
                    aria-current={isSelected ? 'true' : undefined}
                    style={{
                      '--planet-color': planet.visual.color,
                      '--planet-glow': planet.visual.glow,
                      '--planet-soft': planet.visual.softBg,
                      marginTop: `${isSelected ? Math.max(0, planet.archOffset - 12) : planet.archOffset}px`,
                    } as CSSProperties}
                    onClick={() => choose(planet.key)}
                  >
                    {isSelected && <span className="orbit-planet-beam" aria-hidden="true" />}
                    <span className="orbit-planet-disc" style={{ width: ringSize, height: ringSize }}>
                      <svg viewBox="0 0 84 84" className="orbit-planet-ring" aria-hidden="true">
                        <circle cx="42" cy="42" r="36" fill="none" stroke="rgba(255,255,255,0.09)" strokeWidth="4" />
                        <circle
                          cx="42"
                          cy="42"
                          r="36"
                          fill="none"
                          stroke={planet.visual.color}
                          strokeWidth="4.2"
                          strokeLinecap="round"
                          pathLength="100"
                          strokeDasharray={`${Math.max(planet.pct, 6)} 100`}
                          transform="rotate(-90 42 42)"
                        />
                      </svg>
                      <span className="orbit-planet-glyph" aria-hidden="true">
                        <Glyph size={isSelected ? 26 : 21} strokeWidth={1.75} />
                      </span>
                    </span>
                    <span className="orbit-planet-label">
                      <span className={`health-dot ${planet.dotClass}`} aria-hidden="true" />
                      <strong>{planet.key || 'Unassigned'}</strong>
                    </span>
                    <small className="orbit-planet-pct">{planet.pct}% · {planet.items.length} tasks</small>
                  </button>
                )
              })}
            </div>
          </section>

          {/* Lower 2-Pane Project Capsule */}
          <motion.section
            key={id || 'unassigned'}
            initial={{ opacity: 0.78, y: 6 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.16, ease: 'easeOut' }}
            className="project-capsule"
            aria-label={`${id || 'Unassigned'} project workspace`}
          >
            {/* Left 64% — Milestone Roadmap & Sub-views */}
            <div className="capsule-main">
              <div className="capsule-main-head">
                <div>
                  <h2>
                    {viewTab === 'roadmap'
                      ? 'Milestone Roadmap'
                      : viewTab === 'tasks'
                        ? 'Tasks & Milestones'
                        : viewTab === 'board'
                          ? 'Execution Board'
                          : 'Conversations & Artifacts'}
                  </h2>
                  <p>
                    <span className="capsule-dot dot-done" />{completedList.length} shipped
                    <span className="capsule-dot dot-active" />{buildList.length + queuedList.length} active
                    <span className="capsule-dot dot-blocked" />{blocked.length} review / blocked
                  </p>
                </div>

                <nav className="capsule-subnav" aria-label="Project sections">
                  <button type="button" aria-pressed={viewTab === 'roadmap'} onClick={() => setViewTab('roadmap')}>Roadmap</button>
                  <button type="button" aria-pressed={viewTab === 'tasks'} onClick={() => setViewTab('tasks')}>
                    Tasks <span>{records.length}</span>
                  </button>
                  <button type="button" aria-pressed={viewTab === 'board'} onClick={() => setViewTab('board')}>Board</button>
                  <button type="button" aria-pressed={viewTab === 'conversations'} onClick={() => setViewTab('conversations')}>
                    Threads <span>{conversations.length + files.length}</span>
                  </button>
                </nav>
              </div>

              <div className="capsule-body">
                {viewTab === 'roadmap' && (
                  <div className="milestone-ribbon" aria-label="Project milestone roadmap">
                    {[
                      { key: 'queued', title: 'Discovery', items: queuedList, tone: 'idle' },
                      { key: 'build', title: 'Build', items: buildList, tone: 'active' },
                      { key: 'review', title: 'Review', items: blocked, tone: blocked.length ? 'attention' : 'idle' },
                      { key: 'ship', title: 'Ship', items: completedList, tone: completedList.length ? 'done' : 'idle' },
                    ].map(stage => (
                      <div key={stage.key} className={`ribbon-stage stage-${stage.tone}`}>
                        <div className="ribbon-stage-head">
                          <span className="ribbon-stage-title">{stage.title}</span>
                          <span className="ribbon-stage-count">{stage.items.length}</span>
                        </div>
                        <div className="ribbon-track" aria-hidden="true">
                          <span className="ribbon-node" />
                          <span className="ribbon-line" />
                        </div>
                        <div className="ribbon-cards">
                          {stage.items.length === 0 ? (
                            <p className="ribbon-empty">No items</p>
                          ) : (
                            stage.items.map(task => {
                              const primaryAgentId = task.assignedAgentIds[0]
                              const primaryAgent = primaryAgentId ? agents.find(a => a.id === primaryAgentId) : undefined
                              const isTaskBlocked = task.status === 'failed' || task.blockedBy.length > 0
                              const isAwaiting = waiting.has(task.id) || task.status === 'waiting_for_approval' || task.status === 'under_review'
                              return (
                                <button
                                  key={task.id}
                                  type="button"
                                  className={`ribbon-chip${isTaskBlocked ? ' is-blocked' : isAwaiting ? ' is-awaiting' : ''}`}
                                  onClick={() => selectTask(task.id)}
                                >
                                  <div className="ribbon-chip-row">
                                    {primaryAgent && (
                                      <AgentAvatar
                                        id={primaryAgent.id}
                                        name={primaryAgent.name}
                                        size="xs"
                                        active={task.status === 'in_progress'}
                                      />
                                    )}
                                    <span className="ribbon-chip-title">{task.title}</span>
                                  </div>
                                  {(isTaskBlocked || isAwaiting) && (
                                    <span className={`ribbon-flag ${isTaskBlocked ? 'flag-blocked' : 'flag-approval'}`}>
                                      {isTaskBlocked ? 'Blocked' : 'Awaiting approval'}
                                    </span>
                                  )}
                                </button>
                              )
                            })
                          )}
                        </div>
                      </div>
                    ))}
                  </div>
                )}

                {viewTab === 'tasks' && (
                  <div className="capsule-tasks-view">
                    <div className="projects-tasks-toolbar">
                      <input type="search" placeholder="Search tasks…" aria-label="Search project tasks" value={taskSearch} onChange={e => setTaskSearch(e.target.value)} />
                      <SelectMenu ariaLabel="Filter project tasks" value={taskStatusFilter} options={statusFilterOptions} onChange={setTaskStatusFilter} />
                      <SelectMenu ariaLabel="Sort project tasks" value={taskSort} options={sortOptions} onChange={setTaskSort} />
                    </div>
                    <div className="projects-table-wrap">
                      <table className="projects-table">
                        <thead><tr><th>Task</th><th>Status</th><th>Priority</th><th>Agents</th></tr></thead>
                        <tbody>
                          {filteredTasks.map(task => (
                            <tr key={task.id}>
                              <td>
                                <button type="button" className="projects-task-btn" onClick={() => selectTask(task.id)}>{task.title}</button>
                                {isSeededGoal(task.id) && <small className="muted" style={{ display: 'block', fontSize: '0.68rem' }}>Demo</small>}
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
                                  return agent ? (
                                    <button key={agentId} type="button" className="projects-agent-pill" onClick={() => selectAgent(agentId)}>
                                      <AgentAvatar id={agentId} name={agent.name} size="xs" />
                                      {agent.name}
                                    </button>
                                  ) : <span key={agentId}>{agentId}</span>
                                }) : '—'}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                      {!filteredTasks.length && <p className="muted" style={{ fontSize: '0.8rem' }}>No tasks match these filters.</p>}
                    </div>
                  </div>
                )}

                {viewTab === 'board' && (
                  <div className="projects-board">
                    {[
                      { key: 'queued', title: 'Queued', items: filteredTasks.filter(t => ['queued', 'planning', 'assigned'].includes(t.status)) },
                      { key: 'active', title: 'In Progress', items: filteredTasks.filter(t => ['in_progress', 'retrying', 'waiting'].includes(t.status)) },
                      { key: 'review', title: 'Review & Blocked', items: filteredTasks.filter(t => ['waiting_for_approval', 'under_review', 'revision_requested', 'paused', 'failed'].includes(t.status)) },
                      { key: 'done', title: 'Completed', items: filteredTasks.filter(t => ['completed', 'cancelled'].includes(t.status)) },
                    ].map(col => (
                      <div className="projects-board-col" key={col.key}>
                        <header><span>{col.title}</span><span>{col.items.length}</span></header>
                        {!col.items.length && <p className="muted" style={{ fontSize: '0.74rem', margin: 0 }}>Empty</p>}
                        {col.items.map(task => (
                          <button key={task.id} type="button" className="projects-board-card" onClick={() => selectTask(task.id)}>
                            <strong>{task.title}</strong>
                            <div className="projects-rail-row">
                              <Status value={task.status} />
                              <span className={`priority-badge priority-${task.priority}`}>{task.priority}</span>
                            </div>
                          </button>
                        ))}
                      </div>
                    ))}
                  </div>
                )}

                {viewTab === 'conversations' && (
                  <div className="capsule-threads-grid">
                    <div className="capsule-thread-col">
                      <h3>Conversations ({conversations.length})</h3>
                      {goals.historyError
                        ? <p role="alert">{goals.historyError}</p>
                        : !conversations.length && <p className="muted" style={{ margin: 0, fontSize: '0.78rem' }}>No matches in latest 30 conversations.</p>}
                      {conversations.map(goal => (
                        <button key={goal.id} type="button" className="projects-activity-row" onClick={() => { void goals.open(goal.id); navigate('/') }}>
                          <span><strong>{goal.title}</strong><small>{new Date(goal.createdAt).toLocaleDateString()}</small></span>
                          <NavIcon name="next" />
                        </button>
                      ))}
                    </div>
                    <div className="capsule-thread-col">
                      <h3>Artifacts ({files.length})</h3>
                      {!files.length && <p className="muted" style={{ margin: 0, fontSize: '0.78rem' }}>No artifacts recorded yet.</p>}
                      {files.map(file => (
                        <button key={file.id} type="button" className="projects-activity-row" onClick={() => selectTask(file.taskId)}>
                          <span><strong>{file.name}</strong><small>{file.summary}</small></span>
                          <NavIcon name="next" />
                        </button>
                      ))}
                    </div>
                  </div>
                )}
              </div>

              <div className="capsule-drawer-bar">
                <button type="button" onClick={() => setViewTab('tasks')}>
                  <NavIcon name="tasks" />Tasks ({records.length})
                </button>
                <button type="button" onClick={() => setViewTab('conversations')}>
                  <NavIcon name="activity" />Conversations ({conversations.length})
                </button>
                <button type="button" onClick={() => setViewTab('conversations')}>
                  <NavIcon name="file" />Artifacts ({files.length})
                </button>
                {id === 'business-lab' && (
                  <Link to="/lab" className="capsule-lab-link">Open Business Lab →</Link>
                )}
              </div>
            </div>

            {/* Right 36% — Contextual Project Inspector */}
            <aside className="capsule-inspector" aria-label="Selected project inspector">
              <div className="inspector-project-head">
                <div className="inspector-project-id">
                  <span className="inspector-project-glyph" aria-hidden="true">
                    <ActiveGlyph size={20} strokeWidth={1.85} />
                  </span>
                  <h2>{id || 'Unassigned'}</h2>
                </div>
                <span className={`project-health-pill tone-${projectHealth.tone}`}>
                  {projectHealth.label}
                </span>
              </div>

              <div className="inspector-progress-crew">
                <div className="inspector-ring-col">
                  <ProjectRing pct={pctDone} color={activeVisual.color} size={74} />
                  <small>Completion</small>
                </div>
                <div className="inspector-crew-col">
                  <span className="inspector-section-label">Assigned crew</span>
                  <div className="inspector-crew-list">
                    {assignedAgentList.length ? assignedAgentList.map(agent => (
                      <button
                        key={agent.id}
                        type="button"
                        className="inspector-crew-chip"
                        onClick={() => selectAgent(agent.id)}
                        title={`${agent.name} — ${agent.role}`}
                      >
                        <AgentAvatar
                          id={agent.id}
                          name={agent.name}
                          size="xs"
                          active={!['idle', 'offline', 'completed'].includes(agent.status)}
                        />
                        <span>{agent.name}</span>
                      </button>
                    )) : <span className="muted" style={{ fontSize: '0.76rem' }}>No crew assigned</span>}
                  </div>
                </div>
              </div>

              {pending.length > 0 ? (
                <div className="inspector-decision-callout tone-attention">
                  <div>
                    <strong>Next decision</strong>
                    <p>{pending[0]?.title}</p>
                  </div>
                  <Link to="/approvals" className="secondary">Review approval</Link>
                </div>
              ) : blocked.length > 0 ? (
                <div className="inspector-decision-callout tone-blocked">
                  <div>
                    <strong>Needs attention</strong>
                    <p>{blocked[0]?.title}</p>
                  </div>
                  <button type="button" className="secondary" onClick={() => selectTask(blocked[0]!.id)}>Inspect</button>
                </div>
              ) : (
                <div className="inspector-decision-callout tone-ok">
                  <div>
                    <strong>On track</strong>
                    <p>{buildList[0]?.title ?? 'All recorded milestones clear with no pending gates.'}</p>
                  </div>
                </div>
              )}

              <div className="inspector-controls-row">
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
              </div>

              <details className="capsule-activity-details">
                <summary>Recent activity ({history.length}) &amp; policy boundary</summary>
                <div className="capsule-activity-body">
                  {history.slice(0, 4).map(event => (
                    <button key={event.id} type="button" className="projects-activity-row" onClick={() => selectTask(event.taskId!)}>
                      <span><strong>{event.summary}</strong><small>{new Date(event.timestamp).toLocaleDateString()}</small></span>
                    </button>
                  ))}
                  {!history.length && <p className="muted" style={{ margin: 0, fontSize: '0.74rem' }}>No linked audit events yet.</p>}
                  <p className="capsule-policy-note">
                    Priority ({currentPref}) is a local policy preference grouped strictly by native <code>projectId</code>.
                  </p>
                </div>
              </details>
            </aside>
          </motion.section>
        </>
      )}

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
