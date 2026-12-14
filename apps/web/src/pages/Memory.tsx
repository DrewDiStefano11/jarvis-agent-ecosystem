import { useMemo, useState, type MouseEvent } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { NavIcon } from '../components/NavIcon'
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
}

export interface MemoryEdge {
  id: string
  source: string
  target: string
  relation: string
}

const categoryColors: Record<MemoryCategory, string> = {
  project: '#a78bfa',
  task: '#60a5fa',
  agent: '#34d399',
  decision: '#fbbf24',
  artifact: '#f472b6',
  conversation: '#c084fc',
}

const categoryLabels: Record<MemoryCategory, string> = {
  project: 'Projects',
  task: 'Tasks',
  agent: 'Agents',
  decision: 'Decisions',
  artifact: 'Artifacts',
  conversation: 'Conversations',
}

type ViewMode = 'graph' | 'hierarchy' | 'timeline'

export function Memory() {
  const { tasks, agents, approvals, artifacts, auditEvents, goals, selectTask, selectAgent } = useAppStore()
  const navigate = useNavigate()
  const [view, setView] = useState<ViewMode>('graph')
  const [query, setQuery] = useState('')
  const [activeCategories, setActiveCategories] = useState<Set<MemoryCategory>>(
    () => new Set(['project', 'task', 'agent', 'decision', 'artifact', 'conversation']),
  )
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [hoveredId, setHoveredId] = useState<string | null>(null)
  const [zoom, setZoom] = useState(1)
  const [pan, setPan] = useState({ x: 0, y: 0 })
  const [dragOrigin, setDragOrigin] = useState<{ x: number; y: number } | null>(null)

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

    for (const goal of goals.items.slice(0, 12)) {
      const gid = `goal:${goal.id}`
      addNode({
        id: gid,
        label: goal.title,
        category: 'conversation',
        summary: `${goal.planning ? 'Bounded planning' : 'Draft intake'} · ${goal.messages.length} message(s)`,
        provenance: import.meta.env.VITE_SHOWCASE ? 'demonstration' : 'native',
        timestamp: goal.createdAt,
        sourceRoute: '/',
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
        sourceRoute: '/approvals',
        taskId: approval.taskId,
      })
      if (nodeIds.has(`task:${approval.taskId}`)) {
        edgeList.push({ id: `${aid}->task:${approval.taskId}`, source: aid, target: `task:${approval.taskId}`, relation: 'gates' })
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
        sourceRoute: '/audit',
        taskId: event.taskId ?? undefined,
      })
      if (event.taskId && nodeIds.has(`task:${event.taskId}`)) {
        edgeList.push({ id: `${eid}->task:${event.taskId}`, source: eid, target: `task:${event.taskId}`, relation: 'recorded_for' })
      }
    }

    return { nodes: nodeList, edges: edgeList }
  }, [tasks, agents, approvals, artifacts, auditEvents, goals.items])

  const needle = query.trim().toLowerCase()
  const filteredNodes = useMemo(
    () => nodes.filter(node =>
      activeCategories.has(node.category)
      && (!needle || [node.label, node.summary, node.category, node.projectId ?? ''].join(' ').toLowerCase().includes(needle))),
    [nodes, activeCategories, needle],
  )
  const visibleSet = useMemo(() => new Set(filteredNodes.map(n => n.id)), [filteredNodes])
  const filteredEdges = useMemo(
    () => edges.filter(e => visibleSet.has(e.source) && visibleSet.has(e.target)),
    [edges, visibleSet],
  )

  // Deterministic spacious clustered radial layout inside 1040x560 SVG viewBox
  const positioned = useMemo(() => {
    const cx = 520
    const cy = 280
    const catOrder: MemoryCategory[] = ['project', 'task', 'conversation', 'agent', 'decision', 'artifact']
    const byCat = new Map<MemoryCategory, MemoryNode[]>()
    for (const cat of catOrder) byCat.set(cat, [])
    for (const n of filteredNodes) byCat.get(n.category)?.push(n)

    const coords = new Map<string, { x: number; y: number }>()
    catOrder.forEach((cat, catIdx) => {
      const group = byCat.get(cat) ?? []
      const sectorAngle = (catIdx / catOrder.length) * Math.PI * 2 - Math.PI / 2
      const clusterRadiusX = cat === 'project' ? 95 : 325
      const clusterRadiusY = cat === 'project' ? 68 : 182
      const clusterCx = cx + Math.cos(sectorAngle) * clusterRadiusX
      const clusterCy = cy + Math.sin(sectorAngle) * clusterRadiusY
      group.forEach((node, idx) => {
        const localAngle = (idx / Math.max(1, group.length)) * Math.PI * 2 + catIdx * 0.45
        const ring = Math.floor(idx / 6)
        const localR = group.length <= 1 ? 0 : 48 + (idx % 2) * 28 + ring * 34
        coords.set(node.id, {
          x: Math.max(70, Math.min(895, Math.round(clusterCx + Math.cos(localAngle) * localR))),
          y: Math.max(38, Math.min(522, Math.round(clusterCy + Math.sin(localAngle) * localR))),
        })
      })
    })
    return coords
  }, [filteredNodes])

  const selectedNode = filteredNodes.find(n => n.id === selectedId) ?? filteredNodes[0] ?? null
  const relatedEdges = selectedNode
    ? filteredEdges.filter(e => e.source === selectedNode.id || e.target === selectedNode.id)
    : []

  const toggleCategory = (cat: MemoryCategory) => {
    setActiveCategories(prev => {
      const next = new Set(prev)
      if (next.has(cat)) { if (next.size > 1) next.delete(cat) }
      else next.add(cat)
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
    if (node.taskId && !node.sourceRoute) { selectTask(node.taskId); return }
    if (node.agentId) { selectAgent(node.agentId); return }
    if (node.sourceRoute) navigate(node.sourceRoute)
  }

  return (
    <section className="memory-workspace" aria-labelledby="memory-title">
      <header className="page-title">
        <div>
          <p className="eyebrow">Knowledge &amp; provenance</p>
          <h1 id="memory-title">Memory</h1>
          <p>
            Interactive knowledge graph, hierarchy, and decision timeline across loaded workspace entities.
            {import.meta.env.VITE_SHOWCASE ? ' Read-only demonstration records.' : ''}
          </p>
        </div>
        <Link className="secondary" to="/library">Open Library →</Link>
      </header>

      <div className="memory-toolbar">
        <div className="memory-tabs" role="group" aria-label="Memory view mode">
          <button type="button" aria-pressed={view === 'graph'} onClick={() => setView('graph')}>Knowledge Graph</button>
          <button type="button" aria-pressed={view === 'hierarchy'} onClick={() => setView('hierarchy')}>Hierarchy</button>
          <button type="button" aria-pressed={view === 'timeline'} onClick={() => setView('timeline')}>Timeline</button>
        </div>

        <label className="memory-search">
          <input
            type="search"
            aria-label="Search memory nodes"
            placeholder="Search projects, tasks, agents, decisions, artifacts…"
            value={query}
            onChange={event => setQuery(event.target.value)}
          />
        </label>

        <div className="memory-filters" role="group" aria-label="Filter memory categories">
          {(Object.keys(categoryLabels) as MemoryCategory[]).map(cat => (
            <button
              key={cat}
              type="button"
              className="memory-chip"
              aria-pressed={activeCategories.has(cat)}
              onClick={() => toggleCategory(cat)}
            >
              <span className="memory-dot" style={{ background: categoryColors[cat] }} />
              {categoryLabels[cat]}
            </button>
          ))}
        </div>
      </div>

      <div className="memory-main">
        <div className="memory-stage">
          <div className="memory-stage-bar">
            <span>{filteredNodes.length} nodes · {filteredEdges.length} relationships</span>
            {view === 'graph' && (
              <div className="memory-zoom-controls">
                <button type="button" className="secondary" aria-label="Zoom out" onClick={() => setZoom(z => Math.max(0.6, Number((z - 0.15).toFixed(2))))}>−</button>
                <span>{Math.round(zoom * 100)}%</span>
                <button type="button" className="secondary" aria-label="Zoom in" onClick={() => setZoom(z => Math.min(2.2, Number((z + 0.15).toFixed(2))))}>+</button>
                <button type="button" className="secondary" onClick={() => { setZoom(1); setPan({ x: 0, y: 0 }) }}>Reset</button>
              </div>
            )}
          </div>

          {view === 'graph' && (
            <div
              className="memory-graph-canvas"
              onMouseDown={handleCanvasMouseDown}
              onMouseMove={handleCanvasMouseMove}
              onMouseUp={handleCanvasMouseUp}
              onMouseLeave={handleCanvasMouseUp}
            >
              {filteredNodes.length === 0 ? (
                <div className="empty"><p>No memory nodes match the active filters.</p></div>
              ) : (
                <svg viewBox="0 0 1040 560" role="img" aria-label="Interactive memory knowledge graph">
                  <g transform={`translate(${pan.x} ${pan.y}) translate(520 280) scale(${zoom}) translate(-520 -280)`}>
                    {filteredEdges.map(edge => {
                      const from = positioned.get(edge.source)
                      const to = positioned.get(edge.target)
                      if (!from || !to) return null
                      const highlighted = selectedNode?.id === edge.source || selectedNode?.id === edge.target || hoveredId === edge.source || hoveredId === edge.target
                      return (
                        <line
                          key={edge.id}
                          className={highlighted ? 'memory-edge-active' : undefined}
                          x1={from.x}
                          y1={from.y}
                          x2={to.x}
                          y2={to.y}
                          stroke={highlighted ? '#a78bfa' : 'rgba(255,255,255,0.11)'}
                          strokeWidth={highlighted ? 1.85 : 1}
                          strokeOpacity={highlighted ? 0.92 : 0.6}
                        />
                      )
                    })}
                    {filteredNodes.map(node => {
                      const pt = positioned.get(node.id)
                      if (!pt) return null
                      const isSelected = selectedNode?.id === node.id
                      const color = categoryColors[node.category]
                      const radius = node.category === 'project' ? 11 : node.category === 'agent' ? 9 : 7
                      return (
                        <g
                          key={node.id}
                          className="memory-node-group"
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
                          {isSelected && <circle r={radius + 6} fill="none" stroke={color} strokeWidth={1.6} strokeOpacity={0.75} />}
                          <circle r={radius} fill={color} fillOpacity={isSelected ? 1 : 0.85} stroke="#08080e" strokeWidth={1.5} />
                          <text className="memory-node-label" x={radius + 6} y={4}>
                            {node.label.length > 20 ? `${node.label.slice(0, 19)}…` : node.label}
                          </text>
                        </g>
                      )
                    })}
                  </g>
                </svg>
              )}
            </div>
          )}

          {view === 'hierarchy' && (
            <div className="memory-hierarchy">
              {(Object.keys(categoryLabels) as MemoryCategory[]).map(cat => {
                const items = filteredNodes.filter(n => n.category === cat)
                if (!items.length) return null
                return (
                  <section className="memory-tree-group" key={cat}>
                    <header>
                      <span><span className="memory-dot" style={{ background: categoryColors[cat], marginRight: 8 }} />{categoryLabels[cat]}</span>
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
                          <span>{node.label}</span>
                          <small className="muted">{node.provenance}</small>
                        </button>
                      ))}
                    </div>
                  </section>
                )
              })}
            </div>
          )}

          {view === 'timeline' && (
            <div className="memory-timeline">
              <div className="memory-dist-bars" aria-label="Memory category distribution">
                {(Object.keys(categoryLabels) as MemoryCategory[]).map(cat => {
                  const count = filteredNodes.filter(n => n.category === cat).length
                  const pct = filteredNodes.length ? Math.round((count / filteredNodes.length) * 100) : 0
                  return (
                    <div className="memory-dist-row" key={cat}>
                      <span>{categoryLabels[cat]}</span>
                      <div className="memory-dist-track">
                        <div className="memory-dist-fill" style={{ width: `${pct}%`, background: categoryColors[cat] }} />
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
                      <button type="button" onClick={() => setSelectedId(node.id)}>
                        <span>
                          <strong>{node.label}</strong>
                          <small className="muted" style={{ display: 'block' }}>{categoryLabels[node.category]} · {node.summary}</small>
                        </span>
                        <time className="muted" dateTime={node.timestamp}>{new Date(node.timestamp).toLocaleDateString()}</time>
                      </button>
                    </li>
                  ))}
              </ol>
            </div>
          )}
        </div>

        <aside className="memory-inspector" aria-label="Memory node inspector">
          {selectedNode ? (
            <>
              <div>
                <span className="eyebrow" style={{ color: categoryColors[selectedNode.category] }}>
                  {categoryLabels[selectedNode.category]}
                </span>
                <h2>{selectedNode.label}</h2>
              </div>
              <p className="muted" style={{ margin: 0, fontSize: '0.84rem' }}>{selectedNode.summary}</p>
              <dl className="memory-inspector-meta">
                <div><dt>Provenance</dt><dd>{selectedNode.provenance}</dd></div>
                <div><dt>Recorded</dt><dd>{new Date(selectedNode.timestamp).toLocaleString()}</dd></div>
                {selectedNode.projectId && <div><dt>Project</dt><dd>{selectedNode.projectId}</dd></div>}
              </dl>
              {(selectedNode.taskId || selectedNode.agentId || selectedNode.sourceRoute) && (
                <button type="button" className="secondary" onClick={() => openOrigin(selectedNode)}>
                  Open source record <NavIcon name="next" />
                </button>
              )}
              <div className="memory-relations">
                <h3>Relationships ({relatedEdges.length})</h3>
                {!relatedEdges.length && <p className="muted" style={{ margin: 0, fontSize: '0.8rem' }}>No linked edges in the current filter.</p>}
                {relatedEdges.map(edge => {
                  const otherId = edge.source === selectedNode.id ? edge.target : edge.source
                  const other = filteredNodes.find(n => n.id === otherId)
                  if (!other) return null
                  return (
                    <button key={edge.id} type="button" onClick={() => setSelectedId(other.id)}>
                      <span>{other.label}</span>
                      <small className="muted">{edge.relation.replaceAll('_', ' ')}</small>
                    </button>
                  )
                })}
              </div>
            </>
          ) : (
            <p className="muted">Select a node to inspect its provenance and relationships.</p>
          )}
          <div className="memory-boundary-note">
            <strong>Memory architecture boundary:</strong> This view projects native workspace records (projects, tasks, agents, approvals, artifacts, and audit events). Dedicated vector/graph memory storage will integrate here in a future campaign.
          </div>
        </aside>
      </div>
    </section>
  )
}
