import type { Agent, Approval, Task } from '../types/contracts'

export type PixelAgentBehavior = 'idle' | 'walk' | 'work' | 'talk' | 'ack' | 'alert'

export const BEHAVIOR_ROW: Record<PixelAgentBehavior, number> = {
  idle: 0,
  walk: 1,
  work: 2,
  talk: 3,
  ack: 4,
  alert: 5,
}

export const SPRITE_COLS = 6
export const SPRITE_ROWS = 6

export const ACTIVE_TASK_STATUSES = new Set(['in_progress', 'planning', 'assigned', 'retrying'])

export interface DeckPoint {
  xPct: number
  yPct: number
}

export interface AgentDeckHome {
  side: 'left' | 'right'
  station: DeckPoint
  waypoints: DeckPoint[]
  immersiveStation: DeckPoint
  immersiveWaypoints: DeckPoint[]
  depthScale: number
}

export interface LiveAgentPose {
  id: string
  xPct: number
  yPct: number
  facing: 1 | -1
  behavior: PixelAgentBehavior
  frameCol: number
  peerId: string | null
  color: string
  isWorking: boolean
  isSelected: boolean
  isHovered: boolean
  pendingGate: boolean
  stationX: number
  stationY: number
}

export interface WorkforceRuntimeActor {
  id: string
  xPct: number
  yPct: number
  targetXPct: number
  targetYPct: number
  facing: 1 | -1
  behavior: PixelAgentBehavior
  frameCol: number
  frameTimer: number
  stateTimer: number
  ackTimer: number
  peerId: string | null
  waypointIdx: number
  stationX: number
  stationY: number
  waypoints: DeckPoint[]
  depthScale: number
  speedPctPerSec: number
  initialized: boolean
}

