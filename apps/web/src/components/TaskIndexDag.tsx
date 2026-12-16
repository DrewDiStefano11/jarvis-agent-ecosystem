import { useEffect, useMemo, useRef, useState } from 'react'
import type { Task } from '../types/contracts'

interface TaskIndexDagProps {
  tasks: Task[]
  selectedTaskId?: string
  reducedMotion: boolean | null
  statusAccent: Record<string, string>
  onSelect: (id: string) => void
  onInspect: (id: string) => void
}

interface PositionedNode {
  task: Task
  layer: number
  x: number
  y: number
  w: number
  h: number
}

interface DagEdge {
  id: string
  fromId: string
  toId: string
  kind: 'parent' | 'blocked'
  active: boolean
}

export function TaskIndexDag({
  tasks,
  selectedTaskId,
  reducedMotion,
  statusAccent,
  onSelect,
  onInspect,
}: TaskIndexDagProps) {
  const containerRef = useRef<HTMLDivElement | null>(null)
  const [size, setSize] = useState({ width: 840, height: 420 })
  const [hoveredId, setHoveredId] = useState<string | null>(null)

  useEffect(() => {
    const el = containerRef.current
    if (!el || typeof ResizeObserver === 'undefined') return
    const update = () => {
      const rect = el.getBoundingClientRect()
      if (rect.width > 120 && rect.height > 120) {
        setSize({
          width: Math.round(rect.width),
          height: Math.max(300, Math.round(rect.height)),
        })
      }
    }
    update()
    const obs = new ResizeObserver(update)
    obs.observe(el)
    return () => obs.disconnect()
  }, [])

  const { nodes, edges, viewW, viewH, layerLabels } = useMemo(() => {
    const visible = tasks.slice(0, 14)
    const idSet = new Set(visible.map(t => t.id))
    const byId = new Map(visible.map(t => [t.id, t]))

    const edgeList: DagEdge[] = []
    for (const node of visible) {
      if (node.parentTaskId && idSet.has(node.parentTaskId)) {
        edgeList.push({
          id: `parent:${node.parentTaskId}->${node.id}`,
          fromId: node.parentTaskId,
          toId: node.id,
          kind: 'parent',
          active: node.status === 'in_progress' || node.status === 'assigned',
        })
      }
      for (const dep of node.blockedBy) {
        if (idSet.has(dep) && dep !== node.parentTaskId) {
          edgeList.push({
            id: `dep:${dep}->${node.id}`,
            fromId: dep,
            toId: node.id,
            kind: 'blocked',
            active: false,
          })
        }
      }
    }

    const depthMap = new Map<string, number>()
    const getDepth = (id: string, trail = new Set<string>()): number => {
      const cached = depthMap.get(id)
      if (cached !== undefined) return cached
      if (trail.has(id)) return 0
      trail.add(id)
      const task = byId.get(id)
      if (!task) return 0
      let d = 0
      if (task.parentTaskId && idSet.has(task.parentTaskId)) {
        d = Math.max(d, getDepth(task.parentTaskId, trail) + 1)
      }
      for (const dep of task.blockedBy) {
        if (idSet.has(dep)) {
          d = Math.max(d, getDepth(dep, trail) + 1)
        }
      }
      trail.delete(id)
      depthMap.set(id, d)
      return d
    }

    for (const t of visible) getDepth(t.id)
    const maxLayer = Math.max(0, ...visible.map(t => depthMap.get(t.id) ?? 0))

    const w = Math.max(560, size.width - 16)
    const h = Math.max(320, size.height - 16)
    const padX = 28
    const padY = 44

    const colCount = maxLayer === 0 ? (visible.length > 4 ? 3 : Math.min(2, Math.max(1, visible.length))) : maxLayer + 1
    const cols: Task[][] = Array.from({ length: colCount }, () => [])

    if (maxLayer === 0) {
      visible.forEach((task, idx) => {
        cols[idx % colCount]!.push(task)
      })
    } else {
      visible.forEach(task => {
        const layer = Math.min(colCount - 1, depthMap.get(task.id) ?? 0)
        cols[layer]!.push(task)
      })
    }

    const maxRows = Math.max(1, ...cols.map(c => c.length))
    const neededH = Math.max(h, padY + maxRows * 76 + 24)
    const usableW = w - padX * 2
    const gapX = colCount > 1 ? Math.max(28, Math.min(84, usableW * 0.08)) : 0
    const cardW = Math.max(
      176,
      Math.min(268, Math.floor((usableW - gapX * (colCount - 1)) / colCount)),
    )
    const cardH = Math.max(56, Math.min(68, Math.floor((neededH - padY - 20 - (maxRows - 1) * 14) / maxRows)))
    const totalGridW = cardW * colCount + gapX * (colCount - 1)
    const startX = Math.max(padX, Math.round((w - totalGridW) / 2))

    const positioned: PositionedNode[] = []
    cols.forEach((colTasks, colIdx) => {
      const colTotalH = colTasks.length * cardH + Math.max(0, colTasks.length - 1) * 16
      const colStartY = padY + Math.max(0, Math.round((neededH - padY - 16 - colTotalH) / 2))
      const x = startX + colIdx * (cardW + gapX)
      colTasks.forEach((task, rowIdx) => {
        positioned.push({
          task,
          layer: colIdx,
          x,
          y: colStartY + rowIdx * (cardH + 16),
          w: cardW,
          h: cardH,
        })
      })
    })

    const labels = cols.map((colTasks, idx) => ({
      x: startX + idx * (cardW + gapX),
      w: cardW,
      label:
        maxLayer === 0
          ? `Execution Stream ${idx + 1} (${colTasks.length})`
          : idx === 0
            ? `Root Requests (${colTasks.length})`
            : idx === 1
              ? `Subtasks & Direct Dependencies (${colTasks.length})`
              : `Downstream Stage ${idx + 1} (${colTasks.length})`,
    }))

    return {
      nodes: positioned,
      edges: edgeList,
      viewW: w,
      viewH: neededH,
      layerLabels: labels,
    }
  }, [tasks, size.width, size.height])

  const posMap = useMemo(() => new Map(nodes.map(n => [n.task.id, n])), [nodes])
  const focusId = hoveredId ?? selectedTaskId ?? null

  const relatedIds = useMemo(() => {
    if (!focusId) return null
    const set = new Set<string>([focusId])
    for (const edge of edges) {
      if (edge.fromId === focusId || edge.toId === focusId) {
        set.add(edge.fromId)
        set.add(edge.toId)
      }
    }
    return set
  }, [focusId, edges])

  return (
    <div ref={containerRef} className="task-graph-view" aria-label="Task dependency graph">
      <svg
        viewBox={`0 0 ${viewW} ${viewH}`}
        role="img"
        aria-label="Task dependency and parent hierarchy graph"
        style={{ width: '100%', minHeight: 320, height: viewH }}
      >
        <defs>
          <pattern id="taskDagGrid" width="28" height="28" patternUnits="userSpaceOnUse">
            <path d="M 28 0 L 0 0 0 28" fill="none" stroke="rgba(167,139,250,0.05)" strokeWidth="1" />
          </pattern>
          <marker id="taskDagArrow" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="5.5" markerHeight="5.5" orient="auto-start-reverse">
            <path d="M 0 1 L 8 5 L 0 9 z" fill="rgba(167, 139, 250, 0.72)" />
          </marker>
          <marker id="taskDagArrowWarn" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="5.5" markerHeight="5.5" orient="auto-start-reverse">
            <path d="M 0 1 L 8 5 L 0 9 z" fill="rgba(251, 191, 36, 0.8)" />
          </marker>
        </defs>

        <rect width={viewW} height={viewH} fill="url(#taskDagGrid)" pointerEvents="none" />

        {layerLabels.map((col, idx) => (
          <g key={idx} pointerEvents="none">
            <rect
              x={col.x}
              y={10}
              width={col.w}
              height={22}
              rx={6}
              fill="rgba(255,255,255,0.03)"
              stroke="rgba(255,255,255,0.06)"
            />
            <text
              x={col.x + 10}
              y={24}
              fill="#94a3b8"
              fontSize="10"
              fontWeight="600"
              letterSpacing="0.04em"
            >
              {col.label.toUpperCase()}
            </text>
          </g>
        ))}

        {edges.map(edge => {
          const src = posMap.get(edge.fromId)
          const dst = posMap.get(edge.toId)
          if (!src || !dst) return null

          const sameCol = src.layer === dst.layer
          const x1 = sameCol ? src.x + src.w * 0.5 : src.x + src.w
          const y1 = src.y + src.h * 0.5
          const x2 = sameCol ? dst.x + dst.w * 0.5 : dst.x
          const y2 = dst.y + dst.h * 0.5
          const dx = sameCol ? 72 : Math.max(44, (x2 - x1) * 0.52)
          const pathD = sameCol
            ? `M ${x1} ${y1} C ${x1 + dx} ${y1}, ${x2 + dx} ${y2}, ${x2} ${y2}`
            : `M ${x1} ${y1} C ${x1 + dx} ${y1}, ${x2 - dx} ${y2}, ${x2} ${y2}`

          const highlighted = !relatedIds || (edge.fromId === focusId || edge.toId === focusId)
          const isBlocked = edge.kind === 'blocked'

          return (
            <g
              key={edge.id}
              pointerEvents="none"
              style={{ opacity: highlighted ? 1 : 0.2, transition: 'opacity 180ms ease' }}
            >
              <path
                d={pathD}
                fill="none"
                stroke={
                  isBlocked
                    ? 'rgba(251, 191, 36, 0.7)'
                    : highlighted && focusId
                      ? 'rgba(56, 189, 248, 0.78)'
                      : 'rgba(167, 139, 250, 0.45)'
                }
                strokeWidth={highlighted && focusId ? 2.1 : 1.5}
                strokeDasharray={isBlocked ? '5 4' : undefined}
                markerEnd={isBlocked ? 'url(#taskDagArrowWarn)' : 'url(#taskDagArrow)'}
              />
              {!reducedMotion && edge.active && (
                <circle r="3" fill="#38bdf8">
                  <animateMotion dur="2.4s" repeatCount="indefinite" path={pathD} />
                </circle>
              )}
            </g>
          )
        })}

        {nodes.map(({ task, x, y, w, h }) => {
          const isSelected = selectedTaskId === task.id
          const isRelated = !relatedIds || relatedIds.has(task.id)
          const accent = statusAccent[task.status] ?? '#a78bfa'
          const progress = Number.isFinite(task.progress) ? Math.max(0, Math.min(100, task.progress)) : 0
          const maxChars = Math.max(18, Math.floor((w - 42) / 6.7))
          const shortTitle = task.title.length > maxChars ? `${task.title.slice(0, maxChars - 1)}…` : task.title

          return (
            <g
              key={task.id}
              className="task-dag-node"
              tabIndex={0}
              role="button"
              aria-label={`Select task ${task.title}`}
              style={{ opacity: isRelated ? 1 : 0.36, transition: 'opacity 180ms ease' }}
              onMouseEnter={() => setHoveredId(task.id)}
              onMouseLeave={() => setHoveredId(null)}
              onClick={() => onSelect(task.id)}
              onDoubleClick={() => onInspect(task.id)}
              onKeyDown={e => {
                if (e.key === 'Enter' || e.key === ' ') {
                  e.preventDefault()
                  onSelect(task.id)
                }
              }}
            >
              <rect
                x={x}
                y={y}
                width={w}
                height={h}
                rx={11}
                fill={isSelected ? 'rgba(30, 24, 58, 0.96)' : 'rgba(13, 15, 25, 0.92)'}
                stroke={isSelected ? '#a78bfa' : 'rgba(255, 255, 255, 0.14)'}
                strokeWidth={isSelected ? 1.9 : 1}
              />
              <rect
                x={x + 12}
                y={y + h - 8}
                width={w - 24}
                height={3}
                rx={1.5}
                fill="rgba(255, 255, 255, 0.08)"
                pointerEvents="none"
              />
              <rect
                x={x + 12}
                y={y + h - 8}
                width={Math.max(4, ((w - 24) * progress) / 100)}
                height={3}
                rx={1.5}
                fill={accent}
                pointerEvents="none"
              />
              <circle cx={x + 17} cy={y + 22} r="4.5" fill={accent} pointerEvents="none" />
              <text x={x + 29} y={y + 25} fill="#f3f4f6" fontSize="12" fontWeight="600" pointerEvents="none">
                {shortTitle}
              </text>
              <text x={x + 29} y={y + 41} fill="#9ca3af" fontSize="10" pointerEvents="none">
                {task.status.replaceAll('_', ' ')} · {progress}% · {task.priority}
              </text>
            </g>
          )
        })}
      </svg>
    </div>
  )
}
