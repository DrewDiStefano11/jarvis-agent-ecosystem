import { useEffect, useRef, type RefObject } from 'react'
import type { HomeMotionLevel } from '../state/homePreferences'
import type { IntelligenceState } from './IntelligenceCore'

export type CanonicalCoreState = Exclude<IntelligenceState, 'active'>

interface JarvisCoreCanvasProps {
  state: CanonicalCoreState
  activeAgents: number
  size: 'xs' | 'sm' | 'lg' | 'xl'
  motionLevel: HomeMotionLevel
  interactive?: boolean
  hostRef?: RefObject<HTMLDivElement | null>
}

interface Vec3 {
  x: number
  y: number
  z: number
}

interface Edge {
  a: number
  b: number
}

interface StateConfig {
  primaryRgb: [number, number, number]
  secondaryRgb: [number, number, number]
  brightRgb: [number, number, number]
  accentRgb: [number, number, number]
  spinSpeed: number
  innerSpinSpeed: number
  breathSpeed: number
  ringTiltScale: number
  neuralRate: number
  waveCount: number
  energy: number
  blockedLock: boolean
  offlineDim: boolean
}

const STATE_CONFIGS: Record<CanonicalCoreState, StateConfig> = {
  idle: {
    primaryRgb: [56, 189, 248],
    secondaryRgb: [67, 56, 202],
    brightRgb: [224, 247, 255],
    accentRgb: [139, 92, 246],
    spinSpeed: 0.24,
    innerSpinSpeed: -0.38,
    breathSpeed: 1.35,
    ringTiltScale: 1.0,
    neuralRate: 0.45,
    waveCount: 0,
    energy: 0.85,
    blockedLock: false,
    offlineDim: false,
  },
  listening: {
    primaryRgb: [34, 211, 238],
    secondaryRgb: [6, 182, 212],
    brightRgb: [240, 253, 255],
    accentRgb: [103, 232, 249],
    spinSpeed: 0.34,
    innerSpinSpeed: -0.52,
    breathSpeed: 2.3,
    ringTiltScale: 0.56,
    neuralRate: 0.72,
    waveCount: 3,
    energy: 1.08,
    blockedLock: false,
    offlineDim: false,
  },
  thinking: {
    primaryRgb: [96, 165, 250],
    secondaryRgb: [91, 33, 182],
    brightRgb: [248, 250, 255],
    accentRgb: [167, 139, 250],
    spinSpeed: 0.72,
    innerSpinSpeed: -1.18,
    breathSpeed: 2.9,
    ringTiltScale: 1.12,
    neuralRate: 1.65,
    waveCount: 1,
    energy: 1.24,
    blockedLock: false,
    offlineDim: false,
  },
  responding: {
    primaryRgb: [56, 189, 248],
    secondaryRgb: [2, 132, 199],
    brightRgb: [240, 249, 255],
    accentRgb: [45, 212, 191],
    spinSpeed: 0.44,
    innerSpinSpeed: -0.68,
    breathSpeed: 2.6,
    ringTiltScale: 0.86,
    neuralRate: 1.05,
    waveCount: 4,
    energy: 1.15,
    blockedLock: false,
    offlineDim: false,
  },
  working: {
    primaryRgb: [34, 211, 238],
    secondaryRgb: [16, 185, 129],
    brightRgb: [236, 254, 255],
    accentRgb: [52, 211, 153],
    spinSpeed: 0.54,
    innerSpinSpeed: -0.82,
    breathSpeed: 1.9,
    ringTiltScale: 1.04,
    neuralRate: 1.15,
    waveCount: 2,
    energy: 1.12,
    blockedLock: false,
    offlineDim: false,
  },
  success: {
    primaryRgb: [52, 211, 153],
    secondaryRgb: [5, 150, 105],
    brightRgb: [236, 253, 245],
    accentRgb: [34, 211, 238],
    spinSpeed: 0.36,
    innerSpinSpeed: -0.5,
    breathSpeed: 1.7,
    ringTiltScale: 0.72,
    neuralRate: 0.9,
    waveCount: 2,
    energy: 1.1,
    blockedLock: false,
    offlineDim: false,
  },
  alerting: {
    primaryRgb: [56, 189, 248],
    secondaryRgb: [217, 119, 6],
    brightRgb: [254, 243, 199],
    accentRgb: [251, 191, 36],
    spinSpeed: 0.36,
    innerSpinSpeed: -0.48,
    breathSpeed: 1.85,
    ringTiltScale: 1.08,
    neuralRate: 0.8,
    waveCount: 1,
    energy: 0.98,
    blockedLock: false,
    offlineDim: false,
  },
  warning: {
    primaryRgb: [251, 191, 36],
    secondaryRgb: [180, 83, 9],
    brightRgb: [254, 243, 199],
    accentRgb: [56, 189, 248],
    spinSpeed: 0.38,
    innerSpinSpeed: 0.56,
    breathSpeed: 2.1,
    ringTiltScale: 1.18,
    neuralRate: 0.95,
    waveCount: 2,
    energy: 0.98,
    blockedLock: false,
    offlineDim: false,
  },
  blocked: {
    primaryRgb: [244, 63, 94],
    secondaryRgb: [159, 18, 57],
    brightRgb: [255, 228, 230],
    accentRgb: [251, 113, 133],
    spinSpeed: 0.06,
    innerSpinSpeed: -0.08,
    breathSpeed: 0.85,
    ringTiltScale: 0.42,
    neuralRate: 0.15,
    waveCount: 0,
    energy: 0.62,
    blockedLock: true,
    offlineDim: false,
  },
  stopped: {
    primaryRgb: [251, 113, 133],
    secondaryRgb: [136, 19, 55],
    brightRgb: [255, 228, 230],
    accentRgb: [244, 63, 94],
    spinSpeed: 0.04,
    innerSpinSpeed: -0.05,
    breathSpeed: 0.6,
    ringTiltScale: 0.38,
    neuralRate: 0.08,
    waveCount: 0,
    energy: 0.55,
    blockedLock: true,
    offlineDim: false,
  },
  offline: {
    primaryRgb: [100, 116, 139],
    secondaryRgb: [30, 41, 59],
    brightRgb: [186, 230, 253],
    accentRgb: [56, 189, 248],
    spinSpeed: 0.03,
    innerSpinSpeed: 0.02,
    breathSpeed: 0.45,
    ringTiltScale: 0.9,
    neuralRate: 0.04,
    waveCount: 0,
    energy: 0.32,
    blockedLock: false,
    offlineDim: true,
  },
}

