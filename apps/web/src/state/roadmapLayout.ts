import type { Agent, Approval, Artifact, Task } from '../types/contracts'

export type MilestoneState = 'completed' | 'active' | 'blocked' | 'review' | 'upcoming' | 'unknown'
export type RoadmapStageKey = 'discovery' | 'execution' | 'review' | 'shipped'

export interface RoadmapNode {
  id: string
  title: string
  status: Task['status']
  milestoneState: MilestoneState
  stageKey: RoadmapStageKey
  progress: number | null
  priority: Task['priority']
  assignedAgents: Agent[]
  pendingApprovals: Approval[]
  artifactCount: number
  subtaskCount: number
  updatedAt: string
  completedAt: string | null
  statusMessage: string
  errorMessage: string | null
  blockedReason: string | null
  blockedBy: string[]
  dependencyIds: string[]
  parentTaskId: string | null
}

export interface RoadmapEdge {
  id: string
  fromId: string
  toId: string
  kind: 'dependency' | 'hierarchy'
  active: boolean
  completed: boolean
  blocked: boolean
}

export interface PositionedRoadmapNode {
  node: RoadmapNode
  x: number
  y: number
  w: number
  h: number
  colIdx: number
  rowIdx: number
  densityMode: 'spacious' | 'balanced' | 'compact'
}

export interface RoadmapStageBand {
  key: RoadmapStageKey
  title: string
  x: number
  w: number
  centerX: number
  waypointY: number
  count: number
  tone: 'done' | 'active' | 'attention' | 'idle'
  nodes: PositionedRoadmapNode[]
}

export interface RoadmapBranchPath {
  id: string
  nodeId: string
  d: string
  state: MilestoneState
}

export interface RoadmapEdgePath {
  edge: RoadmapEdge
  d: string
  midX: number
  midY: number
}

export interface RoadmapSpineSegment {
  id: string
  x1: number
  x2: number
  y: number
  active: boolean
  completed: boolean
  attention: boolean
}

export interface RoadmapLayout {
  width: number
  height: number
  canvasWidth: number
  canvasHeight: number
  needsPanZoom: boolean
  stages: RoadmapStageBand[]
  nodes: PositionedRoadmapNode[]
  spineSegments: RoadmapSpineSegment[]
  branches: RoadmapBranchPath[]
  edgePaths: RoadmapEdgePath[]
}

const STAGE_ORDER: { key: RoadmapStageKey; title: string }[] = [
  { key: 'discovery', title: 'Discovery & Queue' },
  { key: 'execution', title: 'Active Execution' },
  { key: 'review', title: 'Review & Gates' },
  { key: 'shipped', title: 'Shipped' },
]

export function classifyMilestone(
  task: Task,
  waitingTaskIds: Set<string>,
): { milestoneState: MilestoneState; stageKey: RoadmapStageKey } {
  if (task.status === 'completed') {
    return { milestoneState: 'completed', stageKey: 'shipped' }
  }
  if (task.status === 'failed' || task.blockedBy.length > 0 || task.status === 'paused') {
    return { milestoneState: 'blocked', stageKey: 'review' }
  }
  if (
    waitingTaskIds.has(task.id) ||
    task.status === 'waiting_for_approval' ||
    task.status === 'under_review' ||
    task.status === 'revision_requested'
  ) {
    return { milestoneState: 'review', stageKey: 'review' }
  }
  if (['in_progress', 'retrying', 'waiting'].includes(task.status)) {
    return { milestoneState: 'active', stageKey: 'execution' }
  }
  if (['queued', 'planning', 'assigned'].includes(task.status)) {
    return { milestoneState: 'upcoming', stageKey: 'discovery' }
  }
  if (task.status === 'cancelled') {
    return { milestoneState: 'unknown', stageKey: 'review' }
  }
  return { milestoneState: 'unknown', stageKey: 'discovery' }
}

