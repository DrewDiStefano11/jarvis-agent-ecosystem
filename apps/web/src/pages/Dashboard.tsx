import { lazy, Suspense, useEffect, useState } from 'react'
import { motion, useReducedMotion } from 'motion/react'
import { Link } from 'react-router-dom'
import { AgentAvatar } from '../components/AgentAvatar'
import { NavIcon } from '../components/NavIcon'
import { Status } from '../components/Status'
import { NewTaskButton } from '../components/NewTaskButton'
import { ActionDrawer } from '../components/ActionDrawer'
import { WorkDistribution, matchesWorkFilter, type WorkFilter } from '../components/WorkDistribution'
import { SnapshotActivity } from '../components/SnapshotActivity'
import { WorkspaceAtmosphereCanvas } from '../components/WorkspaceAtmosphereCanvas'
import { useAppStore } from '../state/AppStore'
import '../styles/dashboard.css'

const PlanningInspector = lazy(() => import('./Runtime').then(module => ({ default: module.Runtime })))
const SystemInspector = lazy(() => import('./System').then(module => ({ default: module.System })))
const ApprovalInspector = lazy(() => import('./Approvals').then(module => ({ default: module.Approvals })))
const terminalRuns = new Set(['succeeded', 'cancelled', 'failed', 'timed_out', 'abandoned'])
const closedTasks = new Set(['completed', 'failed', 'cancelled'])
type Inspector = 'planning' | 'system' | 'approvals' | null

function ProgressRing({ value }: { value: number }) {
  const progress = Number.isFinite(value) ? Math.max(0, Math.min(100, value)) : 0
  return (
    <div className="task-progress-ring" title={`Reported task progress: ${progress}%`}>
      <svg viewBox="0 0 40 40" aria-hidden="true">
        <circle cx="20" cy="20" r="16" fill="none" stroke="#30394e" strokeWidth="3" />
        <circle
          cx="20"
          cy="20"
          r="16"
          fill="none"
          stroke="currentColor"
          strokeWidth="3"
          strokeLinecap="round"
          pathLength="100"
          strokeDasharray="100"
          strokeDashoffset={100 - progress}
          transform="rotate(-90 20 20)"
          className="mc-ring-arc"
        />
      </svg>
      <span>{progress}%</span>
    </div>
  )
}

