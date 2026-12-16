import { useEffect, useState, type ReactNode } from 'react'
import { Link, useInRouterContext, useSearchParams } from 'react-router-dom'
import { Activity as ActivityIcon, ArrowRight } from 'lucide-react'
import { AgentAvatar } from '../components/AgentAvatar'
import { ActivityEvidence } from '../components/ActivityEvidence'
import { redactEvidenceText } from '../components/activity-evidence'
import { projectTitle } from '../state/projectVisual'
import { useAppStore } from '../state/AppStore'
import type { AuditEvent } from '../types/contracts'
import { WorkspaceAtmosphereCanvas } from '../components/WorkspaceAtmosphereCanvas'
import '../styles/activity.css'

function SafeAuditLink({ to, className, children }: { to: string; className?: string; children: ReactNode }) {
  const inRouter = useInRouterContext()
  if (!inRouter) {
    return <a href={to} className={className} onClick={e => e.preventDefault()}>{children}</a>
  }
  return <Link to={to} className={className}>{children}</Link>
}

function AuditRouterSync({
  onParams,
}: {
  onParams: (next: { actor?: string; category?: string; date?: string; task?: string; event?: string }) => void
}) {
  const [searchParams] = useSearchParams()
  const key = searchParams.toString()
  useEffect(() => {
    if (!key) return
    const p = new URLSearchParams(key)
    onParams({
      actor: p.get('actor') ?? undefined,
      category: p.get('category') ?? undefined,
      date: p.get('date') ?? undefined,
      task: p.get('task') ?? undefined,
      event: p.get('event') ?? undefined,
    })
  }, [key, onParams])
  return null
}

const safe = (value: string) => redactEvidenceText(value).text

function ActivityRow({
  event,
  actorName,
  taskName,
  selected,
  onSelect,
  onOpenTask,
}: {
  event: AuditEvent
  actorName: string
  taskName: string
  selected: boolean
  onSelect: () => void
  onOpenTask?: () => void
}) {
  const [open, setOpen] = useState(false)
  const cat = event.eventType.split('.')[0] ?? 'task'
  const tone = event.newState === 'failed' || event.eventType.includes('failed')
    ? 'tone-failed'
    : event.newState === 'completed'
      ? 'tone-done'
      : ''

  return (
    <li className={`cat-${cat} ${tone}${selected ? ' is-selected' : ''}`}>
      <details onToggle={e => setOpen(e.currentTarget.open)}>
        <summary onClick={onSelect}>
          <span className="activity-sequence">#{event.sequenceNumber}</span>
          <span className="activity-event-type">{safe(event.eventType)}</span>
          <strong>{safe(event.summary)}</strong>
          <span className="activity-context">
            <span className="activity-actor-wrap">
              <AgentAvatar id={event.actorAgentId ?? 'system'} name={actorName} size="xs" />
              <span>{actorName} · {taskName}</span>
            </span>
            {event.payload.simulated === true && <small>Demonstration</small>}
          </span>
          <time dateTime={event.timestamp}>{new Date(event.timestamp).toLocaleDateString()}</time>
        </summary>
        {open && <ActivityEvidence event={event} actorName={actorName} taskName={taskName} onOpenTask={onOpenTask} />}
      </details>
    </li>
  )
}

