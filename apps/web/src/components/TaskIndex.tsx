import { Fragment, useMemo, useState, type ReactNode } from 'react'
import { Link, useInRouterContext } from 'react-router-dom'
import { useReducedMotion } from 'motion/react'
import type { Agent, Approval, Task, TaskStatus } from '../types/contracts'
import type { RuntimeIdentity } from '../types/runtime'
import { projectTitle, projectVisual } from '../state/projectVisual'
import { AgentAvatar } from './AgentAvatar'
import { NavIcon } from './NavIcon'
import { Status } from './Status'
import '../styles/task-index.css'

const statuses: TaskStatus[] = ['queued', 'planning', 'assigned', 'in_progress', 'waiting', 'waiting_for_approval', 'under_review', 'revision_requested', 'paused', 'failed', 'retrying', 'completed', 'cancelled']
const terminal = new Set(['completed', 'failed', 'cancelled'])
const previewLimit = 4000
const views = [['all', 'All'], ['active', 'Active'], ['attention', 'Needs attention'], ['blocked', 'Blocked'], ['approval', 'Awaiting approval'], ['completed', 'Completed'], ['failed', 'Failed or cancelled']] as const

type LayoutMode = 'list' | 'kanban' | 'timeline' | 'graph'

type Props = {
  tasks: Task[]; agents: Agent[]; approvals: Approval[]; identities?: RuntimeIdentity[]
  stale: boolean; loading: boolean; confirmed?: boolean
  onInspect: (id: string) => void; onRefresh: () => Promise<void>
  onPlan?: (id: string) => void; onCorrect?: (id: string) => void; onApprovals?: () => void
  onSelectAgent?: (id: string) => void
  initialAssignment?: string; initialTaskId?: string; initialView?: string
  projectFilter?: string; projectTitle?: string; onClearProject?: () => void
}

function SafeIndexLink({ to, className, children }: { to: string; className?: string; children: ReactNode }) {
  const inRouter = useInRouterContext()
  if (!inRouter) {
    return <a href={to} className={className} onClick={e => e.preventDefault()}>{children}</a>
  }
  return <Link to={to} className={className}>{children}</Link>
}

const statusAccent: Record<string, string> = {
  completed: '#34d399',
  in_progress: '#a78bfa',
  assigned: '#818cf8',
  planning: '#c084fc',
  queued: '#94a3b8',
  waiting: '#fbbf24',
  waiting_for_approval: '#fbbf24',
  under_review: '#38bdf8',
  revision_requested: '#fb923c',
  paused: '#94a3b8',
  failed: '#f87171',
  cancelled: '#6b7280',
  retrying: '#f472b6',
}

