import { useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { ArrowRight, ChevronDown, GitBranch } from 'lucide-react'
import { AgentAvatar } from '../components/AgentAvatar'
import { Status } from '../components/Status'
import { useAppStore } from '../state/AppStore'
import { measuredOutbox } from '../state/outbox'
import { isSeededGoal } from '../state/goalProvenance'
import { useSelfImprovementState } from '../state/useSelfImprovementState'
import '../styles/evolution.css'

type FilterKind = 'all' | 'completed' | 'active' | 'proposed'
type RecordKind = 'completed' | 'active' | 'waiting' | 'closed' | 'proposed'

interface EvolutionItem {
  id: string
  kind: RecordKind
  title: string
  detail: string
  evidence: string
  pct: number | null
  source: string
  taskId?: string
  taskStatus?: string
  demonstration?: boolean
  agentIds?: string[]
  artifactCount?: number
  eventCount?: number
}

const ACTIVE_STATUSES = new Set(['planning', 'assigned', 'in_progress', 'under_review', 'revision_requested', 'retrying'])

function recordKind(status: string): RecordKind {
  if (status === 'completed') return 'completed'
  if (ACTIVE_STATUSES.has(status)) return 'active'
  if (status === 'failed' || status === 'cancelled') return 'closed'
  return 'waiting'
}

function recordLabel(item: EvolutionItem) {
  if (item.kind === 'proposed') return 'Proposed · Not Yet Built'
  if (item.kind === 'completed') return 'Completed record'
  if (item.taskStatus === 'failed') return 'Failed record'
  if (item.taskStatus === 'cancelled') return 'Cancelled record'
  if (item.taskStatus === 'queued') return 'Queued record'
  if (item.kind === 'waiting') return 'Waiting record'
  return 'Active record'
}

interface CapabilityTrack {
  id: string
  shortLabel: string
  name: string
  pct: number | null
  detail: string
  basis: string
}

const proposedRoadmap: EvolutionItem[] = [
  {
    id: 'prop-sched',
    kind: 'proposed',
    title: 'Natural-language recurring schedules',
    detail: 'Proposed next milestone: wire cron expression persistence to native worker leases with revocable per-project caps.',
    evidence: 'Proposed objective · Not yet implemented',
    pct: 0,
    source: 'Roadmap proposal',
  },
  {
    id: 'prop-memory',
    kind: 'proposed',
    title: 'Open-source memory engine bridge',
    detail: 'Connect local semantic retrieval and consolidation cleanly behind the Memory graph provenance interface in a future campaign.',
    evidence: 'Deferred to future memory campaign',
    pct: 0,
    source: 'Future integration boundary',
  },
  {
    id: 'prop-host',
    kind: 'proposed',
    title: 'Permanent host & Hyper-V acceptance',
    detail: 'Separate infrastructure campaign for physical host onboarding and production credential enrollment.',
    evidence: 'Out of current remote showcase scope',
    pct: 0,
    source: 'Excluded infrastructure scope',
  },
]

const knownLimitations = [
  {
    id: 'lim-voice',
    title: 'Realtime voice interface intentionally excluded',
    detail: 'Conversation contracts preserve text-first modularity so future speech pipelines can attach without rewriting state.',
  },
  {
    id: 'lim-preview',
    title: 'Remote showcase preview uses read-only fixtures',
    detail: 'Preview deployment displays isolated demonstration telemetry and disables mutating actions cleanly.',
  },
  {
    id: 'lim-billing',
    title: 'Zero paid cloud inference allowed ($0.00 cap)',
    detail: 'Paid billing endpoints remain strictly blocked; only free-tier personal quotas or local host runtime are permitted.',
  },
]

function radarVertex(angleDeg: number, ratio: number, cx = 64, cy = 56, maxR = 38) {
  const rad = ((angleDeg - 90) * Math.PI) / 180
  return {
    x: cx + Math.cos(rad) * maxR * ratio,
    y: cy + Math.sin(rad) * maxR * ratio,
  }
}

export function Evolution() {
  const { tasks = [], agents = [], approvals = [], artifacts = [], auditEvents = [], goals, runtime, system, lastSync, connection, resyncRequired, error, demoPulse, selectTask, selectAgent } = useAppStore()
  const stale = Boolean(error || resyncRequired || (!import.meta.env?.VITE_SHOWCASE && connection && connection !== 'connected'))
  const si = useSelfImprovementState(runtime?.actorId, lastSync, stale)
  const hasBaselines = si.baselinesAvailable ?? (!si.loading && !si.error)
  const hasBacklog = !si.loading && (si.available?.backlog ?? si.authorized)
  const countScope = hasBacklog ? 'Loaded platform and backlog'
    : si.loading ? 'Platform only · loading backlog' : 'Platform only · backlog unavailable'
  const hasCandidates = si.available?.candidates ?? si.authorized
  const refillAdmissions = new Set(si.schedule?.refills?.flatMap(({ selection }) =>
    selection.entry && selection.entry.task_id !== si.schedule?.result?.task_id ? [selection.entry.task_id] : [],
  )).size
  const capacity = si.schedule?.admission_capacity
  // A manual analysis can be newer than the last scheduled capture.
  const analysis = si.baselines.find(item => item.baseline.id === si.schedule?.result?.baseline_id)
  const sources = analysis?.baseline.sources
  const outsideLimits = analysis?.proposals.filter(item =>
    item.priority === 'high' || item.priority === 'critical' || item.risk === 'high',
  ).length
  const [filter, setFilter] = useState<FilterKind>('all')
  const [selectedId, setSelectedId] = useState<string>('')
  const [activeTrackIdx, setActiveTrackIdx] = useState(0)
  const isShowcase = Boolean(import.meta.env?.VITE_SHOWCASE || system?.environment === 'showcase')

  const hasSnapshot = system != null && !stale
  const goalCount = hasSnapshot && goals?.historyLoaded && !goals.loading && !goals.historyError
    ? goals.items.length : null
  const registryLoaded = hasSnapshot && runtime?.identityLoaded && !runtime.identityLoading && !runtime.identityError

  const capabilityTracks = useMemo<CapabilityTrack[]>(() => {
    const observedTasks = tasks.filter(t => !isSeededGoal(t.id))
    const platformTasks = observedTasks.filter(t => t.projectId === 'jarvis-platform')
    const platformDone = platformTasks.filter(t => t.status === 'completed').length
    const platformAvg = platformTasks.length
      ? Math.round(platformTasks.reduce((s, t) => s + (t.progress ?? (t.status === 'completed' ? 100 : 0)), 0) / platformTasks.length)
      : 0

    const allDone = observedTasks.filter(t => t.status === 'completed').length
    const projectsPct = observedTasks.length
      ? Math.round(observedTasks.reduce((s, t) => s + (t.status === 'completed' ? 100 : t.progress ?? 0), 0) / observedTasks.length)
      : 0

    const identities = runtime?.identities ?? []
    const activeIdentities = identities.filter(i => i.lifecycle_state === 'active' && i.is_enabled).length
    const agentAvgRel = agents.length
      ? Math.round((agents.reduce((s, a) => s + (a.performance?.reliabilityScore ?? 0.5), 0) / agents.length) * 100)
      : 0
    const agentsPct = agents.length
      ? Math.min(100, Math.round(agentAvgRel * 0.75 + (activeIdentities > 0 ? 20 : 5)))
      : activeIdentities > 0 ? 60 : 0

    // The failed storage probe also returns zeros. Exclude it from
    // the tab and the aggregate rather than scoring a missing reading.
    const current = !stale && (isShowcase || connection === 'connected')
    const outbox = current ? measuredOutbox(system) : null
    const sysScore = outbox
      ? (outbox.status === 'healthy' ? 40 : outbox.status === 'degraded' ? 20 : 0)
        + 25 + (outbox.schemaCurrent ? 20 : 0)
        + (outbox.emergencyStop === false && outbox.outboxExhaustedCount === 0 ? 15 : 0)
      : null

    const linkedEntities = tasks.length + agents.length + approvals.length + artifacts.length + (goalCount ?? 0)
    const memoryPct = linkedEntities > 0 ? Math.min(68, 28 + Math.round(Math.min(40, linkedEntities * 0.8))) : 0

    const worker = !current || system?.schemaCurrent !== true || system?.databaseHealthy !== true
      || system?.autonomousWorker?.reasonCode === 'autonomous_worker_status_unavailable'
      || system?.autonomousWorker?.reasonCode === 'schema_unavailable' ? undefined : system?.autonomousWorker
    const infRate = worker?.inferenceMetrics?.successfulExecutionRate
    const routingPct = infRate == null ? null : Math.min(100, Math.round(infRate * 100))

    return [
      {
        id: 'home',
        shortLabel: 'HOME AI',
        name: 'Conversational AI OS',
        pct: hasSnapshot ? Math.min(100, platformAvg) : null,
        detail: hasSnapshot
          ? `${goalCount == null ? 'Goal history unavailable' : `${goalCount} loaded goals`} · ${platformDone}/${platformTasks.length} platform tasks completed`
          : 'Workspace snapshot unavailable',
        basis: isShowcase ? 'Showcase snapshot' : 'Derived from platform task progress',
      },
      {
        id: 'projects',
        shortLabel: 'PROJECTS',
        name: 'Projects Studio',
        pct: hasSnapshot ? Math.min(100, projectsPct) : null,
        detail: !hasSnapshot ? 'Workspace snapshot unavailable' : `${allDone}/${observedTasks.length} tasks completed across ${new Set(observedTasks.map(t => t.projectId).filter(Boolean)).size} project(s)`,
        basis: isShowcase ? 'Showcase snapshot' : 'Derived from task progress',
      },
      {
        id: 'workforce',
        shortLabel: 'AGENTS',
        name: 'Workforce Mesh',
        pct: registryLoaded ? agentsPct : null,
        detail: registryLoaded
          ? `${activeIdentities} active runtime identities · ${agents.length} demonstration agents`
          : 'Runtime identities unavailable',
        basis: isShowcase ? 'Showcase snapshot' : 'Derived from registry & roster',
      },
      {
        id: 'system',
        shortLabel: 'SYSTEM',
        name: 'Outbox & Recovery',
        pct: sysScore,
        detail: outbox
          ? `Backend ${outbox.status} · DB healthy · Outbox ${outbox.outboxPendingCount} pending · ${outbox.outboxExhaustedCount} exhausted`
          : 'Outbox measurement unavailable. Check workspace sync and database connectivity.',
        basis: isShowcase ? 'Showcase snapshot' : outbox ? 'Derived from system health' : 'System snapshot unavailable',
      },
      {
        id: 'memory',
        shortLabel: 'MEMORY',
        name: 'Knowledge Graph',
        pct: hasSnapshot ? memoryPct : null,
        detail: hasSnapshot ? `${linkedEntities} loaded records · Projected (no vector DB connected yet)` : 'Workspace snapshot unavailable',
        basis: 'Projection from loaded records',
      },
      {
        id: 'routing',
        shortLabel: 'ROUTING',
        name: 'Zero-Cost Router',
        pct: routingPct,
        detail: worker ? `Provider ${worker.providerReady ? 'configured' : 'not configured'} · ${infRate != null ? `${routingPct}% recorded execution success` : 'No execution rate reported'}. Verify role qualification and remaining capacity separately.` : 'Worker telemetry unavailable',
        basis: isShowcase ? 'Showcase snapshot' : 'Derived from worker & inference metrics',
      },
    ]
  }, [tasks, hasSnapshot, goalCount, registryLoaded, agents, runtime?.identities, system, approvals.length, artifacts.length, isShowcase, stale, connection])

  const confirmedItems = useMemo<EvolutionItem[]>(() => {
    const platformTasks = tasks.filter(t => t.projectId === 'jarvis-platform')
    const seenTaskIds = new Set<string>()
    // Task artifact IDs can reference the very same loaded rows. Count
    // distinct evidence available for inspection, once per task.
    const loadedArtifacts = (taskId: string) =>
      new Set(artifacts.filter(item => item.taskId === taskId).map(item => item.id)).size
    const mapped: EvolutionItem[] = platformTasks.map(task => {
      seenTaskIds.add(task.id)
      return {
        id: `task-${task.id}`,
        kind: recordKind(task.status),
        title: task.title,
        detail: task.result ?? task.description,
        evidence: `Saved task record · ${task.status.replaceAll('_', ' ')} (${task.progress ?? 0}%)`,
        pct: task.progress ?? (task.status === 'completed' ? 100 : 0),
        source: 'Native jarvis-platform task record',
        taskId: task.id,
        taskStatus: task.status,
        demonstration: isShowcase || isSeededGoal(task.id),
        agentIds: task.assignedAgentIds ?? [],
        artifactCount: loadedArtifacts(task.id),
        eventCount: auditEvents.filter(e => e.taskId === task.id).length,
      }
    })
    for (const item of hasBacklog ? si.backlog : []) {
      if (seenTaskIds.has(item.entry.task_id)) continue
      seenTaskIds.add(item.entry.task_id)
      const linked = tasks.find(t => t.id === item.entry.task_id)
      mapped.push({
        id: `si-${item.entry.id}`,
        kind: recordKind(item.task_status),
        title: linked?.title ?? `Improvement backlog ${item.entry.work_kind.replaceAll('_', ' ')}`,
        detail: linked?.description ?? `Admitted self-improvement backlog item (${item.entry.priority} priority) from baseline ${item.entry.baseline_id.slice(0, 10)}.`,
        evidence: `Backlog task record · ${item.task_status.replaceAll('_', ' ')}`,
        // The schedule and task snapshots refresh independently.
        pct: linked?.status === item.task_status ? linked.progress ?? null : null,
        source: 'Self-improvement backlog API',
        taskId: item.entry.task_id,
        taskStatus: item.task_status,
        demonstration: isShowcase || isSeededGoal(item.entry.task_id),
        agentIds: linked?.assignedAgentIds ?? [],
        artifactCount: loadedArtifacts(item.entry.task_id),
        eventCount: auditEvents.filter(e => e.taskId === item.entry.task_id).length,
      })
    }
    return mapped
  }, [tasks, hasBacklog, si.backlog, artifacts, auditEvents, isShowcase])

  const dynamicProposals = useMemo<EvolutionItem[]>(() => {
    const fromBaselines: EvolutionItem[] = (si.baselines[0]?.proposals ?? []).slice(0, 2).map(prop => ({
      id: `prop-si-${prop.id}`,
      kind: 'proposed',
      title: prop.change_description.slice(0, 64),
      detail: `${prop.change_description} Expected effect: ${prop.expected_effect}`,
      evidence: `Baseline proposal · ${prop.status.replaceAll('_', ' ')} (${prop.risk} risk)`,
      pct: 0,
      source: `Self-improvement baseline (${prop.target_subsystem})`,
    }))
    return [...fromBaselines, ...proposedRoadmap]
  }, [si.baselines])

  const allItems = useMemo(() => [...confirmedItems, ...dynamicProposals], [confirmedItems, dynamicProposals])
  const completedStage = confirmedItems.filter(i => i.kind === 'completed').slice(0, 3)
  const activeStage = [
    ...confirmedItems.filter(i => i.kind === 'active'),
    ...confirmedItems.filter(i => i.kind === 'waiting'),
    ...confirmedItems.filter(i => i.kind === 'closed'),
  ].slice(0, 3)
  const proposedStage = dynamicProposals.slice(0, 3)

  const stageItems = useMemo(
    () => [...completedStage, ...activeStage, ...proposedStage],
    [completedStage, activeStage, proposedStage],
  )

  const selectedItem = allItems.find(i => i.id === selectedId) ?? activeStage[0] ?? stageItems[0]
  const completedCount = confirmedItems.filter(i => !i.demonstration && i.kind === 'completed').length
  const activeCount = confirmedItems.filter(i => !i.demonstration && i.kind === 'active').length
  const activeTrack = capabilityTracks[activeTrackIdx] ?? capabilityTracks[0]!
  const scores = capabilityTracks.flatMap(track => track.pct == null ? [] : [track.pct])
  const avgMaturity = scores.length ? Math.round(scores.reduce((sum, value) => sum + value, 0) / scores.length) : null

  const radarPolygon = scores.length !== capabilityTracks.length ? null : scores
    .map((score, idx) => {
      const pt = radarVertex(idx * 60, score / 100)
      return `${pt.x.toFixed(1)},${pt.y.toFixed(1)}`
    })
    .join(' ')

  const animateFlow = !isShowcase || Boolean(demoPulse)

  function nodePositions(count: number, colX: number) {
    const startY = count === 1 ? 136 : count === 2 ? 92 : 52
    const stepY = count === 2 ? 96 : 82
    return Array.from({ length: count }, (_, idx) => ({ x: colX, y: startY + idx * stepY }))
  }

  const col1Pos = nodePositions(completedStage.length, 24)
  const col2Pos = nodePositions(activeStage.length, 294)
  const col3Pos = nodePositions(proposedStage.length, 564)

  const isDimmed = (kind: EvolutionItem['kind']) => filter !== 'all' && filter !== kind

  return (
    <div className="evolution-workspace">
      <header className="evo-command-bar">
        <div className="evo-bar-left">
          <div>
            <p className="eyebrow">System development &amp; capability growth</p>
            <h1>Evolution</h1>
          </div>
        </div>

        <nav className="evo-tabs" aria-label="Filter evolution records">
          {(['all', 'completed', 'active', 'proposed'] as FilterKind[]).map(kind => (
            <button key={kind} type="button" aria-pressed={filter === kind} onClick={() => setFilter(kind)}>
              {kind === 'all' ? 'All' : kind[0]!.toUpperCase() + kind.slice(1)}
            </button>
          ))}
        </nav>

        <div className="evo-bar-right">
          <span className="evo-chip">
            {isShowcase ? 'Demonstration records' : !hasSnapshot ? 'Record counts unavailable' : <>
              <span>{completedCount} completed records · {activeCount} active</span>
              <small>{countScope}</small>
            </>}
          </span>
          <Link to="/projects?id=jarvis-platform" className="evo-project-link">Platform →</Link>
        </div>
      </header>

      <div className="evo-workspace-grid">
        <div className="evo-left-stage">
          <section className="evo-dag-stage" aria-label="Capability and milestone trajectory graph">
            <div className="evo-dag-head">
              <div className="evo-dag-head-title">
                <GitBranch size={15} color="#a78bfa" />
                <span>Capability &amp; Milestone Trajectory</span>
              </div>
              <div className="evo-dag-legend">
                <span><i style={{ background: '#34d399' }} /> Completed records</span>
                <span><i style={{ background: '#a78bfa' }} /> Other task records</span>
                <span><i style={{ border: '1.5px dashed #fbbf24', background: 'transparent' }} /> Proposed horizon</span>
              </div>
            </div>

            <div className="evo-dag-svg-wrap">
              <svg className="evo-dag-svg" viewBox="0 0 820 302" role="img" aria-label="Interactive Jarvis system evolution trajectory">
                <defs>
                  <pattern id="evoGrid" width="24" height="24" patternUnits="userSpaceOnUse">
                    <path d="M 24 0 L 0 0 0 24" fill="none" stroke="rgba(255,255,255,0.035)" strokeWidth="1" />
                  </pattern>
                </defs>
                <rect width="820" height="302" fill="url(#evoGrid)" pointerEvents="none" />

                {/* Column Header Pills */}
                {[
                  { x: 24, label: 'COMPLETED RECORDS', accent: '#34d399' },
                  { x: 294, label: 'OTHER TASK RECORDS', accent: '#a78bfa' },
                  { x: 564, label: 'PROPOSED NEXT HORIZON', accent: '#fbbf24' },
                ].map(hdr => (
                  <g key={hdr.label} transform={`translate(${hdr.x} 8)`} pointerEvents="none">
                    <rect width="230" height="26" rx="8" fill="rgba(255,255,255,0.03)" stroke="rgba(255,255,255,0.08)" />
                    <circle cx="14" cy="13" r="3.5" fill={hdr.accent} />
                    <text x="25" y="16.5" fill="#cbd5e1" fontSize="9.8" fontWeight="650" letterSpacing="0.06em" fontFamily="var(--font-mono)">
                      {hdr.label}
                    </text>
                  </g>
                ))}

                {/* Dependency Bezier Edges: Verified -> Active */}
                {col1Pos.map((p1, i) =>
                  col2Pos.map((p2, j) => {
                    const fromY = p1.y + 32
                    const toY = p2.y + 32
                    const pathD = `M ${p1.x + 230} ${fromY} C ${p1.x + 264} ${fromY}, ${p2.x - 34} ${toY}, ${p2.x} ${toY}`
                    const isHot = (i === j || i === 0) && (filter === 'all' || filter === 'completed' || filter === 'active')
                    return (
                      <g key={`v-a-${i}-${j}`} pointerEvents="none">
                        <path d={pathD} fill="none" stroke={isHot ? '#34d399' : 'rgba(255,255,255,0.12)'} strokeWidth={isHot ? 1.5 : 0.9} strokeOpacity={isHot ? 0.52 : 0.2} />
                        {isHot && animateFlow && i === j && (
                          <circle r="2.5" fill="#34d399">
                            <animateMotion dur="2.6s" begin={`${i * 0.4}s`} repeatCount="indefinite" path={pathD} />
                          </circle>
                        )}
                      </g>
                    )
                  }),
                )}

                {/* Dependency Bezier Edges: Active -> Proposed (Dashed!) */}
                {col2Pos.map((p2, i) =>
                  col3Pos.map((p3, j) => {
                    const fromY = p2.y + 32
                    const toY = p3.y + 32
                    const pathD = `M ${p2.x + 230} ${fromY} C ${p2.x + 264} ${fromY}, ${p3.x - 34} ${toY}, ${p3.x} ${toY}`
                    const isHot = i === j && (filter === 'all' || filter === 'proposed')
                    return (
                      <path
                        key={`a-p-${i}-${j}`}
                        d={pathD}
                        fill="none"
                        stroke={isHot ? '#a78bfa' : 'rgba(255,255,255,0.12)'}
                        strokeWidth={isHot ? 1.4 : 0.9}
                        strokeOpacity={isHot ? 0.56 : 0.18}
                        strokeDasharray="4 4"
                        pointerEvents="none"
                      />
                    )
                  }),
                )}

                {/* Render Stage Nodes */}
                {[
                  ...completedStage.map((item, idx) => ({ item, pos: col1Pos[idx]! })),
                  ...activeStage.map((item, idx) => ({ item, pos: col2Pos[idx]! })),
                  ...proposedStage.map((item, idx) => ({ item, pos: col3Pos[idx]! })),
                ].map(({ item, pos }) => {
                  const isSelected = selectedItem?.id === item.id
                  const accent = item.kind === 'completed' ? '#34d399' : item.kind === 'proposed' ? '#fbbf24' : '#a78bfa'
                  const shortTitle = item.title.length > 26 ? `${item.title.slice(0, 24)}…` : item.title
                  const progress = item.pct == null ? 'Unavailable' : `${item.pct}%`
                  const subText = item.kind === 'proposed' ? 'Proposed · Not built' : `${progress} · ${item.taskStatus?.replaceAll('_', ' ') ?? item.kind}`
                  return (
                    <g
                      key={item.id}
                      className={`evo-node-group${isDimmed(item.kind) ? ' is-dimmed' : ''}`}
                      transform={`translate(${pos.x} ${pos.y})`}
                      role="button"
                      tabIndex={0}
                      aria-label={`Inspect evolution milestone ${item.title}`}
                      onClick={() => setSelectedId(item.id)}
                      onKeyDown={event => {
                        if (event.key === 'Enter' || event.key === ' ') {
                          event.preventDefault()
                          setSelectedId(item.id)
                        }
                      }}
                    >
                      <rect
                        width="230"
                        height="64"
                        rx="12"
                        fill={isSelected ? 'rgba(28, 28, 48, 0.98)' : 'rgba(15, 16, 28, 0.94)'}
                        stroke={isSelected ? accent : 'rgba(255,255,255,0.11)'}
                        strokeWidth={isSelected ? 1.8 : 1}
                        strokeDasharray={item.kind === 'proposed' ? '5 4' : undefined}
                      />
                      <rect width="230" height="64" rx="12" fill="transparent" />

                      {/* Status/Progress Mini Ring */}
                      <g transform="translate(27 32)">
                        <circle r="15" fill="none" stroke="rgba(255,255,255,0.08)" strokeWidth="3.2" strokeDasharray={item.kind === 'proposed' ? '3 3' : undefined} />
                        {item.kind !== 'proposed' && item.pct != null && (
                          <circle
                            r="15"
                            fill="none"
                            stroke={accent}
                            strokeWidth="3.2"
                            strokeLinecap="round"
                            pathLength="100"
                            strokeDasharray={`${item.pct} 100`}
                            transform="rotate(-90)"
                          />
                        )}
                        <text x="0" y="3.5" textAnchor="middle" fill="#eef0f6" fontSize="8.8" fontWeight="700" fontFamily="var(--font-mono)">
                          {item.kind === 'proposed' ? 'PLAN' : item.pct == null ? '—' : progress}
                        </text>
                      </g>

                      <text x="52" y="28" fill="#eef0f6" fontSize="11.5" fontWeight="600" fontFamily="var(--font-sans)">
                        {shortTitle}
                      </text>
                      <text x="52" y="45" fill={accent} fontSize="10" fontFamily="var(--font-mono)">
                        {subText}
                      </text>
                    </g>
                  )
                })}
              </svg>
            </div>
          </section>

          {/* Bottom Hexagon Capability Maturity Radar & Subsystem Breakdown */}
          <section className="evo-bottom-strip" aria-label="Capability maturity matrix">
            <div className="evo-radar-card">
              <svg className="evo-radar-svg" viewBox="0 0 128 112" role="img" aria-label="6-axis capability maturity radar">
                {[0.35, 0.68, 1].map(scale => (
                  <polygon
                    key={scale}
                    points={capabilityTracks.map((_, idx) => {
                      const pt = radarVertex(idx * 60, scale)
                      return `${pt.x.toFixed(1)},${pt.y.toFixed(1)}`
                    }).join(' ')}
                    fill="none"
                    stroke="rgba(255,255,255,0.08)"
                    strokeWidth="0.9"
                  />
                ))}
                {capabilityTracks.map((_, idx) => {
                  const pt = radarVertex(idx * 60, 1)
                  return <line key={idx} x1="64" y1="56" x2={pt.x} y2={pt.y} stroke="rgba(255,255,255,0.07)" strokeWidth="0.8" />
                })}
                {radarPolygon && <polygon points={radarPolygon} fill="rgba(139, 92, 246, 0.25)" stroke="#a78bfa" strokeWidth="1.6" />}
                {capabilityTracks.map((track, idx) => {
                  if (track.pct == null) return null
                  const pt = radarVertex(idx * 60, track.pct / 100)
                  const isHot = idx === activeTrackIdx
                  return (
                    <circle
                      key={track.id}
                      cx={pt.x}
                      cy={pt.y}
                      r={isHot ? 4 : 2.6}
                      fill={isHot ? '#34d399' : '#c4b5fd'}
                      style={{ cursor: 'pointer' }}
                      onClick={() => setActiveTrackIdx(idx)}
                    />
                  )
                })}
              </svg>
              <div className="evo-radar-summary">
                <span>Activity estimate</span>
                <strong>{avgMaturity == null ? 'Unavailable' : `${avgMaturity}%`}</strong>
                <small>{isShowcase ? 'Showcase snapshot' : 'Illustrative estimate'} across {scores.length} of {capabilityTracks.length} subsystems</small>
              </div>
            </div>

            <div className="evo-cap-detail-card">
              <div className="evo-cap-pills-row" role="tablist" aria-label="Capability subsystem selector">
                {capabilityTracks.map((track, idx) => (
                  <button
                    key={track.id}
                    type="button"
                    role="tab"
                    aria-selected={idx === activeTrackIdx}
                    className={`evo-cap-pill${idx === activeTrackIdx ? ' is-active' : ''}`}
                    onClick={() => setActiveTrackIdx(idx)}
                  >
                    {track.shortLabel} · {track.pct == null ? 'Unavailable' : `${track.pct}%`}
                  </button>
                ))}
              </div>
              <div className="evo-cap-active-row">
                <strong>{activeTrack.name}</strong>
                <span>{activeTrack.pct == null ? 'No rate reported' : `${activeTrack.pct}%`} · {activeTrack.basis}</span>
              </div>
              {activeTrack.pct != null && <div className="evo-cap-track" aria-hidden="true">
                <div className="evo-cap-fill" style={{ width: `${activeTrack.pct}%` }} />
              </div>}
              <p className="evo-cap-desc">{activeTrack.detail}</p>
            </div>
          </section>
        </div>

        {/* Right Contextual Milestone & Evidence Inspector */}
        <aside className="evo-inspector" aria-label="Milestone and evidence inspector">
          <div className="evo-insp-eyebrow">
            <span>Milestone Inspector</span>
            <span>{system?.environment ?? 'preview'}</span>
          </div>

          {selectedItem && (
            <>
              <h2 className="evo-insp-title">{selectedItem.title}</h2>
              <div className="evo-insp-badges">
                <span className={`evo-origin-tag is-${selectedItem.kind === 'completed' ? 'verified' : selectedItem.kind === 'proposed' ? 'proposed' : 'active'}`}>
                  {recordLabel(selectedItem)}
                </span>
                <Status
                  value={selectedItem.taskStatus ?? (selectedItem.kind === 'proposed' ? 'queued' : selectedItem.kind === 'completed' ? 'completed' : 'in_progress')}
                />
              </div>

              <p className="evo-insp-detail">{selectedItem.detail}</p>
              {selectedItem.demonstration && <p className="muted">Demonstration record</p>}
              {selectedItem.kind === 'completed' && !selectedItem.demonstration && (
                <p className="muted">Saved task evidence may include demonstration results. Inspect the native task to verify model execution.</p>
              )}

              <div className="evo-evidence-card">
                <div className="evo-kv-row"><span>Evidence</span><strong>{selectedItem.evidence}</strong></div>
                <div className="evo-kv-row"><span>Source</span><strong>{selectedItem.source}</strong></div>
                <div className="evo-kv-row"><span>Completion</span><strong>{selectedItem.kind === 'proposed' ? 'Unstarted' : selectedItem.pct == null ? 'Unavailable' : `${selectedItem.pct}%`}</strong></div>
                {selectedItem.taskId && (
                  <div className="evo-kv-row">
                    <span>Loaded evidence</span>
                    <strong>{selectedItem.artifactCount ?? 0} {selectedItem.artifactCount === 1 ? 'artifact' : 'artifacts'} · {selectedItem.eventCount ?? 0} audit {selectedItem.eventCount === 1 ? 'event' : 'events'}</strong>
                  </div>
                )}
                <div className="evo-kv-row"><span>Cost policy</span><strong>$0.00 / mo ceiling</strong></div>
              </div>

              {selectedItem.agentIds && selectedItem.agentIds.length > 0 && (
                <div className="evo-agent-row" aria-label="Assigned operators">
                  {selectedItem.agentIds.map(aid => {
                    const ag = agents.find(a => a.id === aid)
                    return (
                      <button
                        key={aid}
                        type="button"
                        className="evo-agent-chip"
                        onClick={() => selectAgent?.(aid)}
                      >
                        <AgentAvatar id={aid} name={ag?.name ?? aid} size="xs" />
                        <span>{ag?.name ?? aid}</span>
                      </button>
                    )
                  })}
                </div>
              )}

              {selectedItem.taskId && (
                <div className="evo-cta-stack">
                  <button type="button" className="evo-task-cta" onClick={() => selectTask(selectedItem.taskId!)}>
                    <span>Inspect Native Task</span>
                    <ArrowRight size={14} />
                  </button>
                  <Link to="/projects?id=jarvis-platform" className="evo-secondary-cta">
                    Open Platform Project →
                  </Link>
                </div>
              )}
            </>
          )}

          <details className="evo-boundaries-drawer">
            <summary>
              <span>Self-Improvement Engine ({hasBaselines ? `${si.baselines.length} baselines` : 'Baselines unavailable'} · {hasCandidates ? `${si.candidates.length} candidates` : 'Candidates unavailable'})</span>
              <ChevronDown size={14} />
            </summary>
            <div className="evo-boundaries-list">
              {stale && <small role="status">Scheduler readings are unavailable until workspace sync recovers.</small>}
              {runtime?.actorId && <button type="button" className="link-button" disabled={si.loading || stale} onClick={() => void si.refresh()}>Refresh schedule</button>}
              {si.loading && <small className="muted">Querying /api/self-improvement endpoints…</small>}
              {si.error && <small className="muted">Backend baselines unavailable: {si.error}</small>}
              <div className="evo-kv-row"><span>Baselines loaded</span><strong>{hasBaselines ? si.baselines.length : 'Unavailable'}</strong></div>
              <div className="evo-kv-row"><span>Admitted backlog loaded</span><strong>{hasBacklog ? si.backlog.length : 'Unavailable'}</strong></div>
              <div className="evo-kv-row"><span>Unselected candidates loaded</span><strong>{hasCandidates ? si.candidates.length : 'Unavailable'}</strong></div>
              <div className="evo-kv-row">
                <span>Refill scheduler</span>
                <strong>{si.schedule ? (si.schedule.enabled ? `Enabled (${si.schedule.interval_seconds}s)` : 'Disabled') : (runtime?.actorId ? 'Unavailable' : 'Select identity')}</strong>
              </div>
              {si.schedule?.enabled && !si.schedule.auto_admit && <small>Automatic admission is disabled.</small>}
              {si.schedule?.enabled && si.schedule.auto_admit && (
                <div>
                  {capacity && si.observedAt && <small>Schedule received {new Date(si.observedAt).toLocaleString()}</small>}
                  {capacity && si.schedule.maximum_active_tasks != null
                    ? <p>{capacity.work_slots_used} of {si.schedule.maximum_active_tasks} work slots occupied</p>
                    : <small>Work slot measurements unavailable.</small>}
                  {capacity?.drafts_pending_review != null && si.schedule.maximum_review_pending_drafts != null && (
                    <p>{capacity.drafts_pending_review} of {si.schedule.maximum_review_pending_drafts} draft review slots occupied</p>
                  )}
                  {capacity?.blocker === 'draft_limit' && <small>Draft review limit reached. Review pending drafts before admitting more work.</small>}
                  {capacity?.blocker === 'work_limit' && <small>Work limit reached. Active or retryable tasks hold the available slots.</small>}
                  {si.schedule.pending_refill && <p>Refill {si.schedule.pending_refill.ordinal} awaits a recorded outcome.</p>}
                </div>
              )}
              {si.schedule?.result && (
                <div className="evo-kv-row">
                  <span>Initial schedule outcome</span>
                  <strong>{si.schedule.result.outcome}</strong>
                </div>
              )}
              {si.schedule?.result && (
                analysis ? (
                  <div>
                    <div className="evo-kv-row">
                      <span>Scheduled proposals</span>
                      <strong>{analysis.proposals.filter(item => item.status === 'needs_evidence').length} awaiting evidence · {analysis.proposals.filter(item => item.experiment != null).length} proposed experiments</strong>
                    </div>
                    {sources?.some(source => source.repo_sha === 'unknown')
                      ? <small>Source revision is unknown. The scheduled baseline alone cannot establish which code produced these observations.</small>
                      : !sources?.length || sources.some(source => !source.complete || source.repo_sha !== analysis.baseline.repo_sha)
                        ? <small>Source evidence is incomplete or differs from the scheduled revision.</small>
                        : null}
                    {Boolean(outsideLimits) && <p>{outsideLimits} outside standing priority or risk limits.</p>}
                    <small>Exact paths and independent review still determine which changes can proceed.</small>
                  </div>
                ) : <small>Scheduled analysis is outside the loaded records or unavailable.</small>
              )}
              {si.schedule?.result?.outcome === 'blocked' && (
                <small>The initial cycle reported a planning or admission blocker.</small>
              )}
              {refillAdmissions > 0 && (
                <div className="evo-kv-row">
                  <span>Recorded refill admissions</span>
                  <strong>{refillAdmissions}</strong>
                </div>
              )}
              {si.baselines[0]?.baseline.missing_metrics.length ? (
                <small className="muted">
                  Latest loaded baseline lacks {si.baselines[0].baseline.missing_metrics.join(', ')}
                </small>
              ) : null}
            </div>
          </details>

          <details className="evo-boundaries-drawer">
            <summary>
              <span>Known Boundaries &amp; Exclusions ({knownLimitations.length})</span>
              <ChevronDown size={14} />
            </summary>
            <div className="evo-boundaries-list">
              {knownLimitations.map(limit => (
                <div className="evo-boundary-item" key={limit.id}>
                  <strong>{limit.title}</strong>
                  <small>{limit.detail}</small>
                </div>
              ))}
            </div>
          </details>
        </aside>
      </div>
    </div>
  )
}