export function buildRoadmapModel(
  tasks: Task[],
  agents: Agent[],
  approvals: Approval[],
  artifacts: Artifact[],
): { nodes: RoadmapNode[]; edges: RoadmapEdge[] } {
  const agentMap = new Map(agents.map(a => [a.id, a]))
  const taskIds = new Set(tasks.map(t => t.id))
  const waitingTaskIds = new Set(
    approvals.filter(a => a.status === 'pending').map(a => a.taskId),
  )

  const stateOrderRank: Record<MilestoneState, number> = {
    active: 0,
    blocked: 1,
    review: 2,
    upcoming: 3,
    completed: 4,
    unknown: 5,
  }

  const nodes: RoadmapNode[] = tasks
    .map(task => {
      const { milestoneState, stageKey } = classifyMilestone(task, waitingTaskIds)
      const pendingApprovals = approvals.filter(a => a.taskId === task.id && a.status === 'pending')
      const artifactCount = artifacts.filter(a => a.taskId === task.id).length || task.artifactIds.length
      const assignedAgents = task.assignedAgentIds
        .map(id => agentMap.get(id))
        .filter((a): a is Agent => Boolean(a))
      const dependencyIds = Array.from(
        new Set([
          ...task.dependencies.map(d => d.taskId),
          ...task.blockedBy,
        ]),
      ).filter(depId => depId !== task.id && taskIds.has(depId))

      const rawProgress = typeof task.progress === 'number' && Number.isFinite(task.progress)
        ? Math.max(0, Math.min(100, Math.round(task.progress)))
        : null

      const blockedReason = task.error?.message
        ?? (pendingApprovals.length > 0
          ? `Awaiting approval: ${pendingApprovals[0]!.title}`
          : task.blockedBy.length > 0
            ? `Blocked by ${task.blockedBy.length} upstream task${task.blockedBy.length === 1 ? '' : 's'}`
            : task.status === 'failed'
              ? task.statusMessage || 'Execution failed'
              : null)

      return {
        id: task.id,
        title: task.title,
        status: task.status,
        milestoneState,
        stageKey,
        progress: task.status === 'completed' ? 100 : rawProgress,
        priority: task.priority,
        assignedAgents,
        pendingApprovals,
        artifactCount,
        subtaskCount: task.childTaskIds.length,
        updatedAt: task.updatedAt,
        completedAt: task.completedAt,
        statusMessage: task.statusMessage,
        errorMessage: task.error?.message ?? null,
        blockedReason,
        blockedBy: task.blockedBy.filter(id => taskIds.has(id)),
        dependencyIds,
        parentTaskId: task.parentTaskId && taskIds.has(task.parentTaskId) ? task.parentTaskId : null,
      }
    })
    .sort((a, b) => {
      const rankDiff = stateOrderRank[a.milestoneState] - stateOrderRank[b.milestoneState]
      if (rankDiff !== 0) return rankDiff
      return b.updatedAt.localeCompare(a.updatedAt)
    })

  const nodeById = new Map(nodes.map(n => [n.id, n]))
  const edges: RoadmapEdge[] = []
  const seenEdge = new Set<string>()

  const pushEdge = (fromId: string, toId: string, kind: 'dependency' | 'hierarchy') => {
    if (fromId === toId) return
    const key = `${fromId}->${toId}`
    if (seenEdge.has(key)) return
    const from = nodeById.get(fromId)
    const to = nodeById.get(toId)
    if (!from || !to) return
    seenEdge.add(key)
    edges.push({
      id: `edge-${fromId}-${toId}`,
      fromId,
      toId,
      kind,
      active: to.milestoneState === 'active' || from.milestoneState === 'active',
      completed: from.milestoneState === 'completed' && to.milestoneState === 'completed',
      blocked: to.milestoneState === 'blocked' || from.milestoneState === 'blocked',
    })
  }

  for (const node of nodes) {
    for (const depId of node.dependencyIds) {
      pushEdge(depId, node.id, 'dependency')
    }
    if (node.parentTaskId) {
      pushEdge(node.parentTaskId, node.id, 'hierarchy')
    }
  }

  return { nodes, edges }
}

