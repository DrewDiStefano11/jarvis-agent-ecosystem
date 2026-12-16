import { useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { Activity, ChevronDown } from 'lucide-react'
import { AgentAvatar } from '../components/AgentAvatar'
import { WorkspaceAtmosphereCanvas } from '../components/WorkspaceAtmosphereCanvas'
import { projectGroups } from '../state/projects'
import { projectVisual } from '../state/projectVisual'
import { useAppStore } from '../state/AppStore'
import '../styles/analytics.css'

type RangeKey = '7d' | '14d' | '30d' | 'all'
type CurveMode = 'velocity' | 'cumulative'

function smoothPath(points: Array<{ x: number; y: number }>) {
  if (!points.length) return ''
  if (points.length === 1) return `M ${points[0]!.x} ${points[0]!.y}`
  let d = `M ${points[0]!.x} ${points[0]!.y}`
  for (let i = 0; i < points.length - 1; i += 1) {
    const p0 = points[i]!
    const p1 = points[i + 1]!
    const cx = (p0.x + p1.x) / 2
    d += ` C ${cx} ${p0.y}, ${cx} ${p1.y}, ${p1.x} ${p1.y}`
  }
  return d
}

export function Analytics() {
  const { tasks = [], agents = [], auditEvents = [], system, demoPulse, selectTask, selectAgent, connection, error, resyncRequired } = useAppStore()
  const [range, setRange] = useState<RangeKey>('14d')
  const [curveMode, setCurveMode] = useState<CurveMode>('velocity')
  const [hoverDay, setHoverDay] = useState<string | null>(null)
  const [showAllAgents, setShowAllAgents] = useState(false)
  const isShowcase = Boolean(import.meta.env?.VITE_SHOWCASE)
  const stale = Boolean(!isShowcase && (error || resyncRequired || (connection && connection !== 'connected')))
  const reducedMotion = typeof window !== 'undefined' && typeof window.matchMedia === 'function'
    ? Boolean(window.matchMedia('(prefers-reduced-motion: reduce)').matches)
    : false

  const latestTs = useMemo(() => {
    const timestamps = auditEvents.map(e => Date.parse(e.timestamp)).filter(Number.isFinite)
    return timestamps.length ? Math.max(...timestamps) : 0
  }, [auditEvents])

  const windowEvents = useMemo(() => {
    if (range === 'all' || latestTs === 0) return auditEvents
    const days = range === '7d' ? 7 : range === '14d' ? 14 : 30
    const cutoff = latestTs - days * 86_400_000
    return auditEvents.filter(e => Date.parse(e.timestamp) >= cutoff)
  }, [auditEvents, range, latestTs])

  const dailyBuckets = useMemo(() => {
    const map = new Map<string, { day: string; total: number; completed: number; review: number }>()
    for (const ev of windowEvents) {
      const day = ev.timestamp.slice(0, 10)
      const prev = map.get(day) ?? { day, total: 0, completed: 0, review: 0 }
      prev.total += 1
      if (ev.newState === 'completed') prev.completed += 1
      if (ev.newState === 'under_review' || ev.newState === 'waiting_for_approval') prev.review += 1
      map.set(day, prev)
    }
    const sorted = [...map.values()].sort((a, b) => a.day.localeCompare(b.day))
    const out: Array<{ day: string; total: number; completed: number; review: number; cumTotal: number; cumOutcomes: number }> = []
    let runTotal = 0
    let runDone = 0
    for (const b of sorted) {
      runTotal += b.total
      runDone += b.completed + b.review
      out.push({ ...b, cumTotal: runTotal, cumOutcomes: runDone })
    }
    return out
  }, [windowEvents])

  const completedTasks = tasks.filter(t => t.status === 'completed').length
  const failedTasks = tasks.filter(t => t.status === 'failed').length
  const activeTasks = tasks.filter(t => ['in_progress', 'planning', 'assigned'].includes(t.status)).length
  const queuedOrReview = Math.max(0, tasks.length - completedTasks - failedTasks - activeTasks)
  const totalTasks = Math.max(1, tasks.length)
  const completionRate = tasks.length ? Math.round((completedTasks / tasks.length) * 100) : 0

  const meanReliability = agents.length
    ? ((agents.reduce((s, a) => s + (a.performance?.reliabilityScore ?? 0), 0) / agents.length) * 100).toFixed(1)
    : 'Unavailable'

  const inference = system?.autonomousWorker?.inferenceMetrics
  const totalTokens = inference?.recordedInputTokens != null || inference?.recordedOutputTokens != null
    ? ((inference.recordedInputTokens ?? 0) + (inference.recordedOutputTokens ?? 0)).toLocaleString()
    : 'Unavailable'

  const projects = [...projectGroups(tasks).entries()].filter(([id]) => Boolean(id))
  const sortedAgents = useMemo(
    () => [...agents].sort((a, b) => (b.performance?.completionRate ?? 0) - (a.performance?.completionRate ?? 0)),
    [agents],
  )
  const visibleAgents = showAllAgents ? sortedAgents : sortedAgents.slice(0, 5)

  const maxPrimary = useMemo(
    () => Math.max(1, ...dailyBuckets.map(b => (curveMode === 'velocity' ? b.total : b.cumTotal))),
    [dailyBuckets, curveMode],
  )
  const inspectedBucket = dailyBuckets.find(b => b.day === hoverDay) ?? dailyBuckets.at(-1)

  const chartPoints = useMemo(() => {
    const count = dailyBuckets.length
    const left = 42
    const width = 700
    const baseY = 324
    const plotH = 282
    return dailyBuckets.map((bucket, idx) => {
      const x = count <= 1 ? left + width / 2 : left + (idx / (count - 1)) * width
      const primaryVal = curveMode === 'velocity' ? bucket.total : bucket.cumTotal
      const outcomeVal = curveMode === 'velocity' ? bucket.completed + bucket.review : bucket.cumOutcomes
      const yTotal = Math.round(baseY - (primaryVal / maxPrimary) * plotH)
      const yOutcome = Math.round(baseY - (outcomeVal / maxPrimary) * plotH)
      return { ...bucket, x, yTotal, yOutcome, primaryVal, outcomeVal }
    })
  }, [dailyBuckets, curveMode, maxPrimary])

  const totalLinePath = useMemo(() => smoothPath(chartPoints.map(p => ({ x: p.x, y: p.yTotal }))), [chartPoints])
  const outcomeLinePath = useMemo(() => smoothPath(chartPoints.map(p => ({ x: p.x, y: p.yOutcome }))), [chartPoints])
  const areaFillPath = useMemo(() => {
    if (!chartPoints.length) return ''
    const first = chartPoints[0]!
    const last = chartPoints.at(-1)!
    return `${totalLinePath} L ${last.x} 324 L ${first.x} 324 Z`
  }, [chartPoints, totalLinePath])

  const inspectedPt = chartPoints.find(p => p.day === inspectedBucket?.day) ?? chartPoints.at(-1)
  const animateFlow = !isShowcase || Boolean(demoPulse)

  return (
    <div className="analytics-workspace ws-obsidian-shell">
      <WorkspaceAtmosphereCanvas variant="telemetry" intensity={0.78} />
      <header className="ana-command-bar">
        <div className="ana-bar-left">
          <div>
            <p className="eyebrow">Observed throughput &amp; telemetry</p>
            <h1>Analytics</h1>
          </div>
          <span className="ana-live-pill">
            {animateFlow && !stale && <span className="ws-live-pulse" aria-hidden="true" />}
            {tasks.length} tasks · {agents.length} agents · $0.00 spend
          </span>
        </div>

        <div className="ana-bar-controls">
          <div className="ana-segmented" role="group" aria-label="Telemetry chart series">
            <button type="button" aria-pressed={curveMode === 'velocity'} onClick={() => setCurveMode('velocity')}>
              Daily Velocity
            </button>
            <button type="button" aria-pressed={curveMode === 'cumulative'} onClick={() => setCurveMode('cumulative')}>
              Cumulative
            </button>
          </div>

          <div className="ana-segmented" role="group" aria-label="Time window">
            {(['7d', '14d', '30d', 'all'] as RangeKey[]).map(key => (
              <button key={key} type="button" aria-pressed={range === key} onClick={() => setRange(key)}>
                {key === 'all' ? 'All history' : key.toUpperCase()}
              </button>
            ))}
          </div>
        </div>
      </header>

      <div className="ana-workspace-grid">
        <div className="ana-left-stage">
          {stale && (
            <p className="ana-stale-notice" role="status">
              {error ?? (resyncRequired ? 'Reconciling event stream; metrics reflect last-known snapshot.' : 'Event stream disconnected; metrics reflect last-known snapshot.')}
            </p>
          )}
          <section className="ana-chart-stage" aria-label="Execution and delivery telemetry chart">
            <div className="ana-stage-head">
              <div className="ana-stage-title">
                <Activity size={16} color="#a78bfa" />
                <h2>{curveMode === 'velocity' ? 'Event & Delivery Velocity' : 'Cumulative Task Trajectory'}</h2>
                <div className="ana-stage-legend">
                  <span className="ana-legend-dot"><i style={{ background: '#a78bfa' }} /> Events</span>
                  <span className="ana-legend-dot"><i style={{ background: '#34d399' }} /> Completions &amp; gates</span>
                </div>
              </div>

              {inspectedBucket && (
                <div className="ana-readout-pill" aria-label="Inspected day metrics">
                  <strong>{inspectedBucket.day}</strong>
                  <span>{inspectedBucket.total} events</span>
                  <span>{inspectedBucket.completed} done · {inspectedBucket.review} gates</span>
                  <Link to={`/audit?date=${encodeURIComponent(inspectedBucket.day)}`} className="ana-day-link">
                    Activity →
                  </Link>
                </div>
              )}
            </div>

            <div className="ana-svg-wrap">
              {!dailyBuckets.length ? (
                <p className="muted" style={{ margin: '70px 0', textAlign: 'center' }}>No recorded events in selected window.</p>
              ) : (
                <svg className="ana-svg" viewBox="0 0 770 356" role="img" aria-label="Daily recorded event activity chart">
                  <defs>
                    <linearGradient id="anaAreaGrad" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="0%" stopColor="#8b5cf6" stopOpacity="0.44" />
                      <stop offset="100%" stopColor="#8b5cf6" stopOpacity="0.02" />
                    </linearGradient>
                    <linearGradient id="anaBarGrad" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="0%" stopColor="#a78bfa" stopOpacity="0.62" />
                      <stop offset="100%" stopColor="#5b21b6" stopOpacity="0.16" />
                    </linearGradient>
                    <linearGradient id="anaFocusBand" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="0%" stopColor="#8b5cf6" stopOpacity="0.14" />
                      <stop offset="100%" stopColor="#34d399" stopOpacity="0.02" />
                    </linearGradient>
                    <filter id="anaGlow" x="-25%" y="-25%" width="150%" height="150%">
                      <feGaussianBlur stdDeviation="2.4" result="blur" />
                      <feMerge>
                        <feMergeNode in="blur" />
                        <feMergeNode in="SourceGraphic" />
                      </feMerge>
                    </filter>
                  </defs>

                  {inspectedPt && (
                    <rect
                      x={inspectedPt.x - Math.min(28, Math.max(12, 520 / Math.max(1, chartPoints.length * 1.4))) / 2}
                      y={32}
                      width={Math.min(28, Math.max(12, 520 / Math.max(1, chartPoints.length * 1.4)))}
                      height={292}
                      rx="6"
                      fill="url(#anaFocusBand)"
                      pointerEvents="none"
                    />
                  )}

                  {[0.25, 0.5, 0.75, 1].map(frac => {
                    const y = Math.round(324 - frac * 282)
                    const labelVal = Math.round(maxPrimary * frac)
                    return (
                      <g key={frac}>
                        <line x1="38" y1={y} x2="748" y2={y} stroke="rgba(255,255,255,0.06)" strokeDasharray="3 4" />
                        <text x="30" y={y + 3.5} textAnchor="end" fill="#70738b" fontSize="9.5" fontFamily="var(--font-mono)">
                          {labelVal}
                        </text>
                      </g>
                    )
                  })}

                  {/* Soft spline area fill */}
                  <path d={areaFillPath} fill="url(#anaAreaGrad)" pointerEvents="none" />

                  {/* Vertical activity bars */}
                  {chartPoints.map(pt => {
                    const barW = Math.min(24, Math.max(8, 520 / Math.max(1, chartPoints.length * 1.6)))
                    const barH = Math.max(4, 324 - pt.yTotal)
                    return (
                      <rect
                        key={`bar-${pt.day}`}
                        x={pt.x - barW / 2}
                        y={pt.yTotal}
                        width={barW}
                        height={barH}
                        rx="4"
                        fill="url(#anaBarGrad)"
                        opacity={inspectedPt?.day === pt.day ? 0.92 : 0.42}
                        pointerEvents="none"
                      />
                    )
                  })}

                  {/* Spline lines */}
                  <path d={totalLinePath} fill="none" stroke="#a78bfa" strokeWidth="2.4" strokeLinecap="round" filter="url(#anaGlow)" pointerEvents="none" />
                  <path d={outcomeLinePath} fill="none" stroke="#34d399" strokeWidth="2" strokeLinecap="round" strokeDasharray="5 3" pointerEvents="none" />

                  {/* Animated pulses along velocity splines */}
                  {animateFlow && !reducedMotion && chartPoints.length > 1 && (
                    <g pointerEvents="none">
                      <circle r="3.1" fill="#c4b5fd">
                        <animateMotion dur="3.4s" repeatCount="indefinite" path={totalLinePath} />
                      </circle>
                      <circle r="2.5" fill="#34d399">
                        <animateMotion dur="4.1s" repeatCount="indefinite" path={outcomeLinePath} />
                      </circle>
                    </g>
                  )}

                  {/* Active Crosshair */}
                  {inspectedPt && (
                    <g pointerEvents="none">
                      <line
                        x1={inspectedPt.x}
                        y1={36}
                        x2={inspectedPt.x}
                        y2={324}
                        stroke="rgba(167,139,250,0.45)"
                        strokeWidth="1.2"
                        strokeDasharray="3 3"
                      />
                      <circle cx={inspectedPt.x} cy={inspectedPt.yTotal} r="6.5" fill="rgba(167,139,250,0.25)" />
                      <circle cx={inspectedPt.x} cy={inspectedPt.yTotal} r="3.6" fill="#c4b5fd" stroke="#080910" strokeWidth="1.4" />
                      <circle cx={inspectedPt.x} cy={inspectedPt.yOutcome} r="3.4" fill="#34d399" stroke="#080910" strokeWidth="1.4" />
                    </g>
                  )}

                  {/* Interactive column hit-targets */}
                  {chartPoints.map((pt, idx) => {
                    const hitW = chartPoints.length <= 1 ? 120 : 700 / chartPoints.length
                    return (
                      <g
                        key={pt.day}
                        className="ana-day-hitbox"
                        role="button"
                        tabIndex={0}
                        aria-label={`Inspect ${pt.day}: ${pt.total} events, ${pt.completed} completed`}
                        onMouseEnter={() => setHoverDay(pt.day)}
                        onClick={() => setHoverDay(pt.day)}
                        onKeyDown={event => {
                          if (event.key === 'Enter' || event.key === ' ') {
                            event.preventDefault()
                            setHoverDay(pt.day)
                          }
                        }}
                      >
                        <rect x={pt.x - hitW / 2} y="20" width={hitW} height="328" fill="transparent" />
                        {(chartPoints.length <= 14 || idx % 2 === 0 || inspectedPt?.day === pt.day) && (
                          <text
                            x={pt.x}
                            y="345"
                            textAnchor="middle"
                            fill={inspectedPt?.day === pt.day ? '#eef0f6' : '#8b8fa6'}
                            fontSize="9.8"
                            fontWeight={inspectedPt?.day === pt.day ? '650' : '400'}
                            fontFamily="var(--font-mono)"
                          >
                            {pt.day.slice(5)}
                          </text>
                        )}
                      </g>
                    )
                  })}
                </svg>
              )}
            </div>
          </section>

          <section className="ana-bottom-strip" aria-label="Delivery and inference summary">
            <div className="ana-summary-card">
              <div className="ana-ring-wrap">
                <svg viewBox="0 0 48 48" aria-hidden="true">
                  <circle cx="24" cy="24" r="19" fill="none" stroke="rgba(255,255,255,0.08)" strokeWidth="4.2" />
                  <circle
                    className="ana-ring-arc"
                    cx="24"
                    cy="24"
                    r="19"
                    fill="none"
                    stroke="#34d399"
                    strokeWidth="4.2"
                    strokeLinecap="round"
                    pathLength="100"
                    strokeDasharray={`${completionRate} 100`}
                    transform="rotate(-90 24 24)"
                  />
                </svg>
                <strong>{completionRate}%</strong>
              </div>
              <div className="ana-summary-meta">
                <span>Completion Rate</span>
                <strong>{completedTasks}/{tasks.length} Done</strong>
                <small>{windowEvents.length} events in window</small>
              </div>
            </div>

            <div className="ana-spectrum-card">
              <div className="ana-spectrum-head">
                <span>Task Lifecycle Spectrum</span>
                <strong>{meanReliability}{agents.length ? '% rel' : ''}</strong>
              </div>
              <div className="ana-spectrum-bar" aria-hidden="true">
                {completedTasks > 0 && <div className="ana-spectrum-seg" style={{ width: `${(completedTasks / totalTasks) * 100}%`, background: '#34d399' }} />}
                {activeTasks > 0 && <div className="ana-spectrum-seg" style={{ width: `${(activeTasks / totalTasks) * 100}%`, background: '#a78bfa' }} />}
                {queuedOrReview > 0 && <div className="ana-spectrum-seg" style={{ width: `${(queuedOrReview / totalTasks) * 100}%`, background: '#fbbf24' }} />}
                {failedTasks > 0 && <div className="ana-spectrum-seg" style={{ width: `${(failedTasks / totalTasks) * 100}%`, background: '#f87171' }} />}
              </div>
              <div className="ana-spectrum-legend">
                <span>{completedTasks} done</span>
                <span>{activeTasks} active</span>
                <span>{queuedOrReview} review/queued</span>
                <span>{failedTasks} failed</span>
              </div>
            </div>

            <div className="ana-summary-card">
              <div className="ana-ring-wrap">
                <svg viewBox="0 0 48 48" aria-hidden="true">
                  <circle cx="24" cy="24" r="19" fill="none" stroke="rgba(255,255,255,0.08)" strokeWidth="4.2" />
                  <circle
                    className="ana-ring-arc"
                    cx="24"
                    cy="24"
                    r="19"
                    fill="none"
                    stroke="#a78bfa"
                    strokeWidth="4.2"
                    strokeLinecap="round"
                    pathLength="100"
                    strokeDasharray={`${inference?.successfulExecutionRate != null ? Math.round(inference.successfulExecutionRate * 100) : 0} 100`}
                    transform="rotate(-90 24 24)"
                  />
                </svg>
                <strong>{inference?.successfulExecutionRate != null ? `${Math.round(inference.successfulExecutionRate * 100)}%` : '—'}</strong>
              </div>
              <div className="ana-summary-meta">
                <span>Recorded Tokens</span>
                <strong>{totalTokens}</strong>
                <small>{inference?.meanRecordedLatencyMs != null ? `${Math.round(inference.meanRecordedLatencyMs)} ms mean` : 'Latency unavailable'}</small>
              </div>
            </div>
          </section>
        </div>

        <aside className="ana-right-rail" aria-label="Project and workforce breakdown">
          <div className="ana-rail-section">
            <div className="ana-rail-head">
              <h2>Project Progress ({projects.length})</h2>
              <Link to="/projects">Open Projects →</Link>
            </div>
            <div className="ana-proj-list">
              {projects.map(([projId, items]) => {
                const done = items.filter(t => t.status === 'completed').length
                const pct = items.length ? Math.round((done / items.length) * 100) : 0
                const vis = projectVisual(projId)
                return (
                  <Link className="ana-proj-row ana-proj-link" key={projId} to={`/projects?id=${encodeURIComponent(projId)}`}>
                    <div className="ana-bar-label">
                      <span className="ana-proj-name">
                        <i style={{ background: vis.color }} aria-hidden="true" />
                        {projId}
                      </span>
                      <small>{done}/{items.length} · {pct}%</small>
                    </div>
                    <div className="ana-track" aria-hidden="true">
                      <div className="ana-fill" style={{ width: `${pct}%`, background: vis.color }} />
                    </div>
                  </Link>
                )
              })}
            </div>
          </div>

          <div className="ana-rail-section">
            <div className="ana-rail-head">
              <h2>Workforce Completion</h2>
              {agents.length > 5 && (
                <button type="button" onClick={() => setShowAllAgents(v => !v)}>
                  {showAllAgents ? 'Top 5' : `All ${agents.length}`}
                </button>
              )}
            </div>
            <div className="ana-agent-list">
              {visibleAgents.map(agent => {
                const pct = Math.round((agent.performance?.completionRate ?? 0) * 100)
                return (
                  <button
                    key={agent.id}
                    type="button"
                    className="ana-agent-btn"
                    onClick={() => selectAgent(agent.id)}
                  >
                    <AgentAvatar id={agent.id} name={agent.name} size="xs" active={!['idle', 'offline', 'paused', 'failed', 'completed'].includes(agent.status)} />
                    <div className="ana-agent-meta">
                      <div className="ana-bar-label">
                        <span>{agent.name} · {agent.role}</span>
                        <small>{pct}%</small>
                      </div>
                      <div className="ana-track" aria-hidden="true">
                        <div className="ana-fill" style={{ width: `${pct}%` }} />
                      </div>
                    </div>
                  </button>
                )
              })}
            </div>
          </div>

          <details className="ana-details-drawer">
            <summary>
              <span>Native Runtime &amp; Defects ({failedTasks})</span>
              <ChevronDown size={14} />
            </summary>
            <div className="ana-details-body">
              <div className="ana-kv-row"><span>Recorded executions</span><strong>{inference?.executionCount ?? 'Unavailable'}</strong></div>
              <div className="ana-kv-row"><span>Success rate</span><strong>{inference?.successfulExecutionRate != null ? `${(inference.successfulExecutionRate * 100).toFixed(1)}%` : 'Unavailable'}</strong></div>
              <div className="ana-kv-row"><span>Mean latency</span><strong>{inference?.meanRecordedLatencyMs != null ? `${inference.meanRecordedLatencyMs.toFixed(1)} ms` : 'Unavailable'}</strong></div>
              <div className="ana-kv-row"><span>Unmeasured usage runs</span><strong>{inference?.unknownUsageExecutionCount ?? 'Unavailable'}</strong></div>
              {tasks.filter(t => t.status === 'failed').slice(0, 3).map(t => (
                <button key={t.id} type="button" className="ana-defect-btn" onClick={() => selectTask(t.id)}>
                  <span>{t.title}</span>
                  <span>Inspect →</span>
                </button>
              ))}
            </div>
          </details>
        </aside>
      </div>
    </div>
  )
}
