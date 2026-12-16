import { useEffect, useId, useMemo, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { ArrowRight, Briefcase, ChevronDown } from 'lucide-react'
import { AgentAvatar } from '../components/AgentAvatar'
import { TaskCreateForm } from '../components/TaskCreateForm'
import { Empty, Progress, Status } from '../components/Status'
import { useAppStore } from '../state/AppStore'
import {
  LANE_COPY,
  OBJECTIVE_LANES,
  businessObjectives,
  filterObjectives,
  formatTimestamp,
  laneCounts,
  objectiveLane,
  participantLabel,
  recordedStatuses,
  sortObjectives,
  type ObjectiveLane,
  type ObjectiveSort,
} from './business-lab/objectives'
import { WorkspaceAtmosphereCanvas } from '../components/WorkspaceAtmosphereCanvas'
import '../styles/business-lab.css'

const MATRIX_COLS = [
  { key: 'queued', label: 'QUEUED', x: 18, color: '#94a3b8' },
  { key: 'planning', label: 'PLANNING', x: 204, color: '#fbbf24' },
  { key: 'execution', label: 'ACTIVE', x: 390, color: '#a78bfa' },
  { key: 'completed', label: 'VERIFIED', x: 576, color: '#34d399' },
] as const

export function BusinessLab() {
  const { tasks, artifacts, agents, runtime, demoPulse, selectTask, selectAgent, loading, error, connection, lastSync, refresh, resyncRequired } = useAppStore()
  const [creating, setCreating] = useState(false)
  const [viewMode, setViewMode] = useState<'studio' | 'matrix'>('studio')
  const [focusedId, setFocusedId] = useState('')
  const [message, setMessage] = useState('')
  const [refreshing, setRefreshing] = useState(false)
  const refreshPending = useRef(false)
  const [query, setQuery] = useState('')
  const [status, setStatus] = useState('')
  const [lane, setLane] = useState<ObjectiveLane | ''>('')
  const [sort, setSort] = useState<ObjectiveSort>('updated-desc')
  const createHeading = useRef<HTMLHeadingElement>(null)
  const searchId = useId()
  const { loadIdentities, identityError, identityLoading } = runtime

  useEffect(() => { void loadIdentities().catch(() => undefined) }, [loadIdentities])
  useEffect(() => { if (creating) createHeading.current?.focus() }, [creating])

  const objectives = useMemo(() => businessObjectives(tasks), [tasks])
  const counts = useMemo(() => laneCounts(tasks), [tasks])
  const statuses = useMemo(() => [...new Set([...recordedStatuses(tasks), ...(status ? [status] : [])])].sort(), [tasks, status])
  const visible = useMemo(
    () => sortObjectives(filterObjectives(tasks, { query, status, lane }), sort),
    [tasks, query, status, lane, sort],
  )
  const lanes = lane ? OBJECTIVE_LANES.filter(item => item === lane) : OBJECTIVE_LANES
  const filtersActive = Boolean(query.trim() || status || lane)
  const artifactCount = (taskId: string) => artifacts.filter(item => item.taskId === taskId).length

  const inspectedVenture = useMemo(
    () => objectives.find(item => item.id === focusedId) ?? visible[0] ?? objectives[0] ?? null,
    [objectives, visible, focusedId],
  )

  const matrixData = useMemo(() => {
    const colOffsets: Record<string, number> = {}
    const rawNodes = objectives.slice(0, 16).map(item => {
      const stage = objectiveLane(item.status)
      const colKey = stage === 'attention' ? 'execution' : stage
      const colMeta = MATRIX_COLS.find(c => c.key === colKey) ?? MATRIX_COLS[0]
      const slot = colOffsets[colKey] ?? 0
      colOffsets[colKey] = slot + 1
      return { item, colMeta, slot }
    })
    const maxSlots = Math.max(3, ...Object.values(colOffsets))
    const rowStep = viewMode === 'matrix' || maxSlots <= 3 ? 54 : Math.max(40, Math.floor(156 / maxSlots))
    const cardH = Math.min(48, rowStep - 6)
    const svgHeight = Math.max(198, 38 + maxSlots * rowStep)
    return {
      svgHeight,
      cardH,
      nodes: rawNodes.map(({ item, colMeta, slot }) => ({
        item,
        colMeta,
        x: colMeta.x,
        y: 34 + slot * rowStep,
      })),
    }
  }, [objectives, viewMode])

  const reducedMotion = typeof window !== 'undefined' && typeof window.matchMedia === 'function'
    ? Boolean(window.matchMedia('(prefers-reduced-motion: reduce)').matches)
    : false
  const isShowcase = Boolean(import.meta.env?.VITE_SHOWCASE)
  const animateFlow = (!isShowcase || Boolean(demoPulse)) && !reducedMotion

  const refreshObjectives = async () => {
    if (refreshPending.current) return
    refreshPending.current = true
    setRefreshing(true)
    try { await refresh() }
    finally { refreshPending.current = false; setRefreshing(false) }
  }

  return (
    <div className="lab-workspace ws-obsidian-shell">
      <WorkspaceAtmosphereCanvas variant="flow" intensity={0.76} />
      <header className="lab-command-bar">
        <div className="lab-bar-left">
          <div>
            <p className="eyebrow">Venture pipeline &amp; zero-capital research</p>
            <h1>Business Lab</h1>
          </div>
          <span className="lab-cap-badge"><i aria-hidden="true" /> $0.00 Revenue · $0.00 Spend Limit</span>
        </div>

        <nav className="lab-view-switch" aria-label="Business Lab studio view">
          <button type="button" className="lab-view-tab" aria-pressed={viewMode === 'studio'} onClick={() => setViewMode('studio')}>
            Studio Split
          </button>
          <button type="button" className="lab-view-tab" aria-pressed={viewMode === 'matrix'} onClick={() => setViewMode('matrix')}>
            Opportunity Matrix
          </button>
        </nav>

        <div className="lab-bar-right">
          <button
            type="button"
            className="secondary"
            disabled={loading || refreshing}
            onClick={() => void refreshObjectives()}
          >
            {loading || refreshing ? 'Refreshing…' : 'Refresh objectives'}
          </button>
          <button
            className="primary"
            type="button"
            aria-expanded={creating}
            aria-controls="lab-create"
            onClick={() => setCreating(value => !value)}
          >
            {creating ? 'Hide objective form' : 'New objective'}
          </button>
        </div>
      </header>

      <div className="lab-workspace-grid">
        <div className="lab-left-stage">
          {objectives.length > 0 && !creating && (
            <section className={`lab-matrix-stage${viewMode === 'matrix' ? ' is-expanded' : ''}`} aria-label="Venture opportunity matrix">
              <div className="lab-stage-head">
                <div className="lab-stage-title">
                  <Briefcase size={15} color="#a78bfa" />
                  <span>Venture Opportunity &amp; Stage Matrix ({objectives.length})</span>
                </div>
                <span className="lab-stage-hint">{counts.completed} verified · {counts.execution} active · Click node to inspect</span>
              </div>

              <div className="lab-matrix-svg-wrap">
                <svg className="lab-matrix-svg" viewBox={`0 0 760 ${matrixData.svgHeight}`} role="img" aria-label="Business objectives priority vs progress scatter chart">
                  <defs>
                    <pattern id="labGrid" width="24" height="24" patternUnits="userSpaceOnUse">
                      <path d="M 24 0 L 0 0 0 24" fill="none" stroke="rgba(255,255,255,0.035)" strokeWidth="1" />
                    </pattern>
                    <filter id="labNodeGlow" x="-20%" y="-20%" width="140%" height="140%">
                      <feGaussianBlur stdDeviation="2.4" result="blur" />
                      <feMerge>
                        <feMergeNode in="blur" />
                        <feMergeNode in="SourceGraphic" />
                      </feMerge>
                    </filter>
                  </defs>
                  <rect width="760" height={matrixData.svgHeight} fill="url(#labGrid)" pointerEvents="none" />

                  {MATRIX_COLS.map(col => (
                    <g key={col.key} pointerEvents="none">
                      <line x1={col.x} y1="30" x2={col.x} y2={matrixData.svgHeight - 6} stroke="rgba(255,255,255,0.06)" strokeDasharray="3 4" />
                      <rect x={col.x} y="5" width="166" height="21" rx="6" fill="rgba(255,255,255,0.03)" stroke="rgba(255,255,255,0.08)" />
                      <circle cx={col.x + 12} cy="15.5" r="3" fill={col.color} />
                      <text x={col.x + 22} y="19" fill="#cbd5e1" fontSize="9.2" fontWeight="650" fontFamily="var(--font-mono)" letterSpacing="0.06em">
                        {col.label}
                      </text>
                    </g>
                  ))}

                  {/* Stage progression guide paths */}
                  {[0, 1, 2].map(idx => {
                    const x1 = MATRIX_COLS[idx]!.x + 166
                    const x2 = MATRIX_COLS[idx + 1]!.x
                    const pathD = `M ${x1} 58 L ${x2} 58`
                    return (
                      <g key={idx} pointerEvents="none">
                        <path d={pathD} fill="none" stroke="rgba(167,139,250,0.34)" strokeWidth="1.2" strokeDasharray="4 3" />
                        {animateFlow && (
                          <circle r="2.2" fill="#a78bfa">
                            <animateMotion dur="2.4s" begin={`${idx * 0.4}s`} repeatCount="indefinite" path={pathD} />
                          </circle>
                        )}
                      </g>
                    )
                  })}

                  {matrixData.nodes.map(({ item, colMeta, x, y }) => {
                    const isSelected = inspectedVenture?.id === item.id
                    const shortTitle = item.title.length > 22 ? `${item.title.slice(0, 20)}…` : item.title
                    const cardH = matrixData.cardH
                    const barY = Math.max(30, cardH - 9.5)
                    return (
                      <g
                        key={item.id}
                        className="lab-matrix-node"
                        transform={`translate(${x} ${y})`}
                        role="button"
                        tabIndex={0}
                        aria-label={`Inspect venture ${item.title}`}
                        onClick={() => setFocusedId(item.id)}
                        onKeyDown={event => {
                          if (event.key === 'Enter' || event.key === ' ') {
                            event.preventDefault()
                            setFocusedId(item.id)
                          }
                        }}
                      >
                        <rect
                          width="166"
                          height={cardH}
                          rx="9"
                          fill={isSelected ? 'rgba(28, 28, 48, 0.98)' : 'rgba(15, 16, 28, 0.94)'}
                          stroke={isSelected ? colMeta.color : 'rgba(255,255,255,0.1)'}
                          strokeWidth={isSelected ? 1.7 : 1}
                          filter={isSelected ? 'url(#labNodeGlow)' : undefined}
                        />
                        <rect width="166" height={cardH} rx="9" fill="transparent" />
                        <circle cx="13" cy="14.5" r="3.2" fill={colMeta.color} />
                        <text x="22" y="17.5" fill="#eef0f6" fontSize="10.4" fontWeight="600" fontFamily="var(--font-sans)">
                          {shortTitle}
                        </text>
                        {cardH >= 42 && (
                          <text x="12" y="30" fill="#8b8fa6" fontSize="8.8" fontFamily="var(--font-mono)">
                            {item.priority} · {item.progress}%
                          </text>
                        )}
                        <rect x="12" y={barY} width="142" height="3" rx="2" fill="rgba(255,255,255,0.08)" />
                        <rect x="12" y={barY} width={Math.max(4, Math.round((item.progress / 100) * 142))} height="3" rx="2" fill={colMeta.color} />
                      </g>
                    )
                  })}
                </svg>
              </div>
            </section>
          )}

          {viewMode === 'studio' && (
            <section className="lab-pipeline-panel" aria-label="Venture objectives pipeline">
              {creating && (
                <section className="lab-create" id="lab-create" aria-labelledby="lab-create-title">
                  <h2 id="lab-create-title" ref={createHeading} tabIndex={-1}>Create a queued objective</h2>
                  <p className="muted" style={{ margin: 0, fontSize: '0.75rem' }}>
                    Title and description are stored on the task. Priority is recorded task priority, not a budget or profitability score.
                  </p>
                  <TaskCreateForm
                    projectId="business-lab"
                    onCreated={(task, warning) => {
                      runtime.setTaskId(task.id)
                      setCreating(false)
                      setFocusedId(task.id)
                      setMessage(`Objective saved and still queued. Open its workspace when you want to prepare a plan.${warning ? ` ${warning}` : ''}`)
                      setLane('')
                      setStatus('')
                      setQuery('')
                    }}
                  />
                </section>
              )}

              {message && <p className="callout success" role="status" style={{ margin: 0 }}>{message}</p>}
              {loading && !objectives.length && <p role="status" style={{ margin: 0 }}>Loading objectives…</p>}
              {error && (
                <p className="callout danger" role="alert" style={{ margin: 0 }}>
                  {error}{objectives.length ? ' Showing the last synchronized objectives, which may be stale.' : ' No objectives are available until synchronization succeeds.'}
                </p>
              )}
              {resyncRequired && !error && <p className="callout warning" role="status" style={{ margin: 0 }}>Control outcome requires reconciliation. Refresh before relying on this list.</p>}
              {identityError && <p className="callout danger" role="alert" style={{ margin: 0 }}>Workforce identities could not be loaded: {identityError}. Assigned names may show unresolved ids.</p>}
              {identityLoading && <p role="status" style={{ margin: 0 }}>Loading workforce identities…</p>}

              <div className="filters lab-toolbar">
                <label htmlFor={searchId}>
                  Search objectives
                  <input id={searchId} value={query} onChange={event => setQuery(event.target.value)} placeholder="Title or description" autoComplete="off" />
                </label>
                <label>
                  Recorded status
                  <select aria-label="Recorded status" value={status} onChange={event => setStatus(event.target.value)}>
                    <option value="">All statuses</option>
                    {statuses.map(item => <option key={item} value={item}>{item.replaceAll('_', ' ')}</option>)}
                  </select>
                </label>
                <label>
                  Sort within stage
                  <select aria-label="Sort objectives" value={sort} onChange={event => setSort(event.target.value as ObjectiveSort)}>
                    <option value="updated-desc">Recently updated</option>
                    <option value="updated-asc">Oldest update</option>
                    <option value="title">Title</option>
                  </select>
                </label>
              </div>

              <div className="lab-summary-row">
                <div className="lab-summary" role="group" aria-label="Objective stages">
                  {OBJECTIVE_LANES.map(item => (
                    <button key={item} type="button" className="lab-chip" aria-pressed={lane === item} onClick={() => setLane(current => current === item ? '' : item)}>
                      {LANE_COPY[item].title}<small>{counts[item]}</small>
                    </button>
                  ))}
                </div>
                <div className="lab-meta" aria-live="polite">
                  <span>Showing {visible.length} of {objectives.length} objectives{artifacts.length ? ` · ${artifacts.length} artifacts in the current snapshot` : ''}</span>
                  {filtersActive && (
                    <button type="button" className="secondary lab-clear" onClick={() => { setQuery(''); setStatus(''); setLane('') }}>
                      Clear filters
                    </button>
                  )}
                </div>
              </div>

              {!loading && !error && !objectives.length && (
                <Empty>Create your first objective. It stays queued until you explicitly prepare and launch its plan.</Empty>
              )}
              {!loading && objectives.length > 0 && !visible.length && (
                <div className="empty lab-empty">No objectives match this search or filter. Clear the filters to see every Business Lab objective.</div>
              )}

              <div className="lab-lanes-scroll">
                {lanes.map(item => {
                  const rows = visible.filter(task => objectiveLane(task.status) === item)
                  if (!rows.length) return null
                  return (
                    <section key={item} className={`lab-lane lab-lane-${item}`} aria-labelledby={`lab-lane-${item}`}>
                      <header>
                        <h2 id={`lab-lane-${item}`}>
                          {LANE_COPY[item].title} <span className="lab-stage">{rows.length}</span>
                        </h2>
                        <p>{LANE_COPY[item].detail}</p>
                      </header>
                      <div className="lab-cards">
                        {rows.map(task => {
                          const participants = task.assignedAgentIds.map(id => participantLabel(id, runtime.identities, agents))
                          const recordedArtifacts = Math.max(task.artifactIds.length, artifactCount(task.id))
                          return (
                            <article
                              className={`lab-card${inspectedVenture?.id === task.id ? ' is-selected' : ''}`}
                              key={task.id}
                              aria-labelledby={`objective-${task.id}`}
                              onClick={() => setFocusedId(task.id)}
                            >
                              <div className="lab-card-top">
                                <h3 id={`objective-${task.id}`}>{task.title}</h3>
                                <div className="lab-card-badges">
                                  <span className="lab-stage">{LANE_COPY[item].title}</span>
                                  <Status value={task.status} />
                                </div>
                              </div>
                              <p>{task.description || 'No description recorded.'}</p>
                              {task.statusMessage && <p>{task.statusMessage}</p>}
                              <Progress value={task.progress} label="Recorded progress" />
                              <div className="lab-facts">
                                <span>Priority {task.priority}</span>
                                <span>Updated {formatTimestamp(task.updatedAt)}</span>
                                <span>{task.result ? 'Result recorded' : 'No result recorded'}</span>
                                <span>{recordedArtifacts === 1 ? '1 recorded artifact' : `${recordedArtifacts} recorded artifacts`}</span>
                              </div>
                              {task.result && <p className="lab-result">{task.result}</p>}
                              {task.error && <p className="callout danger" role="alert">{task.error.code}: {task.error.message}</p>}
                              <p>Participating agents: {participants.length ? participants.join(', ') : 'No agent assigned yet'}</p>
                              <div className="lab-actions">
                                <Link className="secondary" to="/runtime?mode=workspace" onClick={() => runtime.setTaskId(task.id)}>Open objective workspace</Link>
                                <button type="button" className="secondary" onClick={() => selectTask(task.id)}>Inspect task history</button>
                              </div>
                              <p className="muted">Opening the workspace selects this objective. It does not queue a plan or approve execution.</p>
                              {task.correctionOfTaskId && (
                                <p>
                                  Corrected follow-up · <button type="button" className="secondary" onClick={() => selectTask(task.correctionOfTaskId!)}>Inspect original objective</button>
                                </p>
                              )}
                            </article>
                          )
                        })}
                      </div>
                    </section>
                  )
                })}
              </div>
            </section>
          )}
        </div>

        {/* Right Contextual Venture & Financial Boundary Inspector */}
        <aside className="lab-inspector" aria-label="Venture and financial inspector">
          <div className="lab-insp-eyebrow">
            <span>Venture &amp; Capital Inspector</span>
            <span>Zero-Capital Policy</span>
          </div>

          {inspectedVenture ? (
            <>
              <div className="lab-insp-title">{inspectedVenture.title}</div>
              <div className="lab-card-badges">
                <span className="lab-stage">{LANE_COPY[objectiveLane(inspectedVenture.status)].title}</span>
                <Status value={inspectedVenture.status} />
                <span className="lab-stage">Priority {inspectedVenture.priority}</span>
              </div>
              <p className="lab-insp-desc">{inspectedVenture.description || 'No description recorded.'}</p>

              <Progress value={inspectedVenture.progress} label="Recorded progress" />

              {inspectedVenture.assignedAgentIds.length > 0 && (
                <div className="lab-insp-agents">
                  {inspectedVenture.assignedAgentIds.map(id => {
                    const matched = agents.find(a => a.id === id)
                    return (
                      <button
                        type="button"
                        className="lab-agent-pill"
                        key={id}
                        onClick={() => selectAgent(id)}
                        style={{ cursor: 'pointer', color: 'inherit' }}
                      >
                        <AgentAvatar id={id} name={matched?.name ?? id} size="xs" />
                        <span>{participantLabel(id, runtime.identities, agents)}</span>
                      </button>
                    )
                  })}
                </div>
              )}

              <div className="lab-ledger-card">
                <div className="lab-insp-eyebrow" style={{ marginBottom: 2 }}>
                  <span>Actual Financial Ledger</span>
                  <span>Unconnected</span>
                </div>
                <div className="lab-ledger-grid">
                  <div className="lab-ledger-metric">
                    <span>Recorded Revenue</span>
                    <strong>$0.00</strong>
                  </div>
                  <div className="lab-ledger-metric">
                    <span>Allowed Spend Limit</span>
                    <strong>$0.00 / mo</strong>
                  </div>
                </div>
              </div>

              <div className="lab-fin-disclosure">
                <strong>Hypothetical Projection Notice:</strong> Target B2B opportunity notes assume organic zero-capital validation without paid ad spend or paid infrastructure. No real revenue ledger is connected.
              </div>

              <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                <Link
                  className="lab-insp-cta"
                  style={{ flex: 1 }}
                  to={`/runtime?mode=workspace&task=${encodeURIComponent(inspectedVenture.id)}`}
                  onClick={() => runtime.setTaskId(inspectedVenture.id)}
                >
                  <span>Open Objective Workspace</span>
                  <ArrowRight size={14} />
                </Link>
                <button
                  type="button"
                  className="secondary"
                  style={{ minHeight: 36, fontSize: '0.78rem', padding: '6px 12px', borderRadius: 10 }}
                  onClick={() => selectTask(inspectedVenture.id)}
                >
                  Inspect Task
                </button>
              </div>
            </>
          ) : (
            <div className="lab-ledger-card">
              <div className="lab-insp-eyebrow">
                <span>Actual Financial Ledger</span>
                <span>$0.00 Limit</span>
              </div>
              <p className="lab-insp-desc">Select or create a Business Lab objective to inspect hypotheses, assigned identities, and zero-capital constraints.</p>
            </div>
          )}

          <details className="lab-rules-drawer">
            <summary>
              <span>Workspace Rules &amp; Sync</span>
              <ChevronDown size={14} />
            </summary>
            <div className="lab-rules-body">
              <span>Supply facts and desired deliverables. Saving an objective keeps it queued without automatically planning or starting execution.</span>
              <span>
                <Link to="/agents">Manage workforce identities</Link> · <Link to="/runtime?mode=workspace">Planning workspace</Link>
              </span>
              <span className="lab-meta">
                Sync <Status value={connection} />
                {lastSync ? ` · ${formatTimestamp(lastSync)}` : ' · Not synced'}
              </span>
            </div>
          </details>
        </aside>
      </div>
    </div>
  )
}