function buildGeodesicMesh(): { vertices: Vec3[]; edges: Edge[]; innerVertices: Vec3[]; innerEdges: Edge[] } {
  const phi = (1 + Math.sqrt(5)) / 2
  const raw: Vec3[] = [
    { x: -1, y: phi, z: 0 }, { x: 1, y: phi, z: 0 }, { x: -1, y: -phi, z: 0 }, { x: 1, y: -phi, z: 0 },
    { x: 0, y: -1, z: phi }, { x: 0, y: 1, z: phi }, { x: 0, y: -1, z: -phi }, { x: 0, y: 1, z: -phi },
    { x: phi, y: 0, z: -1 }, { x: phi, y: 0, z: 1 }, { x: -phi, y: 0, z: -1 }, { x: -phi, y: 0, z: 1 },
  ].map(normalize)

  const faces: [number, number, number][] = [
    [0, 11, 5], [0, 5, 1], [0, 1, 7], [0, 7, 10], [0, 10, 11],
    [1, 5, 9], [5, 11, 4], [11, 10, 2], [10, 7, 6], [7, 1, 8],
    [3, 9, 4], [3, 4, 2], [3, 2, 6], [3, 6, 8], [3, 8, 9],
    [4, 9, 5], [2, 4, 11], [6, 2, 10], [8, 6, 7], [9, 8, 1],
  ]

  const vertices: Vec3[] = [...raw]
  const midpointCache = new Map<string, number>()

  function getMidpoint(i: number, j: number): number {
    const key = i < j ? `${i}:${j}` : `${j}:${i}`
    const cached = midpointCache.get(key)
    if (cached !== undefined) return cached
    const a = vertices[i]!
    const b = vertices[j]!
    const m = normalize({ x: (a.x + b.x) / 2, y: (a.y + b.y) / 2, z: (a.z + b.z) / 2 })
    const idx = vertices.length
    vertices.push(m)
    midpointCache.set(key, idx)
    return idx
  }

  const edgeSet = new Set<string>()
  const edges: Edge[] = []
  const addEdge = (a: number, b: number) => {
    const key = a < b ? `${a}:${b}` : `${b}:${a}`
    if (!edgeSet.has(key)) {
      edgeSet.add(key)
      edges.push({ a, b })
    }
  }

  for (const [f0, f1, f2] of faces) {
    const a = getMidpoint(f0, f1)
    const b = getMidpoint(f1, f2)
    const c = getMidpoint(f2, f0)
    addEdge(f0, a); addEdge(a, c); addEdge(c, f0)
    addEdge(f1, b); addEdge(b, a); addEdge(a, f1)
    addEdge(f2, c); addEdge(c, b); addEdge(b, f2)
    addEdge(a, b); addEdge(b, c); addEdge(c, a)
  }

  const innerVertices: Vec3[] = [
    { x: 0, y: 1, z: 0 },
    { x: 0, y: -1, z: 0 },
    { x: 1, y: 0, z: 0 },
    { x: -1, y: 0, z: 0 },
    { x: 0, y: 0, z: 1 },
    { x: 0, y: 0, z: -1 },
  ]
  const innerEdges: Edge[] = [
    { a: 0, b: 2 }, { a: 0, b: 3 }, { a: 0, b: 4 }, { a: 0, b: 5 },
    { a: 1, b: 2 }, { a: 1, b: 3 }, { a: 1, b: 4 }, { a: 1, b: 5 },
    { a: 2, b: 4 }, { a: 4, b: 3 }, { a: 3, b: 5 }, { a: 5, b: 2 },
  ]

  return { vertices, edges, innerVertices, innerEdges }
}

function normalize(v: Vec3): Vec3 {
  const len = Math.hypot(v.x, v.y, v.z) || 1
  return { x: v.x / len, y: v.y / len, z: v.z / len }
}

const GEODESIC = buildGeodesicMesh()

const SHELL_PARTICLES = Array.from({ length: 38 }, (_, i) => {
  const phi = Math.acos(1 - (2 * (i + 0.5)) / 38)
  const theta = Math.PI * (1 + Math.sqrt(5)) * i
  return {
    phi,
    theta,
    radiusMul: 1.08 + (i % 5) * 0.08,
    speed: (i % 2 === 0 ? 1 : -1) * (0.25 + (i % 4) * 0.09),
    size: 1.1 + (i % 3) * 0.65,
  }
})

function lerpRgb(
  cur: [number, number, number],
  target: [number, number, number],
  t: number,
): [number, number, number] {
  return [
    cur[0] + (target[0] - cur[0]) * t,
    cur[1] + (target[1] - cur[1]) * t,
    cur[2] + (target[2] - cur[2]) * t,
  ]
}

function rgba(rgb: [number, number, number], a: number): string {
  return `rgba(${Math.round(rgb[0])},${Math.round(rgb[1])},${Math.round(rgb[2])},${Math.max(0, Math.min(1, a)).toFixed(3)})`
}

function clamp(val: number, min: number, max: number): number {
  return Math.max(min, Math.min(max, val))
}

function rotatePoint(v: Vec3, ax: number, ay: number, az: number): Vec3 {
  const cy = Math.cos(ay)
  const sy = Math.sin(ay)
  const x1 = v.x * cy + v.z * sy
  const z1 = -v.x * sy + v.z * cy
  const cx = Math.cos(ax)
  const sx = Math.sin(ax)
  const y2 = v.y * cx - z1 * sx
  const z2 = v.y * sx + z1 * cx
  const cz = Math.cos(az)
  const sz = Math.sin(az)
  return {
    x: x1 * cz - y2 * sz,
    y: x1 * sz + y2 * cz,
    z: z2,
  }
}

