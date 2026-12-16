import { useEffect, useRef } from 'react'
import type { HomeMotionLevel } from '../state/homePreferences'
import type { CanonicalCoreState } from './JarvisCoreCanvas'

interface HomeAtmosphereCanvasProps {
  mode: 'chamber' | 'immersive' | 'conversation'
  coreState: CanonicalCoreState
  motionLevel: HomeMotionLevel
  activeTaskCount?: number
  pendingGateCount?: number
  demoPulse?: boolean
  coreAnchor?: { xPct: number; yPct: number }
}

interface AmbientMote {
  x: number
  y: number
  z: number
  vx: number
  vy: number
  phase: number
  radius: number
  alpha: number
  tint: 'cyan' | 'violet' | 'ice'
  clustered: boolean
}

interface OrbitalLayer {
  rxScale: number
  tiltX: number
  tiltZ: number
  baseSpeed: number
  modAmp: number
  modFreq: number
  arcSpan: number
  fragmentCount: number
  tint: 'cyan' | 'violet' | 'ice'
}

interface OrbitalParticle {
  layerIdx: number
  angle: number
  speedMul: number
  size: number
  alpha: number
}

interface LightStreak {
  x0: number
  y0: number
  angle: number
  length: number
  period: number
  offset: number
  tint: 'cyan' | 'violet'
}

function hash01(seed: number): number {
  return ((seed * 2654435761) >>> 0) / 4294967295
}

function createMotes(count: number): AmbientMote[] {
  const out: AmbientMote[] = []
  for (let i = 0; i < count; i++) {
    const s1 = hash01(i + 11)
    const s2 = hash01(i * 7 + 31)
    const s3 = hash01(i * 13 + 73)
    const s4 = hash01(i * 19 + 101)
    const plane = i % 3
    const z = plane === 0 ? 0.34 : plane === 1 ? 0.66 : 0.96
    // Bias a subtle fraction into loose orbital clusters without creating repeating patterns
    const clustered = i % 5 === 0
    const ang = s1 * Math.PI * 2
    const rad = 0.16 + s2 * 0.24
    const x = clustered ? 0.5 + Math.cos(ang) * rad : s1
    const y = clustered ? 0.36 + Math.sin(ang) * rad * 0.72 : s2
    out.push({
      x,
      y,
      z,
      vx: (s3 - 0.5) * 0.0085 * z,
      vy: (-0.0038 - s4 * 0.0055) * z,
      phase: s4 * Math.PI * 2,
      radius: (0.6 + s3 * 1.15) * z,
      alpha: (0.1 + s2 * 0.28) * z,
      tint: i % 5 === 0 ? 'violet' : i % 3 === 0 ? 'cyan' : 'ice',
      clustered,
    })
  }
  return out
}

const STATIC_MOTES = createMotes(104)

const ORBITAL_LAYERS: OrbitalLayer[] = [
  { rxScale: 0.215, tiltX: 1.08, tiltZ: -0.26, baseSpeed: 0.11, modAmp: 0.35, modFreq: 0.18, arcSpan: 0.92, fragmentCount: 3, tint: 'cyan' },
  { rxScale: 0.268, tiltX: -0.96, tiltZ: 0.34, baseSpeed: -0.085, modAmp: 0.28, modFreq: 0.14, arcSpan: 0.78, fragmentCount: 2, tint: 'violet' },
  { rxScale: 0.328, tiltX: 1.24, tiltZ: 0.14, baseSpeed: 0.062, modAmp: 0.32, modFreq: 0.11, arcSpan: 0.64, fragmentCount: 3, tint: 'ice' },
  { rxScale: 0.395, tiltX: -1.18, tiltZ: -0.22, baseSpeed: -0.044, modAmp: 0.22, modFreq: 0.09, arcSpan: 0.52, fragmentCount: 2, tint: 'violet' },
  { rxScale: 0.465, tiltX: 1.32, tiltZ: 0.08, baseSpeed: 0.032, modAmp: 0.25, modFreq: 0.07, arcSpan: 0.46, fragmentCount: 2, tint: 'cyan' },
]

const ORBITAL_PARTICLES: OrbitalParticle[] = Array.from({ length: 26 }, (_, i) => ({
  layerIdx: i % ORBITAL_LAYERS.length,
  angle: hash01(i * 23 + 7) * Math.PI * 2,
  speedMul: 0.75 + hash01(i * 17 + 3) * 0.6,
  size: 1.0 + hash01(i * 29 + 5) * 1.15,
  alpha: 0.22 + hash01(i * 37 + 9) * 0.34,
}))