// Carefully zoned sanctuary coordinates across 10 specialists so:
// - Top HUD (y < 11%), Jarvis interactive core (x: 34-66%, y: 12-62%), and composer (x: 20-80%, y: 63-99%) remain 100% clear
// - Characters inhabit midground, flanks, and foreground workstations with depth scale (0.88 - 1.08)
const DECK_HOMES: Record<string, AgentDeckHome> = {
  jarvis: {
    side: 'left',
    station: { xPct: 29.0, yPct: 48.0 },
    waypoints: [{ xPct: 29.0, yPct: 48.0 }, { xPct: 26.2, yPct: 53.5 }, { xPct: 30.8, yPct: 53.0 }],
    immersiveStation: { xPct: 26.5, yPct: 47.0 },
    immersiveWaypoints: [{ xPct: 26.5, yPct: 47.0 }, { xPct: 23.5, yPct: 54.0 }, { xPct: 28.0, yPct: 55.5 }],
    depthScale: 1.0,
  },
  atlas: {
    side: 'left',
    station: { xPct: 19.5, yPct: 25.0 },
    waypoints: [{ xPct: 19.5, yPct: 25.0 }, { xPct: 24.5, yPct: 28.5 }, { xPct: 16.5, yPct: 31.0 }],
    immersiveStation: { xPct: 19.5, yPct: 22.0 },
    immersiveWaypoints: [{ xPct: 19.5, yPct: 22.0 }, { xPct: 25.5, yPct: 27.0 }, { xPct: 15.5, yPct: 28.5 }],
    depthScale: 0.91,
  },
  sentinel: {
    side: 'left',
    station: { xPct: 8.5, yPct: 33.5 },
    waypoints: [{ xPct: 8.5, yPct: 33.5 }, { xPct: 13.0, yPct: 38.0 }, { xPct: 7.5, yPct: 42.0 }],
    immersiveStation: { xPct: 8.0, yPct: 31.0 },
    immersiveWaypoints: [{ xPct: 8.0, yPct: 31.0 }, { xPct: 13.5, yPct: 36.5 }, { xPct: 7.5, yPct: 42.5 }],
    depthScale: 0.94,
  },
  forge: {
    side: 'left',
    station: { xPct: 8.6, yPct: 53.0 },
    waypoints: [{ xPct: 8.6, yPct: 53.0 }, { xPct: 11.4, yPct: 55.5 }, { xPct: 7.4, yPct: 58.0 }],
    immersiveStation: { xPct: 8.5, yPct: 54.0 },
    immersiveWaypoints: [{ xPct: 8.5, yPct: 54.0 }, { xPct: 13.5, yPct: 58.0 }, { xPct: 7.5, yPct: 62.0 }],
    depthScale: 1.0,
  },
  pulse: {
    side: 'left',
    station: { xPct: 9.2, yPct: 67.5 },
    waypoints: [{ xPct: 9.2, yPct: 67.5 }, { xPct: 6.8, yPct: 71.5 }, { xPct: 10.6, yPct: 73.5 }],
    immersiveStation: { xPct: 12.5, yPct: 70.0 },
    immersiveWaypoints: [{ xPct: 12.5, yPct: 70.0 }, { xPct: 9.0, yPct: 75.5 }, { xPct: 14.5, yPct: 77.5 }],
    depthScale: 1.03,
  },
  nova: {
    side: 'left',
    station: { xPct: 6.8, yPct: 83.0 },
    waypoints: [{ xPct: 6.8, yPct: 83.0 }, { xPct: 10.2, yPct: 85.0 }, { xPct: 6.2, yPct: 79.0 }],
    immersiveStation: { xPct: 7.2, yPct: 82.0 },
    immersiveWaypoints: [{ xPct: 7.2, yPct: 82.0 }, { xPct: 12.0, yPct: 85.0 }, { xPct: 7.5, yPct: 78.5 }],
    depthScale: 1.06,
  },
  scout: {
    side: 'right',
    station: { xPct: 71.0, yPct: 48.0 },
    waypoints: [{ xPct: 71.0, yPct: 48.0 }, { xPct: 74.5, yPct: 52.5 }, { xPct: 69.5, yPct: 53.5 }],
    immersiveStation: { xPct: 73.5, yPct: 47.0 },
    immersiveWaypoints: [{ xPct: 73.5, yPct: 47.0 }, { xPct: 77.0, yPct: 53.5 }, { xPct: 72.0, yPct: 55.5 }],
    depthScale: 1.0,
  },
  archive: {
    side: 'right',
    station: { xPct: 81.5, yPct: 24.5 },
    waypoints: [{ xPct: 81.5, yPct: 24.5 }, { xPct: 76.0, yPct: 28.5 }, { xPct: 84.5, yPct: 31.0 }],
    immersiveStation: { xPct: 80.5, yPct: 22.0 },
    immersiveWaypoints: [{ xPct: 80.5, yPct: 22.0 }, { xPct: 74.5, yPct: 27.5 }, { xPct: 85.0, yPct: 28.5 }],
    depthScale: 0.91,
  },
  venture: {
    side: 'right',
    station: { xPct: 91.5, yPct: 35.0 },
    waypoints: [{ xPct: 91.5, yPct: 35.0 }, { xPct: 87.0, yPct: 40.5 }, { xPct: 92.5, yPct: 44.5 }],
    immersiveStation: { xPct: 92.0, yPct: 33.0 },
    immersiveWaypoints: [{ xPct: 92.0, yPct: 33.0 }, { xPct: 86.5, yPct: 38.5 }, { xPct: 92.0, yPct: 45.0 }],
    depthScale: 0.95,
  },
  ledger: {
    side: 'right',
    station: { xPct: 90.8, yPct: 70.0 },
    waypoints: [{ xPct: 90.8, yPct: 70.0 }, { xPct: 88.2, yPct: 75.0 }, { xPct: 92.2, yPct: 79.5 }],
    immersiveStation: { xPct: 89.5, yPct: 69.0 },
    immersiveWaypoints: [{ xPct: 89.5, yPct: 69.0 }, { xPct: 86.0, yPct: 76.0 }, { xPct: 91.5, yPct: 80.5 }],
    depthScale: 1.06,
  },
}

const FALLBACK_SLOTS: AgentDeckHome[] = Object.values(DECK_HOMES)