// Applies true 3D orbital camera pitch/yaw over rotated local model geometry
function applyCameraOrientation(v: Vec3, camPitch: number, camYaw: number): Vec3 {
  const cy = Math.cos(camYaw)
  const sy = Math.sin(camYaw)
  const x1 = v.x * cy + v.z * sy
  const z1 = -v.x * sy + v.z * cy
  const cp = Math.cos(camPitch)
  const sp = Math.sin(camPitch)
  return {
    x: x1,
    y: v.y * cp - z1 * sp,
    z: v.y * sp + z1 * cp,
  }
}

function safeGetContext2d(canvas: HTMLCanvasElement): CanvasRenderingContext2D | null {
  try {
    return canvas.getContext('2d')
  } catch {
    return null
  }
}

export function JarvisCoreCanvas({
  state,
  activeAgents,
  size,
  motionLevel,
  interactive = false,
  hostRef,
}: JarvisCoreCanvasProps) {
  const wrapRef = useRef<HTMLDivElement | null>(null)
  const canvasRef = useRef<HTMLCanvasElement | null>(null)
  const propsRef = useRef({ state, activeAgents, size, motionLevel, interactive, hostRef })
  const redrawRef = useRef<(() => void) | null>(null)

  useEffect(() => {
    propsRef.current = { state, activeAgents, size, motionLevel, interactive, hostRef }
    redrawRef.current?.()
  }, [state, activeAgents, size, motionLevel, interactive, hostRef])

  useEffect(() => {
    const wrap = wrapRef.current
    const canvas = canvasRef.current
    if (!wrap || !canvas) return

    const context = safeGetContext2d(canvas)
    let width = 340
    let height = 340
    let dpr = 1
    let isVisible = true
    let isDocHidden = typeof document !== 'undefined' ? document.hidden : false
    let reducedMotion = typeof window !== 'undefined' && typeof window.matchMedia === 'function'
      ? window.matchMedia('(prefers-reduced-motion: reduce)').matches
      : false

    let rafId = 0
    let lastTs = 0
    let simTime = 0
    let smoothTilt = 1.0
    let smoothEnergy = 0.85
    const initialCfg = STATE_CONFIGS[propsRef.current.state] ?? STATE_CONFIGS.idle
    let curPrimary: [number, number, number] = [...initialCfg.primaryRgb]
    let curSecondary: [number, number, number] = [...initialCfg.secondaryRgb]
    let curBright: [number, number, number] = [...initialCfg.brightRgb]
    let curAccent: [number, number, number] = [...initialCfg.accentRgb]

    // 3D interactive camera state (zero React rerenders per frame!)
    let userYaw = 0
    let userPitch = 0
    let velYaw = 0
    let velPitch = 0
    let targetZoom = 1.0
    let currentZoom = 1.0
    let isDragging = false
    let ambientBlend = 1.0
    let lastAttrSync = ''

    const activePointers = new Map<number, { x: number; y: number }>()
    let primaryPointerId: number | null = null
    let lastPointerX = 0
    let lastPointerY = 0
    let prevPinchDist = 0

    const projOuterX = new Float32Array(GEODESIC.vertices.length)
    const projOuterY = new Float32Array(GEODESIC.vertices.length)
    const projOuterZ = new Float32Array(GEODESIC.vertices.length)
    const projInnerX = new Float32Array(GEODESIC.innerVertices.length)
    const projInnerY = new Float32Array(GEODESIC.innerVertices.length)
    const projInnerZ = new Float32Array(GEODESIC.innerVertices.length)

    const syncCanvasSize = () => {
      const rect = wrap.getBoundingClientRect()
      width = Math.max(36, Math.round(rect.width))
      height = Math.max(36, Math.round(rect.height))
      dpr = Math.min(window.devicePixelRatio || 1, 2)
      const targetW = Math.round(width * dpr)
      const targetH = Math.round(height * dpr)
      if (canvas.width !== targetW || canvas.height !== targetH) {
        canvas.width = targetW
        canvas.height = targetH
      }
    }

    syncCanvasSize()

    const syncHostAttributes = () => {
      const host = propsRef.current.hostRef?.current ?? wrap
      if (!host || !propsRef.current.interactive) return
      const key = `${userYaw.toFixed(2)}|${userPitch.toFixed(2)}|${currentZoom.toFixed(2)}|${isDragging ? '1' : '0'}`
      if (key !== lastAttrSync) {
        lastAttrSync = key
        host.setAttribute('data-yaw', userYaw.toFixed(2))
        host.setAttribute('data-pitch', userPitch.toFixed(2))
        host.setAttribute('data-zoom', currentZoom.toFixed(2))
        host.setAttribute('data-dragging', isDragging ? 'true' : 'false')
      }
    }

    const drawRing3D = (
      cx: number,
      cy: number,
      radius: number,
      ax: number,
      ay: number,
      az: number,
      camPitch: number,
      camYaw: number,
      frontHalf: boolean,
      strokeColor: string,
      lineWidth: number,
      segments = 72,
      dashed = false,
      waveMod = 0,
      phase = 0,
    ) => {
      if (!context) return
      context.save()
      context.strokeStyle = strokeColor
      context.lineWidth = lineWidth
      if (dashed) {
        context.setLineDash([Math.max(2, radius * 0.045), Math.max(3, radius * 0.055)])
      }
      let drawing = false
      context.beginPath()
      for (let i = 0; i <= segments; i++) {
        const theta = (i / segments) * Math.PI * 2
        const wave = waveMod > 0 ? Math.sin(theta * 6 + phase * 5) * waveMod * radius : 0
        const r = radius + wave
        const raw: Vec3 = { x: Math.cos(theta) * r, y: Math.sin(theta) * r, z: 0 }
        const localP = rotatePoint(raw, ax, ay, az)
        const p = applyCameraOrientation(localP, camPitch, camYaw)
        const isFront = p.z >= 0
        if (isFront === frontHalf) {
          const persp = 1 / (1 - (p.z / (radius * 5.2)) * 0.25)
          const sx = cx + p.x * persp
          const sy = cy + p.y * persp
          if (!drawing) {
            context.moveTo(sx, sy)
            drawing = true
          } else {
            context.lineTo(sx, sy)
          }
        } else if (drawing) {
          drawing = false
        }
      }
      context.stroke()
      context.restore()
    }

    const drawFrame = (dt: number) => {
      const { state: st, activeAgents: activeCount, size: sz, motionLevel: mLvl, interactive: isInter } = propsRef.current
      const cfg = STATE_CONFIGS[st] ?? STATE_CONFIGS.idle
      const isCompact = sz === 'xs' || sz === 'sm'
      const motionMul = reducedMotion ? 0 : mLvl === 'minimal' ? 0.16 : mLvl === 'subtle' ? 0.55 : 1.0

      // Update camera inertia and smooth zoom lerp (no reset control; seamless ambient continuation)
      if (isInter) {
        if (!isDragging) {
          userYaw += velYaw * dt
          if (Math.abs(userYaw) > Math.PI * 100) {
            userYaw %= Math.PI * 2
          }
          userPitch = clamp(userPitch + velPitch * dt, -1.35, 1.35)
          const damping = Math.exp(-3.1 * dt)
          velYaw *= damping
          velPitch *= damping
          if (Math.abs(velYaw) < 0.002) velYaw = 0
          if (Math.abs(velPitch) < 0.002) velPitch = 0
        }
        currentZoom += (targetZoom - currentZoom) * Math.min(1, dt * 11.0 + 0.18)
        const targetBlend = isDragging ? 0.18 : (Math.abs(velYaw) > 0.08 || Math.abs(velPitch) > 0.08 ? 0.48 : 1.0)
        ambientBlend += (targetBlend - ambientBlend) * Math.min(1, dt * 3.2 + 0.08)
        syncHostAttributes()
      }

      const colorT = Math.min(1, dt * 5.2 + 0.14)
      curPrimary = lerpRgb(curPrimary, cfg.primaryRgb, colorT)
      curSecondary = lerpRgb(curSecondary, cfg.secondaryRgb, colorT)
      curBright = lerpRgb(curBright, cfg.brightRgb, colorT)
      curAccent = lerpRgb(curAccent, cfg.accentRgb, colorT)

      simTime += dt * motionMul * (isInter ? ambientBlend : 1.0)
      smoothTilt += (cfg.ringTiltScale - smoothTilt) * Math.min(1, dt * 3.5 + 0.12)
      smoothEnergy += (cfg.energy - smoothEnergy) * Math.min(1, dt * 4.0 + 0.12)

      if (!context) return
      context.setTransform(dpr, 0, 0, dpr, 0, 0)
      context.clearRect(0, 0, width, height)

      const cx = width * 0.5
      const cy = height * 0.5
      const minDim = Math.min(width, height)
      const zoomMul = isInter ? currentZoom : 1.0
      const baseR = minDim * (sz === 'xl' ? 0.265 : sz === 'lg' ? 0.27 : sz === 'sm' ? 0.31 : 0.34) * zoomMul
      const breath = 1 + Math.sin(simTime * cfg.breathSpeed) * 0.025 * smoothEnergy

      // 1. Tightly localized dark-sanctuary volumetric nebula behind core
      const glowAlphaScale = cfg.offlineDim ? 0.28 : smoothEnergy * 0.9
      const haloR = Math.min(minDim * 0.495, baseR * 1.92)
      const outerHalo = context.createRadialGradient(cx, cy, baseR * 0.08, cx, cy, haloR)
      outerHalo.addColorStop(0, rgba(curBright, 0.28 * glowAlphaScale))
      outerHalo.addColorStop(0.26, rgba(curPrimary, 0.19 * glowAlphaScale))
      outerHalo.addColorStop(0.58, rgba(curAccent, 0.085 * glowAlphaScale))
      outerHalo.addColorStop(0.84, rgba(curSecondary, 0.03 * glowAlphaScale))
      outerHalo.addColorStop(1, rgba(curSecondary, 0))
      context.fillStyle = outerHalo
      context.beginPath()
      context.arc(cx, cy, haloR, 0, Math.PI * 2)
      context.fill()

      // 2. Calibrated 2D outer HUD azimuth ring
      if (!isCompact) {
        const hudR = Math.min(minDim * 0.46, baseR * 1.66)
        context.save()
        context.strokeStyle = rgba(curPrimary, cfg.offlineDim ? 0.08 : 0.16)
        context.lineWidth = 1
        context.beginPath()
        context.arc(cx, cy, hudR, 0, Math.PI * 2)
        context.stroke()

        const tickCount = 72
        const hudYawOffset = isInter ? userYaw * 0.28 : 0
        for (let i = 0; i < tickCount; i++) {
          const ang = (i / tickCount) * Math.PI * 2 + simTime * 0.035 + hudYawOffset
          const isMajor = i % 9 === 0
          const isMid = i % 3 === 0
          const r0 = hudR - (isMajor ? 6.5 : isMid ? 3.5 : 1.5)
          const r1 = hudR + (isMajor ? 2.5 : 0.5)
          context.strokeStyle = rgba(
            isMajor ? curBright : curPrimary,
            cfg.offlineDim ? 0.08 : isMajor ? 0.36 : isMid ? 0.19 : 0.09,
          )
          context.beginPath()
          context.moveTo(cx + Math.cos(ang) * r0, cy + Math.sin(ang) * r0)
          context.lineTo(cx + Math.cos(ang) * r1, cy + Math.sin(ang) * r1)
          context.stroke()
        }

        const vernierRot = simTime * (cfg.blockedLock ? 0.02 : 0.14) - hudYawOffset * 0.65
        context.strokeStyle = rgba(curAccent, cfg.offlineDim ? 0.14 : 0.44)
        context.lineWidth = 1.6
        for (let q = 0; q < 4; q++) {
          const a0 = vernierRot + (q * Math.PI) / 2 - 0.18
          const a1 = a0 + 0.36
          context.beginPath()
          context.arc(cx, cy, hudR + 6, a0, a1)
          context.stroke()
        }
        context.restore()
      }

      // 3. Acoustic / Responding / Working expanding wave echoes
      if (cfg.waveCount > 0 && !isCompact && !reducedMotion) {
        const waves = st === 'listening' ? 3 : st === 'responding' ? 4 : 2
        for (let w = 0; w < waves; w++) {
          const prog = ((simTime * (st === 'responding' ? 0.65 : 0.48) + w / waves) % 1)
          const ringR = baseR * (1.02 + prog * 0.68)
          const ringAlpha = Math.sin(prog * Math.PI) * 0.24 * (cfg.offlineDim ? 0.3 : 1)
          context.strokeStyle = rgba(w % 2 === 0 ? curPrimary : curAccent, ringAlpha)
          context.lineWidth = 1.3 - prog * 0.6
          context.beginPath()
          context.arc(cx, cy, ringR, 0, Math.PI * 2)
          context.stroke()
        }
      }

      const camP = isInter ? userPitch : 0
      const camY = isInter ? userYaw : 0

      // Three 3D gyroscopic gimbal ring orientations
      const r1 = baseR * 1.42 * breath
      const r2 = baseR * 1.24 * breath
      const r3 = baseR * 1.54 * breath
      const ax1 = 1.12 * smoothTilt + Math.sin(simTime * 0.27) * 0.16
      const ay1 = simTime * cfg.spinSpeed * 0.9
      const az1 = 0.25 + simTime * cfg.spinSpeed * 0.3

      const ax2 = -0.94 * smoothTilt + Math.cos(simTime * 0.31) * 0.18
      const ay2 = -simTime * cfg.spinSpeed * 1.15
      const az2 = -0.45

      const ax3 = 1.42 * smoothTilt
      const ay3 = simTime * cfg.spinSpeed * 0.45
      const az3 = simTime * cfg.spinSpeed * 0.55

      const waveAmp = st === 'responding' ? 0.022 : st === 'listening' ? 0.016 : 0

      // 4. BACK HALVES of 3D gyroscopic rings (spatial occlusion)
      if (!isCompact) {
        drawRing3D(cx, cy, r3, ax3, ay3, az3, camP, camY, false, rgba(curSecondary, cfg.offlineDim ? 0.12 : 0.28), 1.1, 64, true)
      }
      drawRing3D(cx, cy, r1, ax1, ay1, az1, camP, camY, false, rgba(curPrimary, cfg.offlineDim ? 0.14 : 0.32), isCompact ? 1 : 1.5, 68, false, waveAmp, simTime)
      drawRing3D(cx, cy, r2, ax2, ay2, az2, camP, camY, false, rgba(curAccent, cfg.offlineDim ? 0.12 : 0.28), isCompact ? 0.85 : 1.3, 64, true)

      // 5. Geodesic outer shell 3D projection (rotated by ambient spin + camera orientation)
      const sphereR = baseR * breath
      const sAx = 0.32 + Math.sin(simTime * 0.35) * 0.15
      const sAy = simTime * cfg.spinSpeed
      const sAz = Math.cos(simTime * 0.21) * 0.12

      for (let i = 0; i < GEODESIC.vertices.length; i++) {
        const localR = rotatePoint(GEODESIC.vertices[i]!, sAx, sAy, sAz)
        const oriented = applyCameraOrientation(localR, camP, camY)
        const persp = 1 / (1 - oriented.z * 0.22)
        projOuterX[i] = cx + oriented.x * sphereR * persp
        projOuterY[i] = cy + oriented.y * sphereR * persp
        projOuterZ[i] = oriented.z
      }

      // Inner counter-rotating octahedron crystal
      const innerR = sphereR * 0.44
      const iAx = -0.45 + simTime * cfg.innerSpinSpeed * 0.6
      const iAy = simTime * cfg.innerSpinSpeed
      const iAz = simTime * 0.28
      for (let i = 0; i < GEODESIC.innerVertices.length; i++) {
        const localR = rotatePoint(GEODESIC.innerVertices[i]!, iAx, iAy, iAz)
        const oriented = applyCameraOrientation(localR, camP, camY)
        const persp = 1 / (1 - oriented.z * 0.22)
        projInnerX[i] = cx + oriented.x * innerR * persp
        projInnerY[i] = cy + oriented.y * innerR * persp
        projInnerZ[i] = oriented.z
      }

      // Draw back-hemisphere geodesic edges first for genuine 3D occlusion
      context.save()
      context.lineCap = 'round'
      for (let i = 0; i < GEODESIC.edges.length; i++) {
        const e = GEODESIC.edges[i]!
        const zAvg = (projOuterZ[e.a]! + projOuterZ[e.b]!) * 0.5
        if (zAvg >= 0) continue
        const depth = (zAvg + 1) * 0.5
        const baseAlpha = (cfg.offlineDim ? 0.08 : 0.1 + depth * 0.2) * (isCompact ? 1.1 : 1)
        context.strokeStyle = rgba(curSecondary, baseAlpha)
        context.lineWidth = isCompact ? 0.65 : 0.6 + depth * 0.35
        context.beginPath()
        context.moveTo(projOuterX[e.a]!, projOuterY[e.a]!)
        context.lineTo(projOuterX[e.b]!, projOuterY[e.b]!)
        context.stroke()
      }

      // Subtle obsidian volumetric occlusion core separating rear & front hemispheres
      if (!isCompact) {
        const occludeGrad = context.createRadialGradient(cx, cy, sphereR * 0.1, cx, cy, sphereR * 0.94)
        occludeGrad.addColorStop(0, 'rgba(3, 6, 16, 0.54)')
        occludeGrad.addColorStop(0.68, 'rgba(2, 4, 12, 0.32)')
        occludeGrad.addColorStop(1, 'rgba(2, 4, 12, 0)')
        context.fillStyle = occludeGrad
        context.beginPath()
        context.arc(cx, cy, sphereR * 0.94, 0, Math.PI * 2)
        context.fill()
      }

      // Inner crystal nucleus edges
      context.globalCompositeOperation = 'lighter'
      for (let i = 0; i < GEODESIC.innerEdges.length; i++) {
        const e = GEODESIC.innerEdges[i]!
        const depth = ((projInnerZ[e.a]! + projInnerZ[e.b]!) * 0.5 + 1) * 0.5
        context.strokeStyle = rgba(curBright, (cfg.offlineDim ? 0.2 : 0.34 + depth * 0.56) * smoothEnergy)
        context.lineWidth = isCompact ? 1.0 : 1.45
        context.beginPath()
        context.moveTo(projInnerX[e.a]!, projInnerY[e.a]!)
        context.lineTo(projInnerX[e.b]!, projInnerY[e.b]!)
        context.stroke()
      }

      // Volumetric plasma core corona + specular crystalline star
      const coreGrad = context.createRadialGradient(cx, cy, 0, cx, cy, sphereR * 0.64)
      coreGrad.addColorStop(0, rgba([255, 255, 255], cfg.offlineDim ? 0.36 : 0.92))
      coreGrad.addColorStop(0.24, rgba(curBright, cfg.offlineDim ? 0.22 : 0.62 * smoothEnergy))
      coreGrad.addColorStop(0.6, rgba(curPrimary, cfg.offlineDim ? 0.08 : 0.24 * smoothEnergy))
      coreGrad.addColorStop(1, rgba(curAccent, 0))
      context.fillStyle = coreGrad
      context.beginPath()
      context.arc(cx, cy, sphereR * 0.64, 0, Math.PI * 2)
      context.fill()

      // True 3D spherical Lissajous internal plasma ribbons rotated by camera orientation
      if (!isCompact && !cfg.offlineDim) {
        for (let f = 0; f < 3; f++) {
          const offset = f * ((Math.PI * 2) / 3)
          context.strokeStyle = rgba(f === 1 ? curAccent : curBright, 0.28 * smoothEnergy)
          context.lineWidth = 1.2
          context.beginPath()
          for (let s = 0; s <= 28; s++) {
            const p = (s / 28) * Math.PI * 2
            const rawF: Vec3 = {
              x: Math.sin(p * 2 + simTime * 1.4 + offset) * 0.44,
              y: Math.sin(p * 3 - simTime * 1.1 + offset) * 0.36,
              z: Math.cos(p + simTime * 0.9 + offset) * 0.36,
            }
            const oF = applyCameraOrientation(rawF, camP, camY)
            const persp = 1 / (1 - oF.z * 0.22)
            const px = cx + oF.x * sphereR * persp
            const py = cy + oF.y * sphereR * persp
            if (s === 0) context.moveTo(px, py)
            else context.lineTo(px, py)
          }
          context.stroke()
        }
      }

      // Draw front-hemisphere geodesic edges with neural synapse firing
      context.globalCompositeOperation = 'source-over'
      for (let i = 0; i < GEODESIC.edges.length; i++) {
        const e = GEODESIC.edges[i]!
        const zAvg = (projOuterZ[e.a]! + projOuterZ[e.b]!) * 0.5
        if (zAvg < 0) continue
        const depth = (zAvg + 1) * 0.5
        const fire = Math.sin(simTime * 4.4 * cfg.neuralRate + i * 0.93)
        const isFiring = !cfg.offlineDim && fire > (st === 'thinking' ? 0.55 : 0.86)
        const baseAlpha = (cfg.offlineDim ? 0.14 : 0.24 + depth * 0.44) * (isCompact ? 1.15 : 1)
        context.strokeStyle = isFiring
          ? rgba(curBright, 0.55 + depth * 0.42)
          : rgba(curPrimary, baseAlpha)
        context.lineWidth = isCompact ? 0.8 : isFiring ? 1.65 : 0.78 + depth * 0.65
        context.beginPath()
        context.moveTo(projOuterX[e.a]!, projOuterY[e.a]!)
        context.lineTo(projOuterX[e.b]!, projOuterY[e.b]!)
        context.stroke()
      }

      // Luminous front synaptic vertex nodes
      if (!isCompact) {
        context.globalCompositeOperation = 'lighter'
        for (let i = 0; i < GEODESIC.vertices.length; i++) {
          const z = projOuterZ[i]!
          if (z < -0.1) continue
          const depth = (z + 1) * 0.5
          const pulse = 0.5 + 0.5 * Math.sin(simTime * 3.8 * cfg.neuralRate + i * 1.37)
          const r = (1.1 + depth * 1.6 + (pulse > 0.88 ? 0.9 : 0)) * (sz === 'xl' ? 1.2 : 1.0)
          context.fillStyle = rgba(pulse > 0.8 ? curBright : curPrimary, (cfg.offlineDim ? 0.25 : 0.42 + depth * 0.52))
          context.beginPath()
          context.arc(projOuterX[i]!, projOuterY[i]!, r, 0, Math.PI * 2)
          context.fill()
        }
      }
      context.restore()

      // 6. FRONT HALVES of 3D gyroscopic armillary rings + traveling orbital tracer beads
      context.save()
      context.globalCompositeOperation = 'lighter'
      if (!isCompact) {
        drawRing3D(cx, cy, r3, ax3, ay3, az3, camP, camY, true, rgba(curAccent, cfg.offlineDim ? 0.18 : 0.46), 1.35, 64, true)
      }
      drawRing3D(cx, cy, r1, ax1, ay1, az1, camP, camY, true, rgba(curBright, cfg.offlineDim ? 0.25 : 0.72), isCompact ? 1.25 : 2.1, 68, false, waveAmp, simTime)
      drawRing3D(cx, cy, r2, ax2, ay2, az2, camP, camY, true, rgba(curPrimary, cfg.offlineDim ? 0.2 : 0.58), isCompact ? 1.0 : 1.65, 64, true)

      if (!isCompact && !cfg.offlineDim) {
        const ringConfigs = [
          { r: r1, ax: ax1, ay: ay1, az: az1, speed: 0.95, rgb: curBright },
          { r: r2, ax: ax2, ay: ay2, az: az2, speed: -1.25, rgb: curAccent },
          { r: r3, ax: ax3, ay: ay3, az: az3, speed: 0.65, rgb: curPrimary },
        ]
        for (let b = 0; b < ringConfigs.length; b++) {
          const rc = ringConfigs[b]!
          const th = simTime * rc.speed + b * 2.1
          const p = applyCameraOrientation(rotatePoint({ x: Math.cos(th) * rc.r, y: Math.sin(th) * rc.r, z: 0 }, rc.ax, rc.ay, rc.az), camP, camY)
          const persp = 1 / (1 - (p.z / (rc.r * 5.2)) * 0.25)
          const bx = cx + p.x * persp
          const by = cy + p.y * persp
          const frontMul = p.z >= 0 ? 1 : 0.35
          context.fillStyle = rgba(rc.rgb, 0.85 * frontMul * smoothEnergy)
          context.beginPath()
          context.arc(bx, by, (p.z >= 0 ? 2.4 : 1.5) * (sz === 'xl' ? 1.15 : 1), 0, Math.PI * 2)
          context.fill()
        }
      }

      // 7. Blocked / Stopped vertical containment brackets
      if (cfg.blockedLock && !isCompact) {
        context.strokeStyle = rgba([251, 113, 133], 0.72)
        context.lineWidth = 2.4
        const lockR = baseR * 1.56
        context.beginPath()
        context.arc(cx, cy, lockR, -0.48, 0.48)
        context.stroke()
        context.beginPath()
        context.arc(cx, cy, lockR, Math.PI - 0.48, Math.PI + 0.48)
        context.stroke()
      }

      // 8. Orbiting micro-motes shell around sphere
      if (!isCompact) {
        const visibleMotes = cfg.offlineDim ? 10 : Math.min(SHELL_PARTICLES.length, 22 + activeCount * 3)
        for (let i = 0; i < visibleMotes; i++) {
          const mp = SHELL_PARTICLES[i]!
          const th = mp.theta + simTime * mp.speed * (0.6 + cfg.spinSpeed)
          const sinP = Math.sin(mp.phi)
          const raw: Vec3 = {
            x: sinP * Math.cos(th),
            y: Math.cos(mp.phi),
            z: sinP * Math.sin(th),
          }
          const rot = applyCameraOrientation(rotatePoint(raw, 0.18, simTime * 0.08, 0), camP, camY)
          const depth = (rot.z + 1) * 0.5
          const rr = sphereR * mp.radiusMul
          const persp = 1 / (1 - rot.z * 0.22)
          const mx = cx + rot.x * rr * persp
          const my = cy + rot.y * rr * persp
          context.fillStyle = rgba(i % 4 === 0 ? curAccent : curBright, (0.18 + depth * 0.65) * (cfg.offlineDim ? 0.35 : 1))
          context.beginPath()
          context.arc(mx, my, mp.size * (0.65 + depth * 0.55) * (sz === 'xl' ? 1.2 : 1), 0, Math.PI * 2)
          context.fill()
        }
      }
      context.restore()
    }

    redrawRef.current = () => drawFrame(0)
    drawFrame(0)

    const stopLoop = () => {
      if (rafId) {
        cancelAnimationFrame(rafId)
        rafId = 0
      }
    }

    const tick = (ts: number) => {
      if (!isVisible || isDocHidden || reducedMotion) {
        rafId = 0
        return
      }
      if (!lastTs) lastTs = ts
      const dt = Math.min(0.05, Math.max(0.001, (ts - lastTs) / 1000))
      lastTs = ts
      drawFrame(dt)
      rafId = requestAnimationFrame(tick)
    }

    const startLoop = () => {
      if (!rafId && isVisible && !isDocHidden && !reducedMotion) {
        lastTs = 0
        rafId = requestAnimationFrame(tick)
      }
    }

    startLoop()

    // Interactive 3D Pointer Drag, Pinch-to-Zoom, Localized Wheel Zoom, Double-Click & Keyboard Controls
    const pinchDistance = () => {
      const pts = [...activePointers.values()]
      if (pts.length < 2) return 0
      return Math.hypot(pts[0]!.x - pts[1]!.x, pts[0]!.y - pts[1]!.y)
    }

    const onPointerDown = (e: PointerEvent) => {
      if (!propsRef.current.interactive) return
      if (e.button !== 0 && e.pointerType === 'mouse') return
      activePointers.set(e.pointerId, { x: e.clientX, y: e.clientY })
      wrap.setPointerCapture?.(e.pointerId)

      if (activePointers.size === 1) {
        primaryPointerId = e.pointerId
        isDragging = true
        lastPointerX = e.clientX
        lastPointerY = e.clientY
        velYaw = 0
        velPitch = 0
        drawFrame(0)
      } else if (activePointers.size === 2) {
        isDragging = false
        prevPinchDist = pinchDistance()
      }
    }

    const onPointerMove = (e: PointerEvent) => {
      if (!propsRef.current.interactive || !activePointers.has(e.pointerId)) return
      activePointers.set(e.pointerId, { x: e.clientX, y: e.clientY })

      if (activePointers.size === 2) {
        const curDist = pinchDistance()
        if (prevPinchDist > 0 && curDist > 0) {
          targetZoom = clamp(targetZoom + (curDist - prevPinchDist) * 0.004, 0.72, 1.48)
          drawFrame(0)
        }
        prevPinchDist = curDist
        return
      }

      if (isDragging && e.pointerId === primaryPointerId) {
        const dx = e.clientX - lastPointerX
        const dy = e.clientY - lastPointerY
        lastPointerX = e.clientX
        lastPointerY = e.clientY
        const dYaw = dx * 0.0085
        const dPitch = dy * 0.0085
        userYaw += dYaw
        userPitch = clamp(userPitch + dPitch, -1.35, 1.35)
        // Smooth velocity estimation (~60 FPS impulse scaling)
        const instVelYaw = dYaw * 52
        const instVelPitch = dPitch * 52
        velYaw = velYaw * 0.55 + clamp(instVelYaw, -6.5, 6.5) * 0.45
        velPitch = velPitch * 0.55 + clamp(instVelPitch, -4.5, 4.5) * 0.45
        drawFrame(0)
      }
    }

    const endPointer = (e: PointerEvent) => {
      activePointers.delete(e.pointerId)
      try {
        wrap.releasePointerCapture?.(e.pointerId)
      } catch { /* pointer capture optional */ }
      if (e.pointerId === primaryPointerId) {
        isDragging = false
        primaryPointerId = null
        drawFrame(0)
      }
      if (activePointers.size < 2) prevPinchDist = 0
    }

    const onWheel = (e: WheelEvent) => {
      if (!propsRef.current.interactive) return
      const rect = wrap.getBoundingClientRect()
      const cxAbs = rect.left + rect.width * 0.5
      const cyAbs = rect.top + rect.height * 0.5
      const rLimit = Math.min(rect.width, rect.height) * 0.48
      // Only intercept wheel events inside the circular Jarvis core envelope so page/mobile scrolling stays natural
      if (Math.hypot(e.clientX - cxAbs, e.clientY - cyAbs) > rLimit) return
      e.preventDefault()
      targetZoom = clamp(targetZoom - e.deltaY * 0.00085, 0.72, 1.48)
      drawFrame(0)
    }

    const onKeyDown = (e: KeyboardEvent) => {
      if (!propsRef.current.interactive) return
      if (e.key === 'ArrowLeft') {
        e.preventDefault(); userYaw -= 0.14; velYaw = -1.6; drawFrame(0)
      } else if (e.key === 'ArrowRight') {
        e.preventDefault(); userYaw += 0.14; velYaw = 1.6; drawFrame(0)
      } else if (e.key === 'ArrowUp') {
        e.preventDefault(); userPitch = clamp(userPitch - 0.12, -1.35, 1.35); velPitch = -1.2; drawFrame(0)
      } else if (e.key === 'ArrowDown') {
        e.preventDefault(); userPitch = clamp(userPitch + 0.12, -1.35, 1.35); velPitch = 1.2; drawFrame(0)
      } else if (e.key === '+' || e.key === '=') {
        e.preventDefault(); targetZoom = clamp(targetZoom + 0.1, 0.72, 1.48); drawFrame(0)
      } else if (e.key === '-' || e.key === '_') {
        e.preventDefault(); targetZoom = clamp(targetZoom - 0.1, 0.72, 1.48); drawFrame(0)
      }
    }

    wrap.addEventListener('pointerdown', onPointerDown)
    wrap.addEventListener('pointermove', onPointerMove)
    wrap.addEventListener('pointerup', endPointer)
    wrap.addEventListener('pointercancel', endPointer)
    wrap.addEventListener('wheel', onWheel, { passive: false })
    wrap.addEventListener('keydown', onKeyDown)

    const handleVisibility = () => {
      isDocHidden = document.hidden
      if (isDocHidden) stopLoop()
      else startLoop()
    }
    document.addEventListener('visibilitychange', handleVisibility)

    let resizeObs: ResizeObserver | null = null
    if (typeof ResizeObserver !== 'undefined') {
      resizeObs = new ResizeObserver(() => {
        syncCanvasSize()
        drawFrame(0)
      })
      resizeObs.observe(wrap)
    }

    let interObs: IntersectionObserver | null = null
    if (typeof IntersectionObserver !== 'undefined') {
      interObs = new IntersectionObserver(entries => {
        isVisible = Boolean(entries[0]?.isIntersecting ?? true)
        if (!isVisible) stopLoop()
        else startLoop()
      })
      interObs.observe(wrap)
    }

    let mq: MediaQueryList | null = null
    const handleMotionChange = () => {
      reducedMotion = Boolean(mq?.matches)
      if (reducedMotion) {
        stopLoop()
        drawFrame(0)
      } else {
        startLoop()
      }
    }
    if (typeof window.matchMedia === 'function') {
      mq = window.matchMedia('(prefers-reduced-motion: reduce)')
      mq.addEventListener?.('change', handleMotionChange)
    }

    return () => {
      redrawRef.current = null
      stopLoop()
      wrap.removeEventListener('pointerdown', onPointerDown)
      wrap.removeEventListener('pointermove', onPointerMove)
      wrap.removeEventListener('pointerup', endPointer)
      wrap.removeEventListener('pointercancel', endPointer)
      wrap.removeEventListener('wheel', onWheel)
      wrap.removeEventListener('keydown', onKeyDown)
      document.removeEventListener('visibilitychange', handleVisibility)
      resizeObs?.disconnect()
      interObs?.disconnect()
      mq?.removeEventListener?.('change', handleMotionChange)
    }
  }, [])

  return (
    <div
      ref={wrapRef}
      className={`jarvis-core-canvas-wrap${interactive ? ' is-interactive' : ''}`}
      tabIndex={interactive ? 0 : undefined}
      role={interactive ? 'group' : undefined}
      aria-label={interactive ? 'Interactive 3D Jarvis holographic core. Drag to rotate, scroll or pinch to zoom, use arrow keys and plus or minus to adjust.' : undefined}
    >
      <canvas ref={canvasRef} className="jarvis-core-canvas" aria-hidden="true" />
    </div>
  )
}
