import { useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { projectGroups } from '../state/projects'
import { useAppStore } from '../state/AppStore'
import '../styles/analytics.css'

type RangeKey = '7d' | '14d' | '30d' | 'all'

export function Analytics() {
  const { tasks, agents, auditEvents, system, selectTask, selectAgent } = useAppStore()
  const [range, setRange] = useState<RangeKey>('14d')
  const [hoverDay, setHoverDay] = useState<string | null>(null)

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
    return [...map.values()].sort((a, b) => a.day.localeCompare(b.day))
  }, [windowEvents])

  const completedTasks = tasks.filter(t => t.status === 'completed').length
  const failedTasks = tasks.filter(t => t.status === 'failed').length
  const activeTasks = tasks.filter(t => ['in_progress', 'planning', 'assigned'].includes(t.status)).length
  const completionRate = tasks.length ? Math.round((completedTasks / tasks.length) * 100) : 0
  const meanReliability = agents.length
    ? ((agents.reduce((s, a) => s + (a.performance?.reliabilityScore ?? 0), 0) / agents.length) * 100).toFixed(1)
    : 'Unavailable'
  const inference = system?.autonomousWorker?.inferenceMetrics
  const totalTokens = inference?.recordedInputTokens != null || inference?.recordedOutputTokens != null
    ? ((inference.recordedInputTokens ?? 0) + (inference.recordedOutputTokens ?? 0)).toLocaleString()
    : 'Unavailable'

  const projects = [...projectGroups(tasks).entries()].filter(([id]) => Boolean(id))
  const maxEvents = Math.max(...dailyBuckets.map(b => b.total), 1)
  const inspectedBucket = dailyBuckets.find(b => b.day === hoverDay) ?? dailyBuckets.at(-1)

  return (
    <div className="analytics-page">
      <header className="page-title">
        <div>
          <p className="eyebrow">Observed throughput &amp; historical metrics</p>
          <h1>Analytics</h1>
          <p>Aggregated task completion, event velocity, project progress, and recorded inference telemetry.</p>
        </div>
        <div className="analytics-range-tabs" role="group" aria-label="Time window">
          {(['7d', '14d', '30d', 'all'] as RangeKey[]).map(key => (
            <button key={key} type="button" aria-pressed={range === key} onClick={() => setRange(key)}>
              {key === 'all' ? 'All history' : key.toUpperCase()}
            </button>
          ))}
        </div>
      </header>

      <section className="analytics-kpi-grid" aria-label="Key analytics metrics">
        <div className="analytics-kpi">
          <span>Task Completion Rate</span>
          <strong>{completionRate}%</strong>
          <small>{completedTasks} of {tasks.length} recorded tasks · {failedTasks} failed</small>
        </div>
        <div className="analytics-kpi">
          <span>Active Throughput</span>
          <strong>{activeTasks}</strong>
          <small>{windowEvents.length} recorded events in window</small>
        </div>
        <div className="analytics-kpi">
          <span>Mean Workforce Reliability</span>
          <strong>{meanReliability}{agents.length ? '%' : ''}</strong>
          <small>{agents.length} roster operators indexed</small>
        </div>
        <div className="analytics-kpi">
          <span>Recorded Inference Tokens</span>
          <strong>{totalTokens}</strong>
          <small>$0.00 operating spend · free-tier policy</small>
        </div>
      </section>

      <section className="analytics-main-grid" aria-label="Throughput and project breakdowns">
        <div className="analytics-panel">
          <div className="analytics-panel-head">
            <div>
              <h2>Event &amp; Delivery Velocity</h2>
              <small>Hover any bar to inspect daily completions and review gates</small>
            </div>
            <Link to="/audit" style={{ fontSize: '0.78rem' }}>Full activity log →</Link>
          </div>
          <div className="analytics-chart-wrap">
            {!dailyBuckets.length ? (
              <p className="muted" style={{ margin: '40px 0', textAlign: 'center' }}>No recorded events in selected window.</p>
            ) : (
              <>
                <svg viewBox="0 0 640 200" role="img" aria-label="Daily recorded event activity chart">
                  <defs>
                    <linearGradient id="analyticsBarGrad" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="0%" stopColor="#a78bfa" />
                      <stop offset="100%" stopColor="#5b21b6" />
                    </linearGradient>
                  </defs>
                  {[0.25, 0.5, 0.75, 1].map(frac => (
                    <line
                      key={frac}
                      x1="16"
                      y1={165 - frac * 140}
                      x2="624"
                      y2={165 - frac * 140}
                      stroke="rgba(255,255,255,0.06)"
                      strokeDasharray="3 4"
                    />
                  ))}
                  {dailyBuckets.map((bucket, idx) => {
                    const slotW = 608 / dailyBuckets.length
                    const barW = Math.min(34, Math.max(10, slotW * 0.56))
                    const barH = Math.max(8, Math.round((bucket.total / maxEvents) * 140))
                    const x = Math.round(16 + idx * slotW + (slotW - barW) / 2)
                    const y = 165 - barH
                    return (
                      <g
                        key={bucket.day}
                        className="analytics-bar-col"
                        onMouseEnter={() => setHoverDay(bucket.day)}
                      >
                        <rect x={x} y={y} width={barW} height={barH} rx="5" fill="url(#analyticsBarGrad)" />
                        <text x={x + barW / 2} y="186" textAnchor="middle" fill="#9392aa" fontSize="10">
                          {bucket.day.slice(5)}
                        </text>
                      </g>
                    )
                  })}
                </svg>
                {inspectedBucket && (
                  <div className="analytics-tooltip">
                    <span><strong>{inspectedBucket.day}</strong> · {inspectedBucket.total} events recorded</span>
                    <span>{inspectedBucket.completed} completed · {inspectedBucket.review} review/approval gates</span>
                  </div>
                )}
              </>
            )}
          </div>
        </div>

        <div className="analytics-panel">
          <div className="analytics-panel-head">
            <div>
              <h2>Project Progress Breakdown</h2>
              <small>Confirmed completion ratio per workspace</small>
            </div>
            <Link to="/projects" style={{ fontSize: '0.78rem' }}>Open Projects →</Link>
          </div>
          <div className="analytics-bars">
            {projects.map(([projId, items]) => {
              const done = items.filter(t => t.status === 'completed').length
              const pct = items.length ? Math.round((done / items.length) * 100) : 0
              return (
                <div className="analytics-bar-item" key={projId}>
                  <div className="analytics-bar-label">
                    <span>{projId}</span>
                    <small>{done}/{items.length} done ({pct}%)</small>
                  </div>
                  <div className="analytics-track" aria-hidden="true">
                    <div className="analytics-fill" style={{ width: `${pct}%` }} />
                  </div>
                </div>
              )
            })}
          </div>
        </div>
      </section>

      <section className="analytics-main-grid" aria-label="Agent and inference metrics">
        <div className="analytics-panel">
          <div className="analytics-panel-head">
            <div>
              <h2>Workforce Completion &amp; Accuracy</h2>
              <small>Click an agent to open full operator profile</small>
            </div>
          </div>
          <div className="analytics-bars">
            {agents.slice(0, 8).map(agent => {
              const pct = Math.round((agent.performance?.completionRate ?? 0) * 100)
              return (
                <button
                  key={agent.id}
                  type="button"
                  onClick={() => selectAgent(agent.id)}
                  style={{ background: 'transparent', border: 0, padding: 0, textAlign: 'left', color: 'inherit', display: 'grid', gap: 5 }}
                >
                  <div className="analytics-bar-label">
                    <span>{agent.name} · {agent.role}</span>
                    <small>{pct}% completion</small>
                  </div>
                  <div className="analytics-track" aria-hidden="true">
                    <div className="analytics-fill" style={{ width: `${pct}%` }} />
                  </div>
                </button>
              )
            })}
          </div>
        </div>

        <div className="analytics-panel">
          <div className="analytics-panel-head">
            <div>
              <h2>Native Inference &amp; Recovery Summary</h2>
              <small>Recorded runtime observations (no fabricated estimates)</small>
            </div>
          </div>
          <div className="analytics-bars">
            <div className="analytics-bar-item">
              <div className="analytics-bar-label">
                <span>Recorded Executions</span>
                <small>{inference?.executionCount ?? 'Unavailable'}</small>
              </div>
              <div className="analytics-bar-label">
                <span>Success Rate</span>
                <small>{inference?.successfulExecutionRate != null ? `${(inference.successfulExecutionRate * 100).toFixed(1)}%` : 'Unavailable'}</small>
              </div>
              <div className="analytics-bar-label">
                <span>Mean Recorded Latency</span>
                <small>{inference?.meanRecordedLatencyMs != null ? `${inference.meanRecordedLatencyMs.toFixed(1)} ms` : 'Unavailable'}</small>
              </div>
              <div className="analytics-bar-label">
                <span>Unmeasured Usage Runs</span>
                <small>{inference?.unknownUsageExecutionCount ?? 'Unavailable'}</small>
              </div>
            </div>
            {failedTasks > 0 && (
              <div style={{ marginTop: 8, paddingTop: 10, borderTop: '1px solid var(--line)' }}>
                <small className="muted" style={{ display: 'block', marginBottom: 6 }}>Open defect records</small>
                {tasks.filter(t => t.status === 'failed').slice(0, 3).map(t => (
                  <button key={t.id} type="button" className="secondary" style={{ width: '100%', justifyContent: 'space-between', marginBottom: 6 }} onClick={() => selectTask(t.id)}>
                    <span>{t.title}</span>
                    <span>Inspect →</span>
                  </button>
                ))}
              </div>
            )}
          </div>
        </div>
      </section>
    </div>
  )
}
