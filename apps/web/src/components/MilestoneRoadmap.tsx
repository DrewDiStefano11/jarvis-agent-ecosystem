import { useEffect, useId, useMemo, useRef, useState, type CSSProperties, type KeyboardEvent } from 'react'
import {
  Activity,
  AlertOctagon,
  ArrowRight,
  CheckCircle2,
  CircleDashed,
  Clock,
  FileText,
  GitBranch,
  HelpCircle,
  Plus,
  X,
} from 'lucide-react'
import {
  buildRoadmapModel,
  computeRoadmapLayout,
  getRelatedNodeIds,
  type MilestoneState,
  type RoadmapNode,
} from '../state/roadmapLayout'
import type { Agent, Approval, Artifact, Task } from '../types/contracts'
import { AgentAvatar } from './AgentAvatar'

interface MilestoneRoadmapProps {
  projectId: string
  accentColor: string
  accentGlow: string
  tasks: Task[]
  agents: Agent[]
  approvals: Approval[]
  artifacts: Artifact[]
  canCreateTask?: boolean
  onSelectTask: (taskId: string) => void
  onSelectAgent: (agentId: string) => void
  onCreateTask?: () => void
}

const STATE_LABEL: Record<MilestoneState, string> = {
  completed: 'Completed',
  active: 'Active',
  review: 'Awaiting review',
  blocked: 'Blocked',
  upcoming: 'Queued',
  unknown: 'Unknown',
}

function StateIcon({ state, size = 13 }: { state: MilestoneState; size?: number }) {
  if (state === 'completed') return <CheckCircle2 size={size} aria-hidden="true" />
  if (state === 'active') return <Activity size={size} aria-hidden="true" />
  if (state === 'review') return <Clock size={size} aria-hidden="true" />
  if (state === 'blocked') return <AlertOctagon size={size} aria-hidden="true" />
  if (state === 'upcoming') return <CircleDashed size={size} aria-hidden="true" />
  return <HelpCircle size={size} aria-hidden="true" />
}

function formatShortDate(iso: string): string {
  const ts = Date.parse(iso)
  if (!Number.isFinite(ts)) return ''
  return new Date(ts).toLocaleDateString(undefined, { month: 'short', day: 'numeric' })
}