export function Dashboard() {
  const reducedMotion = useReducedMotion()
  const { system, tasks, agents, approvals, auditEvents, results, runtime, selectTask, selectAgent, error, connection, resyncRequired } = useAppStore()
  const pendingReviewCount = results?.items?.length ?? 0
  const [filter, setFilter] = useState<WorkFilter>('all')
  const [query, setQuery] = useState('')
  const [expanded, setExpanded] = useState(false)
  const [inspector, setInspector] = useState<Inspector>(null)
  const [approvalId, setApprovalId] = useState('')
  const [choosingIdentity, setChoosingIdentity] = useState(false)
  const [activityExpanded, setActivityExpanded] = useState(false)
  const [activityDate, setActivityDate] = useState('')
  const { loadIdentities } = runtime
  useEffect(() => { void loadIdentities?.().catch(() => { /* Shared projection reports errors. */ }) }, [loadIdentities])

  const stale = Boolean(error || resyncRequired || connection !== 'connected')
  const worker = system?.autonomousWorker
  const registryValue = runtime.identityError ? 'Unavailable' : runtime.identityLoaded ? runtime.identities.length : runtime.identityLoading ? 'Loading...' : 'Not loaded'
  const pending = approvals.filter(approval => approval.status === 'pending')
  const roots = tasks.filter(task => !task.parentTaskId)
  const openTasks = roots.filter(task => !closedTasks.has(task.status))
  const completed = roots.filter(task => task.status === 'completed').sort((a, b) => (b.completedAt ?? b.updatedAt).localeCompare(a.completedAt ?? a.updatedAt))
  const candidates = filter === 'all' ? roots : filter === 'open' ? openTasks : tasks.filter(task => matchesWorkFilter(task.status, filter))
  const filtered = candidates.filter(task => [task.title, task.statusMessage, task.description].join(' ').toLowerCase().includes(query.toLowerCase())).sort((a, b) => Number(closedTasks.has(a.status)) - Number(closedTasks.has(b.status)) || b.updatedAt.localeCompare(a.updatedAt))
  const visible = filtered.slice(0, expanded ? 30 : 5)
  const runs = runtime.runs.filter(run => !terminalRuns.has(run.state))
  const availableIdentities = runtime.identities.filter(identity => identity.lifecycle_state === 'active' && identity.is_enabled)

  const attention: { title: string; detail: string; inspector: Inspector }[] = []
  if (system?.emergencyStop) attention.push({ title: 'Emergency stop is active', detail: 'Review interrupted work before resuming the system.', inspector: 'system' })
  if (system && (!system.databaseHealthy || !system.schemaCurrent)) attention.push({ title: 'Database needs attention', detail: 'Inspect connectivity and migration state.', inspector: 'system' })
  if (system?.outboxExhaustedCount) attention.push({ title: `${system.outboxExhaustedCount} event deliveries exhausted`, detail: 'Durable events need operator reconciliation.', inspector: 'system' })
  if (system?.staleWorkerCount || system?.expiredLeaseCount) attention.push({ title: 'Worker or lease recovery needed', detail: `${system.staleWorkerCount} stale workers; ${system.expiredLeaseCount} expired leases`, inspector: 'system' })
  if (worker?.enabled && worker.status !== 'healthy' && worker.status !== 'ready') attention.push({ title: `Local execution: ${worker.status}`, detail: worker.reasonCode?.replaceAll('_', ' ') ?? 'Inspect worker configuration and provider readiness.', inspector: 'planning' })
  if (system?.recoveryRequired) attention.push({ title: 'Demonstration recovery required', detail: 'A simulator workflow remains at its persisted checkpoint.', inspector: 'system' })
  if (system?.status === 'degraded' && attention.length === 0) attention.push({ title: 'System is degraded', detail: 'Inspect existing runtime and persistence diagnostics.', inspector: 'system' })

  const inspectTask = (id: string) => { setInspector(null); requestAnimationFrame(() => selectTask(id)) }
  const health = [
    ['API', system?.status ?? 'unavailable'],
    ['Database', !system ? 'unavailable' : !system.databaseHealthy ? 'unavailable' : system.schemaCurrent ? 'current' : 'stale'],
    ['Event delivery', !system ? 'unavailable' : system.outboxExhaustedCount ? 'exhausted' : system.outboxPendingCount ? `${system.outboxPendingCount} pending` : 'clear'],
  ]

  return (
    <motion.div
      className="mc-workspace ws-obsidian-shell mission-overview dashboard-v2"
      initial={reducedMotion ? undefined : { opacity: 0 }}
      animate={{ opacity: 1 }}
      transition={{ duration: 0.22 }}
    >
      <WorkspaceAtmosphereCanvas
        variant="orbital"
        accentHex={attention.length > 0 ? '#fbbf24' : '#a78bfa'}
        secondaryHex="#38bdf8"
        intensity={system ? Math.min(1, openTasks.length / 10) : 0.1}
      />
      <header className="mc-command-bar">
        <div className="mc-bar-left">
          <div>
            <p className="eyebrow">Executive Command</p>
            <h1>Mission Control</h1>
          </div>
          <div className="dashboard-scope">
            <span className="snapshot-dot" />
            <span>{stale ? 'Last-known snapshot; refresh to confirm' : 'Current Hub snapshot'}</span>
            <span>Task records include demonstration work</span>
            <details>
              <summary>Data scope</summary>
              <p>Root requests and saved outcomes include demonstration and operator work; execution provenance is not available for every request. Registry counts reflect the loaded registry. Runtime evidence is scoped to the selected identity and fetched page. No measured throughput or utilization is available.</p>
            </details>
          </div>
        </div>
        <div className="mc-bar-right">
          <div className="mc-quick-jumps">
            <Link to="/projects">Projects</Link>
            <Link to="/agents">Agents</Link>
            <Link to="/inbox">Inbox{pendingReviewCount ? ` (${pendingReviewCount})` : ''}</Link>
            <Link to="/analytics">Analytics</Link>
            <Link to="/system">System</Link>
          </div>
          <NewTaskButton />
        </div>
      </header>

      <div className="dashboard-kpis" aria-label="Snapshot summary">
        <button type="button" className="dashboard-kpi" onClick={() => { setFilter('open'); setExpanded(true); document.getElementById('requests-heading')?.scrollIntoView?.({ block: 'center' }) }}>
          <span className="kpi-icon"><NavIcon name="tasks" /></span>
          <span><small>{system && openTasks.length > 0 ? <span className="ws-live-pulse is-violet" aria-hidden="true" style={{ marginRight: 5 }} /> : null}Open requests</small><strong className={system ? undefined : 'kpi-unknown'}>{system ? openTasks.length : 'Unavailable'}</strong><small>Current root requests</small></span>
        </button>
        <button type="button" className="dashboard-kpi" onClick={() => { setFilter('completed'); document.getElementById('requests-heading')?.scrollIntoView?.({ block: 'center' }) }}>
          <span className="kpi-icon kpi-success"><NavIcon name="approvals" /></span>
          <span><small>Completed records</small><strong className={system ? undefined : 'kpi-unknown'}>{system ? completed.length : 'Unavailable'}</strong><small>Saved task outcomes</small></span>
        </button>
        <button type="button" className="dashboard-kpi" onClick={() => setInspector('approvals')}>
          <span className="kpi-icon kpi-warning"><NavIcon name="attention" /></span>
          <span><small>Pending approvals</small><strong className={system ? undefined : 'kpi-unknown'}>{system ? pending.length : 'Unavailable'}</strong><small>Awaiting your review</small></span>
        </button>
        <button type="button" className="dashboard-kpi" onClick={() => { setChoosingIdentity(true); if (!runtime.identityLoading) void loadIdentities?.().catch(() => {}); document.getElementById('runtime-heading')?.scrollIntoView?.({ block: 'center' }) }}>
          <span className="kpi-icon"><NavIcon name="agents" /></span>
          <span><small>Registered identities</small><strong className={!runtime.identityLoaded || runtime.identityError ? 'kpi-unknown' : ''}>{registryValue}</strong><small>{runtime.identityLoaded && !runtime.identityError ? `Loaded registry: ${availableIdentities.length} active` : 'Reading workforce'}</small></span>
        </button>
        <button type="button" className="dashboard-kpi" onClick={() => setInspector('planning')}>
          <span className="kpi-icon"><NavIcon name="planning" /></span>
          <span><small>Local execution</small><strong className="kpi-state">{!worker ? 'Unknown' : worker.enabled ? worker.status.replaceAll('_', ' ') : 'Disabled'}</strong><small>{!worker ? 'Provider unavailable' : worker.providerReady ? 'Provider configured' : 'Provider not ready'}</small></span>
        </button>
      </div>

      {(attention.length > 0 || !system) && (
        <section className="mc-panel attention-panel attention-needed" aria-labelledby="attention-heading">
          <NavIcon name="attention" />
          <div>
            <h2 id="attention-heading">Needs attention</h2>
            {!system ? (
              <p>System health could not be confirmed. Inspect synchronization before acting.</p>
            ) : (
              <ul className="attention-list">
                {attention.map(item => (
                  <li key={item.title}>
                    <button type="button" className="link-button" onClick={() => setInspector(item.inspector)}>{item.title}</button>
                    <small>{item.detail}</small>
                  </li>
                ))}
              </ul>
            )}
            {system && error && <p className="mc-note">Last-known blockers shown. System health could not be refreshed.</p>}
          </div>
        </section>
      )}

      {/* 3-Column Full-Viewport Matrix */}
      <div className="mc-matrix-grid">
        {/* Col 1: Telemetry & System Health */}
        <div className="mc-col-telemetry">
          <section className="mc-panel event-chart-panel">
            <SnapshotActivity events={auditEvents} onDate={date => { setActivityDate(date); setActivityExpanded(true); document.getElementById('recent-activity')?.scrollIntoView?.({ block: 'center' }) }} />
          </section>

          <section className="mc-panel distribution-panel">
            <div className="mc-heading"><h2><NavIcon name="distribution" />Task record distribution</h2></div>
            {system || tasks.length ? (
              <WorkDistribution tasks={tasks} filter={filter} onFilter={value => { setFilter(value); document.getElementById('requests-heading')?.scrollIntoView?.({ block: 'center' }) }} />
            ) : (
              <div className="dashboard-empty">
                <NavIcon name="distribution" />
                <strong>Task snapshot unavailable</strong>
                <p>Reconnect and refresh before reading record counts.</p>
              </div>
            )}
          </section>

          <section className="mc-panel health-panel" aria-labelledby="health-heading">
            <div className="mc-heading">
              <h2 id="health-heading"><NavIcon name="system" />System health</h2>
              <button type="button" className="secondary" onClick={() => setInspector('system')}>Inspect system</button>
            </div>
            <dl className="mc-health">
              {health.map(([label, value]) => (
                <div key={label}><dt>{label}</dt><dd><Status value={value!} /></dd></div>
              ))}
            </dl>
            <p className="mc-note">
              {!system ? 'Health unavailable' : !attention.length ? (error ? 'Last-known snapshot reported no system blockers. Refresh to confirm.' : 'No system blockers reported') : 'Review reported blockers above.'}
            </p>
          </section>

          <details className="mc-panel demo-disclosure">
            <summary>Demonstration state <span>Simulator {system?.simulator.state ?? 'unavailable'}; {agents.length} demonstration agents</span></summary>
            <p className="mc-note">Current agent activity resets to idle after a run. Completed simulation evidence remains in task results and audit records above. These agents do not execute real model work.</p>
            <div className="resource-grid">
              {system?.resources.map(resource => (
                <div key={resource.name}><span>{resource.name}</span><strong>{resource.value}</strong><small>{resource.label}</small></div>
              ))}
            </div>
            <div className="demo-agent-row">
              {agents.map(agent => (
                <button key={agent.id} type="button" className="secondary" onClick={() => selectAgent(agent.id)}>
                  <AgentAvatar id={agent.id} name={agent.name} size="xs" active={!['idle', 'offline', 'paused', 'failed', 'completed'].includes(agent.status)} />
                  <span>{agent.name}</span>
                  <Status value={agent.status} />
                </button>
              ))}
            </div>
            <button type="button" className="secondary" onClick={() => setInspector('system')}>Inspect simulator controls</button>
          </details>
        </div>

        {/* Col 2: Task Requests & Runtime Work */}
        <div className="mc-col-work">
          <section className="mc-panel requests-panel" aria-labelledby="requests-heading">
            <div className="mc-heading">
              <div><h2 id="requests-heading"><NavIcon name="tasks" />Task requests</h2></div>
              <label className="request-search">
                Search requests
                <input type="search" value={query} onChange={event => setQuery(event.target.value)} placeholder="Find a request..." />
              </label>
            </div>
            <div className="request-tabs" role="group" aria-label="Request view">
              {(['all', 'active', 'queued', 'waiting', 'completed', 'failed'] as const).map(value => (
                <button key={value} type="button" aria-pressed={filter === value} onClick={() => setFilter(value)}>
                  {value === 'all' ? 'All requests' : value === 'active' ? 'In progress' : value[0]!.toUpperCase() + value.slice(1)}
                </button>
              ))}
            </div>
            <div className="mc-scroll-region">
              <ul className="mc-records visual-task-records">
                {visible.map(task => (
                  <li key={task.id}>
                    <button type="button" onClick={() => selectTask(task.id)} aria-label={`Inspect ${task.title}`}>
                      <ProgressRing value={task.progress} />
                      <span>
                        <strong>{task.title}</strong>
                        <small>{task.statusMessage}{task.blockedBy.length > 0 ? `; ${task.blockedBy.length} blockers` : ''}</small>
                      </span>
                      <Status value={task.status} />
                      <NavIcon name="next" />
                    </button>
                  </li>
                ))}
              </ul>
              {!visible.length && (
                <div className="dashboard-empty">
                  <NavIcon name="tasks" />
                  <strong>{tasks.length ? 'No requests match this view' : !system ? 'Request snapshot unavailable' : 'Start your first request'}</strong>
                  <p>{tasks.length ? 'Choose another status or clear your search.' : !system ? 'Reconnect and refresh before creating work.' : 'Create a task to describe the outcome you want. It stays queued until you prepare a plan.'}</p>
                  {tasks.length > 0 && <button type="button" className="secondary" onClick={() => { setFilter('all'); setQuery('') }}>Clear filters</button>}
                </div>
              )}
              {filtered.length > 5 && (
                <button type="button" className="secondary dashboard-expand" onClick={() => setExpanded(value => !value)}>
                  {expanded ? 'Show fewer requests' : `Show more requests (${filtered.length})`}
                </button>
              )}
              {expanded && filtered.length > 30 && <p className="mc-note">Showing the first 30 matching records. Refine the search to inspect more.</p>}
              <p className="mc-note">{filter === 'all' || filter === 'open' ? 'Root requests' : 'Matching root and child tasks'}: {filtered.length} records. Rings show recorded task progress, including simulation.</p>
            </div>
          </section>

          <section className="mc-panel runtime-panel" aria-labelledby="runtime-heading">
            <div className="mc-heading">
              <div>
                <h2 id="runtime-heading"><NavIcon name="agents" />Runtime work</h2>
                <p className="mc-note">Real identities and authorized run evidence</p>
              </div>
              <button type="button" className="secondary" onClick={() => setInspector('planning')}>Prepare a plan</button>
            </div>
            <div className="mc-scroll-region">
              <div className="runtime-readiness-banner">
                <NavIcon name="provider" />
                <div>
                  <strong>{!worker ? 'Execution status unavailable' : worker.enabled ? worker.status.replaceAll('_', ' ') : 'Local execution is disabled'}</strong>
                  <p>{worker?.providerReady ? 'Provider configured; a task plan still requires approval.' : 'Prepare a plan to inspect the available setup.'}</p>
                </div>
              </div>
              <div className="readiness-path">
                <div><NavIcon name="agents" /><span><small>Registered identities</small><strong>{registryValue}</strong></span></div>
                <div><NavIcon name="provider" /><span><small>Local provider</small><strong>{worker ? (worker.providerReady ? 'Configured' : 'Not configured') : 'Unknown'}</strong></span></div>
                <div><NavIcon name="approvals" /><span><small>Workspace execution</small><strong>Separate approval</strong></span></div>
              </div>
              {runtime.identityError && <p role="alert">{runtime.identityError}</p>}
              <div className="identity-selection">
                <button type="button" className="secondary" aria-expanded={choosingIdentity} onClick={() => { setChoosingIdentity(value => !value); if (!choosingIdentity && !runtime.identityLoading) void loadIdentities?.().catch(() => {}) }}>
                  {runtime.actorId ? 'Change identity' : 'Choose identity'}
                </button>
                {choosingIdentity && (
                  <label>
                    Inspect as identity
                    <select value={runtime.actorId} disabled={runtime.identityLoading} onChange={event => runtime.selectActor(event.target.value)}>
                      <option value="">Select identity</option>
                      {availableIdentities.map(identity => <option key={identity.id} value={identity.id}>{identity.display_name}</option>)}
                    </select>
                  </label>
                )}
                {choosingIdentity && runtime.identityLoaded && !availableIdentities.length && (
                  <p>No enabled active identities. Use Prepare a plan to set up a task-scoped local planner.</p>
                )}
              </div>
              {availableIdentities.length > 0 && (
                <div className="runtime-identity-list">
                  {availableIdentities.slice(0, 3).map(identity => (
                    <button key={identity.id} type="button" aria-label={`Inspect runtime as ${identity.display_name}`} aria-pressed={runtime.actorId === identity.id} onClick={() => runtime.selectActor(identity.id)}>
                      <span className="identity-monogram" aria-hidden="true">{identity.display_name.slice(0, 1).toUpperCase()}</span>
                      <span><strong>{identity.display_name}</strong><small>Enabled identity</small></span>
                      <NavIcon name="next" />
                    </button>
                  ))}
                </div>
              )}
              {!runtime.actorId ? (
                <p className="mc-note">Select an identity to inspect runtime work</p>
              ) : (
                <>
                  <p className="mc-note">
                    Selected identity: {runtime.identities.find(identity => identity.id === runtime.actorId)?.display_name ?? runtime.actorId}.{' '}
                    {runtime.taskId ? 'Filtered to the selected task.' : 'Loaded authorized runs only.'}
                  </p>
                  {runtime.error ? (
                    <p role="alert">{runtime.error}</p>
                  ) : runtime.loading ? (
                    <p role="status">Synchronizing authorized runs...</p>
                  ) : runs.length ? (
                    <ul className="mc-records">
                      {runs.slice(0, 4).map(run => (
                        <li key={run.specification.run_id}>
                          <button type="button" onClick={() => { runtime.setTaskId(run.specification.task_id); setInspector('planning') }}>
                            <NavIcon name="planning" />
                            <span>
                              <strong>{tasks.find(task => task.id === run.specification.task_id)?.title ?? run.specification.task_id}</strong>
                              <small>{run.status_detail ?? run.specification.requested_operation}; Attempt {run.attempt_count}</small>
                            </span>
                            <Status value={run.state} />
                          </button>
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <div className="runtime-inline-empty">
                      <strong>No active runs in this view</strong>
                      <p>This reflects the current identity, task filter, and fetched page. It is not a system-wide total.</p>
                    </div>
                  )}
                  {runtime.nextOffset !== null && (
                    <p className="mc-note">
                      More runs exist beyond this page.{' '}
                      <button type="button" className="link-button" onClick={() => setInspector('planning')}>Inspect runtime history</button>.
                    </p>
                  )}
                </>
              )}
            </div>
          </section>
        </div>

        {/* Col 3: Decisions, Completed Outcomes & Activity */}
        <div className="mc-col-decisions">
          <section className="mc-panel decision-panel">
            <div className="mc-heading">
              <h2><NavIcon name="attention" />Needs a decision</h2>
              <span className="decision-count">{system || approvals.length ? pending.length : '?'}</span>
            </div>
            {pending.length > 0 && (
              <div className="dashboard-approval-preview">
                {pending.slice(0, 2).map((approval, idx) => (
                  <button key={approval.id ?? `pending-${idx}`} type="button" onClick={() => { setApprovalId(approval.id); setInspector('approvals') }} aria-label={`Review ${approval.title}`}>
                    <NavIcon name="approvals" />
                    <span>{approval.title}</span>
                    <small>{approval.riskLevel} risk</small>
                    <NavIcon name="next" />
                  </button>
                ))}
              </div>
            )}
            {pending.length > 0 && (
              <button type="button" className="decision-review-all link-button" onClick={() => setInspector('approvals')}>
                Review {pending.length} pending approval records<NavIcon name="next" />
              </button>
            )}
            {!pending.length && (
              <div className="decision-clear">
                <NavIcon name="approvals" />
                <strong>{system ? 'No pending decisions' : 'Approval snapshot unavailable'}</strong>
                <p>{system ? 'Approval requests will appear here.' : 'Reconnect and refresh to inspect approvals.'}</p>
              </div>
            )}
          </section>

          <section className="mc-panel completed-panel">
            <div className="mc-heading"><h2><NavIcon name="approvals" />Completed work</h2></div>
            {completed.length ? (
              <ul className="mc-records">
                {completed.slice(0, 3).map(task => (
                  <li key={task.id}>
                    <button type="button" onClick={() => selectTask(task.id)} aria-label={`View result for ${task.title}`}>
                      <span className="completed-mark"><NavIcon name="approvals" /></span>
                      <span>
                        <strong>{task.title}</strong>
                        <small>{task.completedAt ? new Date(task.completedAt).toLocaleString() : 'Completion time not recorded'}</small>
                      </span>
                      <NavIcon name="next" />
                    </button>
                  </li>
                ))}
              </ul>
            ) : (
              <div className="dashboard-empty">
                <NavIcon name="approvals" />
                <strong>No completed records yet</strong>
                <p>Saved outcomes will appear here when tasks finish.</p>
              </div>
            )}
          </section>

          <section className="mc-panel activity-panel" id="recent-activity">
            <div className="mc-heading">
              <h2><NavIcon name="activity" />Recent activity</h2>
              <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                <Link
                  to={activityDate ? `/audit?date=${encodeURIComponent(activityDate)}` : '/audit'}
                  style={{ fontSize: '0.76rem', color: 'var(--accent)', textDecoration: 'none' }}
                >
                  Activity →
                </Link>
                <button type="button" className="secondary" onClick={() => setActivityExpanded(value => !value)}>
                  {activityExpanded ? 'Show recent' : 'Expand activity'}
                </button>
              </div>
            </div>
            {activityDate && (
              <p className="mc-note">
                Events on {activityDate} (UTC).{' '}
                <button type="button" className="link-button" onClick={() => setActivityDate('')}>Clear date filter</button>
              </p>
            )}
            <div className="mc-scroll-region">
              <ol className="mc-activity visual-activity">
                {auditEvents
                  .filter(event => !activityDate || (Number.isFinite(Date.parse(event.timestamp)) && new Date(event.timestamp).toISOString().slice(0, 10) === activityDate))
                  .slice(activityExpanded ? -20 : -4)
                  .reverse()
                  .map(event => {
                    const actor = event.actorAgentId ? agents.find(a => a.id === event.actorAgentId) : undefined
                    return (
                    <li key={event.id}>
                      {event.actorAgentId ? (
                        <AgentAvatar id={event.actorAgentId} name={actor?.name ?? event.actorAgentId} size="xs" />
                      ) : (
                        <span className="activity-marker" aria-hidden="true" />
                      )}
                      <div>
                        <strong>{event.summary}</strong>
                        <time dateTime={event.timestamp}>{new Date(event.timestamp).toLocaleString()}</time>
                        <details>
                          <summary>Inspect event evidence</summary>
                          <p>Event: {event.eventType}; Sequence: {event.sequenceNumber}</p>
                          {event.taskId && (
                            <button type="button" className="secondary" disabled={!tasks.some(task => task.id === event.taskId)} onClick={() => selectTask(event.taskId!)}>
                              Inspect related task
                            </button>
                          )}
                          <pre>{JSON.stringify(event.payload, null, 2)}</pre>
                        </details>
                      </div>
                    </li>
                    )
                  })}
              </ol>
              {!auditEvents.length && (
                <div className="dashboard-empty">
                  <NavIcon name="activity" />
                  <strong>No recorded activity yet</strong>
                  <p>New audit events will appear here as work is recorded.</p>
                </div>
              )}
            </div>
          </section>
        </div>
      </div>

      <ActionDrawer open={inspector !== null} title={inspector === 'planning' ? 'Planning and authorized runtime' : inspector === 'approvals' ? 'Review approvals' : 'System inspection'} onClose={() => { setInspector(null); setApprovalId('') }}>
        <Suspense fallback={<p role="status">Loading inspection...</p>}>
          {inspector === 'planning' ? (
            <PlanningInspector onInspectTask={inspectTask} />
          ) : inspector === 'system' ? (
            <SystemInspector />
          ) : inspector === 'approvals' ? (
            <ApprovalInspector initialQuery={approvalId} onInspectTask={inspectTask} onOpenPlanning={() => setInspector('planning')} />
          ) : null}
        </Suspense>
      </ActionDrawer>
    </motion.div>
  )
}