export function TaskIndex({
  tasks, agents, approvals, identities = [], stale, loading, confirmed = true,
  onInspect, onRefresh, onPlan, onCorrect, onApprovals, onSelectAgent,
  initialAssignment, initialTaskId, initialView, projectFilter = '', onClearProject,
}: Props) {
  const reducedMotion = useReducedMotion()
  const [search, setSearch] = useState('')
  const [view, setView] = useState(initialView || 'all')
  const [status, setStatus] = useState('all')
  const [assignment, setAssignment] = useState(initialAssignment || 'all')
  const [priority, setPriority] = useState('all')
  const [limit, setLimit] = useState(50)
  const [refreshing, setRefreshing] = useState(false)
  const [refreshError, setRefreshError] = useState('')
  const [filtersOpen, setFiltersOpen] = useState(false)
  const [layout, setLayout] = useState<LayoutMode>('list')
  const [selectedTaskId, setSelectedTaskId] = useState<string>(initialTaskId || '')

  const byTask = useMemo(() => new Map(tasks.map(task => [task.id, task])), [tasks])
  const byAgent = useMemo(() => new Map(agents.map(agent => [agent.id, agent])), [agents])
  const byIdentity = useMemo(() => new Map(identities.map(identity => [identity.id, identity])), [identities])
  const byApproval = useMemo(() => new Map(approvals.map(approval => [approval.id, approval])), [approvals])
  const agentName = (id: string) => byIdentity.get(id)?.display_name ?? byAgent.get(id)?.name ?? id
  const pendingCount = (task: Task) => task.approvalIds.filter(id => byApproval.get(id)?.status === 'pending').length
  const needsAttention = (task: Task) => task.blockedBy.length > 0 || task.status === 'failed' || ['waiting_for_approval', 'under_review', 'revision_requested'].includes(task.status) || pendingCount(task) > 0
  const assignments = Array.from(new Set([...tasks.flatMap(task => task.assignedAgentIds), ...(assignment === 'all' || assignment === 'unassigned' ? [] : [assignment.startsWith('agent:') ? assignment.slice(6) : assignment])])).sort((a, b) => agentName(a).localeCompare(agentName(b)))

  const filtered = tasks.filter(task => {
    const parent = byTask.get(task.parentTaskId ?? '')
    const matchesProject = !projectFilter || task.projectId === projectFilter
    const matchesView = view === 'all' || (view === 'active' && !terminal.has(task.status)) || (view === 'attention' && needsAttention(task)) || (view === 'blocked' && task.blockedBy.length > 0) || (view === 'approval' && (task.status === 'waiting_for_approval' || pendingCount(task) > 0)) || (view === 'completed' && task.status === 'completed') || (view === 'failed' && ['failed', 'cancelled'].includes(task.status))
    const assignedNeedle = assignment.startsWith('agent:') ? assignment.slice(6) : assignment
    return matchesProject && matchesView && (status === 'all' || task.status === status) && (priority === 'all' || task.priority === priority) && (assignment === 'all' || (assignment === 'unassigned' ? task.assignedAgentIds.length === 0 : task.assignedAgentIds.includes(assignedNeedle))) && [task.title, task.id, task.request, task.result ?? '', task.statusMessage, task.error?.code ?? '', parent?.title ?? '', task.parentTaskId ?? '', ...task.assignedAgentIds.map(agentName), ...task.assignedAgentIds].join(' ').toLowerCase().includes(search.trim().toLowerCase())
  }).sort((a, b) => b.updatedAt.localeCompare(a.updatedAt) || a.id.localeCompare(b.id))

  const shown = filtered.slice(0, limit)
  const roots = tasks.filter(task => !task.parentTaskId)
  const pending = approvals.filter(approval => approval.status === 'pending').length
  const filter = (set: (value: string) => void, value: string) => { set(value); setLimit(50) }
  const reset = () => { setSearch(''); setView('all'); setStatus('all'); setAssignment('all'); setPriority('all'); onClearProject?.(); setLimit(50) }
  const activeFilterCount = [status, assignment, priority].filter(value => value !== 'all').length + (projectFilter ? 1 : 0)

  const summaries = [
    { label: 'Open requests', count: roots.filter(task => !terminal.has(task.status)).length, detail: 'Root task records', icon: 'tasks', target: 'active' },
    { label: 'Needs attention', count: tasks.filter(needsAttention).length, detail: 'Loaded records', icon: 'attention', target: 'attention' },
    { label: 'Completed', count: roots.filter(task => task.status === 'completed').length, detail: 'Saved root outcomes', icon: 'approvals', target: 'completed' },
    { label: 'Pending decisions', count: pending, detail: 'Approval records', icon: 'attention', target: 'approval' },
  ] as const

  const inspectedTask = shown.find(t => t.id === selectedTaskId) ?? shown[0] ?? null
  const inspectedProgress = inspectedTask && Number.isFinite(inspectedTask.progress) ? Math.max(0, Math.min(100, inspectedTask.progress)) : 0
  const inspectedParent = inspectedTask?.parentTaskId ? byTask.get(inspectedTask.parentTaskId) : undefined
  const inspectedCorrectable = inspectedTask ? ['under_review', 'failed', 'cancelled', 'completed'].includes(inspectedTask.status) : false

  // Graph DAG coordinates for visible slice (up to 10 nodes to keep DAG readable)
  const graphNodes = shown.slice(0, 10)
  const graphNodeIds = new Set(graphNodes.map(t => t.id))
  const rootNodes = graphNodes.filter(t => !t.parentTaskId || !graphNodeIds.has(t.parentTaskId))
  const childNodes = graphNodes.filter(t => t.parentTaskId && graphNodeIds.has(t.parentTaskId))
  const dagPositions = new Map<string, { x: number; y: number; task: Task }>()
  rootNodes.forEach((task, idx) => {
    dagPositions.set(task.id, { x: 36, y: 26 + idx * 62, task })
  })
  childNodes.forEach((task, idx) => {
    dagPositions.set(task.id, { x: 344, y: 26 + idx * 62, task })
  })
  const dagHeight = Math.max(260, Math.max(rootNodes.length, childNodes.length, 3) * 62 + 24)

  return (
    <section className="task-record-index" aria-label="Task records">
      {/* Interactive Summary Filter Strip */}
      <div className="task-summary-strip" aria-label="Task snapshot summary">
        {summaries.map(item => (
          <button
            key={item.label}
            type="button"
            className={view === item.target ? 'is-selected' : ''}
            onClick={() => {
              reset()
              filter(setView, item.target)
              if (item.target === 'approval') onApprovals?.()
            }}
          >
            <span className={`task-summary-icon summary-${item.target}`}><NavIcon name={item.icon} /></span>
            <span>
              <small>{item.label}</small>
              <strong>{confirmed ? item.count : 'Unavailable'}</strong>
              <small>{item.detail}</small>
            </span>
          </button>
        ))}
      </div>

      {(loading || stale) && (
        <p className="task-index-notice" role="status">
          {loading ? 'Loading task records.' : 'Last-known task data may be outdated. Refresh state.'}
        </p>
      )}

      <div className="task-index-toolbar">
        <div className="task-view-tabs" role="group" aria-label="Task view">
          {views.filter(([value]) => ['all', 'active', 'attention', 'completed'].includes(value)).map(([value, label]) => (
            <button key={value} type="button" aria-pressed={view === value} onClick={() => filter(setView, value)}>
              {label}
            </button>
          ))}
        </div>
        <label className="task-search">
          Search task records
          <input type="search" value={search} placeholder="Title, request or saved result" onChange={event => filter(setSearch, event.target.value)} />
        </label>
        <button type="button" className="task-filter-toggle" aria-expanded={filtersOpen} aria-controls="task-advanced-filters" onClick={() => setFiltersOpen(value => !value)}>
          <NavIcon name="tasks" />Filters{activeFilterCount > 0 && <span>{activeFilterCount}</span>}
        </button>
        <div className="task-layout-switch" role="group" aria-label="Task layout">
          <button type="button" aria-pressed={layout === 'list'} onClick={() => setLayout('list')}>List</button>
          <button type="button" aria-pressed={layout === 'kanban'} onClick={() => setLayout('kanban')}>Kanban</button>
          <button type="button" aria-pressed={layout === 'timeline'} onClick={() => setLayout('timeline')}>Timeline</button>
          <button type="button" aria-pressed={layout === 'graph'} onClick={() => setLayout('graph')}>Graph</button>
        </div>
        <button
          type="button"
          className="task-refresh-button"
          disabled={refreshing}
          onClick={async () => {
            setRefreshing(true)
            setRefreshError('')
            try { await onRefresh() } catch (error) { setRefreshError(error instanceof Error ? error.message : 'State refresh failed') } finally { setRefreshing(false) }
          }}
        >
          <NavIcon name="activity" />{refreshing ? 'Refreshing...' : 'Refresh state'}
        </button>
      </div>

      <div className="task-advanced-filters" id="task-advanced-filters" hidden={!filtersOpen}>
        <label>
          View
          <select aria-label="View" value={view} onChange={event => filter(setView, event.target.value)}>
            {views.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select>
        </label>
        <label>
          Status
          <select aria-label="Status" value={status} onChange={event => filter(setStatus, event.target.value)}>
            <option value="all">All</option>
            {statuses.map(value => <option key={value} value={value}>{value.replaceAll('_', ' ')}</option>)}
          </select>
        </label>
        <label>
          Assigned agent
          <select aria-label="Assigned agent" value={assignment} onChange={event => filter(setAssignment, event.target.value)}>
            <option value="all">All</option>
            <option value="unassigned">Unassigned</option>
            {assignments.map(id => <option key={id} value={`agent:${id}`}>{agentName(id)}</option>)}
          </select>
        </label>
        <label>
          Priority
          <select aria-label="Priority" value={priority} onChange={event => filter(setPriority, event.target.value)}>
            <option value="all">All</option>
            {['urgent', 'high', 'medium', 'low'].map(value => <option key={value}>{value}</option>)}
          </select>
        </label>
        <button type="button" onClick={reset}>Clear filters</button>
      </div>

      {refreshError && <p className="task-index-notice" role="alert">{refreshError}</p>}

      <div className="task-index-scope">
        <span>{shown.length} of {filtered.length} matching task records shown · {tasks.length} loaded. Updated most recently first.</span>
        {(search || view !== 'all' || activeFilterCount > 0) && <button type="button" className="task-index-link" onClick={reset}>Clear filters</button>}
      </div>

      {/* Main Execution Stage + Contextual Inspector Split */}
      <div className="task-exec-split">
        <div className="task-stage-panel">
          <div className="task-stage-scroll">
            {!shown.length && !loading && (
              <div className="task-index-empty">
                <NavIcon name="tasks" />
                <h2>{tasks.length ? 'No task records match these filters.' : stale || !confirmed ? 'Task records have not been confirmed.' : 'No task records are available.'}</h2>
                <p>{tasks.length ? 'Clear a filter or try another request, identifier, or saved result.' : 'Start with a clear request. Creating it saves a task; planning and execution are separate actions.'}</p>
                {tasks.length > 0 && <button type="button" onClick={reset}>Reset view</button>}
              </div>
            )}

            {shown.length > 0 && layout === 'kanban' && (
              <div className="task-kanban-board" aria-label="Task Kanban board">
                {[
                  { key: 'queued', title: 'Queued & Planning', items: shown.filter(t => ['queued', 'planning', 'assigned'].includes(t.status)) },
                  { key: 'active', title: 'In Progress', items: shown.filter(t => ['in_progress', 'retrying', 'waiting'].includes(t.status)) },
                  { key: 'review', title: 'Review & Blocked', items: shown.filter(t => ['waiting_for_approval', 'under_review', 'revision_requested', 'paused', 'failed'].includes(t.status)) },
                  { key: 'done', title: 'Completed', items: shown.filter(t => ['completed', 'cancelled'].includes(t.status)) },
                ].map(col => (
                  <section className="task-kanban-col" key={col.key}>
                    <header><h3>{col.title}</h3><span>{col.items.length}</span></header>
                    <div className="task-kanban-cards">
                      {!col.items.length && <p className="muted" style={{ fontSize: '0.78rem', margin: '4px 0' }}>No tasks</p>}
                      {col.items.map(task => (
                        <button key={task.id} type="button" className="task-kanban-card" onClick={() => { setSelectedTaskId(task.id); onInspect(task.id) }}>
                          <strong>{task.title}</strong>
                          <div className="task-kanban-meta">
                            <Status value={task.status} />
                            <span className={`task-prio-badge prio-${task.priority}`}>{task.priority}</span>
                          </div>
                          {task.assignedAgentIds.length > 0 && (
                            <div className="task-kanban-avatars">
                              {task.assignedAgentIds.slice(0, 3).map(id => (
                                <AgentAvatar key={id} id={id} name={agentName(id)} size="xs" active={task.status === 'in_progress'} />
                              ))}
                            </div>
                          )}
                          <small>{task.statusMessage.slice(0, 80)}</small>
                        </button>
                      ))}
                    </div>
                  </section>
                ))}
              </div>
            )}

            {shown.length > 0 && layout === 'timeline' && (
              <div className="task-timeline-view" aria-label="Task execution timeline">
                {shown.slice(0, 30).map(task => {
                  const progress = Number.isFinite(task.progress) ? Math.max(0, Math.min(100, task.progress)) : 0
                  const accent = statusAccent[task.status] ?? '#a78bfa'
                  return (
                    <div
                      key={task.id}
                      className={`task-timeline-row ${inspectedTask?.id === task.id ? 'is-selected' : ''}`}
                      onClick={() => setSelectedTaskId(task.id)}
                    >
                      <div className="task-tl-meta">
                        <div className="task-tl-title">{task.title}</div>
                        <small>{new Date(task.updatedAt).toLocaleString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' })} · {task.priority}</small>
                      </div>
                      <div className="task-tl-track">
                        <div className="task-tl-fill" style={{ width: `${Math.max(8, progress)}%`, background: accent }} />
                        <span>{progress}%</span>
                      </div>
                      <div className="task-tl-agents">
                        {task.assignedAgentIds.slice(0, 3).map(id => (
                          <AgentAvatar key={id} id={id} name={agentName(id)} size="xs" />
                        ))}
                      </div>
                      <button type="button" className="secondary task-tl-open" onClick={e => { e.stopPropagation(); onInspect(task.id) }}>
                        Inspect
                      </button>
                    </div>
                  )
                })}
              </div>
            )}

            {shown.length > 0 && layout === 'graph' && (
              <div className="task-graph-view" aria-label="Task dependency graph">
                <svg viewBox={`0 0 640 ${dagHeight}`} role="img" aria-label="Task dependency and parent hierarchy graph">
                  <defs>
                    <pattern id="taskDagGrid" width="24" height="24" patternUnits="userSpaceOnUse">
                      <path d="M 24 0 L 0 0 0 24" fill="none" stroke="rgba(167,139,250,0.06)" strokeWidth="1" />
                    </pattern>
                  </defs>
                  <rect width="640" height={dagHeight} fill="url(#taskDagGrid)" pointerEvents="none" />
                  {graphNodes.map(node => {
                    const targetPos = dagPositions.get(node.id)
                    if (!targetPos) return null
                    const edges: string[] = []
                    if (node.parentTaskId && dagPositions.has(node.parentTaskId)) edges.push(node.parentTaskId)
                    for (const dep of node.blockedBy) if (dagPositions.has(dep)) edges.push(dep)
                    return edges.map(srcId => {
                      const src = dagPositions.get(srcId)
                      if (!src) return null
                      const isSameCol = src.x === targetPos.x
                      const x1 = isSameCol ? src.x + 128 : src.x + 256
                      const y1 = src.y + 24
                      const x2 = isSameCol ? targetPos.x + 128 : targetPos.x
                      const y2 = targetPos.y + 24
                      const cx = isSameCol ? src.x + 280 : (x1 + x2) / 2
                      const pathD = `M ${x1} ${y1} Q ${cx} ${(y1 + y2) / 2}, ${x2} ${y2}`
                      const isBlocked = node.blockedBy.includes(srcId)
                      return (
                        <g key={`${srcId}->${node.id}`} pointerEvents="none">
                          <path d={pathD} fill="none" stroke={isBlocked ? 'rgba(251, 191, 36, 0.5)' : 'rgba(167, 139, 250, 0.4)'} strokeWidth="1.6" strokeDasharray={isBlocked ? '4 4' : undefined} />
                          {!reducedMotion && node.status === 'in_progress' && (
                            <circle r="3" fill="#a78bfa">
                              <animateMotion dur="2.6s" repeatCount="indefinite" path={pathD} />
                            </circle>
                          )}
                        </g>
                      )
                    })
                  })}
                  {Array.from(dagPositions.values()).map(({ x, y, task }) => {
                    const isSelected = inspectedTask?.id === task.id
                    const accent = statusAccent[task.status] ?? '#a78bfa'
                    return (
                      <g key={task.id} className="task-dag-node" onClick={() => setSelectedTaskId(task.id)}>
                        <rect
                          x={x}
                          y={y}
                          width="256"
                          height="48"
                          rx="10"
                          fill={isSelected ? 'rgba(32, 24, 62, 0.96)' : 'rgba(13, 14, 24, 0.94)'}
                          stroke={isSelected ? '#a78bfa' : 'rgba(255, 255, 255, 0.14)'}
                          strokeWidth={isSelected ? 1.8 : 1}
                        />
                        <circle cx={x + 16} cy={y + 24} r="4.5" fill={accent} pointerEvents="none" />
                        <text x={x + 28} y={y + 21} fill="#f3f4f6" fontSize="11.5" fontWeight="600" pointerEvents="none">
                          {task.title.length > 27 ? `${task.title.slice(0, 26)}…` : task.title}
                        </text>
                        <text x={x + 28} y={y + 36} fill="#9ca3af" fontSize="9.8" pointerEvents="none">
                          {task.status.replaceAll('_', ' ')} · {task.progress}% · {task.priority}
                        </text>
                      </g>
                    )
                  })}
                </svg>
              </div>
            )}

            {shown.length > 0 && layout === 'list' && (
              <div className="task-table-frame">
                <table className="task-index-table" role="table" aria-label="Task record index">
                  <thead role="rowgroup">
                    <tr role="row">
                      {['Request', 'Progress', 'Assignment', 'Evidence', 'Updated', 'Actions'].map(label => (
                        <th key={label} role="columnheader" scope="col">{label}</th>
                      ))}
                    </tr>
                  </thead>
                  <tbody role="rowgroup">
                    {shown.map(task => {
                      const parent = byTask.get(task.parentTaskId ?? '')
                      const taskPending = pendingCount(task)
                      const progress = Number.isFinite(task.progress) ? Math.max(0, Math.min(100, task.progress)) : 0
                      const correctable = ['under_review', 'failed', 'cancelled', 'completed'].includes(task.status)
                      const isSelected = inspectedTask?.id === task.id
                      return (
                        <Fragment key={task.id}>
                          <tr
                            role="row"
                            className={`task-index-row ${isSelected ? 'is-selected' : ''}`}
                            onClick={() => setSelectedTaskId(task.id)}
                          >
                            <td role="cell" className="task-index-title">
                              <div className="task-request-heading">
                                <span className={`task-request-symbol request-${task.status}`}>
                                  <NavIcon name={task.error ? 'attention' : task.status === 'completed' ? 'approvals' : 'tasks'} />
                                </span>
                                <div>
                                  <strong>{task.title}</strong>
                                  <small>
                                    {task.parentTaskId ? (
                                      <>
                                        Subtask of{' '}
                                        <button className="task-index-link" disabled={!parent} onClick={e => { e.stopPropagation(); onInspect(task.parentTaskId!) }}>
                                          {parent?.title ?? task.parentTaskId}
                                        </button>
                                      </>
                                    ) : 'Root request'}{' '}
                                    · {task.priority} priority
                                  </small>
                                </div>
                              </div>
                              <details className="task-record-identity" onClick={e => e.stopPropagation()}>
                                <summary>Record details</summary>
                                <code>{task.id}</code>
                                <small>{task.retryCount}/{task.maxRetries} retries</small>
                                {task.error && <small>{task.error.code}</small>}
                                {task.correctionOfTaskId && (
                                  <small>
                                    Corrected follow-up to{' '}
                                    <button className="task-index-link" disabled={!byTask.has(task.correctionOfTaskId)} onClick={() => onInspect(task.correctionOfTaskId!)}>
                                      {byTask.get(task.correctionOfTaskId)?.title ?? task.correctionOfTaskId}
                                    </button>
                                  </small>
                                )}
                              </details>
                              {task.childTaskIds.length > 0 && (
                                <details className="task-index-children" onClick={e => e.stopPropagation()}>
                                  <summary>{task.childTaskIds.length} subtasks</summary>
                                  {task.childTaskIds.map(id => (
                                    <button key={id} disabled={!byTask.has(id)} onClick={() => onInspect(id)}>
                                      {byTask.get(id)?.title ?? id}
                                    </button>
                                  ))}
                                </details>
                              )}
                            </td>

                            <td role="cell" className="task-index-state">
                              <div className="task-state-primary">
                                {task.status === 'under_review' && task.result?.startsWith('model-execution:') ? (
                                  <span>Awaiting your review</span>
                                ) : (
                                  <span className="task-list-ring" aria-label={`${progress}% reported progress`}>
                                    <svg viewBox="0 0 40 40" aria-hidden="true">
                                      <circle cx="20" cy="20" r="16" fill="none" stroke="#30394e" strokeWidth="3" />
                                      <circle cx="20" cy="20" r="16" fill="none" stroke="currentColor" strokeWidth="3" pathLength="100" strokeDasharray={`${progress} 100`} transform="rotate(-90 20 20)" />
                                    </svg>
                                    <span>{progress}%</span>
                                  </span>
                                )}
                                <Status value={task.status} />
                              </div>
                              <small>{task.statusMessage.slice(0, 140)}{task.statusMessage.length > 140 ? '...' : ''}</small>
                            </td>

                            <td role="cell" className="task-index-assignment">
                              {task.assignedAgentIds.length ? (
                                task.assignedAgentIds.map(id => (
                                  <div className="task-assignee" key={id}>
                                    <AgentAvatar id={id} name={agentName(id)} size="xs" active={task.status === 'in_progress'} />
                                    <span>
                                      {agentName(id)}
                                      <small>{byIdentity.has(id) ? 'Registered identity' : byAgent.has(id) ? 'Demonstration agent' : 'Identity not loaded'}</small>
                                    </span>
                                  </div>
                                ))
                              ) : (
                                <span className="task-unassigned">Unassigned</span>
                              )}
                            </td>

                            <td role="cell" className="task-index-evidence">
                              {task.error && <strong>Error recorded</strong>}
                              {task.result !== null && <span className="task-result-available"><NavIcon name="approvals" />Result available</span>}
                              <small>{task.blockedBy.length} blockers · {taskPending} pending approval records</small>
                            </td>

                            <td role="cell" className="task-index-updated">
                              <time dateTime={task.updatedAt}>
                                {new Date(task.updatedAt).toLocaleDateString(undefined, { month: 'short', day: 'numeric' })}
                                <small>{new Date(task.updatedAt).toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' })}</small>
                              </time>
                              {task.completedAt && <small>Completed {new Date(task.completedAt).toLocaleDateString()}</small>}
                            </td>

                            <td role="cell" className="task-index-inspect" onClick={e => e.stopPropagation()}>
                              <button type="button" className="task-inspect-action" aria-label={`Open ${task.title}`} onClick={() => onInspect(task.id)}>
                                Inspect<NavIcon name="next" />
                              </button>
                              <div className="task-row-secondary-actions">
                                {onPlan && (
                                  <button type="button" className="task-secondary-action" aria-label={`${task.result !== null ? 'View runtime evidence for' : 'Plan'} ${task.title}`} onClick={() => onPlan(task.id)}>
                                    {task.result !== null ? 'Runtime evidence' : 'Plan'}
                                  </button>
                                )}
                                {onCorrect && correctable && (
                                  <button type="button" className="task-secondary-action" aria-label={`Revise ${task.title}`} onClick={() => onCorrect(task.id)}>
                                    Revise input
                                  </button>
                                )}
                              </div>
                            </td>
                          </tr>
                          {task.status === 'completed' && task.result !== null && (
                            <tr role="row" className="task-index-result-row">
                              <td role="cell" colSpan={6}>
                                <details>
                                  <summary><NavIcon name="approvals" />Result preview for {task.title}</summary>
                                  <pre>{task.result.slice(0, previewLimit)}</pre>
                                  {task.result.length > previewLimit && (
                                    <p>Result truncated to {previewLimit.toLocaleString()} characters. Open task to inspect its recorded result.</p>
                                  )}
                                  <p>Recorded task result. Runtime verification is inspected in Planning.</p>
                                  <button type="button" onClick={() => onInspect(task.id)}>View full result</button>
                                </details>
                              </td>
                            </tr>
                          )}
                        </Fragment>
                      )
                    })}
                  </tbody>
                </table>
              </div>
            )}

            <p className="task-index-provenance">Task records may include demonstration work. Runtime evidence is inspected separately. Progress is reported by the task record.</p>
            {shown.length < filtered.length && limit < 200 && (
              <button type="button" className="task-index-load" onClick={() => setLimit(Math.min(200, limit + 50))}>
                Show 50 more records
              </button>
            )}
            {limit >= 200 && filtered.length > 200 && (
              <p className="task-index-notice">Display limited to 200 records. Refine the filters to inspect other loaded tasks.</p>
            )}
          </div>
        </div>

        {/* Right Contextual Execution Inspector */}
        <aside className="task-inspector-panel" aria-label="Execution inspector">
          {inspectedTask ? (
            <>
              <div className="task-insp-head">
                <p className="eyebrow">Task Inspector · {inspectedTask.id}</p>
                <div className="task-insp-title">{inspectedTask.title}</div>
                <div className="task-insp-badges">
                  <Status value={inspectedTask.status} />
                  <span className={`task-prio-badge prio-${inspectedTask.priority}`}>{inspectedTask.priority}</span>
                </div>
              </div>

              <div className="task-insp-scroll">
                <div className="task-insp-ring-row">
                  <div className="task-insp-ring" aria-hidden="true">
                    <svg viewBox="0 0 64 64">
                      <circle cx="32" cy="32" r="26" fill="none" stroke="rgba(255,255,255,0.08)" strokeWidth="5" />
                      <circle
                        cx="32"
                        cy="32"
                        r="26"
                        fill="none"
                        stroke={statusAccent[inspectedTask.status] ?? '#a78bfa'}
                        strokeWidth="5"
                        strokeLinecap="round"
                        pathLength="100"
                        strokeDasharray={`${inspectedProgress} 100`}
                        transform="rotate(-90 32 32)"
                      />
                    </svg>
                    <span>{inspectedProgress}%</span>
                  </div>
                  <div className="task-insp-stats">
                    <div><small>Blockers</small><strong>{inspectedTask.blockedBy.length}</strong></div>
                    <div><small>Approvals queued</small><strong>{pendingCount(inspectedTask)}</strong></div>
                    <div><small>Retry count</small><strong>{inspectedTask.retryCount}/{inspectedTask.maxRetries}</strong></div>
                  </div>
                </div>

                {(inspectedTask.error || inspectedTask.blockedBy.length > 0) && (
                  <div className="task-insp-alert">
                    <strong>{inspectedTask.error ? `Error: ${inspectedTask.error.code}` : 'Blocked Dependencies'}</strong>
                    {inspectedTask.error ? (
                      <p>{inspectedTask.error.message}</p>
                    ) : (
                      <p>
                        Waiting on{' '}
                        {inspectedTask.blockedBy.map((id, idx) => {
                          const blocker = byTask.get(id)
                          return (
                            <Fragment key={id}>
                              {idx > 0 ? ', ' : null}
                              {blocker ? (
                                <button type="button" className="link-button" onClick={() => setSelectedTaskId(blocker.id)}>
                                  {blocker.title}
                                </button>
                              ) : (
                                id
                              )}
                            </Fragment>
                          )
                        })}
                      </p>
                    )}
                  </div>
                )}

                {inspectedTask.projectId && (
                  <div className="task-insp-block">
                    <h4>Project</h4>
                    <SafeIndexLink
                      to={`/projects?id=${encodeURIComponent(inspectedTask.projectId)}`}
                      className="task-insp-agent-chip"
                    >
                      <span
                        style={{
                          width: 7,
                          height: 7,
                          borderRadius: 999,
                          background: projectVisual(inspectedTask.projectId).color,
                        }}
                        aria-hidden="true"
                      />
                      <span>{projectTitle(inspectedTask.projectId)} →</span>
                    </SafeIndexLink>
                  </div>
                )}

                <div className="task-insp-block">
                  <h4>Assigned Agents</h4>
                  {inspectedTask.assignedAgentIds.length ? (
                    <div className="task-insp-agents">
                      {inspectedTask.assignedAgentIds.map(id =>
                        onSelectAgent ? (
                          <button
                            key={id}
                            type="button"
                            className="task-insp-agent-chip"
                            onClick={() => onSelectAgent(id)}
                            style={{ cursor: 'pointer' }}
                          >
                            <AgentAvatar id={id} name={agentName(id)} size="sm" active={inspectedTask.status === 'in_progress'} />
                            <span>{agentName(id)}</span>
                          </button>
                        ) : (
                          <div key={id} className="task-insp-agent-chip">
                            <AgentAvatar id={id} name={agentName(id)} size="sm" active={inspectedTask.status === 'in_progress'} />
                            <span>{agentName(id)}</span>
                          </div>
                        ),
                      )}
                    </div>
                  ) : (
                    <small className="muted">No agents currently assigned</small>
                  )}
                </div>

                <div className="task-insp-block">
                  <h4>Dependency Lineage</h4>
                  <div className="task-lineage-tree">
                    {inspectedParent ? (
                      <div className="task-lineage-node is-parent" onClick={() => setSelectedTaskId(inspectedParent.id)}>
                        <small>Parent</small>
                        <span>{inspectedParent.title}</span>
                      </div>
                    ) : null}
                    <div className="task-lineage-node is-current">
                      <small>Active selection</small>
                      <span>{inspectedTask.title}</span>
                    </div>
                    {inspectedTask.childTaskIds.slice(0, 3).map(childId => {
                      const ch = byTask.get(childId)
                      return (
                        <div key={childId} className="task-lineage-node is-child" onClick={() => ch && setSelectedTaskId(ch.id)}>
                          <small>Subtask</small>
                          <span>{ch?.title ?? childId}</span>
                        </div>
                      )
                    })}
                  </div>
                </div>
              </div>

              <footer className="task-insp-dock">
                <button type="button" className="primary" onClick={() => onInspect(inspectedTask.id)}>Open drawer</button>
                {onPlan && (
                  <button type="button" className="secondary" onClick={() => onPlan(inspectedTask.id)}>
                    {inspectedTask.result !== null ? 'Evidence' : 'Open Plan'}
                  </button>
                )}
                {onCorrect && inspectedCorrectable && (
                  <button type="button" className="secondary" onClick={() => onCorrect(inspectedTask.id)}>Revise</button>
                )}
                <SafeIndexLink to={`/memory?node=${encodeURIComponent(`task:${inspectedTask.id}`)}`} className="secondary">
                  Memory →
                </SafeIndexLink>
              </footer>
            </>
          ) : (
            <div className="task-insp-scroll">
              <div className="empty-box">Select a task record to inspect its execution progress, agent assignment, and dependency lineage.</div>
            </div>
          )}
        </aside>
      </div>
    </section>
  )
}
