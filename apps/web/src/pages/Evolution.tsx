import { useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { ArrowRight, ChevronDown, GitBranch } from 'lucide-react'
import { AgentAvatar } from '../components/AgentAvatar'
import { Status } from '../components/Status'
import { WorkspaceAtmosphereCanvas } from '../components/WorkspaceAtmosphereCanvas'
import { useAppStore } from '../state/AppStore'
import { useSelfImprovementState } from '../state/useSelfImprovementState'
import '../styles/evolution.css'

type FilterKind = 'all' | 'completed' | 'active' | 'proposed'

interface EvolutionItem {
  id: string
  kind: 'completed' | 'active' | 'proposed'
  title: string
  detail: string
  evidence: string
  pct: number
  source: string
  taskId?: string
  agentIds?: string[]
  artifactCount?: number
  eventCount?: number
}

interface CapabilityTrack {
  id: string
  shortLabel: string
  name: string
  pct: number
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
  const { tasks = [], agents = [], approvals = [], artifacts = [], auditEvents = [], goals, runtime, system, demoPulse, selectTask, selectAgent } = useAppStore()
  const si = useSelfImprovementState(runtime?.actorId)
  const [filter, setFilter] = useState<FilterKind>('all')
  const [selectedId, setSelectedId] = useState<string>('')
  const [hoveredId, setHoveredId] = useState<string | null>(null)
  const [activeTrackIdx, setActiveTrackIdx] = useState(0)
  const isShowcase = Boolean(import.meta.env?.VITE_SHOWCASE)
  const reducedMotion = typeof window !== 'undefined' && typeof window.matchMedia === 'function'
    ? Boolean(window.matchMedia('(prefers-reduced-motion: reduce)').matches)
    : false

  const capabilityTracks = useMemo<CapabilityTrack[]>(() => {
    const platformTasks = tasks.filter(t => t.projectId === 'jarvis-platform')
    const platformDone = platformTasks.filter(t => t.status === 'completed').length
    const platformAvg = platformTasks.length
      ? Math.round(platformTasks.reduce((s, t) => s + (t.progress ?? (t.status === 'completed' ? 100 : 0)), 0) / platformTasks.length)
      : (goals?.items?.length ? 65 : 40)

    const allDone = tasks.filter(t => t.status === 'completed').length
    const projectsPct = tasks.length
      ? Math.round(tasks.reduce((s, t) => s + (t.status === 'completed' ? 100 : Math.max(15, t.progress ?? 0)), 0) / tasks.length)
      : 0

    const identities = runtime?.identities ?? []
    const activeIdentities = identities.filter(i => i.lifecycle_state === 'active' && i.is_enabled).length
    const agentAvgRel = agents.length
      ? Math.round((agents.reduce((s, a) => s + (a.performance?.reliabilityScore ?? 0.5), 0) / agents.length) * 100)
      : 0
    const agentsPct = agents.length
      ? Math.min(100, Math.round(agentAvgRel * 0.75 + (activeIdentities > 0 ? 20 : 5)))
      : activeIdentities > 0 ? 60 : 0

    let sysScore = 0
    if (system) {
      if (system.status === 'healthy') sysScore += 40
      else if (system.status === 'degraded') sysScore += 20
      if (system.databaseHealthy) sysScore += 25
      if (system.schemaCurrent) sysScore += 20
      if (!system.emergencyStop && !system.outboxExhaustedCount) sysScore += 15
    }

    const linkedEntities = tasks.length + agents.length + approvals.length + artifacts.length + (goals?.items?.length ?? 0)
    const memoryPct = linkedEntities > 0 ? Math.min(68, 28 + Math.round(Math.min(40, linkedEntities * 0.8))) : 0

    const worker = system?.autonomousWorker
    const infRate = worker?.inferenceMetrics?.successfulExecutionRate
    let routingPct = 35
    if (worker?.providerReady) routingPct += 30
    if (worker?.enabled) routingPct += 10
    if (infRate != null) routingPct += Math.round(infRate * 25)
    else if (!system) routingPct = 0

    return [
      {
        id: 'home',
        shortLabel: 'HOME AI',
        name: 'Conversational AI OS',
        pct: Math.min(100, platformAvg),
        detail: `${goals?.items?.length ?? 0} conversations · ${platformDone}/${platformTasks.length} platform tasks completed`,
        basis: isShowcase ? 'Showcase snapshot' : 'Derived from goals & platform tasks',
      },
      {
        id: 'projects',
        shortLabel: 'PROJECTS',
        name: 'Projects Studio',
        pct: Math.min(100, projectsPct),
        detail: `${allDone}/${tasks.length} tasks completed across ${new Set(tasks.map(t => t.projectId).filter(Boolean)).size} project(s)`,
        basis: isShowcase ? 'Showcase snapshot' : 'Derived from task progress',
      },
      {
        id: 'workforce',
        shortLabel: 'AGENTS',
        name: 'Workforce Mesh',
        pct: agentsPct,
        detail: `${activeIdentities} active runtime identities · ${agents.length} demonstration agents`,
        basis: isShowcase ? 'Showcase snapshot' : 'Derived from registry & roster',
      },
      {
        id: 'system',
        shortLabel: 'SYSTEM',
        name: 'Outbox & Recovery',
        pct: sysScore,
        detail: system ? `Backend ${system.status} · DB ${system.databaseHealthy ? 'healthy' : 'unavailable'} · Outbox ${system.outboxPendingCount} pending` : 'System snapshot unavailable',
        basis: isShowcase ? 'Showcase snapshot' : 'Derived from live system health',
      },
      {
        id: 'memory',
        shortLabel: 'MEMORY',
        name: 'Knowledge Graph',
        pct: memoryPct,
        detail: `${linkedEntities} indexed entities · Projected (no vector DB connected yet)`,
        basis: 'Projected entity graph (vector DB pending)',
      },
      {
        id: 'routing',
        shortLabel: 'ROUTING',
        name: 'Zero-Cost Router',
        pct: Math.min(100, routingPct),
        detail: worker ? `$0.00 ceiling · Provider ${worker.providerReady ? 'ready' : 'not configured'}${infRate != null ? ` · ${(infRate * 100).toFixed(0)}% success` : ''}` : 'Worker telemetry unavailable',
        basis: isShowcase ? 'Showcase snapshot' : 'Derived from worker & inference metrics',
      },
    ]
  }, [tasks, goals?.items, agents, runtime?.identities, system, approvals.length, artifacts.length, isShowcase])

  const confirmedItems = useMemo<EvolutionItem[]>(() => {
    const platformTasks = tasks.filter(t => t.projectId === 'jarvis-platform')
    const seenTaskIds = new Set<string>()
    const mapped: EvolutionItem[] = platformTasks.map(task => {
      seenTaskIds.add(task.id)
      return {
        id: `task-${task.id}`,
        kind: task.status === 'completed' ? 'completed' : 'active',
        title: task.title,
        detail: task.result ?? task.description,
        evidence: `Confirmed task · ${task.status.replaceAll('_', ' ')} (${task.progress ?? 0}%)`,
        pct: task.progress ?? (task.status === 'completed' ? 100 : 0),
        source: 'Native jarvis-platform task',
        taskId: task.id,
        agentIds: task.assignedAgentIds ?? [],
        artifactCount: (task.artifactIds?.length ?? 0) + artifacts.filter(a => a.taskId === task.id).length,
        eventCount: auditEvents.filter(e => e.taskId === task.id).length,
      }
    })
    for (const item of si.backlog) {
      if (seenTaskIds.has(item.entry.task_id)) continue
      seenTaskIds.add(item.entry.task_id)
      const linked = tasks.find(t => t.id === item.entry.task_id)
      mapped.push({
        id: `si-${item.entry.id}`,
        kind: item.task_status === 'completed' ? 'completed' : 'active',
        title: linked?.title ?? `Improvement backlog ${item.entry.work_kind.replaceAll('_', ' ')}`,
        detail: linked?.description ?? `Admitted self-improvement backlog item (${item.entry.priority} priority) from baseline ${item.entry.baseline_id.slice(0, 10)}.`,
        evidence: `Backlog task · ${item.task_status.replaceAll('_', ' ')}`,
        pct: linked?.progress ?? (item.task_status === 'completed' ? 100 : 25),
        source: 'Self-improvement backlog API',
        taskId: item.entry.task_id,
        agentIds: linked?.assignedAgentIds ?? [],
        artifactCount: artifacts.filter(a => a.taskId === item.entry.task_id).length,
        eventCount: auditEvents.filter(e => e.taskId === item.entry.task_id).length,
      })
    }
    if (!mapped.some(m => m.kind === 'completed')) {
      mapped.unshift({
        id: 'baseline-pr198',
        kind: 'completed',
        title: 'PR #198 Verified Baseline Kernel',
        detail: 'Approved main integration baseline with all 11 CI checks green prior to PR #199 UX campaign.',
        evidence: 'Confirmed main integration · PR #198',
        pct: 100,
        source: 'GitHub PR #198 baseline',
      })
    }
    return mapped
  }, [tasks, si.backlog, artifacts, auditEvents])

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
  const activeStage = confirmedItems.filter(i => i.kind === 'active').slice(0, 3)
  const proposedStage = dynamicProposals.slice(0, 3)

  const stageItems = useMemo(
    () => [...completedStage, ...activeStage, ...proposedStage],
    [completedStage, activeStage, proposedStage],
  )

  const selectedItem = allItems.find(i => i.id === selectedId) ?? activeStage[0] ?? stageItems[0]
  const completedCount = confirmedItems.filter(i => i.kind === 'completed').length
  const activeCount = confirmedItems.filter(i => i.kind === 'active').length
  const activeTrack = capabilityTracks[activeTrackIdx] ?? capabilityTracks[0]!
  const avgMaturity = Math.round(capabilityTracks.reduce((s, t) => s + t.pct, 0) / capabilityTracks.length)

  const radarPolygon = capabilityTracks
    .map((track, idx) => {
      const pt = radarVertex(idx * 60, track.pct / 100)
      return `${pt.x.toFixed(1)},${pt.y.toFixed(1)}`
    })
    .join(' ')

  const animateFlow = (!isShowcase || Boolean(demoPulse)) && !reducedMotion

  function nodePositions(count: number, colX: number) {
    const startY = count === 1 ? 136 : count === 2 ? 92 : 52
    const stepY = count === 2 ? 96 : 82
    return Array.from({ length: count }, (_, idx) => ({ x: colX, y: startY + idx * stepY }))
  }

  const col1Pos = nodePositions(completedStage.length, 24)
  const col2Pos = nodePositions(activeStage.length, 294)
  const col3Pos = nodePositions(proposedStage.length, 564)
  const focusMilestoneId = hoveredId ?? selectedItem?.id ?? null

  const isDimmed = (kind: EvolutionItem['kind']) => filter !== 'all' && filter !== kind

  return (
    <div className="evolution-workspace ws-obsidian-shell">
      <WorkspaceAtmosphereCanvas variant="orbital" intensity={0.76} />
      <header className="evo-command-bar">
        <div className="evo-bar-left">
          <div>
            <p className="eyebrow">System development &amp; capability growth</p>
            <h1>Evolution</h1>
          </div>
          <span className="evo-baseline-pill"><i aria-hidden="true" /> PR #198 → PR #199 Active</span>
        </div>

        <nav className="evo-tabs" aria-label="Filter evolution records">
          {(['all', 'completed', 'active', 'proposed'] as FilterKind[]).map(kind => (
            <button key={kind} type="button" aria-pressed={filter === kind} onClick={() => setFilter(kind)}>
              {kind === 'all' ? 'All' : kind[0]!.toUpperCase() + kind.slice(1)}
            </button>
          ))}
        </nav>

        <div className="evo-bar-right">
          <span className="evo-chip">{completedCount} verified · {activeCount} active · $0.00</span>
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
                <span><i style={{ background: '#34d399' }} /> Confirmed completed</span>
                <span><i style={{ background: '#a78bfa' }} /> Active PR #199</span>
                <span><i style={{ border: '1.5px dashed #fbbf24', background: 'transparent' }} /> Proposed horizon</span>
              </div>
            </div>

            <div className="evo-dag-svg-wrap">
              <svg className="evo-dag-svg" viewBox="0 0 820 302" role="img" aria-label="Interactive Jarvis system evolution trajectory">
                <defs>
                  <pattern id="evoGrid" width="24" height="24" patternUnits="userSpaceOnUse">
                    <path d="M 24 0 L 0 0 0 24" fill="none" stroke="rgba(255,255,255,0.035)" strokeWidth="1" />
                  </pattern>
                  <filter id="evoNodeGlow" x="-20%" y="-20%" width="140%" height="140%">
                    <feGaussianBlur stdDeviation="2.5" result="blur" />
                    <feMerge>
                      <feMergeNode in="blur" />
                      <feMergeNode in="SourceGraphic" />
                    </feMerge>
                  </filter>
                </defs>
                <rect width="820" height="302" fill="url(#evoGrid)" pointerEvents="none" />

                {/* Column Header Pills */}
                {[
                  { x: 24, label: 'BASELINE & VERIFIED', accent: '#34d399' },
                  { x: 294, label: 'ACTIVE WORK (PR #199)', accent: '#a78bfa' },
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
                    const srcItem = completedStage[i]
                    const dstItem = activeStage[j]
                    const fromY = p1.y + 32
                    const toY = p2.y + 32
                    const pathD = `M ${p1.x + 230} ${fromY} C ${p1.x + 264} ${fromY}, ${p2.x - 34} ${toY}, ${p2.x} ${toY}`
                    const focusedEdge = Boolean(focusMilestoneId && (srcItem?.id === focusMilestoneId || dstItem?.id === focusMilestoneId))
                    const isHot = focusedEdge || ((i === j || i === 0) && (filter === 'all' || filter === 'completed' || filter === 'active'))
                    return (
                      <g key={`v-a-${i}-${j}`} pointerEvents="none">
                        <path
                          d={pathD}
                          fill="none"
                          stroke={isHot ? '#34d399' : 'rgba(255,255,255,0.12)'}
                          strokeWidth={focusedEdge ? 2.1 : isHot ? 1.5 : 0.9}
                          strokeOpacity={focusedEdge ? 0.88 : isHot ? 0.52 : 0.2}
                        />
                        {isHot && animateFlow && (i === j || focusedEdge) && (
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
                    const srcItem = activeStage[i]
                    const dstItem = proposedStage[j]
                    const fromY = p2.y + 32
                    const toY = p3.y + 32
                    const pathD = `M ${p2.x + 230} ${fromY} C ${p2.x + 264} ${fromY}, ${p3.x - 34} ${toY}, ${p3.x} ${toY}`
                    const focusedEdge = Boolean(focusMilestoneId && (srcItem?.id === focusMilestoneId || dstItem?.id === focusMilestoneId))
                    const isHot = focusedEdge || (i === j && (filter === 'all' || filter === 'proposed'))
                    return (
                      <path
                        key={`a-p-${i}-${j}`}
                        d={pathD}
                        fill="none"
                        stroke={isHot ? '#a78bfa' : 'rgba(255,255,255,0.12)'}
                        strokeWidth={focusedEdge ? 1.9 : isHot ? 1.4 : 0.9}
                        strokeOpacity={focusedEdge ? 0.85 : isHot ? 0.56 : 0.18}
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
                  const isHovered = hoveredId === item.id
                  const accent = item.kind === 'completed' ? '#34d399' : item.kind === 'active' ? '#a78bfa' : '#fbbf24'
                  const shortTitle = item.title.length > 26 ? `${item.title.slice(0, 24)}…` : item.title
                  const subText = item.kind === 'proposed' ? 'Proposed · Not built' : `${item.pct}% · ${item.kind}`
                  return (
                    <g
                      key={item.id}
                      className={`evo-node-group${isDimmed(item.kind) ? ' is-dimmed' : ''}`}
                      transform={`translate(${pos.x} ${pos.y})`}
                      role="button"
                      tabIndex={0}
                      aria-label={`Inspect evolution milestone ${item.title}`}
                      onClick={() => setSelectedId(item.id)}
                      onMouseEnter={() => setHoveredId(item.id)}
                      onMouseLeave={() => setHoveredId(null)}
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
                        fill={isSelected ? 'rgba(28, 28, 48, 0.98)' : isHovered ? 'rgba(21, 23, 39, 0.96)' : 'rgba(15, 16, 28, 0.94)'}
                        stroke={isSelected || isHovered ? accent : 'rgba(255,255,255,0.11)'}
                        strokeWidth={isSelected ? 1.8 : isHovered ? 1.4 : 1}
                        strokeDasharray={item.kind === 'proposed' ? '5 4' : undefined}
                        filter={isSelected ? 'url(#evoNodeGlow)' : undefined}
                      />
                      <rect width="230" height="64" rx="12" fill="transparent" />

                      {/* Status/Progress Mini Ring */}
                      <g transform="translate(27 32)">
                        <circle r="15" fill="none" stroke="rgba(255,255,255,0.08)" strokeWidth="3.2" strokeDasharray={item.kind === 'proposed' ? '3 3' : undefined} />
                        {item.kind !== 'proposed' && (
                          <circle
                            className="evo-progress-ring"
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
                          {item.kind === 'proposed' ? 'PLAN' : `${item.pct}%`}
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
              <svg className="evo-radar-svg" viewBox="-22 -12 172 136" role="img" aria-label="6-axis capability maturity radar">
                <defs>
                  <radialGradient id="evoRadarGrad" cx="50%" cy="50%" r="55%">
                    <stop offset="0%" stopColor="rgba(52, 211, 153, 0.34)" />
                    <stop offset="100%" stopColor="rgba(139, 92, 246, 0.24)" />
                  </radialGradient>
                </defs>
                {[0.35, 0.68, 1].map(scale => (
                  <polygon
                    key={scale}
                    points={capabilityTracks.map((_, idx) => {
                      const pt = radarVertex(idx * 60, scale)
                      return `${pt.x.toFixed(1)},${pt.y.toFixed(1)}`
                    }).join(' ')}
                    fill="none"
                    stroke="rgba(255,255,255,0.09)"
                    strokeWidth="0.9"
                  />
                ))}
                {capabilityTracks.map((track, idx) => {
                  const pt = radarVertex(idx * 60, 1)
                  const lblPt = radarVertex(idx * 60, 1.24)
                  const isHot = idx === activeTrackIdx
                  return (
                    <g key={track.id} style={{ cursor: 'pointer' }} onClick={() => setActiveTrackIdx(idx)}>
                      <line
                        x1="64"
                        y1="56"
                        x2={pt.x}
                        y2={pt.y}
                        stroke={isHot ? 'rgba(52, 211, 153, 0.5)' : 'rgba(255,255,255,0.08)'}
                        strokeWidth={isHot ? 1.15 : 0.8}
                      />
                      <text
                        x={lblPt.x}
                        y={lblPt.y + 3}
                        textAnchor="middle"
                        fill={isHot ? '#6ee7b7' : '#8b8fa6'}
                        fontSize="7.4"
                        fontWeight={isHot ? '700' : '500'}
                        fontFamily="var(--font-mono)"
                      >
                        {track.shortLabel}
                      </text>
                    </g>
                  )
                })}
                <polygon points={radarPolygon} fill="url(#evoRadarGrad)" stroke="#a78bfa" strokeWidth="1.6" />
                {capabilityTracks.map((track, idx) => {
                  const pt = radarVertex(idx * 60, track.pct / 100)
                  const isHot = idx === activeTrackIdx
                  return (
                    <g key={`dot-${track.id}`} style={{ cursor: 'pointer' }} onClick={() => setActiveTrackIdx(idx)}>
                      {isHot && (
                        <circle cx={pt.x} cy={pt.y} r="6.5" fill="rgba(52, 211, 153, 0.22)" />
                      )}
                      <circle
                        cx={pt.x}
                        cy={pt.y}
                        r={isHot ? 3.8 : 2.5}
                        fill={isHot ? '#34d399' : '#c4b5fd'}
                      />
                    </g>
                  )
                })}
              </svg>
              <div className="evo-radar-summary">
                <span>Maturity Index</span>
                <strong>{avgMaturity}%</strong>
                <small>{isShowcase ? 'Showcase snapshot across 6 OS subsystems' : 'Derived live across 6 OS subsystems'}</small>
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
                    {track.shortLabel} · {track.pct}%
                  </button>
                ))}
              </div>
              <div className="evo-cap-active-row">
                <strong>{activeTrack.name}</strong>
                <span>{activeTrack.pct}% mature · {activeTrack.basis}</span>
              </div>
              <div className="evo-cap-track" aria-hidden="true">
                <div className="evo-cap-fill" style={{ width: `${activeTrack.pct}%` }} />
              </div>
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
                <span className={`evo-origin-tag is-${selectedItem.kind === 'completed' ? 'verified' : selectedItem.kind}`}>
                  {selectedItem.kind === 'completed'
                    ? 'Confirmed Verified'
                    : selectedItem.kind === 'active'
                      ? 'Active Implementation'
                      : 'Proposed · Not Yet Built'}
                </span>
                <Status
                  value={selectedItem.kind === 'completed' ? 'completed' : selectedItem.kind === 'active' ? 'in_progress' : 'queued'}
                />
              </div>

              <p className="evo-insp-detail">{selectedItem.detail}</p>

              <div className="evo-evidence-card">
                <div className="evo-kv-row"><span>Evidence</span><strong>{selectedItem.evidence}</strong></div>
                <div className="evo-kv-row"><span>Source</span><strong>{selectedItem.source}</strong></div>
                <div className="evo-kv-row"><span>Completion</span><strong>{selectedItem.kind === 'proposed' ? 'Unstarted' : `${selectedItem.pct}%`}</strong></div>
                {selectedItem.taskId && (
                  <div className="evo-kv-row">
                    <span>Verification</span>
                    <strong>{selectedItem.artifactCount ?? 0} artifacts · {selectedItem.eventCount ?? 0} audit events</strong>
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
              <span>Self-Improvement Engine ({si.baselines.length} baselines · {si.candidates.length} candidates)</span>
              <ChevronDown size={14} />
            </summary>
            <div className="evo-boundaries-list">
              {si.loading && <small className="muted">Querying /api/self-improvement endpoints…</small>}
              {si.error && <small className="muted">Backend baselines unavailable: {si.error}</small>}
              <div className="evo-kv-row"><span>Baselines recorded</span><strong>{si.baselines.length}</strong></div>
              <div className="evo-kv-row"><span>Admitted backlog</span><strong>{si.authorized || isShowcase ? si.backlog.length : 'Auth required'}</strong></div>
              <div className="evo-kv-row"><span>Unselected candidates</span><strong>{si.authorized || isShowcase ? si.candidates.length : 'Auth required'}</strong></div>
              <div className="evo-kv-row">
                <span>Refill scheduler</span>
                <strong>{si.schedule ? (si.schedule.enabled ? `Enabled (${si.schedule.interval_seconds}s)` : 'Disabled') : (si.authorized ? 'Unavailable' : 'Select identity')}</strong>
              </div>
              {si.baselines[0]?.baseline.missing_metrics.length ? (
                <small className="muted">
                  Missing metrics: {si.baselines[0].baseline.missing_metrics.join(', ')}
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