const LIGHT_STREAKS: LightStreak[] = [
  { x0: 0.16, y0: 0.22, angle: -0.28, length: 92, period: 14.5, offset: 1.8, tint: 'cyan' },
  { x0: 0.78, y0: 0.31, angle: 2.88, length: 84, period: 18.2, offset: 7.4, tint: 'violet' },
  { x0: 0.28, y0: 0.66, angle: -0.18, length: 76, period: 21.0, offset: 12.1, tint: 'cyan' },
]

function projectOrbitPoint(
  theta: number,
  radius: number,
  tiltX: number,
  tiltZ: number,
): { x: number; y: number; z: number } {
  const lx = Math.cos(theta) * radius
  const ly = Math.sin(theta) * radius
  const cz = Math.cos(tiltZ)
  const sz = Math.sin(tiltZ)
  const rx = lx * cz - ly * sz
  const ry = lx * sz + ly * cz
  const cx = Math.cos(tiltX)
  const sx = Math.sin(tiltX)
  return {
    x: rx,
    y: ry * cx,
    z: ry * sx,
  }
}

function safeGetContext2d(canvas: HTMLCanvasElement): CanvasRenderingContext2D | null {
  try {
    return canvas.getContext('2d')
  } catch {
    return null
  }
}

function tintRgba(tint: 'cyan' | 'violet' | 'ice', alpha: number): string {
  const a = Math.max(0, Math.min(1, alpha)).toFixed(3)
  if (tint === 'violet') return `rgba(167, 139, 250, ${a})`
  if (tint === 'cyan') return `rgba(56, 189, 248, ${a})`
  return `rgba(224, 242, 254, ${a})`
}

