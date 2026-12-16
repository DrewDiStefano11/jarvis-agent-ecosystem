import { useEffect, useMemo, useState, type CSSProperties, type MouseEvent } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { motion } from 'motion/react'
import {
  Bot,
  CheckSquare,
  FileText,
  FolderKanban,
  Maximize2,
  MessageSquare,
  Minimize2,
  Scale,
  type LucideIcon,
} from 'lucide-react'
import { AgentAvatar } from '../components/AgentAvatar'
import { NavIcon } from '../components/NavIcon'
import { WorkspaceAtmosphereCanvas } from '../components/WorkspaceAtmosphereCanvas'
import { useAppStore } from '../state/AppStore'
import '../styles/memory.css'

export type MemoryCategory = 'project' | 'task' | 'agent' | 'decision' | 'artifact' | 'conversation'

export interface MemoryNode {
  id: string
  label: string
  category: MemoryCategory
  summary: string
  provenance: 'native' | 'demonstration'
  timestamp: string
  projectId?: string | null
  sourceRoute?: string
  taskId?: string
  agentId?: string
  goalId?: string
  artifactId?: string
  approvalId?: string
  eventId?: string
}

export interface MemoryEdge {
  id: string
  source: string
  target: string
  relation: string
}

const CATEGORY_META: Record<MemoryCategory, { label: string; color: string; glow: string; icon: LucideIcon }> = {
  project: { label: 'Projects', color: '#a78bfa', glow: 'rgba(167, 139, 250, 0.5)', icon: FolderKanban },
  agent: { label: 'Agents', color: '#34d399', glow: 'rgba(52, 211, 153, 0.45)', icon: Bot },
  task: { label: 'Tasks', color: '#60a5fa', glow: 'rgba(96, 165, 250, 0.42)', icon: CheckSquare },
  decision: { label: 'Decisions', color: '#fbbf24', glow: 'rgba(251, 191, 36, 0.45)', icon: Scale },
  artifact: { label: 'Artifacts', color: '#f472b6', glow: 'rgba(244, 114, 182, 0.44)', icon: FileText },
  conversation: { label: 'Conversations', color: '#c084fc', glow: 'rgba(192, 132, 252, 0.44)', icon: MessageSquare },
}

const CATEGORIES = Object.keys(CATEGORY_META) as MemoryCategory[]
type ViewMode = 'graph' | 'hierarchy' | 'timeline'