export function getRelatedNodeIds(
  selectedOrHoveredId: string | null,
  edges: RoadmapEdge[],
): { upstream: Set<string>; downstream: Set<string>; connectedEdgeIds: Set<string> } {
  const upstream = new Set<string>()
  const downstream = new Set<string>()
  const connectedEdgeIds = new Set<string>()
  if (!selectedOrHoveredId) return { upstream, downstream, connectedEdgeIds }

  for (const edge of edges) {
    if (edge.toId === selectedOrHoveredId) {
      upstream.add(edge.fromId)
      connectedEdgeIds.add(edge.id)
    } else if (edge.fromId === selectedOrHoveredId) {
      downstream.add(edge.toId)
      connectedEdgeIds.add(edge.id)
    }
  }
  return { upstream, downstream, connectedEdgeIds }
}

export function computeRoadmapLayout(
  nodes: RoadmapNode[],
  edges: RoadmapEdge[],
  rawWidth: number,
  rawHeight: number,
): RoadmapLayout {
  const width = Math.max(400, Math.round(rawWidth))
  const height = Math.max(200, Math.round(rawHeight))

  const grouped = new Map<RoadmapStageKey, RoadmapNode[]>([
    ['discovery', []],
    ['execution', []],
    ['review', []],
    ['shipped', []],
  ])
  for (const node of nodes) {
    grouped.get(node.stageKey)!.push(node)
  }

  const PAD_X = width < 580 ? 10 : 16
  const STAGE_GAP = width < 580 ? 8 : 12
  const TOP_TRACK_H = width < 580 ? 46 : 54
  const WAYPOINT_Y = width < 580 ? 27 : 30
  const BOTTOM_PAD = 10
  const usableW = Math.max(320, width - PAD_X * 2 - STAGE_GAP * (STAGE_ORDER.length - 1))

  const emptyColTarget = width < 580
    ? 64
    : Math.max(74, Math.min(94, Math.round(usableW * 0.1)))
  const populatedCounts = STAGE_ORDER.map(s => grouped.get(s.key)!.length)
  const emptyTotal = populatedCounts.filter(c => c === 0).length * emptyColTarget
  const remainingW = Math.max(200, usableW - emptyTotal)

  const weights = populatedCounts.map(c => (c === 0 ? 0 : 0.58 + Math.sqrt(c) * 0.42))
  const totalWeight = weights.reduce((acc, w) => acc + w, 0) || 1

  const minPopColW = width < 580 ? 110 : 150
  const colWidths = populatedCounts.map((c, idx) =>
    c === 0 ? emptyColTarget : Math.max(minPopColW, Math.round((weights[idx]! / totalWeight) * remainingW)),
  )

  // Reconcile rounding so stages span the full usable width cleanly
  const widthSum = colWidths.reduce((a, b) => a + b, 0)
  const lastPopulatedIdx = [...populatedCounts].reverse().findIndex(c => c > 0)
  if (lastPopulatedIdx >= 0) {
    const idx = colWidths.length - 1 - lastPopulatedIdx
    colWidths[idx] = Math.max(120, colWidths[idx]! + (usableW - widthSum))
  }

  const availH = Math.max(160, height - TOP_TRACK_H - BOTTOM_PAD)
  let maxNeededH = availH

  // Pre-pass to detect if any populated stage genuinely exceeds vertical height even with 2-subcolumn tiling
  for (let idx = 0; idx < STAGE_ORDER.length; idx++) {
    const list = grouped.get(STAGE_ORDER[idx]!.key)!
    if (!list.length) continue
    const cw = colWidths[idx]!
    const useTwoCols = list.length >= 4 && cw >= 310
    const rows = useTwoCols ? Math.ceil(list.length / 2) : list.length
    const minNeeded = rows * 76 + Math.max(0, rows - 1) * 10
    if (minNeeded > maxNeededH) maxNeededH = minNeeded
  }

  const needsPanZoom = maxNeededH > availH + 14
  const canvasHeight = needsPanZoom ? TOP_TRACK_H + maxNeededH + BOTTOM_PAD : height
  const canvasWidth = width
  const effectiveAvailH = canvasHeight - TOP_TRACK_H - BOTTOM_PAD

  const stages: RoadmapStageBand[] = []
  const positionedNodes: PositionedRoadmapNode[] = []
  const nodeRectMap = new Map<string, PositionedRoadmapNode>()
  const branches: RoadmapBranchPath[] = []

  let cursorX = PAD_X
  for (let idx = 0; idx < STAGE_ORDER.length; idx++) {
    const stageMeta = STAGE_ORDER[idx]!
    const list = grouped.get(stageMeta.key)!
    const w = colWidths[idx]!
    const x = cursorX
    const centerX = x + w * 0.5
    cursorX += w + STAGE_GAP

    const hasBlocked = list.some(n => n.milestoneState === 'blocked')
    const hasReview = list.some(n => n.milestoneState === 'review')
    const hasActive = list.some(n => n.milestoneState === 'active')
    const tone: RoadmapStageBand['tone'] =
      stageMeta.key === 'shipped' && list.length > 0
        ? 'done'
        : hasBlocked || hasReview
          ? 'attention'
          : hasActive
            ? 'active'
            : list.length > 0 && stageMeta.key === 'discovery'
              ? 'active'
              : 'idle'

    const stageNodes: PositionedRoadmapNode[] = []
    if (list.length > 0) {
      const useTwoCols = list.length >= 4 && w >= 310
      const subCols = useTwoCols ? 2 : 1
      const rows = Math.ceil(list.length / subCols)
      const trunkPad = width < 580 ? 10 : 14
      const innerPadRight = width < 580 ? 6 : 8
      const subGapX = 10
      const cardW = useTwoCols
        ? Math.max(116, Math.floor((w - trunkPad - innerPadRight - subGapX) / 2))
        : Math.max(96, w - trunkPad - innerPadRight)

      const rowGap = rows <= 2 ? (width < 580 ? 10 : 16) : rows <= 4 ? 10 : 8
      const rawCardH = (effectiveAvailH - rowGap * Math.max(0, rows - 1)) / rows
      const maxCardH = rows === 1 ? Math.min(216, effectiveAvailH * 0.78) : Math.min(168, effectiveAvailH * 0.48)
      const cardH = Math.max(72, Math.min(maxCardH, Math.floor(rawCardH)))
      const densityMode: PositionedRoadmapNode['densityMode'] =
        cardH >= 138 && cardW >= 164 ? 'spacious' : cardH >= 92 ? 'balanced' : 'compact'

      const totalStackH = rows * cardH + (rows - 1) * rowGap
      const startY = TOP_TRACK_H + Math.max(0, Math.round((effectiveAvailH - totalStackH) * 0.42))

      const trunkX = x + 6
      for (let i = 0; i < list.length; i++) {
        const node = list[i]!
        const subCol = useTwoCols ? i % 2 : 0
        const row = useTwoCols ? Math.floor(i / 2) : i
        const nx = x + trunkPad + subCol * (cardW + subGapX)
        const ny = startY + row * (cardH + rowGap)
        const pos: PositionedRoadmapNode = {
          node,
          x: nx,
          y: ny,
          w: cardW,
          h: cardH,
          colIdx: idx,
          rowIdx: row,
          densityMode,
        }
        stageNodes.push(pos)
        positionedNodes.push(pos)
        nodeRectMap.set(node.id, pos)

        const targetY = ny + cardH * 0.5
        if (subCol === 0) {
          const elbowY = WAYPOINT_Y + 14
          const d = `M ${centerX} ${WAYPOINT_Y + 8} C ${centerX} ${elbowY}, ${trunkX} ${elbowY}, ${trunkX} ${WAYPOINT_Y + 22} L ${trunkX} ${Math.max(WAYPOINT_Y + 22, targetY - 10)} Q ${trunkX} ${targetY}, ${nx} ${targetY}`
          branches.push({ id: `branch-${node.id}`, nodeId: node.id, d, state: node.milestoneState })
        } else {
          const prevX = x + trunkPad + cardW
          const d = `M ${prevX} ${targetY} L ${nx} ${targetY}`
          branches.push({ id: `branch-${node.id}`, nodeId: node.id, d, state: node.milestoneState })
        }
      }
    }

    stages.push({
      key: stageMeta.key,
      title: stageMeta.title,
      x,
      w,
      centerX,
      waypointY: WAYPOINT_Y,
      count: list.length,
      tone,
      nodes: stageNodes,
    })
  }

  const spineSegments: RoadmapSpineSegment[] = []
  for (let i = 0; i < stages.length - 1; i++) {
    const a = stages[i]!
    const b = stages[i + 1]!
    const anyShipped = stages[3]!.count > 0
    const anyReview = stages[2]!.count > 0
    const anyExecution = stages[1]!.count > 0
    const completed =
      (i === 0 && (anyExecution || anyReview || anyShipped)) ||
      (i === 1 && (anyReview || anyShipped)) ||
      (i === 2 && anyShipped)
    const active = a.tone === 'active' || b.tone === 'active'
    const attention = b.tone === 'attention' || a.tone === 'attention'
    spineSegments.push({
      id: `spine-${a.key}-${b.key}`,
      x1: a.centerX + 10,
      x2: b.centerX - 10,
      y: WAYPOINT_Y,
      active,
      completed,
      attention,
    })
  }

  const edgePaths: RoadmapEdgePath[] = []
  for (const edge of edges) {
    const from = nodeRectMap.get(edge.fromId)
    const to = nodeRectMap.get(edge.toId)
    if (!from || !to) continue

    if (from.colIdx < to.colIdx) {
      const x1 = from.x + from.w
      const y1 = from.y + from.h * 0.5
      const x2 = to.x - 4
      const y2 = to.y + to.h * 0.5
      const dx = Math.max(28, (x2 - x1) * 0.48)
      const d = `M ${x1} ${y1} C ${x1 + dx} ${y1}, ${x2 - dx} ${y2}, ${x2} ${y2}`
      edgePaths.push({ edge, d, midX: (x1 + x2) * 0.5, midY: (y1 + y2) * 0.5 })
    } else if (from.colIdx > to.colIdx) {
      const x1 = from.x + from.w * 0.5
      const y1 = from.y
      const x2 = to.x + to.w * 0.5
      const y2 = to.y
      const arcY = Math.min(y1, y2) - 24
      const d = `M ${x1} ${y1} C ${x1} ${arcY}, ${x2} ${arcY}, ${x2} ${y2 - 4}`
      edgePaths.push({ edge, d, midX: (x1 + x2) * 0.5, midY: arcY })
    } else {
      // Same stage column: curve cleanly along the right edge
      const x1 = from.x + from.w
      const y1 = from.y + from.h * 0.5
      const x2 = to.x + to.w
      const y2 = to.y + to.h * 0.5
      const bulge = x1 + 26
      const d = `M ${x1} ${y1} C ${bulge} ${y1}, ${bulge} ${y2}, ${x2 + 4} ${y2}`
      edgePaths.push({ edge, d, midX: bulge - 4, midY: (y1 + y2) * 0.5 })
    }
  }

  return {
    width,
    height,
    canvasWidth,
    canvasHeight,
    needsPanZoom,
    stages,
    nodes: positionedNodes,
    spineSegments,
    branches,
    edgePaths,
  }
}