export function MilestoneRoadmap({
  projectId,
  accentColor,
  accentGlow,
  tasks,
  agents,
  approvals,
  artifacts,
  canCreateTask = false,
  onSelectTask,
  onSelectAgent,
  onCreateTask,
}: MilestoneRoadmapProps) {
  const uid = useId().replace(/[^a-zA-Z0-9_-]/g, '')
  const viewportRef = useRef<HTMLDivElement | null>(null)
  const cardRefs = useRef<Map<string, HTMLButtonElement>>(new Map())
  const [size, setSize] = useState<{ width: number; height: number }>({ width: 760, height: 420 })
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [hoveredId, setHoveredId] = useState<string | null>(null)
  const [zoom, setZoom] = useState(1)
  const [reducedMotion, setReducedMotion] = useState(() =>
    typeof window !== 'undefined' && typeof window.matchMedia === 'function'
      ? window.matchMedia('(prefers-reduced-motion: reduce)').matches
      : false,
  )

  useEffect(() => {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return
    const mq = window.matchMedia('(prefers-reduced-motion: reduce)')
    const onChange = () => setReducedMotion(mq.matches)
    mq.addEventListener?.('change', onChange)
    return () => mq.removeEventListener?.('change', onChange)
  }, [])

  useEffect(() => {
    const el = viewportRef.current
    if (!el) return
    const measure = () => {
      const rect = el.getBoundingClientRect()
      if (rect.width > 40 && rect.height > 40) {
        setSize(prev =>
          Math.abs(prev.width - rect.width) > 1 || Math.abs(prev.height - rect.height) > 1
            ? { width: Math.round(rect.width), height: Math.round(rect.height) }
            : prev,
        )
      }
    }
    measure()
    if (typeof ResizeObserver === 'undefined') return
    const obs = new ResizeObserver(measure)
    obs.observe(el)
    return () => obs.disconnect()
  }, [])

  const { nodes, edges } = useMemo(
    () => buildRoadmapModel(tasks, agents, approvals, artifacts),
    [tasks, agents, approvals, artifacts],
  )

  const isMobileTimeline = size.width < 410
  const layout = useMemo(
    () => computeRoadmapLayout(nodes, edges, size.width, size.height),
    [nodes, edges, size.width, size.height],
  )

  const focusNodeId = hoveredId ?? selectedId
  const related = useMemo(() => getRelatedNodeIds(focusNodeId, edges), [focusNodeId, edges])
  const hasRelationHighlight = Boolean(focusNodeId)

  const selectedNode: RoadmapNode | null = useMemo(
    () => (selectedId ? nodes.find(n => n.id === selectedId) ?? null : null),
    [nodes, selectedId],
  )

  const nodeMap = useMemo(() => new Map(nodes.map(n => [n.id, n])), [nodes])

  const focusCardById = (id: string) => {
    setSelectedId(id)
    cardRefs.current.get(id)?.focus()
  }

  const handleCardKeyDown = (e: KeyboardEvent<HTMLButtonElement>, nodeId: string) => {
    if (e.key === 'Escape') {
      if (selectedId) {
        e.stopPropagation()
        setSelectedId(null)
      }
      return
    }
    if (!['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'].includes(e.key)) return
    const positioned = layout.nodes
    const cur = positioned.find(p => p.node.id === nodeId)
    if (!cur || positioned.length <= 1) return

    e.preventDefault()
    const cx = cur.x + cur.w * 0.5
    const cy = cur.y + cur.h * 0.5

    let best: { id: string; score: number } | null = null
    for (const cand of positioned) {
      if (cand.node.id === nodeId) continue
      const tx = cand.x + cand.w * 0.5
      const ty = cand.y + cand.h * 0.5
      const dx = tx - cx
      const dy = ty - cy
      if (e.key === 'ArrowRight' && dx <= 12) continue
      if (e.key === 'ArrowLeft' && dx >= -12) continue
      if (e.key === 'ArrowDown' && dy <= 12) continue
      if (e.key === 'ArrowUp' && dy >= -12) continue
      const primary = e.key === 'ArrowLeft' || e.key === 'ArrowRight' ? Math.abs(dx) : Math.abs(dy)
      const ortho = e.key === 'ArrowLeft' || e.key === 'ArrowRight' ? Math.abs(dy) : Math.abs(dx)
      const score = primary + ortho * 1.8
      if (!best || score < best.score) best = { id: cand.node.id, score }
    }
    if (best) focusCardById(best.id)
  }

  if (nodes.length === 0) {
    return (
      <div className="roadmap-empty-state" role="status" aria-label="Empty project milestone roadmap">
        <div className="roadmap-empty-orbit" aria-hidden="true">
          <span className="roadmap-empty-ring" />
          <GitBranch size={20} />
        </div>
        <h3>No milestones recorded for {projectId || 'this selection'}</h3>
        <p>
          Tasks assigned to this project automatically populate the progression roadmap, dependency links, and stage gates.
        </p>
        {canCreateTask && onCreateTask && (
          <button type="button" className="secondary" onClick={onCreateTask}>
            <Plus size={14} aria-hidden="true" />
            <span>Create first milestone task</span>
          </button>
        )}
      </div>
    )
  }

  const renderNodeCard = (
    node: RoadmapNode,
    cardStyle?: CSSProperties,
    density: 'spacious' | 'balanced' | 'compact' = 'balanced',
  ) => {
    const isSelected = selectedId === node.id
    const isHovered = hoveredId === node.id
    const isUpstream = related.upstream.has(node.id)
    const isDownstream = related.downstream.has(node.id)
    const isDimmed =
      hasRelationHighlight &&
      focusNodeId !== node.id &&
      !isUpstream &&
      !isDownstream

    const stateLabel = node.pendingApprovals.length > 0
      ? 'Awaiting approval'
      : STATE_LABEL[node.milestoneState]

    const showMetaRow = density !== 'compact' || node.artifactCount > 0 || node.subtaskCount > 0
    const showStatusLine = density === 'spacious' && (node.blockedReason || node.statusMessage)

    return (
      <button
        key={node.id}
        ref={el => {
          if (el) cardRefs.current.set(node.id, el)
          else cardRefs.current.delete(node.id)
        }}
        type="button"
        className={`roadmap-node-card state-${node.milestoneState} density-${density}${isSelected ? ' is-selected' : ''}${isHovered ? ' is-hovered' : ''}${isUpstream ? ' is-upstream' : ''}${isDownstream ? ' is-downstream' : ''}${isDimmed ? ' is-dimmed' : ''}`}
        style={cardStyle}
        aria-pressed={isSelected}
        aria-label={`${node.title} — ${stateLabel}${node.progress !== null ? `, ${node.progress}%` : ''}`}
        onMouseEnter={() => setHoveredId(node.id)}
        onMouseLeave={() => setHoveredId(prev => (prev === node.id ? null : prev))}
        onFocus={() => setHoveredId(node.id)}
        onBlur={() => setHoveredId(prev => (prev === node.id ? null : prev))}
        onClick={() => setSelectedId(prev => (prev === node.id ? null : node.id))}
        onDoubleClick={() => onSelectTask(node.id)}
        onKeyDown={e => handleCardKeyDown(e, node.id)}
      >
        <div className="roadmap-card-top">
          <span className={`roadmap-state-pill tone-${node.milestoneState}`}>
            <StateIcon state={node.milestoneState} size={11} />
            <span>{stateLabel}</span>
          </span>
          <span className="roadmap-pct-badge">
            {node.progress !== null ? `${node.progress}%` : '—'}
          </span>
        </div>

        <strong className="roadmap-card-title">{node.title}</strong>

        {showStatusLine && (
          <p className="roadmap-card-subtitle">
            {node.blockedReason ?? node.statusMessage}
          </p>
        )}

        <div className="roadmap-card-progress" aria-hidden="true">
          <span
            className={`roadmap-card-progress-fill tone-${node.milestoneState}`}
            style={{ width: `${node.progress !== null ? Math.max(node.progress > 0 ? 6 : 0, node.progress) : 0}%` }}
          />
        </div>

        {showMetaRow && (
          <div className="roadmap-card-foot">
            <div className="roadmap-card-crew">
              {node.assignedAgents.slice(0, 3).map(agent => (
                <AgentAvatar
                  key={agent.id}
                  id={agent.id}
                  name={agent.name}
                  size="xs"
                  active={node.milestoneState === 'active'}
                />
              ))}
              {node.assignedAgents.length > 3 && (
                <span className="roadmap-crew-more">+{node.assignedAgents.length - 3}</span>
              )}
            </div>
            <div className="roadmap-card-meta">
              {node.subtaskCount > 0 && (
                <span title={`${node.subtaskCount} linked subtasks`}>
                  <GitBranch size={10} aria-hidden="true" />
                  {node.subtaskCount}
                </span>
              )}
              {node.artifactCount > 0 && (
                <span title={`${node.artifactCount} artifacts`}>
                  <FileText size={10} aria-hidden="true" />
                  {node.artifactCount}
                </span>
              )}
              <span>{formatShortDate(node.completedAt ?? node.updatedAt)}</span>
            </div>
          </div>
        )}
      </button>
    )
  }

  return (
    <div
      className="roadmap-root"
      style={{
        '--roadmap-accent': accentColor,
        '--roadmap-glow': accentGlow,
      } as CSSProperties}
    >
      {layout.needsPanZoom && !isMobileTimeline && (
        <div className="roadmap-zoom-bar" role="group" aria-label="Roadmap zoom controls">
          <button
            type="button"
            aria-label="Zoom out roadmap"
            disabled={zoom <= 0.75}
            onClick={() => setZoom(z => Math.max(0.75, +(z - 0.1).toFixed(2)))}
          >
            −
          </button>
          <button
            type="button"
            aria-label="Reset roadmap zoom"
            onClick={() => setZoom(1)}
          >
            {Math.round(zoom * 100)}%
          </button>
          <button
            type="button"
            aria-label="Zoom in roadmap"
            disabled={zoom >= 1.35}
            onClick={() => setZoom(z => Math.min(1.35, +(z + 0.1).toFixed(2)))}
          >
            +
          </button>
        </div>
      )}

      <div
        ref={viewportRef}
        className={`roadmap-stage-viewport${layout.needsPanZoom ? ' is-scrollable' : ''}`}
        aria-label="Interactive milestone roadmap"
      >
        {isMobileTimeline ? (
          <div className="roadmap-mobile-timeline">
            {layout.stages.filter(s => s.count > 0).map(stage => (
              <section key={stage.key} className={`roadmap-mobile-stage tone-${stage.tone}`}>
                <header className="roadmap-mobile-stage-head">
                  <span className="roadmap-mobile-dot" aria-hidden="true" />
                  <strong>{stage.title}</strong>
                  <span>{stage.count}</span>
                </header>
                <div className="roadmap-mobile-cards">
                  {stage.nodes.map(pos => renderNodeCard(pos.node, undefined, 'balanced'))}
                </div>
              </section>
            ))}
          </div>
        ) : (
          <div
            className="roadmap-canvas-layer"
            style={{
              width: layout.canvasWidth * zoom,
              height: layout.canvasHeight * zoom,
            }}
          >
            <div
              className="roadmap-canvas-inner"
              style={{
                width: layout.canvasWidth,
                height: layout.canvasHeight,
                transform: zoom !== 1 ? `scale(${zoom})` : undefined,
                transformOrigin: 'top left',
              }}
            >
              <svg
                className="roadmap-svg"
                viewBox={`0 0 ${layout.canvasWidth} ${layout.canvasHeight}`}
                width={layout.canvasWidth}
                height={layout.canvasHeight}
                aria-hidden="true"
              >
                <defs>
                  <linearGradient id={`${uid}-active-grad`} x1="0%" y1="0%" x2="100%" y2="0%">
                    <stop offset="0%" stopColor={accentColor} stopOpacity="0.88" />
                    <stop offset="100%" stopColor="#38bdf8" stopOpacity="0.92" />
                  </linearGradient>
                  <linearGradient id={`${uid}-done-grad`} x1="0%" y1="0%" x2="100%" y2="0%">
                    <stop offset="0%" stopColor="#34d399" stopOpacity="0.82" />
                    <stop offset="100%" stopColor="#2dd4bf" stopOpacity="0.65" />
                  </linearGradient>
                  <marker id={`${uid}-arrow-dim`} markerWidth="7" markerHeight="7" refX="6" refY="3.5" orient="auto">
                    <path d="M0 0.5 L6.5 3.5 L0 6.5 z" fill="rgba(148,163,184,0.45)" />
                  </marker>
                  <marker id={`${uid}-arrow-active`} markerWidth="7" markerHeight="7" refX="6" refY="3.5" orient="auto">
                    <path d="M0 0.5 L6.5 3.5 L0 6.5 z" fill="#38bdf8" />
                  </marker>
                  <marker id={`${uid}-arrow-blocked`} markerWidth="7" markerHeight="7" refX="6" refY="3.5" orient="auto">
                    <path d="M0 0.5 L6.5 3.5 L0 6.5 z" fill="#fb7185" />
                  </marker>
                </defs>

                {/* Subtle column zones */}
                {layout.stages.map(stage => (
                  <g key={`band-${stage.key}`}>
                    <rect
                      x={stage.x}
                      y={6}
                      width={stage.w}
                      height={layout.canvasHeight - 12}
                      rx={12}
                      className={`roadmap-stage-zone zone-${stage.tone}${stage.count === 0 ? ' is-empty-stage' : ''}`}
                    />
                  </g>
                ))}

                {/* Continuous stage progression spine */}
                {layout.spineSegments.map(seg => {
                  const stroke = seg.completed
                    ? `url(#${uid}-done-grad)`
                    : seg.active
                      ? `url(#${uid}-active-grad)`
                      : 'rgba(255,255,255,0.1)'
                  const pathD = `M ${seg.x1} ${seg.y} L ${seg.x2} ${seg.y}`
                  return (
                    <g key={seg.id}>
                      <path
                        d={pathD}
                        fill="none"
                        stroke={stroke}
                        strokeWidth={seg.completed || seg.active ? 2 : 1.25}
                        strokeDasharray={seg.completed || seg.active ? undefined : '4 6'}
                      />
                      {seg.active && !reducedMotion && (
                        <circle r="2.6" fill="#e0f7ff" opacity="0.9">
                          <animateMotion dur="2.8s" repeatCount="indefinite" path={pathD} />
                        </circle>
                      )}
                    </g>
                  )
                })}

                {/* Stage waypoints */}
                {layout.stages.map(stage => {
                  const fill = stage.tone === 'done'
                    ? '#34d399'
                    : stage.tone === 'attention'
                      ? '#fbbf24'
                      : stage.tone === 'active'
                        ? accentColor
                        : 'rgba(15, 23, 42, 0.95)'
                  const stroke = stage.tone === 'idle' ? 'rgba(255,255,255,0.22)' : fill
                  return (
                    <g key={`wp-${stage.key}`}>
                      {stage.tone === 'active' && !reducedMotion && (
                        <circle
                          cx={stage.centerX}
                          cy={stage.waypointY}
                          r={10}
                          fill="none"
                          stroke={accentColor}
                          strokeOpacity="0.4"
                          strokeWidth="1.2"
                        >
                          <animate attributeName="r" values="7;12;7" dur="2.6s" repeatCount="indefinite" />
                          <animate attributeName="stroke-opacity" values="0.5;0.1;0.5" dur="2.6s" repeatCount="indefinite" />
                        </circle>
                      )}
                      <circle
                        cx={stage.centerX}
                        cy={stage.waypointY}
                        r={5.5}
                        fill={stage.count > 0 ? fill : '#0c0f1a'}
                        stroke={stroke}
                        strokeWidth="2"
                      />
                    </g>
                  )
                })}

                {/* Stage trunk-to-milestone branches */}
                {layout.branches.map(branch => {
                  const isHighlighted = focusNodeId === branch.nodeId || related.upstream.has(branch.nodeId) || related.downstream.has(branch.nodeId)
                  const stroke = branch.state === 'completed'
                    ? 'rgba(52, 211, 153, 0.38)'
                    : branch.state === 'active'
                      ? accentColor
                      : branch.state === 'blocked'
                        ? 'rgba(251, 113, 133, 0.42)'
                        : branch.state === 'review'
                          ? 'rgba(251, 191, 36, 0.38)'
                          : 'rgba(148, 163, 184, 0.2)'
                  return (
                    <g key={branch.id}>
                      <path
                        d={branch.d}
                        fill="none"
                        stroke={stroke}
                        strokeOpacity={hasRelationHighlight && !isHighlighted ? 0.14 : branch.state === 'active' ? 0.65 : 0.85}
                        strokeWidth={isHighlighted ? 1.8 : 1.25}
                        strokeDasharray={branch.state === 'upcoming' ? '4 5' : undefined}
                      />
                      {branch.state === 'active' && !reducedMotion && (
                        <circle r="2.2" fill="#e0f7ff" opacity="0.88">
                          <animateMotion dur="2.4s" repeatCount="indefinite" path={branch.d} />
                        </circle>
                      )}
                    </g>
                  )
                })}

                {/* Real dependency & parent-child edges */}
                {layout.edgePaths.map(({ edge, d }) => {
                  const isFocused = related.connectedEdgeIds.has(edge.id)
                  const dimmed = hasRelationHighlight && !isFocused
                  const stroke = edge.blocked
                    ? '#fb7185'
                    : isFocused || edge.active
                      ? '#38bdf8'
                      : edge.completed
                        ? 'rgba(52, 211, 153, 0.55)'
                        : 'rgba(148, 163, 184, 0.4)'
                  const markerId = edge.blocked
                    ? `${uid}-arrow-blocked`
                    : isFocused || edge.active
                      ? `${uid}-arrow-active`
                      : `${uid}-arrow-dim`
                  return (
                    <g key={edge.id}>
                      <path
                        d={d}
                        fill="none"
                        stroke={stroke}
                        strokeOpacity={dimmed ? 0.12 : isFocused ? 0.95 : 0.72}
                        strokeWidth={isFocused ? 2.1 : 1.4}
                        strokeDasharray={edge.kind === 'hierarchy' ? '5 4' : undefined}
                        markerEnd={`url(#${markerId})`}
                      />
                      {(edge.active || isFocused) && !reducedMotion && (
                        <circle r="2.6" fill={edge.blocked ? '#fda4af' : '#e0f7ff'}>
                          <animateMotion dur={isFocused ? '1.6s' : '2.6s'} repeatCount="indefinite" path={d} />
                        </circle>
                      )}
                    </g>
                  )
                })}
              </svg>

              {/* Stage labels */}
              {layout.stages.map(stage => (
                <div
                  key={`head-${stage.key}`}
                  className={`roadmap-stage-label tone-${stage.tone}${stage.count === 0 ? ' is-empty' : ''}`}
                  style={{
                    left: stage.x,
                    width: stage.w,
                    top: 6,
                  }}
                >
                  <span className="roadmap-stage-name" title={stage.title}>
                    {stage.count === 0
                      ? (stage.key === 'discovery' ? 'Queue' : stage.key === 'execution' ? 'Build' : stage.key === 'review' ? 'Review' : 'Ship')
                      : stage.w < 135
                        ? (stage.key === 'discovery' ? 'Queue' : stage.key === 'execution' ? 'Build' : stage.key === 'review' ? 'Review' : 'Ship')
                        : stage.title}
                  </span>
                  <span className="roadmap-stage-count">{stage.count}</span>
                </div>
              ))}

              {/* Positioned interactive milestone nodes */}
              {layout.nodes.map(pos =>
                renderNodeCard(
                  pos.node,
                  {
                    position: 'absolute',
                    left: pos.x,
                    top: pos.y,
                    width: pos.w,
                    height: pos.h,
                  },
                  pos.densityMode,
                ),
              )}
            </div>
          </div>
        )}
      </div>

      {selectedNode && (
        <div className="roadmap-detail-dock" role="region" aria-label={`Selected milestone: ${selectedNode.title}`}>
          <div className="roadmap-detail-main">
            <div className="roadmap-detail-head">
              <span className={`roadmap-state-pill tone-${selectedNode.milestoneState}`}>
                <StateIcon state={selectedNode.milestoneState} size={11} />
                <span>{STATE_LABEL[selectedNode.milestoneState]}</span>
              </span>
              <strong>{selectedNode.title}</strong>
              {selectedNode.progress !== null && (
                <span className="roadmap-detail-pct">{selectedNode.progress}%</span>
              )}
            </div>
            <p className="roadmap-detail-msg">
              {selectedNode.blockedReason ?? selectedNode.statusMessage ?? 'No status notes recorded.'}
            </p>
            {(selectedNode.dependencyIds.length > 0 || selectedNode.parentTaskId || related.downstream.size > 0) && (
              <div className="roadmap-detail-links">
                {[...related.upstream].map(upId => {
                  const target = nodeMap.get(upId)
                  if (!target) return null
                  return (
                    <button
                      key={`up-${upId}`}
                      type="button"
                      className="roadmap-dep-pill"
                      onClick={() => focusCardById(upId)}
                    >
                      <span>Depends on: {target.title}</span>
                    </button>
                  )
                })}
                {[...related.downstream].map(downId => {
                  const target = nodeMap.get(downId)
                  if (!target) return null
                  return (
                    <button
                      key={`down-${downId}`}
                      type="button"
                      className="roadmap-dep-pill"
                      onClick={() => focusCardById(downId)}
                    >
                      <span>Unlocks: {target.title}</span>
                    </button>
                  )
                })}
              </div>
            )}
          </div>

          <div className="roadmap-detail-actions">
            <div className="roadmap-detail-crew">
              {selectedNode.assignedAgents.map(agent => (
                <button
                  key={agent.id}
                  type="button"
                  className="roadmap-detail-agent"
                  onClick={() => onSelectAgent(agent.id)}
                  title={`${agent.name} — ${agent.role}`}
                >
                  <AgentAvatar id={agent.id} name={agent.name} size="xs" active={selectedNode.milestoneState === 'active'} />
                  <span>{agent.name}</span>
                </button>
              ))}
            </div>
            <button
              type="button"
              className="secondary roadmap-inspect-btn"
              onClick={() => onSelectTask(selectedNode.id)}
            >
              <span>Inspect task</span>
              <ArrowRight size={13} aria-hidden="true" />
            </button>
            <button
              type="button"
              className="ghost roadmap-close-btn"
              aria-label="Close milestone detail"
              onClick={() => setSelectedId(null)}
            >
              <X size={14} aria-hidden="true" />
            </button>
          </div>
        </div>
      )}
    </div>
  )
}