export function Memory() {
  const { tasks = [], agents = [], approvals = [], artifacts = [], auditEvents = [], goals, results, selectTask, selectAgent, demoPulse } = useAppStore()
  const navigate = useNavigate()
  const [searchParams] = useSearchParams()
  const requestedNodeId = searchParams.get('node')
  const [view, setView] = useState<ViewMode>('graph')
  const [query, setQuery] = useState('')
  const [activeCategories, setActiveCategories] = useState<Set<MemoryCategory>>(() => new Set(CATEGORIES))
  const [pickedNodeState, setPickedNodeState] = useState<{ param: string | null; id: string | null }>({
    param: requestedNodeId,
    id: requestedNodeId,
  })
  const selectedId = pickedNodeState.param === requestedNodeId ? pickedNodeState.id : requestedNodeId
  const setSelectedId = (id: string | null) => setPickedNodeState({ param: requestedNodeId, id })
  const [hoveredId, setHoveredId] = useState<string | null>(null)
  const [zoom, setZoom] = useState(1)
  const [pan, setPan] = useState({ x: 0, y: 0 })
  const [dragOrigin, setDragOrigin] = useState<{ x: number; y: number } | null>(null)
  const [expandedGraph, setExpandedGraph] = useState(false)

  const refreshGoals = goals?.refresh
  const hasGoals = Boolean(goals?.items?.length)
  const goalsLoading = Boolean(goals?.loading)
  useEffect(() => {
    if (!hasGoals && !goalsLoading) void refreshGoals?.()
  }, [hasGoals, goalsLoading, refreshGoals])

  const refreshResults = results?.refresh
  const hasLib = Boolean(results?.artifacts?.length)
  const libLoading = Boolean(results?.loading)
  useEffect(() => {
    if (!hasLib && !libLoading) void refreshResults?.()
  }, [hasLib, libLoading, refreshResults])

  const reviewedArtifacts = useMemo(() => results?.artifacts ?? [], [results?.artifacts])
  const goalItems = useMemo(() => goals?.items ?? [], [goals?.items])

  const { nodes, edges } = useMemo(() => {
    const nodeList: MemoryNode[] = []
    const edgeList: MemoryEdge[] = []
    const nodeIds = new Set<string>()
    const addNode = (node: MemoryNode) => {
      if (nodeIds.has(node.id)) return
      nodeIds.add(node.id)
      nodeList.push(node)
    }

    const projectIds = [...new Set(tasks.map(t => t.projectId).filter((id): id is string => Boolean(id)))]
    for (const pid of projectIds) {
      addNode({
        id: `project:${pid}`,
        label: pid,
        category: 'project',
        summary: `Project workspace grouping ${tasks.filter(t => t.projectId === pid).length} linked task records.`,
        provenance: import.meta.env.VITE_SHOWCASE ? 'demonstration' : 'native',
        timestamp: tasks.find(t => t.projectId === pid)?.updatedAt ?? new Date().toISOString(),
        projectId: pid,
        sourceRoute: `/projects?id=${encodeURIComponent(pid)}`,
      })
    }

    for (const agent of agents.slice(0, 12)) {
      addNode({
        id: `agent:${agent.id}`,
        label: agent.name,
        category: 'agent',
        summary: `${agent.role} · ${agent.status.replaceAll('_', ' ')}`,
        provenance: agent.deploymentStatus === 'simulated' || import.meta.env.VITE_SHOWCASE ? 'demonstration' : 'native',
        timestamp: agent.updatedAt,
        agentId: agent.id,
      })
    }

    for (const task of tasks.slice(0, 24)) {
      const tid = `task:${task.id}`
      addNode({
        id: tid,
        label: task.title,
        category: 'task',
        summary: `${task.status.replaceAll('_', ' ')} · ${task.statusMessage}`,
        provenance: import.meta.env.VITE_SHOWCASE ? 'demonstration' : 'native',
        timestamp: task.updatedAt,
        projectId: task.projectId,
        taskId: task.id,
      })
      if (task.projectId) {
        edgeList.push({ id: `${tid}->project:${task.projectId}`, source: tid, target: `project:${task.projectId}`, relation: 'belongs_to' })
      }
      for (const agentId of task.assignedAgentIds) {
        if (nodeIds.has(`agent:${agentId}`)) {
          edgeList.push({ id: `${tid}->agent:${agentId}`, source: tid, target: `agent:${agentId}`, relation: 'assigned_to' })
        }
      }
      if (task.parentTaskId && nodeIds.has(`task:${task.parentTaskId}`)) {
        edgeList.push({ id: `${tid}->parent:${task.parentTaskId}`, source: tid, target: `task:${task.parentTaskId}`, relation: 'subtask_of' })
      }
    }

    for (const goal of goalItems.slice(0, 12)) {
      const gid = `goal:${goal.id}`
      addNode({
        id: gid,
        label: goal.title,
        category: 'conversation',
        summary: `${goal.planning ? 'Bounded planning' : 'Draft intake'} · ${goal.messages.length} message(s)`,
        provenance: import.meta.env.VITE_SHOWCASE ? 'demonstration' : 'native',
        timestamp: goal.createdAt,
        sourceRoute: '/',
        goalId: goal.id,
      })
      if (nodeIds.has(`task:${goal.taskId}`)) {
        edgeList.push({ id: `${gid}->task:${goal.taskId}`, source: gid, target: `task:${goal.taskId}`, relation: 'linked_task' })
      }
    }

    for (const approval of approvals.slice(0, 10)) {
      const aid = `approval:${approval.id}`
      addNode({
        id: aid,
        label: approval.title,
        category: 'decision',
        summary: `${approval.status} · ${approval.riskLevel} risk · ${approval.reason}`,
        provenance: import.meta.env.VITE_SHOWCASE ? 'demonstration' : 'native',
        timestamp: approval.reviewedAt ?? approval.createdAt,
        sourceRoute: `/approvals?id=${encodeURIComponent(approval.id)}`,
        taskId: approval.taskId,
        approvalId: approval.id,
      })
      if (nodeIds.has(`task:${approval.taskId}`)) {
        edgeList.push({ id: `${aid}->task:${approval.taskId}`, source: aid, target: `task:${approval.taskId}`, relation: 'gates' })
      }
    }

    for (const libArt of reviewedArtifacts.slice(0, 12)) {
      const fid = `artifact:${libArt.id}`
      addNode({
        id: fid,
        label: libArt.name,
        category: 'artifact',
        summary: libArt.summary || `Accepted deliverable (${libArt.resultHash.slice(0, 10)})`,
        provenance: import.meta.env.VITE_SHOWCASE ? 'demonstration' : 'native',
        timestamp: libArt.review.reviewedAt || libArt.createdAt,
        sourceRoute: `/library?artifact=${encodeURIComponent(libArt.id)}`,
        taskId: libArt.taskId,
        artifactId: libArt.id,
      })
      if (nodeIds.has(`task:${libArt.taskId}`)) {
        edgeList.push({ id: `${fid}->task:${libArt.taskId}`, source: fid, target: `task:${libArt.taskId}`, relation: 'verified_for' })
      }
    }

    for (const artifact of artifacts.slice(0, 12)) {
      const fid = `artifact:${artifact.id}`
      addNode({
        id: fid,
        label: artifact.name,
        category: 'artifact',
        summary: artifact.summary || artifact.type,
        provenance: import.meta.env.VITE_SHOWCASE ? 'demonstration' : 'native',
        timestamp: artifact.createdAt,
        sourceRoute: '/library',
        taskId: artifact.taskId,
      })
      if (nodeIds.has(`task:${artifact.taskId}`)) {
        edgeList.push({ id: `${fid}->task:${artifact.taskId}`, source: fid, target: `task:${artifact.taskId}`, relation: 'produced_by' })
      }
    }

    for (const event of auditEvents.slice(0, 8)) {
      const eid = `decision:${event.id}`
      addNode({
        id: eid,
        label: event.summary,
        category: 'decision',
        summary: `${event.eventType} · seq #${event.sequenceNumber}`,
        provenance: event.payload.simulated === true || import.meta.env.VITE_SHOWCASE ? 'demonstration' : 'native',
        timestamp: event.timestamp,
        sourceRoute: `/audit?event=${encodeURIComponent(event.id)}`,
        taskId: event.taskId ?? undefined,
        eventId: event.id,
      })
      if (event.taskId && nodeIds.has(`task:${event.taskId}`)) {
        edgeList.push({ id: `${eid}->task:${event.taskId}`, source: eid, target: `task:${event.taskId}`, relation: 'recorded_for' })
      }
    }

    return { nodes: nodeList, edges: edgeList }
  }, [tasks, agents, approvals, artifacts, reviewedArtifacts, auditEvents, goalItems])

  const categoryCounts = useMemo(() => {
    const counts: Record<MemoryCategory, number> = { project: 0, agent: 0, task: 0, decision: 0, artifact: 0, conversation: 0 }
    for (const node of nodes) counts[node.category] += 1
    return counts
  }, [nodes])

  const needle = query.trim().toLowerCase()
  const filteredNodes = useMemo(
    () => nodes.filter(node =>
      activeCategories.has(node.category)
      && (!needle || [node.label, node.summary, node.category, node.projectId ?? ''].join(' ').toLowerCase().includes(needle))),
    [nodes, activeCategories, needle],
  )
  const filteredNodeMap = useMemo(() => new Map(filteredNodes.map(n => [n.id, n])), [filteredNodes])
  const visibleSet = useMemo(() => new Set(filteredNodes.map(n => n.id)), [filteredNodes])
  const filteredEdges = useMemo(
    () => edges.filter(e => visibleSet.has(e.source) && visibleSet.has(e.target)),
    [edges, visibleSet],
  )

  // Deterministic clustered radial seed + light repulsion pass inside 1080x600 SVG canvas
  const positioned = useMemo(() => {
    const W = 1080
    const H = 600
    const cx = W / 2
    const cy = H / 2
    const byCat = new Map<MemoryCategory, MemoryNode[]>()
    for (const cat of CATEGORIES) byCat.set(cat, [])
    for (const n of filteredNodes) byCat.get(n.category)?.push(n)

    const sectorConfig: Record<MemoryCategory, { cx: number; cy: number; rx: number; ry: number }> = {
      project: { cx, cy: cy - 12, rx: 165, ry: 96 },
      agent: { cx, cy: cy + 172, rx: 225, ry: 80 },
      task: { cx: cx + 295, cy: cy - 95, rx: 205, ry: 145 },
      conversation: { cx: cx - 295, cy: cy - 110, rx: 180, ry: 112 },
      artifact: { cx: cx - 320, cy: cy + 100, rx: 175, ry: 115 },
      decision: { cx: cx + 300, cy: cy + 148, rx: 185, ry: 105 },
    }

    const pts = new Map<string, { x: number; y: number }>()
    CATEGORIES.forEach(cat => {
      const group = byCat.get(cat) ?? []
      const cfg = sectorConfig[cat]
      group.forEach((node, idx) => {
        const golden = idx * 2.3999632
        const t = group.length <= 1 ? 0 : Math.sqrt((idx + 0.5) / group.length)
        pts.set(node.id, {
          x: cfg.cx + Math.cos(golden) * cfg.rx * t,
          y: cfg.cy + Math.sin(golden) * cfg.ry * t,
        })
      })
    })

    // Bounded pairwise repulsion so no two medallions ever pile onto one another
    const list = filteredNodes.map(n => n.id)
    const minDist = 58
    for (let iter = 0; iter < 22; iter += 1) {
      for (let i = 0; i < list.length; i += 1) {
        const a = pts.get(list[i]!)!
        for (let j = i + 1; j < list.length; j += 1) {
          const b = pts.get(list[j]!)!
          const dx = b.x - a.x
          const dy = b.y - a.y
          const d2 = dx * dx + dy * dy
          if (d2 > 0.01 && d2 < minDist * minDist) {
            const d = Math.sqrt(d2)
            const push = ((minDist - d) / d) * 0.35
            a.x -= dx * push
            a.y -= dy * push
            b.x += dx * push
            b.y += dy * push
          }
        }
        a.x = Math.max(54, Math.min(W - 64, a.x))
        a.y = Math.max(52, Math.min(H - 42, a.y))
      }
    }

    const finalCoords = new Map<string, { x: number; y: number }>()
    pts.forEach((val, key) => finalCoords.set(key, { x: Math.round(val.x), y: Math.round(val.y) }))
    return finalCoords
  }, [filteredNodes])

  const selectedNode = filteredNodes.find(n => n.id === selectedId)
    ?? filteredNodes.find(n => n.category === 'project')
    ?? filteredNodes[0]
    ?? null
  const activeFocusId = hoveredId ?? selectedNode?.id ?? null

  const relatedEdges = useMemo(
    () => (selectedNode ? filteredEdges.filter(e => e.source === selectedNode.id || e.target === selectedNode.id) : []),
    [selectedNode, filteredEdges],
  )

  const focusNeighborIds = useMemo(() => {
    const ids = new Set<string>()
    if (!activeFocusId) return ids
    ids.add(activeFocusId)
    for (const edge of filteredEdges) {
      if (edge.source === activeFocusId) ids.add(edge.target)
      else if (edge.target === activeFocusId) ids.add(edge.source)
    }
    return ids
  }, [activeFocusId, filteredEdges])

  const toggleCategory = (cat: MemoryCategory) => {
    setActiveCategories(prev => {
      const next = new Set(prev)
      if (next.has(cat)) {
        if (next.size > 1) next.delete(cat)
      } else {
        next.add(cat)
      }
      return next
    })
  }

  const handleCanvasMouseDown = (event: MouseEvent<HTMLDivElement>) => {
    if ((event.target as HTMLElement).closest('.memory-node-group')) return
    setDragOrigin({ x: event.clientX - pan.x, y: event.clientY - pan.y })
  }
  const handleCanvasMouseMove = (event: MouseEvent<HTMLDivElement>) => {
    if (!dragOrigin) return
    setPan({ x: event.clientX - dragOrigin.x, y: event.clientY - dragOrigin.y })
  }
  const handleCanvasMouseUp = () => setDragOrigin(null)

  const openOrigin = (node: MemoryNode) => {
    if (node.goalId && goals?.open) { void goals.open(node.goalId); navigate('/'); return }
    if (node.artifactId) { navigate(`/library?artifact=${encodeURIComponent(node.artifactId)}`); return }
    if (node.agentId) { selectAgent(node.agentId); return }
    if (node.sourceRoute) { navigate(node.sourceRoute); return }
    if (node.taskId) { selectTask(node.taskId); return }
  }

  const selectedMeta = selectedNode ? CATEGORY_META[selectedNode.category] : null
  const SelectedIcon = selectedMeta?.icon
  const reducedMotion =
    typeof window !== 'undefined' && typeof window.matchMedia === 'function'
      ? Boolean(window.matchMedia('(prefers-reduced-motion: reduce)').matches)
      : false

  return (
    <section
      className={`memory-workspace ws-obsidian-shell${expandedGraph ? ' is-graph-expanded' : ''}`}
      aria-labelledby="memory-title"
    >
      <WorkspaceAtmosphereCanvas
        variant="lattice"
        accentHex={selectedMeta?.color ?? '#a78bfa'}
        secondaryHex="#38bdf8"
        intensity={Math.min(1, filteredNodes.length / 42)}
      />
      <header className="memory-command-bar">
        <div className="memory-bar-left">
          <div>
            <p className="eyebrow">Knowledge &amp; provenance</p>
            <h1 id="memory-title">Memory</h1>
          </div>
          <div className="memory-telemetry-pill">
            {filteredNodes.length > 0 && <span className="ws-live-pulse is-violet" aria-hidden="true" />}
            <span><strong>{filteredNodes.length}</strong> nodes</span>
            <span aria-hidden="true">·</span>
            <span><strong>{filteredEdges.length}</strong> links</span>
            {import.meta.env.VITE_SHOWCASE && <span className="memory-demo-tag">Showcase</span>}
          </div>
        </div>

        <div className="memory-bar-center">
          <div className="memory-tabs" role="group" aria-label="Memory view mode">
            <button type="button" aria-pressed={view === 'graph'} onClick={() => setView('graph')}>Knowledge Graph</button>
            <button type="button" aria-pressed={view === 'hierarchy'} onClick={() => setView('hierarchy')}>Hierarchy</button>
            <button type="button" aria-pressed={view === 'timeline'} onClick={() => setView('timeline')}>Timeline</button>
          </div>
          <label className="memory-search">
            <input
              type="search"
              aria-label="Search memory nodes"
              placeholder="Search nodes, projects, agents…"
              value={query}
              onChange={event => setQuery(event.target.value)}
            />
          </label>
        </div>

        <div className="memory-bar-right">
          {view === 'graph' && (
            <button
              type="button"
              className="secondary memory-expand-btn"
              aria-pressed={expandedGraph}
              onClick={() => setExpandedGraph(v => !v)}
              title={expandedGraph ? 'Show inspector pane' : 'Expand graph canvas'}
            >
              {expandedGraph ? <Minimize2 size={14} /> : <Maximize2 size={14} />}
              <span>{expandedGraph ? 'Show inspector' : 'Expand graph'}</span>
            </button>
          )}
          <Link className="secondary memory-library-link" to="/library">Open Library →</Link>
        </div>
      </header>

      <div className="memory-main">
        <div className="memory-stage">
          {view === 'graph' && (
            <div
              className="memory-graph-canvas"
              onMouseDown={handleCanvasMouseDown}
              onMouseMove={handleCanvasMouseMove}
              onMouseUp={handleCanvasMouseUp}
              onMouseLeave={handleCanvasMouseUp}
            >
              {/* Floating Glass Category Filter Strip */}
              <div className="memory-floating-filters" role="group" aria-label="Filter memory categories">
                {CATEGORIES.map(cat => {
                  const meta = CATEGORY_META[cat]
                  return (
                    <button
                      key={cat}
                      type="button"
                      className="memory-chip"
                      aria-pressed={activeCategories.has(cat)}
                      onClick={() => toggleCategory(cat)}
                    >
                      <span className="memory-dot" style={{ background: meta.color }} />
                      <span>{meta.label}</span>
                      <small>{categoryCounts[cat]}</small>
                    </button>
                  )
                })}
              </div>

              {/* Floating Bottom-Right Zoom & Reset Bar */}
              <div className="memory-floating-zoom">
                <button type="button" aria-label="Zoom out" onClick={() => setZoom(z => Math.max(0.6, Number((z - 0.15).toFixed(2))))}>−</button>
                <span>{Math.round(zoom * 100)}%</span>
                <button type="button" aria-label="Zoom in" onClick={() => setZoom(z => Math.min(2.2, Number((z + 0.15).toFixed(2))))}>+</button>
                <button type="button" onClick={() => { setZoom(1); setPan({ x: 0, y: 0 }) }}>Fit</button>
              </div>

              {filteredNodes.length === 0 ? (
                <div className="empty"><p>No memory nodes match the active filters.</p></div>
              ) : (
                <svg viewBox="0 0 1080 600" role="img" aria-label="Interactive memory knowledge graph">
                  <defs>
                    <radialGradient id="memoryNebula" cx="50%" cy="48%" r="54%">
                      <stop offset="0%" stopColor="#7c3aed" stopOpacity="0.16" />
                      <stop offset="55%" stopColor="#38bdf8" stopOpacity="0.05" />
                      <stop offset="100%" stopColor="#06070c" stopOpacity="0" />
                    </radialGradient>
                  </defs>
                  <g transform={`translate(${pan.x} ${pan.y}) translate(540 300) scale(${zoom}) translate(-540 -300)`}>
                    <rect width="1080" height="600" fill="url(#memoryNebula)" pointerEvents="none" />
                    <circle cx="540" cy="300" r="165" fill="none" stroke="rgba(255,255,255,0.038)" strokeWidth="1" pointerEvents="none" />
                    <circle cx="540" cy="300" r="295" fill="none" stroke="rgba(255,255,255,0.032)" strokeWidth="1" pointerEvents="none" />
                    <circle cx="540" cy="300" r="430" fill="none" stroke="rgba(255,255,255,0.024)" strokeDasharray="4 6" strokeWidth="1" pointerEvents="none" />
                    <g fill="rgba(148,163,184,0.22)" fontSize="9.5" fontWeight="600" letterSpacing="0.08em" pointerEvents="none">
                      <text x="150" y="96">CONVERSATIONS</text>
                      <text x="860" y="96">TASKS</text>
                      <text x="135" y="538">ARTIFACTS</text>
                      <text x="860" y="538">DECISIONS</text>
                    </g>

                    {filteredEdges.map(edge => {
                      const from = positioned.get(edge.source)
                      const to = positioned.get(edge.target)
                      if (!from || !to) return null
                      const highlighted = Boolean(activeFocusId && (edge.source === activeFocusId || edge.target === activeFocusId))
                      const sourceNode = filteredNodeMap.get(edge.source)
                      const edgeColor = sourceNode ? CATEGORY_META[sourceNode.category].color : '#a78bfa'
                      const mx = (from.x + to.x) / 2
                      const my = (from.y + to.y) / 2 - 18
                      const pathD = `M ${from.x} ${from.y} Q ${mx} ${my} ${to.x} ${to.y}`
                      return (
                        <g key={edge.id} pointerEvents="none">
                          <path
                            d={pathD}
                            fill="none"
                            stroke={highlighted ? edgeColor : 'rgba(255,255,255,0.18)'}
                            strokeWidth={highlighted ? 1.85 : 0.95}
                            strokeOpacity={highlighted ? 0.9 : activeFocusId ? 0.24 : 0.45}
                            className="memory-edge-path"
                          />
                          {!reducedMotion && highlighted && (!import.meta.env.VITE_SHOWCASE || Boolean(demoPulse)) && (
                            <circle r="2.6" fill={edgeColor} className="memory-edge-packet">
                              <animateMotion dur="2.6s" repeatCount="indefinite" path={pathD} />
                            </circle>
                          )}
                        </g>
                      )
                    })}

                    {filteredNodes.map(node => {
                      const pt = positioned.get(node.id)
                      if (!pt) return null
                      const meta = CATEGORY_META[node.category]
                      const isSelected = selectedNode?.id === node.id
                      const isNeighbor = focusNeighborIds.has(node.id)
                      const dimmed = Boolean(activeFocusId && !isNeighbor)
                      const radius = node.category === 'project' ? 14 : node.category === 'agent' ? 11 : 8
                      const showLabel = isSelected || isNeighbor || node.category === 'project' || node.category === 'agent' || zoom >= 1.2 || filteredNodes.length <= 20
                      return (
                        <g
                          key={node.id}
                          className={`memory-node-group${dimmed ? ' is-dimmed' : ''}`}
                          transform={`translate(${pt.x} ${pt.y})`}
                          tabIndex={0}
                          role="button"
                          aria-label={`Select memory node ${node.label}`}
                          onClick={() => setSelectedId(node.id)}
                          onMouseEnter={() => setHoveredId(node.id)}
                          onMouseLeave={() => setHoveredId(null)}
                          onKeyDown={event => {
                            if (event.key === 'Enter' || event.key === ' ') {
                              event.preventDefault()
                              setSelectedId(node.id)
                            }
                          }}
                        >
                          <circle r={radius + 14} fill="transparent" />
                          {isSelected && (
                            <circle r={radius + 8} fill={meta.glow} fillOpacity={0.22} stroke={meta.color} strokeWidth={1.6} />
                          )}
                          {!isSelected && isNeighbor && (
                            <circle r={radius + 4} fill="none" stroke={meta.color} strokeOpacity={0.5} strokeWidth={1.1} />
                          )}
                          <circle
                            r={radius}
                            fill={meta.color}
                            fillOpacity={isSelected ? 1 : 0.88}
                            stroke="#080910"
                            strokeWidth={1.8}
                          />
                          <circle r={Math.max(2, radius * 0.34)} fill="#ffffff" fillOpacity={0.85} />
                          {showLabel && (() => {
                            const alignRightEdge = pt.x > 700
                            return (
                              <text
                                className={`memory-node-label${isSelected ? ' is-selected' : ''}`}
                                x={alignRightEdge ? -(radius + 7) : radius + 7}
                                y={4}
                                textAnchor={alignRightEdge ? 'end' : 'start'}
                              >
                                {node.label.length > 22 ? `${node.label.slice(0, 21)}…` : node.label}
                              </text>
                            )
                          })()}
                        </g>
                      )
                    })}
                  </g>
                </svg>
              )}
            </div>
          )}

          {view === 'hierarchy' && (
            <div className="memory-subview-scroll">
              <div className="memory-hierarchy-filters" role="group" aria-label="Filter memory categories">
                {CATEGORIES.map(cat => (
                  <button
                    key={cat}
                    type="button"
                    className="memory-chip"
                    aria-pressed={activeCategories.has(cat)}
                    onClick={() => toggleCategory(cat)}
                  >
                    <span className="memory-dot" style={{ background: CATEGORY_META[cat].color }} />
                    {CATEGORY_META[cat].label}
                  </button>
                ))}
              </div>
              <div className="memory-hierarchy">
                {CATEGORIES.map(cat => {
                  const items = filteredNodes.filter(n => n.category === cat)
                  if (!items.length) return null
                  const meta = CATEGORY_META[cat]
                  const Icon = meta.icon
                  return (
                    <section className="memory-tree-group" key={cat}>
                      <header>
                        <span className="memory-tree-head-id">
                          <Icon size={15} style={{ color: meta.color }} />
                          <span>{meta.label}</span>
                        </span>
                        <span className="muted">{items.length}</span>
                      </header>
                      <div className="memory-tree-items">
                        {items.map(node => (
                          <button
                            key={node.id}
                            type="button"
                            aria-current={selectedNode?.id === node.id ? 'true' : undefined}
                            onClick={() => setSelectedId(node.id)}
                          >
                            <span className="memory-tree-item-label">
                              {node.agentId && <AgentAvatar id={node.agentId} name={node.label} size="xs" />}
                              <span>{node.label}</span>
                            </span>
                            <small className="muted">{node.provenance}</small>
                          </button>
                        ))}
                      </div>
                    </section>
                  )
                })}
              </div>
            </div>
          )}

          {view === 'timeline' && (
            <div className="memory-subview-scroll">
              <div className="memory-timeline">
                <div className="memory-dist-bars" aria-label="Memory category distribution">
                  {CATEGORIES.map(cat => {
                    const count = filteredNodes.filter(n => n.category === cat).length
                    const pct = filteredNodes.length ? Math.round((count / filteredNodes.length) * 100) : 0
                    return (
                      <div className="memory-dist-row" key={cat}>
                        <span>{CATEGORY_META[cat].label}</span>
                        <div className="memory-dist-track">
                          <div className="memory-dist-fill" style={{ width: `${pct}%`, background: CATEGORY_META[cat].color }} />
                        </div>
                        <span className="muted">{count}</span>
                      </div>
                    )
                  })}
                </div>
                <ol className="memory-timeline-list">
                  {[...filteredNodes]
                    .sort((a, b) => b.timestamp.localeCompare(a.timestamp))
                    .slice(0, 25)
                    .map(node => (
                      <li key={node.id}>
                        <button type="button" aria-current={selectedNode?.id === node.id ? 'true' : undefined} onClick={() => setSelectedId(node.id)}>
                          <span className="memory-timeline-main">
                            {node.agentId ? (
                              <AgentAvatar id={node.agentId} name={node.label} size="xs" />
                            ) : (
                              <span className="memory-dot" style={{ background: CATEGORY_META[node.category].color }} />
                            )}
                            <span>
                              <strong>{node.label}</strong>
                              <small className="muted">{CATEGORY_META[node.category].label} · {node.summary}</small>
                            </span>
                          </span>
                          <time className="muted" dateTime={node.timestamp}>{new Date(node.timestamp).toLocaleDateString()}</time>
                        </button>
                      </li>
                    ))}
                </ol>
              </div>
            </div>
          )}
        </div>

        {(!expandedGraph || view !== 'graph') && (
          <motion.aside
            key={selectedNode?.id ?? 'empty'}
            initial={{ opacity: 0.78, y: 4 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.14 }}
            className="memory-inspector"
            aria-label="Memory node inspector"
          >
            {selectedNode && selectedMeta && SelectedIcon ? (
              <>
                <div className="memory-inspector-head">
                  {selectedNode.agentId ? (
                    <AgentAvatar id={selectedNode.agentId} name={selectedNode.label} size="md" active />
                  ) : (
                    <span
                      className="memory-inspector-glyph"
                      style={{ '--cat-color': selectedMeta.color, '--cat-glow': selectedMeta.glow } as CSSProperties}
                    >
                      <SelectedIcon size={18} strokeWidth={1.85} />
                    </span>
                  )}
                  <div className="memory-inspector-titles">
                    <div className="memory-inspector-tags">
                      <span className="memory-cat-badge" style={{ color: selectedMeta.color, borderColor: selectedMeta.color }}>
                        {selectedMeta.label}
                      </span>
                      <span className="memory-prov-badge">{selectedNode.provenance}</span>
                    </div>
                    <h2>{selectedNode.label}</h2>
                  </div>
                </div>

                <p className="memory-inspector-summary">{selectedNode.summary}</p>

                <dl className="memory-inspector-meta">
                  <div><dt>Recorded</dt><dd>{new Date(selectedNode.timestamp).toLocaleString()}</dd></div>
                  {selectedNode.projectId && <div><dt>Project</dt><dd>{selectedNode.projectId}</dd></div>}
                </dl>

                {(selectedNode.taskId || selectedNode.agentId || selectedNode.sourceRoute) && (
                  <button type="button" className="secondary" onClick={() => openOrigin(selectedNode)}>
                    Open source record <NavIcon name="next" />
                  </button>
                )}

                <div className="memory-relations">
                  <h3>Connected memory ({relatedEdges.length})</h3>
                  <div className="memory-relations-list">
                    {!relatedEdges.length && (
                      <p className="muted" style={{ margin: 0, fontSize: '0.78rem' }}>No linked edges in the active filter.</p>
                    )}
                    {relatedEdges.map(edge => {
                      const otherId = edge.source === selectedNode.id ? edge.target : edge.source
                      const other = filteredNodeMap.get(otherId)
                      if (!other) return null
                      const otherMeta = CATEGORY_META[other.category]
                      return (
                        <button key={edge.id} type="button" onClick={() => setSelectedId(other.id)}>
                          <span className="memory-rel-left">
                            {other.agentId ? (
                              <AgentAvatar id={other.agentId} name={other.label} size="xs" />
                            ) : (
                              <span className="memory-dot" style={{ background: otherMeta.color }} />
                            )}
                            <span className="memory-rel-label">{other.label}</span>
                          </span>
                          <small className="muted">{edge.relation.replaceAll('_', ' ')}</small>
                        </button>
                      )
                    })}
                  </div>
                </div>
              </>
            ) : (
              <p className="muted">Select a node to inspect its provenance and relationships.</p>
            )}

            <details className="memory-boundary-details">
              <summary>Future memory engine boundary</summary>
              <p>
                Projects native workspace entities (projects, tasks, agents, approvals, artifacts, and audit events). Dedicated open-source vector/graph memory storage will integrate through these contracts later.
              </p>
            </details>
          </motion.aside>
        )}
      </div>
    </section>
  )
}