export function HomeAtmosphereCanvas({
  mode,
  coreState,
  motionLevel,
  activeTaskCount = 0,
  pendingGateCount = 0,
  demoPulse = false,
  coreAnchor = { xPct: 50, yPct: 34 },
}: HomeAtmosphereCanvasProps) {
  const wrapRef = useRef<HTMLDivElement | null>(null)
  const canvasRef = useRef<HTMLCanvasElement | null>(null)
  const propsRef = useRef({
    mode,
    coreState,
    motionLevel,
    activeTaskCount,
    pendingGateCount,
    demoPulse,
    coreAnchor,
  })
  const redrawRef = useRef<(() => void) | null>(null)

  useEffect(() => {
    propsRef.current = {
      mode,
      coreState,
      motionLevel,
      activeTaskCount,
      pendingGateCount,
      demoPulse,
      coreAnchor,
    }
    redrawRef.current?.()
  }, [mode, coreState, motionLevel, activeTaskCount, pendingGateCount, demoPulse, coreAnchor])

  useEffect(() => {
    const wrap = wrapRef.current
    const canvas = canvasRef.current
    if (!wrap || !canvas) return

    const context = safeGetContext2d(canvas)
    if (!context) return

    let width = 1000
    let height = 700
    let dpr = 1
    let rafId = 0
    let lastTs = 0
    let simTime = 0
    let isVisible = true
    let isDocHidden = typeof document !== 'undefined' ? document.hidden : false
    let reducedMotion = typeof window !== 'undefined' && typeof window.matchMedia === 'function'
      ? window.matchMedia('(prefers-reduced-motion: reduce)').matches
      : false

    let targetPx = 0
    let targetPy = 0
    let smoothPx = 0
    let smoothPy = 0
    const motePos = STATIC_MOTES.map(m => ({ x: m.x, y: m.y }))

    const syncSize = () => {
      const rect = wrap.getBoundingClientRect()
      width = Math.max(240, Math.round(rect.width))
      height = Math.max(200, Math.round(rect.height))
      dpr = Math.min(window.devicePixelRatio || 1, 2)
      const targetW = Math.round(width * dpr)
      const targetH = Math.round(height * dpr)
      if (canvas.width !== targetW || canvas.height !== targetH) {
        canvas.width = targetW
        canvas.height = targetH
      }
    }

    syncSize()

    const drawOrbitHalf = (
      coreX: number,
      coreY: number,
      minDim: number,
      layer: OrbitalLayer,
      layerIdx: number,
      frontHalf: boolean,
      dimFactor: number,
      immersiveBoost: number,
      phaseTime: number,
      isOperational: boolean,
    ) => {
      const radius = minDim * layer.rxScale * immersiveBoost
      const dirShift = Math.sin(phaseTime * layer.modFreq + layerIdx * 1.7) * layer.modAmp
      const rotAngle = phaseTime * (layer.baseSpeed + dirShift * 0.04) + layerIdx * 1.15
      const tiltX = layer.tiltX + Math.sin(phaseTime * 0.17 + layerIdx) * 0.05
      const tiltZ = layer.tiltZ + Math.cos(phaseTime * 0.13 + layerIdx) * 0.04

      // Segmented subtle orbital track
      const segs = 72
      const baseAlpha = (frontHalf ? 0.12 : 0.055) * dimFactor * (isOperational ? 1.18 : 1.0)
      context.save()
      context.strokeStyle = tintRgba(layer.tint, baseAlpha)
      context.lineWidth = frontHalf ? 1.0 : 0.75
      context.setLineDash([4, 9])
      let drawing = false
      context.beginPath()
      for (let s = 0; s <= segs; s++) {
        const th = (s / segs) * Math.PI * 2
        const p = projectOrbitPoint(th, radius, tiltX, tiltZ)
        const isFront = p.z >= 0
        if (isFront === frontHalf) {
          const persp = 1 / (1 - (p.z / (radius * 5.8)) * 0.22)
          const sx = coreX + p.x * persp
          const sy = coreY + p.y * persp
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
      context.setLineDash([])

      // Appearing and dissolving holographic arc
      const arcLife = 0.5 + 0.5 * Math.sin(phaseTime * 0.42 + layerIdx * 2.1)
      if (arcLife > 0.12) {
        const arcStart = rotAngle
        const arcEnd = rotAngle + layer.arcSpan
        const arcAlpha = arcLife * (frontHalf ? 0.34 : 0.14) * dimFactor
        context.strokeStyle = tintRgba(layer.tint === 'ice' ? 'cyan' : layer.tint, arcAlpha)
        context.lineWidth = frontHalf ? 1.45 : 0.9
        let arcOpen = false
        context.beginPath()
        for (let s = 0; s <= 24; s++) {
          const th = arcStart + (s / 24) * (arcEnd - arcStart)
          const p = projectOrbitPoint(th, radius, tiltX, tiltZ)
          if ((p.z >= 0) === frontHalf) {
            const persp = 1 / (1 - (p.z / (radius * 5.8)) * 0.22)
            const sx = coreX + p.x * persp
            const sy = coreY + p.y * persp
            if (!arcOpen) {
              context.moveTo(sx, sy)
              arcOpen = true
            } else {
              context.lineTo(sx, sy)
            }
          } else if (arcOpen) {
            arcOpen = false
          }
        }
        context.stroke()
      }

      // Small geometric fragments traveling along the orbital track
      for (let f = 0; f < layer.fragmentCount; f++) {
        const fragTh = rotAngle + (f / layer.fragmentCount) * Math.PI * 2 + 0.35
        const p = projectOrbitPoint(fragTh, radius, tiltX, tiltZ)
        if ((p.z >= 0) !== frontHalf) continue
        const persp = 1 / (1 - (p.z / (radius * 5.8)) * 0.22)
        const fx = coreX + p.x * persp
        const fy = coreY + p.y * persp
        const fragAlpha = (frontHalf ? 0.52 : 0.2) * dimFactor
        const sz = frontHalf ? 2.6 : 1.7
        context.fillStyle = tintRgba(layer.tint, fragAlpha)
        context.save()
        context.translate(fx, fy)
        context.rotate(fragTh + tiltZ)
        context.beginPath()
        context.moveTo(0, -sz)
        context.lineTo(sz * 0.72, 0)
        context.lineTo(0, sz)
        context.lineTo(-sz * 0.72, 0)
        context.closePath()
        context.fill()
        context.restore()
      }
      context.restore()
    }

    const drawFrame = (dt: number) => {
      const {
        mode: md,
        coreState: st,
        motionLevel: mLvl,
        activeTaskCount: activeCount,
        pendingGateCount: gateCount,
        demoPulse: pulseOn,
        coreAnchor: anchor,
      } = propsRef.current

      const motionMul = reducedMotion ? 0 : mLvl === 'minimal' ? 0.22 : mLvl === 'subtle' ? 0.55 : 1.0
      const dimFactor = md === 'conversation' ? 0.34 : md === 'immersive' ? 1.12 : 1.0
      const immersiveBoost = md === 'immersive' ? 1.24 : 1.0
      const isOperational =
        st === 'working' ||
        st === 'thinking' ||
        st === 'listening' ||
        st === 'responding' ||
        activeCount > 0 ||
        pulseOn

      simTime += dt * motionMul

      smoothPx += (targetPx - smoothPx) * Math.min(1, dt * 3.5 + 0.08)
      smoothPy += (targetPy - smoothPy) * Math.min(1, dt * 3.5 + 0.08)

      context.setTransform(dpr, 0, 0, dpr, 0, 0)
      context.clearRect(0, 0, width, height)

      // 1. Predominantly near-black obsidian backdrop
      const baseBg = context.createLinearGradient(0, 0, 0, height)
      baseBg.addColorStop(0, '#020307')
      baseBg.addColorStop(0.5, '#04050c')
      baseBg.addColorStop(1, '#020308')
      context.fillStyle = baseBg
      context.fillRect(0, 0, width, height)

      const coreX = (anchor.xPct / 100) * width + smoothPx * 0.32
      const coreY = (anchor.yPct / 100) * height + smoothPy * 0.32
      const minDim = Math.min(width, height)

      // Soft localized atmospheric glow around Jarvis that quiets smoothly toward navigation/composer
      const glowMult = (st === 'offline' ? 0.32 : st === 'stopped' ? 0.45 : 1.0) * dimFactor
      const glowRadius = minDim * (md === 'immersive' ? 0.58 : 0.48)
      const sanctuaryGlow = context.createRadialGradient(
        coreX,
        coreY,
        minDim * 0.03,
        coreX,
        coreY,
        glowRadius,
      )
      sanctuaryGlow.addColorStop(0, `rgba(56, 189, 248, ${(0.095 * glowMult).toFixed(3)})`)
      sanctuaryGlow.addColorStop(0.36, `rgba(124, 58, 237, ${(0.068 * glowMult).toFixed(3)})`)
      sanctuaryGlow.addColorStop(0.7, `rgba(15, 23, 42, ${(0.028 * glowMult).toFixed(3)})`)
      sanctuaryGlow.addColorStop(1, 'rgba(2, 3, 7, 0)')
      context.fillStyle = sanctuaryGlow
      context.fillRect(0, 0, width, height)

      const showDeepField = md !== 'conversation'
      const layerCount = md === 'immersive' ? ORBITAL_LAYERS.length : 4

      // 2. Back half of dimensional orbital intelligence structures + rear orbital particles
      if (showDeepField) {
        for (let l = layerCount - 1; l >= 0; l--) {
          drawOrbitHalf(coreX, coreY, minDim, ORBITAL_LAYERS[l]!, l, false, dimFactor, immersiveBoost, simTime, isOperational)
        }
        for (let i = 0; i < ORBITAL_PARTICLES.length; i++) {
          const op = ORBITAL_PARTICLES[i]!
          if (op.layerIdx >= layerCount) continue
          const layer = ORBITAL_LAYERS[op.layerIdx]!
          const r = minDim * layer.rxScale * immersiveBoost
          const th = op.angle + simTime * layer.baseSpeed * op.speedMul * 1.4
          const p = projectOrbitPoint(th, r, layer.tiltX, layer.tiltZ)
          if (p.z >= 0) continue
          const persp = 1 / (1 - (p.z / (r * 5.8)) * 0.22)
          context.fillStyle = tintRgba(layer.tint, op.alpha * 0.55 * dimFactor)
          context.beginPath()
          context.arc(coreX + p.x * persp, coreY + p.y * persp, op.size * 0.8, 0, Math.PI * 2)
          context.fill()
        }
      }

      // 3. Atmospheric layered particle environment (3 depth planes + gentle clustering + sparse streaks)
      const midScreenX: number[] = []
      const midScreenY: number[] = []

      context.save()
      for (let i = 0; i < STATIC_MOTES.length; i++) {
        const m = STATIC_MOTES[i]!
        const pos = motePos[i]!
        if (motionMul > 0) {
          const driftWaveX = Math.sin(simTime * 0.35 + m.phase) * 0.0022 * m.z
          const driftWaveY = Math.cos(simTime * 0.28 + m.phase * 1.3) * 0.0018 * m.z
          pos.x = (pos.x + (m.vx + driftWaveX) * dt * motionMul + 1) % 1
          pos.y = (pos.y + (m.vy + driftWaveY) * dt * motionMul + 1) % 1
        }
        const px = pos.x * width + smoothPx * m.z
        const py = pos.y * height + smoothPy * m.z
        // Quiet detail progressively toward outer edges & lower composer region
        const distFromCore = Math.hypot((px - coreX) / Math.max(width * 0.5, 1), (py - coreY) / Math.max(height * 0.5, 1))
        const edgeQuiet = Math.max(0.28, 1 - distFromCore * 0.42)
        const twinkle = 0.68 + 0.32 * Math.sin(simTime * 1.15 + m.phase)
        const a = m.alpha * twinkle * dimFactor * edgeQuiet

        context.fillStyle = tintRgba(m.tint, a)
        context.beginPath()
        context.arc(px, py, m.radius, 0, Math.PI * 2)
        context.fill()

        if (showDeepField && m.z > 0.5 && distFromCore < 0.72 && midScreenX.length < 24) {
          midScreenX.push(px)
          midScreenY.push(py)
        }
      }

      // Brief, delicate neural-network-like filament connections between nearby central particles
      if (showDeepField && midScreenX.length > 1) {
        context.lineWidth = 0.75
        let edgesDrawn = 0
        for (let a = 0; a < midScreenX.length && edgesDrawn < 14; a++) {
          for (let b = a + 1; b < midScreenX.length && edgesDrawn < 14; b++) {
            const dx = midScreenX[b]! - midScreenX[a]!
            const dy = midScreenY[b]! - midScreenY[a]!
            const d = Math.hypot(dx, dy)
            if (d > 46 && d < 126) {
              const pulse = 0.5 + 0.5 * Math.sin(simTime * 0.75 + a * 1.1 + b * 0.7)
              if (pulse > 0.45) {
                const alpha = ((1 - (d - 46) / 80) * (pulse - 0.45) * 0.22) * dimFactor
                context.strokeStyle = `rgba(125, 211, 252, ${alpha.toFixed(3)})`
                context.beginPath()
                context.moveTo(midScreenX[a]!, midScreenY[a]!)
                context.lineTo(midScreenX[b]!, midScreenY[b]!)
                context.stroke()
                edgesDrawn++
              }
            }
          }
        }
      }

      // Sparse, understated light streaks across the atmosphere
      if (showDeepField && !reducedMotion) {
        for (let s = 0; s < LIGHT_STREAKS.length; s++) {
          const stItem = LIGHT_STREAKS[s]!
          const cycle = ((simTime + stItem.offset) % stItem.period) / stItem.period
          if (cycle > 0.24) continue
          const p = cycle / 0.24
          const alpha = Math.sin(p * Math.PI) * 0.28 * dimFactor
          const cx0 = stItem.x0 * width + Math.cos(stItem.angle) * (p * 110)
          const cy0 = stItem.y0 * height + Math.sin(stItem.angle) * (p * 110)
          const cx1 = cx0 - Math.cos(stItem.angle) * stItem.length
          const cy1 = cy0 - Math.sin(stItem.angle) * stItem.length
          const grad = context.createLinearGradient(cx1, cy1, cx0, cy0)
          grad.addColorStop(0, tintRgba(stItem.tint, 0))
          grad.addColorStop(1, tintRgba(stItem.tint, alpha))
          context.strokeStyle = grad
          context.lineWidth = 1.1
          context.beginPath()
          context.moveTo(cx1, cy1)
          context.lineTo(cx0, cy0)
          context.stroke()
        }
      }
      context.restore()

      // 4. Front half of orbital structures, cross-layer energy pulses, and verified signal ripples
      if (showDeepField) {
        for (let l = 0; l < layerCount; l++) {
          drawOrbitHalf(coreX, coreY, minDim, ORBITAL_LAYERS[l]!, l, true, dimFactor, immersiveBoost, simTime, isOperational)
        }

        for (let i = 0; i < ORBITAL_PARTICLES.length; i++) {
          const op = ORBITAL_PARTICLES[i]!
          if (op.layerIdx >= layerCount) continue
          const layer = ORBITAL_LAYERS[op.layerIdx]!
          const r = minDim * layer.rxScale * immersiveBoost
          const th = op.angle + simTime * layer.baseSpeed * op.speedMul * 1.4
          const p = projectOrbitPoint(th, r, layer.tiltX, layer.tiltZ)
          if (p.z < 0) continue
          const persp = 1 / (1 - (p.z / (r * 5.8)) * 0.22)
          context.fillStyle = tintRgba(layer.tint, op.alpha * dimFactor)
          context.beginPath()
          context.arc(coreX + p.x * persp, coreY + p.y * persp, op.size, 0, Math.PI * 2)
          context.fill()
        }

        // Occasional energy pulse bridging between adjacent orbital rings
        if (!reducedMotion) {
          const pulsePeriod = isOperational ? 4.2 : 7.8
          const pPhase = (simTime % pulsePeriod) / pulsePeriod
          if (pPhase < 0.36) {
            const prog = pPhase / 0.36
            const lA = ORBITAL_LAYERS[0]!
            const lB = ORBITAL_LAYERS[Math.min(2, layerCount - 1)]!
            const pulseAngle = Math.floor(simTime / pulsePeriod) * 2.17 + 0.6
            const pA = projectOrbitPoint(pulseAngle, minDim * lA.rxScale * immersiveBoost, lA.tiltX, lA.tiltZ)
            const pB = projectOrbitPoint(pulseAngle + 0.24, minDim * lB.rxScale * immersiveBoost, lB.tiltX, lB.tiltZ)
            const x = coreX + pA.x + (pB.x - pA.x) * prog
            const y = coreY + pA.y + (pB.y - pA.y) * prog
            const a = Math.sin(prog * Math.PI) * 0.55 * dimFactor
            context.save()
            context.globalCompositeOperation = 'lighter'
            context.strokeStyle = `rgba(103, 232, 249, ${(a * 0.55).toFixed(3)})`
            context.lineWidth = 1.2
            context.beginPath()
            context.moveTo(coreX + pA.x, coreY + pA.y)
            context.lineTo(x, y)
            context.stroke()
            context.fillStyle = `rgba(224, 247, 255, ${a.toFixed(3)})`
            context.beginPath()
            context.arc(x, y, 2.0, 0, Math.PI * 2)
            context.fill()
            context.restore()
          }
        }

        // Verified operational signal ripples propagating outward ONLY when actual active/listening/thinking work exists
        if (isOperational && !reducedMotion) {
          const rippleCount = md === 'immersive' ? 2 : 1
          for (let rIdx = 0; rIdx < rippleCount; rIdx++) {
            const rp = ((simTime * 0.24 + rIdx * 0.5) % 1)
            const rr = minDim * (0.14 + rp * (md === 'immersive' ? 0.38 : 0.28))
            const ra = Math.sin(rp * Math.PI) * 0.14 * dimFactor
            context.strokeStyle = `rgba(56, 189, 248, ${ra.toFixed(3)})`
            context.lineWidth = 1.0
            context.beginPath()
            context.arc(coreX, coreY, rr, 0, Math.PI * 2)
            context.stroke()
          }
        }

        // Restrained attention arc when real pending approvals or output reviews exist
        if (gateCount > 0) {
          const arcR = minDim * 0.24 * immersiveBoost
          const aRot = simTime * 0.08
          context.strokeStyle = `rgba(251, 191, 36, ${(0.22 * dimFactor).toFixed(3)})`
          context.lineWidth = 1.2
          context.beginPath()
          context.arc(coreX, coreY, arcR, aRot - 0.22, aRot + 0.22)
          context.stroke()
        }
      }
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

    const handlePointerMove = (e: PointerEvent) => {
      if (reducedMotion || propsRef.current.mode === 'conversation') return
      const rect = wrap.getBoundingClientRect()
      if (!rect.width || !rect.height) return
      const nx = (e.clientX - rect.left) / rect.width - 0.5
      const ny = (e.clientY - rect.top) / rect.height - 0.5
      targetPx = Math.max(-10, Math.min(10, -nx * 14))
      targetPy = Math.max(-8, Math.min(8, -ny * 10))
    }

    const handleVisibility = () => {
      isDocHidden = document.hidden
      if (isDocHidden) stopLoop()
      else startLoop()
    }

    window.addEventListener('pointermove', handlePointerMove, { passive: true })
    document.addEventListener('visibilitychange', handleVisibility)

    let resizeObs: ResizeObserver | null = null
    if (typeof ResizeObserver !== 'undefined') {
      resizeObs = new ResizeObserver(() => {
        syncSize()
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
      window.removeEventListener('pointermove', handlePointerMove)
      document.removeEventListener('visibilitychange', handleVisibility)
      resizeObs?.disconnect()
      interObs?.disconnect()
      mq?.removeEventListener?.('change', handleMotionChange)
    }
  }, [])

  return (
    <div ref={wrapRef} className="home-atmosphere-wrap" data-mode={mode}>
      <canvas ref={canvasRef} className="home-atmosphere-canvas" aria-hidden="true" />
    </div>
  )
}