export function Audit() {
  const inRouter = useInRouterContext()
  const { auditEvents, agents, tasks, connection, error, loading, resyncRequired, demoPulse, refresh, selectTask, selectAgent } = useAppStore()
  const initialParams = typeof window !== 'undefined' ? new URLSearchParams(window.location.search) : null
  const [actor, setActor] = useState(() => initialParams?.get('actor') ?? 'all')
  const [category, setCategory] = useState(() => initialParams?.get('category') ?? 'all')
  const [dateFilter, setDateFilter] = useState(() => initialParams?.get('date') ?? '')
  const [query, setQuery] = useState(() => initialParams?.get('task') ?? '')
  const [limit, setLimit] = useState(50)
  const [refreshing, setRefreshing] = useState(false)
  const [selectedEventId, setSelectedEventId] = useState(() => initialParams?.get('event') ?? '')
  const canOpenAgent = typeof selectAgent === 'function'

  const handleRouterParams = useState(() => (next: { actor?: string; category?: string; date?: string; task?: string; event?: string }) => {
    if (next.actor !== undefined) setActor(next.actor)
    if (next.category !== undefined) setCategory(next.category)
    if (next.date !== undefined) setDateFilter(next.date)
    if (next.task !== undefined) setQuery(next.task)
    if (next.event !== undefined) setSelectedEventId(next.event)
  })[0]

  const isShowcase = Boolean(import.meta.env?.VITE_SHOWCASE)
  const stale = Boolean(error || resyncRequired || (!isShowcase && connection !== 'connected'))

  const actors = Array.from(
    new Set([...auditEvents.map(e => e.actorAgentId), ...(actor === 'all' ? [] : [actor === 'system' ? null : actor.slice(6)])]),
  ).sort((a, b) => (a ?? '').localeCompare(b ?? ''))

  const categories = Array.from(
    new Set([...auditEvents.map(e => e.eventType.split('.')[0]!), ...(category === 'all' ? [] : [category])]),
  ).sort()

  const actorName = (id: string | null) => id === null ? 'System' : safe(agents.find(a => a.id === id)?.name ?? id)
  const taskName = (id: string | null) => id === null ? 'No task' : safe(tasks.find(t => t.id === id)?.title ?? id)

  const filtered = auditEvents
    .filter(e =>
      (actor === 'all' || (actor === 'system' ? e.actorAgentId === null : `actor:${e.actorAgentId}` === actor))
      && (category === 'all' || e.eventType.split('.')[0] === category)
      && (!dateFilter || e.timestamp.slice(0, 10) === dateFilter)
      && [safe(e.summary), safe(e.eventType), safe(e.id), safe(e.taskId ?? ''), safe(e.actorAgentId ?? ''), actorName(e.actorAgentId), taskName(e.taskId)]
        .join(' ')
        .toLowerCase()
        .includes(query.trim().toLowerCase()),
    )
    .slice()
    .sort((a, b) => b.sequenceNumber - a.sequenceNumber || b.timestamp.localeCompare(a.timestamp) || a.id.localeCompare(b.id))

  const shown = filtered.slice(0, limit)
  const inspectedEvent = shown.find(e => e.id === selectedEventId) ?? shown[0] ?? null
  const inspectedAgent = inspectedEvent?.actorAgentId ? agents.find(a => a.id === inspectedEvent.actorAgentId) : null
  const linkedTask = inspectedEvent?.taskId ? tasks.find(t => t.id === inspectedEvent.taskId) : null

  const dailyMap = new Map<string, number>()
  const catCounts = new Map<string, number>()
  for (const ev of auditEvents) {
    const day = ev.timestamp.slice(0, 10)
    dailyMap.set(day, (dailyMap.get(day) ?? 0) + 1)
    const prefix = ev.eventType.split('.')[0]!
    catCounts.set(prefix, (catCounts.get(prefix) ?? 0) + 1)
  }
  const sparkDays = [...dailyMap.entries()].sort((a, b) => a[0].localeCompare(b[0])).slice(-14)
  const maxSpark = Math.max(...sparkDays.map(([, c]) => c), 1)
  const maxSeq = auditEvents.reduce((m, e) => Math.max(m, e.sequenceNumber), 0)
  const reducedMotion = typeof window !== 'undefined' && typeof window.matchMedia === 'function'
    ? Boolean(window.matchMedia('(prefers-reduced-motion: reduce)').matches)
    : false
  const animatePulse = (!isShowcase || Boolean(demoPulse)) && !reducedMotion
  const [hoveredDay, setHoveredDay] = useState<string | null>(null)

  return (
    <div className="activity-workspace ws-obsidian-shell">
      <WorkspaceAtmosphereCanvas variant="flow" intensity={0.74} />
      {inRouter && <AuditRouterSync onParams={handleRouterParams} />}
      <header className="act-command-bar">
        <div className="act-bar-left">
          <div>
            <p className="eyebrow">Durable audit stream &amp; provenance</p>
            <h1>Activity</h1>
          </div>
          <span className="act-seq-badge">
            <i aria-hidden="true" /> {auditEvents.length} Events · Seq #{maxSeq}
          </span>
        </div>

        <div className="activity-cat-pills" role="group" aria-label="Quick category filter">
          <button type="button" className="activity-cat-pill" aria-pressed={category === 'all'} onClick={() => { setCategory('all'); setLimit(50) }}>
            All <small>{auditEvents.length}</small>
          </button>
          {[...catCounts.entries()].map(([prefix, count]) => (
            <button
              key={prefix}
              type="button"
              className="activity-cat-pill"
              aria-pressed={category === prefix}
              onClick={() => { setCategory(c => c === prefix ? 'all' : prefix); setLimit(50) }}
            >
              {safe(prefix)} <small>{count}</small>
            </button>
          ))}
        </div>

        <button
          type="button"
          className="act-refresh-btn"
          disabled={refreshing}
          onClick={async () => { setRefreshing(true); try { await refresh() } finally { setRefreshing(false) } }}
        >
          {refreshing ? 'Refreshing…' : 'Refresh state'}
        </button>
      </header>

      <div className="act-workspace-grid">
        <div className="act-left-stage">
          {auditEvents.length > 0 && (
            <section className="act-cadence-stage" aria-label="Event velocity and categories">
              <div className="act-cadence-head">
                <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                  <ActivityIcon size={13} color="#a78bfa" />
                  <strong>Event Cadence &amp; Timeline ({sparkDays.length}d)</strong>
                </span>
                <span>
                  {dateFilter ? (
                    <button
                      type="button"
                      className="link-button"
                      style={{ fontSize: '0.72rem' }}
                      onClick={() => { setDateFilter(''); setLimit(50) }}
                    >
                      Date: {dateFilter} · Clear ×
                    </button>
                  ) : (
                    'Click a day bar to filter or any row to reveal redacted payload evidence'
                  )}
                </span>
              </div>
              <svg className="act-cadence-svg" viewBox="0 0 760 66" role="img" aria-label="Event velocity sparkline">
                <defs>
                  <linearGradient id="actSparkBar" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stopColor="#a78bfa" />
                    <stop offset="100%" stopColor="#34d399" stopOpacity="0.4" />
                  </linearGradient>
                  <filter id="actBarGlow" x="-30%" y="-30%" width="160%" height="160%">
                    <feGaussianBlur stdDeviation="2" result="blur" />
                    <feMerge>
                      <feMergeNode in="blur" />
                      <feMergeNode in="SourceGraphic" />
                    </feMerge>
                  </filter>
                </defs>
                <line x1="12" y1="52" x2="748" y2="52" stroke="rgba(255,255,255,0.08)" />
                {sparkDays.map(([day, count], idx) => {
                  const slotW = 736 / Math.max(1, sparkDays.length)
                  const barW = Math.min(28, Math.max(10, slotW * 0.45))
                  const barH = Math.max(6, Math.round((count / maxSpark) * 40))
                  const x = Math.round(12 + idx * slotW + (slotW - barW) / 2)
                  const y = 52 - barH
                  const activeDay = dateFilter === day
                  const hovered = hoveredDay === day
                  const toggleDay = () => { setDateFilter(activeDay ? '' : day); setLimit(50) }
                  return (
                    <g
                      key={day}
                      role="button"
                      tabIndex={0}
                      aria-label={`Filter events on ${day} (${count})`}
                      aria-pressed={activeDay}
                      onClick={toggleDay}
                      onMouseEnter={() => setHoveredDay(day)}
                      onMouseLeave={() => setHoveredDay(null)}
                      onKeyDown={e => {
                        if (e.key === 'Enter' || e.key === ' ') {
                          e.preventDefault()
                          toggleDay()
                        }
                      }}
                      style={{ cursor: 'pointer' }}
                    >
                      <rect x={x - 3} y={0} width={barW + 6} height={66} fill="transparent" />
                      <rect
                        className="act-spark-bar"
                        x={x}
                        y={y}
                        width={barW}
                        height={barH}
                        rx="3"
                        fill={activeDay || hovered ? '#c4b5fd' : 'url(#actSparkBar)'}
                        opacity={dateFilter ? (activeDay ? 1 : 0.34) : hoveredDay ? (hovered ? 1 : 0.46) : 0.9}
                        filter={activeDay || hovered ? 'url(#actBarGlow)' : undefined}
                      />
                      {(activeDay || hovered) && (
                        <text x={x + barW / 2} y={Math.max(9, y - 3)} textAnchor="middle" fill="#e9d5ff" fontSize="8.2" fontWeight="650" fontFamily="var(--font-mono)">
                          {count}
                        </text>
                      )}
                      <text x={x + barW / 2} y="63" textAnchor="middle" fill={activeDay || hovered ? '#e2e8f0' : '#70738b'} fontSize="8.5" fontFamily="var(--font-mono)">
                        {day.slice(5)}
                      </text>
                    </g>
                  )
                })}
                {animatePulse && sparkDays.length > 1 && (
                  <circle r="2.6" fill="#34d399">
                    <animateMotion dur="2.8s" repeatCount="indefinite" path="M 12 52 L 748 52" />
                  </circle>
                )}
              </svg>
            </section>
          )}

          {(stale || loading) && (
            <p className="activity-notice" role="status">
              {loading ? 'Loading activity.' : 'Last-known activity may be outdated. Refresh to reconcile.'} {error ? safe(error) : ''}
            </p>
          )}

          <div className="activity-toolbar">
            <label>
              Search activity
              <input
                type="search"
                value={query}
                placeholder="Summary, event, task or actor"
                onChange={e => { setQuery(e.target.value); setLimit(50) }}
              />
            </label>
            <label>
              Actor
              <select aria-label="Actor" value={actor} onChange={e => { setActor(e.target.value); setLimit(50) }}>
                <option value="all">All</option>
                {actors.map(id => <option key={id === null ? 'system' : `actor:${id}`} value={id === null ? 'system' : `actor:${id}`}>{actorName(id)}</option>)}
              </select>
            </label>
            <label>
              Category
              <select aria-label="Category" value={category} onChange={e => { setCategory(e.target.value); setLimit(50) }}>
                <option value="all">All</option>
                {categories.map(value => <option key={value} value={value}>{safe(value)}</option>)}
              </select>
            </label>
          </div>

          <div className="act-stream-meta">
            <p className="activity-scope">Showing {shown.length} of {filtered.length} matching loaded records. Newest sequence first.</p>
          </div>

          <div className="act-stream-scroll">
            {!shown.length && !loading && (
              <p className="muted" style={{ margin: '12px 2px', fontSize: '0.8rem' }}>
                {auditEvents.length ? 'No activity matches these filters.' : stale ? 'Activity records have not been confirmed.' : 'No stored audit records are available.'}
              </p>
            )}

            <ol className="activity-list">
              {shown.map(event => (
                <ActivityRow
                  key={event.id}
                  event={event}
                  actorName={actorName(event.actorAgentId)}
                  taskName={taskName(event.taskId)}
                  selected={inspectedEvent?.id === event.id}
                  onSelect={() => setSelectedEventId(event.id)}
                  onOpenTask={event.taskId && tasks.some(t => t.id === event.taskId) ? () => selectTask(event.taskId) : undefined}
                />
              ))}
            </ol>

            {shown.length < filtered.length && limit < 200 && (
              <button className="activity-load" onClick={() => setLimit(Math.min(200, limit + 50))}>
                Load 50 more
              </button>
            )}
            {filtered.length > 200 && limit >= 200 && (
              <p className="activity-notice">Display limited to 200 records. Refine the filters to inspect other loaded records.</p>
            )}
          </div>
        </div>

        {/* Right Event & Provenance Inspector */}
        <aside className="act-inspector" aria-label="Event and provenance inspector">
          <div className="act-insp-eyebrow">
            <span>Event Inspector</span>
            <span>{inspectedEvent ? `#${inspectedEvent.sequenceNumber}` : 'Idle'}</span>
          </div>

          {inspectedEvent ? (
            <>
              <h2 style={{ margin: 0, fontSize: '0.95rem', fontWeight: 650, lineHeight: 1.35, fontFamily: 'var(--font-mono)', color: '#c4b5fd' }}>
                #{inspectedEvent.sequenceNumber} · {safe(inspectedEvent.eventType)}
              </h2>
              <p style={{ margin: 0, fontSize: '0.82rem', color: 'var(--text)', lineHeight: 1.45 }}>
                {`Record — ${safe(inspectedEvent.summary)}`}
              </p>

              <div className="act-transition-box" aria-label="State transition">
                <span className="act-state-pill">{inspectedEvent.previousState ?? 'initial'}</span>
                <ArrowRight size={14} color="#a78bfa" />
                <span className="act-state-pill is-new">{inspectedEvent.newState ?? 'recorded'}</span>
              </div>

              {canOpenAgent && inspectedEvent.actorAgentId ? (
                <button
                  type="button"
                  className="act-actor-card act-actor-card--clickable"
                  onClick={() => selectAgent(inspectedEvent.actorAgentId!)}
                >
                  <AgentAvatar
                    id={inspectedEvent.actorAgentId}
                    name={actorName(inspectedEvent.actorAgentId)}
                    size="md"
                  />
                  <div>
                    <strong>{actorName(inspectedEvent.actorAgentId)} →</strong>
                    <small>{inspectedAgent?.role ?? 'Orchestrator / Kernel'}</small>
                  </div>
                </button>
              ) : (
                <div className="act-actor-card">
                  <AgentAvatar
                    id={inspectedEvent.actorAgentId ?? 'system'}
                    name={actorName(inspectedEvent.actorAgentId)}
                    size="md"
                  />
                  <div>
                    <strong>{actorName(inspectedEvent.actorAgentId)}</strong>
                    <small>{inspectedAgent?.role ?? 'Orchestrator / Kernel'}</small>
                  </div>
                </div>
              )}

              <div className="act-kv-panel">
                <div className="act-kv-row"><span>Event type</span><strong>{safe(inspectedEvent.eventType)}</strong></div>
                <div className="act-kv-row"><span>Recorded</span><strong>{new Date(inspectedEvent.timestamp).toLocaleString()}</strong></div>
                <div className="act-kv-row"><span>Correlation</span><strong>{safe(inspectedEvent.correlationId)}</strong></div>
                <div className="act-kv-row"><span>Provenance</span><strong>{inspectedEvent.payload.simulated === true ? 'Demonstration' : 'Loaded record'}</strong></div>
              </div>

              {linkedTask && (
                <div className="act-linked-task">
                  <span>Linked Native Task</span>
                  <strong>{safe(linkedTask.title)}</strong>
                  {linkedTask.projectId && (
                    <SafeAuditLink to={`/projects?id=${encodeURIComponent(linkedTask.projectId)}`} className="act-project-link">
                      Project: {projectTitle(linkedTask.projectId)} →
                    </SafeAuditLink>
                  )}
                  <button type="button" className="act-task-btn" onClick={() => selectTask(linkedTask.id)}>
                    <span>Inspect Linked Task</span>
                    <ArrowRight size={14} />
                  </button>
                </div>
              )}
            </>
          ) : (
            <p className="muted" style={{ fontSize: '0.8rem' }}>No activity event selected.</p>
          )}
        </aside>
      </div>
    </div>
  )
}