export function getDeckHome(agentId: string, fallbackIndex: number, immersive: boolean): {
  side: 'left' | 'right'
  station: DeckPoint
  waypoints: DeckPoint[]
  depthScale: number
} {
  const key = agentId.trim().toLowerCase()
  const home = DECK_HOMES[key] ?? FALLBACK_SLOTS[fallbackIndex % FALLBACK_SLOTS.length]!
  return {
    side: home.side,
    station: immersive ? home.immersiveStation : home.station,
    waypoints: immersive ? home.immersiveWaypoints : home.waypoints,
    depthScale: home.depthScale,
  }
}

export function resolveAuthoritativeMeta(
  agent: Agent,
  allAgents: Agent[],
  tasks: Task[],
  approvals: Approval[],
): {
  agentTasks: Task[]
  currentTask: Task | undefined
  isWorking: boolean
  isAlert: boolean
  isCompletedCelebration: boolean
  pendingGate: boolean
  peerId: string | null
} {
  const agentTasks = tasks.filter(
    t => t.assignedAgentIds.includes(agent.id) || t.assignedManagerId === agent.id || agent.queuedTaskIds.includes(t.id),
  )
  const currentTask = agentTasks.find(t => t.id === agent.currentTaskId)
    ?? agentTasks.find(t => ACTIVE_TASK_STATUSES.has(t.status))
    ?? agentTasks[0]

  const pendingGate = approvals.some(a => a.status === 'pending' && a.requestedByAgentId === agent.id)
  const isAlert = Boolean(
    pendingGate
    || agent.status === 'waiting_for_approval'
    || agent.status === 'failed'
    || agent.status === 'offline',
  )
  const isWorking = !isAlert && Boolean(
    agentTasks.some(t => ACTIVE_TASK_STATUSES.has(t.status))
    || ['executing_tool', 'planning', 'thinking', 'researching', 'reviewing', 'assigned', 'retrying', 'delivering'].includes(agent.status),
  )
  const isCompletedCelebration = !isAlert && !isWorking && Boolean(currentTask?.status === 'completed')

  // Find genuine collaborator peer sharing a live/linked task or project
  let peerId: string | null = null
  if (currentTask) {
    const shared = currentTask.assignedAgentIds.find(id => id !== agent.id && allAgents.some(a => a.id === id))
    if (shared) peerId = shared
    else if (currentTask.assignedManagerId && currentTask.assignedManagerId !== agent.id && allAgents.some(a => a.id === currentTask.assignedManagerId)) {
      peerId = currentTask.assignedManagerId
    }
  }

  return { agentTasks, currentTask, isWorking, isAlert, isCompletedCelebration, pendingGate, peerId }
}

export function stepWorkforceSimulation(
  actors: Map<string, WorkforceRuntimeActor>,
  specs: Array<{
    id: string
    seedIdx: number
    station: DeckPoint
    waypoints: DeckPoint[]
    depthScale: number
    isWorking: boolean
    isAlert: boolean
    isCompleted: boolean
    isSelected: boolean
    isHovered: boolean
    peerId: string | null
  }>,
  dt: number,
  motionFactor: number,
  newlySelectedId: string | null,
): void {
  // Prune removed agents
  const activeIds = new Set(specs.map(s => s.id))
  for (const key of actors.keys()) {
    if (!activeIds.has(key)) actors.delete(key)
  }

  for (const spec of specs) {
    let actor = actors.get(spec.id)
    if (!actor) {
      const startWp = spec.station
      const defaultFacing: 1 | -1 = startWp.xPct < 50 ? 1 : -1
      const initialBehavior: PixelAgentBehavior = spec.isAlert
        ? 'alert'
        : spec.isWorking
          ? 'work'
          : 'idle'
      actor = {
        id: spec.id,
        xPct: startWp.xPct,
        yPct: startWp.yPct,
        targetXPct: startWp.xPct,
        targetYPct: startWp.yPct,
        facing: defaultFacing,
        behavior: initialBehavior,
        frameCol: spec.seedIdx % SPRITE_COLS,
        frameTimer: (spec.seedIdx * 0.13) % 0.2,
        stateTimer: 2.2 + (spec.seedIdx % 4) * 1.15,
        ackTimer: 0,
        peerId: spec.peerId,
        waypointIdx: 0,
        stationX: spec.station.xPct,
        stationY: spec.station.yPct,
        waypoints: spec.waypoints,
        depthScale: spec.depthScale,
        speedPctPerSec: 3.1 + (spec.seedIdx % 3) * 0.35,
        initialized: true,
      }
      actors.set(spec.id, actor)
    } else {
      // Smoothly update station/waypoints when switching standard <-> immersive mode
      actor.stationX = spec.station.xPct
      actor.stationY = spec.station.yPct
      actor.waypoints = spec.waypoints
      actor.depthScale = spec.depthScale
      actor.peerId = spec.peerId
    }

    if (newlySelectedId === spec.id) {
      actor.ackTimer = 1.25
      actor.behavior = 'ack'
      actor.frameCol = 0
      actor.facing = actor.xPct < 50 ? 1 : -1
    }

    // Minimum separation & freeze when selected/hovered so clicks & focus remain rock solid
    if (actor.ackTimer > 0) {
      actor.ackTimer = Math.max(0, actor.ackTimer - dt)
      actor.behavior = 'ack'
      actor.targetXPct = actor.xPct
      actor.targetYPct = actor.yPct
    } else if (spec.isAlert) {
      actor.behavior = 'alert'
      actor.targetXPct = actor.stationX
      actor.targetYPct = actor.stationY
      actor.facing = actor.stationX < 50 ? 1 : -1
    } else if (spec.isSelected || spec.isHovered) {
      actor.behavior = spec.isWorking ? 'work' : 'idle'
      actor.targetXPct = actor.xPct
      actor.targetYPct = actor.yPct
      actor.facing = actor.xPct < 50 ? 1 : -1
    } else if (motionFactor <= 0) {
      actor.xPct = actor.stationX
      actor.yPct = actor.stationY
      actor.behavior = spec.isWorking ? 'work' : 'idle'
      actor.frameCol = 0
      actor.facing = actor.stationX < 50 ? 1 : -1
      continue
    } else {
      actor.stateTimer -= dt * motionFactor
      const dx = actor.targetXPct - actor.xPct
      const dy = actor.targetYPct - actor.yPct
      const dist = Math.hypot(dx, dy)

      if (actor.behavior === 'walk') {
        if (dist <= 0.25) {
          actor.xPct = actor.targetXPct
          actor.yPct = actor.targetYPct
          // Arrived at target: settle into grounded operational state
          const atStation = Math.hypot(actor.xPct - actor.stationX, actor.yPct - actor.stationY) < 1.2
          if (spec.isWorking && spec.peerId && !atStation && ((actor.waypointIdx + spec.seedIdx) % 2 === 1)) {
            actor.behavior = 'talk'
            const peer = actors.get(spec.peerId)
            if (peer) actor.facing = peer.xPct >= actor.xPct ? 1 : -1
            actor.stateTimer = 3.2
          } else if (spec.isWorking && atStation) {
            actor.behavior = 'work'
            actor.facing = actor.stationX < 50 ? 1 : -1
            actor.stateTimer = 5.4 + (spec.seedIdx % 3) * 1.4
          } else if (spec.isCompleted && (actor.waypointIdx % 3 === 0)) {
            actor.behavior = 'ack'
            actor.facing = actor.xPct < 50 ? 1 : -1
            actor.stateTimer = 1.6
          } else {
            actor.behavior = spec.isWorking ? 'work' : 'idle'
            actor.facing = actor.xPct < 50 ? 1 : -1
            actor.stateTimer = 4.2 + (spec.seedIdx % 4) * 1.2
          }
        } else {
          // Move smoothly with gentle minimum-distance repulsion from neighboring sprites
          const step = Math.min(dist, actor.speedPctPerSec * dt * motionFactor)
          let nextX = actor.xPct + (dx / dist) * step
          let nextY = actor.yPct + (dy / dist) * step
          for (const [otherId, other] of actors) {
            if (otherId === actor.id) continue
            const odx = nextX - other.xPct
            const ody = nextY - other.yPct
            if (Math.abs(odx) < 6.8 && Math.abs(ody) < 8.5) {
              const push = Math.max(0.08, step * 0.45)
              nextX += (odx >= 0 ? 1 : -1) * push
            }
          }
          // Keep outside central Jarvis sphere envelope (x: 32-68%, y: 11-62%) & bottom composer/proactive band (x: 11.5-88.5%, y: 58.5-99%)
          const inCore = nextX > 32 && nextX < 68 && nextY > 11 && nextY < 62
          const inComposer = nextX > 11.5 && nextX < 88.5 && nextY > 58.5
          if (!inCore && !inComposer) {
            actor.xPct = Math.max(4, Math.min(96, nextX))
            actor.yPct = Math.max(15, Math.min(87, nextY))
          } else {
            actor.targetXPct = actor.stationX
            actor.targetYPct = actor.stationY
          }
          if (Math.abs(dx) > 0.12) actor.facing = dx >= 0 ? 1 : -1
        }
      } else if (actor.stateTimer <= 0) {
        // Choose next natural behavior grounded in verified runtime state
        if (spec.isWorking) {
          // Working specialists stay ~70% at holo-station, ~20% brief peer consultation / stroll, ~10% breather
          actor.waypointIdx = (actor.waypointIdx + 1) % Math.max(1, actor.waypoints.length)
          const cycleRoll = (actor.waypointIdx + spec.seedIdx) % 5
          if (cycleRoll === 0 || cycleRoll === 2) {
            actor.behavior = 'work'
            actor.targetXPct = actor.stationX
            actor.targetYPct = actor.stationY
            if (Math.hypot(actor.xPct - actor.stationX, actor.yPct - actor.stationY) > 1.2) {
              actor.behavior = 'walk'
            } else {
              actor.facing = actor.stationX < 50 ? 1 : -1
              actor.stateTimer = 5.5 + (spec.seedIdx % 3)
            }
          } else if (cycleRoll === 1 && spec.peerId) {
            const target = actor.waypoints[actor.waypointIdx]!
            actor.targetXPct = target.xPct
            actor.targetYPct = target.yPct
            actor.behavior = Math.hypot(target.xPct - actor.xPct, target.yPct - actor.yPct) > 0.8 ? 'walk' : 'talk'
            actor.stateTimer = 3.2
          } else {
            const target = actor.waypoints[actor.waypointIdx]!
            actor.targetXPct = target.xPct
            actor.targetYPct = target.yPct
            actor.behavior = Math.hypot(target.xPct - actor.xPct, target.yPct - actor.yPct) > 0.8 ? 'walk' : 'idle'
            actor.stateTimer = 4.0
          }
        } else {
          // Pure idle agent: gentle alternation between stationary idle breathing and calm strolling
          actor.waypointIdx = (actor.waypointIdx + 1) % Math.max(1, actor.waypoints.length)
          const wp = actor.waypoints[actor.waypointIdx]!
          if (Math.hypot(wp.xPct - actor.xPct, wp.yPct - actor.yPct) > 0.8) {
            actor.targetXPct = wp.xPct
            actor.targetYPct = wp.yPct
            actor.behavior = 'walk'
          } else {
            actor.behavior = 'idle'
            actor.facing = actor.facing === 1 ? -1 : 1
            actor.stateTimer = 4.8 + (spec.seedIdx % 4)
          }
        }
      }
    }

    // Advance sprite-sheet frame clock smoothly
    const fps =
      actor.behavior === 'walk'
        ? 8.5
        : actor.behavior === 'work'
          ? 5.2
          : actor.behavior === 'ack'
            ? 7.5
            : actor.behavior === 'talk'
              ? 6.0
              : actor.behavior === 'alert'
                ? 4.0
                : 3.2
    const frameDur = 1 / fps
    actor.frameTimer += dt * (motionFactor <= 0 ? 0 : Math.max(0.55, motionFactor))
    if (actor.frameTimer >= frameDur) {
      actor.frameTimer %= frameDur
      actor.frameCol = (actor.frameCol + 1) % SPRITE_COLS
    }
  }
}
