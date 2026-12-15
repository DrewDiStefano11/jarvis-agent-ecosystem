import { useEffect, useRef } from 'react'
import type { HomeMotionLevel } from '../state/homePreferences'
import type { CanonicalCoreState } from './JarvisCoreCanvas'

export interface AtmosphereRelayNode {
  id: string
  xPct: number
  yPct: number
  color: string
  isWorking: boolean
  isSelected: boolean
  isHovered: boolean
  pendingGate: boolean
}

interface HomeAtmosphereCanvasProps {
  mode: 'chamber' | 'immersive' | 'conversation'
  coreState: CanonicalCoreState
  motionLevel: HomeMotionLevel
  demoPulse?: boolean
  coreAnchor?: { xPct: number; yPct: number }
  nodes?: AtmosphereRelayNode[]
}

interface AmbientMote {
  x: number
  y: number
  z: number // 0.25 (far) .. 1.0 (near)
  vx: number
  vy: number
  radius: number
  alpha: number
  tint: 'cyan' | 'indigo' | 'white'
}

function createMotes(count: number): AmbientMote[] {
  const out: AmbientMote[] = []
  for (let i = 0; i < count; i++) {
    // Deterministic seeded scatter (Golden Ratio / Prime hashes) to stay consistent cleanly
    const s1 = ((i * 2654435761) >>> 0) / 4294967295
    const s2 = ((i * 2246822519) >>> 0) / 4294967295
    const s3 = ((i * 3266489917) >>> 0) / 4294967295
    const plane = i % 3
    const z = plane === 0 ? 0.34 : plane === 1 ? 0.66 : 0.96
    out.push({
      x: s1,
      y: s2,
      z,
      vx: (s3 - 0.5) * 0.011 * z,
      vy: (-0.0045 - s1 * 0.007) * z,
      radius: (0.75 + s3 * 1.15) * z,
      alpha: (0.14 + s2 * 0.34) * z,
      tint: i % 7 === 0 ? 'indigo' : i % 3 === 0 ? 'cyan' : 'white',
    })
  }
  return out
}

const STATIC_MOTES = createMotes(84)

function hexToRgb(hex: string): [number, number, number] {
  const clean = hex.replace('#', '')
  if (clean.length === 6) {
    const num = parseInt(clean, 16)
    return [(num >> 16) & 255, (num >> 8) & 255, num & 255]
  }
  return [56, 189, 248]
}

function safeGetContext2d(canvas: HTMLCanvasElement): CanvasRenderingContext2D | null {
  try {
    return canvas.getContext('2d')
  } catch {
    return null
  }
}

export function HomeAtmosphereCanvas({
  mode,
  coreState,
  motionLevel,
  demoPulse = false,
  coreAnchor = { xPct: 50, yPct: 33 },
  nodes = [],
}: HomeAtmosphereCanvasProps) {
  const wrapRef = useRef<HTMLDivElement | null>(null)
  const canvasRef = useRef<HTMLCanvasElement | null>(null)
  const propsRef = useRef({ mode, coreState, motionLevel, demoPulse, coreAnchor, nodes })
  const redrawRef = useRef<(() => void) | null>(null)

  useEffect(() => {
    propsRef.current = { mode, coreState, motionLevel, demoPulse, coreAnchor, nodes }
    redrawRef.current?.()
  }, [mode, coreState, motionLevel, demoPulse, coreAnchor, nodes])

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

    // Subtle smoothed pointer parallax (clamped +/- 8px)
    let targetPx = 0
    let targetPy = 0
    let smoothPx = 0
    let smoothPy = 0

    // Clone positions so particle integration never mutates module array across unmounts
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

    const drawFrame = (dt: number) => {
      const {
        mode: md,
        coreState: st,
        motionLevel: mLvl,
        demoPulse: pulseOn,
        coreAnchor: anchor,
        nodes: relayNodes,
      } = propsRef.current

      const motionMul = reducedMotion ? 0 : mLvl === 'minimal' ? 0.2 : mLvl === 'subtle' ? 0.55 : 1.0
      const dimFactor = md === 'conversation' ? 0.38 : 1.0
      simTime += dt * motionMul

      smoothPx += (targetPx - smoothPx) * Math.min(1, dt * 3.5 + 0.08)
      smoothPy += (targetPy - smoothPy) * Math.min(1, dt * 3.5 + 0.08)

      context.setTransform(dpr, 0, 0, dpr, 0, 0)
      context.clearRect(0, 0, width, height)

      // 1. Deep Obsidian Sanctuary Backdrop (#020308 -> #050711 — zero bright blue haze)
      const baseBg = context.createLinearGradient(0, 0, 0, height)
      baseBg.addColorStop(0, '#020307')
      baseBg.addColorStop(0.55, '#03050c')
      baseBg.addColorStop(1, '#04060f')
      context.fillStyle = baseBg
      context.fillRect(0, 0, width, height)

      const coreX = (anchor.xPct / 100) * width + smoothPx * 0.35
      const coreY = (anchor.yPct / 100) * height + smoothPy * 0.35

      // Faint localized deep-indigo atmospheric edge shadow + tight cyan reflection right under core
      const sanctuaryTint = context.createRadialGradient(
        coreX,
        coreY,
        Math.min(width, height) * 0.04,
        coreX,
        coreY,
        Math.min(width, height) * 0.54,
      )
      const glowMult = (st === 'offline' ? 0.35 : 1.0) * dimFactor
      sanctuaryTint.addColorStop(0, `rgba(14, 165, 233, ${(0.1 * glowMult).toFixed(3)})`)
      sanctuaryTint.addColorStop(0.38, `rgba(12, 34, 68, ${(0.08 * glowMult).toFixed(3)})`)
      sanctuaryTint.addColorStop(0.72, `rgba(15, 12, 36, ${(0.04 * glowMult).toFixed(3)})`)
      sanctuaryTint.addColorStop(1, 'rgba(2, 3, 7, 0)')
      context.fillStyle = sanctuaryTint
      context.fillRect(0, 0, width, height)

      // 2. Subtle 3D Receding Perspective Chamber Floor Grid (grounding agents & core)
      if (md !== 'conversation') {
        const horizonY = height * 0.54
        const vanishX = width * 0.5 + smoothPx * 0.45
        const floorBottom = height
        context.save()

        // Horizontal perspective depth lines
        const hCount = 8
        for (let i = 1; i <= hCount; i++) {
          const t = (i / hCount) * (i / hCount)
          const y = horizonY + t * (floorBottom - horizonY)
          const fade = (0.025 + t * 0.065) * dimFactor
          const grad = context.createLinearGradient(0, y, width, y)
          grad.addColorStop(0, 'rgba(56, 189, 248, 0)')
          grad.addColorStop(0.25, `rgba(56, 189, 248, ${fade.toFixed(3)})`)
          grad.addColorStop(0.5, `rgba(125, 211, 252, ${(fade * 1.45).toFixed(3)})`)
          grad.addColorStop(0.75, `rgba(56, 189, 248, ${fade.toFixed(3)})`)
          grad.addColorStop(1, 'rgba(56, 189, 248, 0)')
          context.strokeStyle = grad
          context.lineWidth = 1
          context.beginPath()
          context.moveTo(0, y)
          context.lineTo(width, y)
          context.stroke()
        }

        // Radial perspective meridian lines fading away cleanly
        const rays = 14
        for (let r = -rays / 2; r <= rays / 2; r++) {
          const spread = r / (rays / 2)
          const bottomX = vanishX + spread * width * 0.92
          const lineFade = (1 - Math.abs(spread) * 0.72) * 0.068 * dimFactor
          const grad = context.createLinearGradient(vanishX, horizonY, bottomX, floorBottom)
          grad.addColorStop(0, 'rgba(56, 189, 248, 0)')
          grad.addColorStop(0.35, `rgba(56, 189, 248, ${(lineFade * 0.6).toFixed(3)})`)
          grad.addColorStop(1, `rgba(56, 189, 248, ${lineFade.toFixed(3)})`)
          context.strokeStyle = grad
          context.lineWidth = 1
          context.beginPath()
          context.moveTo(vanishX + spread * width * 0.08, horizonY)
          context.lineTo(bottomX, floorBottom)
          context.stroke()
        }

        // Faint orbital floor telemetry ring under central chamber
        context.strokeStyle = `rgba(56, 189, 248, ${(0.085 * dimFactor).toFixed(3)})`
        context.lineWidth = 1
        context.beginPath()
        context.ellipse(coreX, height * 0.74, width * 0.34, height * 0.085, 0, 0, Math.PI * 2)
        context.stroke()
        context.restore()
      }

      // 3. Depth-sorted ambient sanctuary dust & micro-signal motes (bounded 84)
      context.save()
      for (let i = 0; i < STATIC_MOTES.length; i++) {
        const m = STATIC_MOTES[i]!
        const pos = motePos[i]!
        if (motionMul > 0) {
          pos.x = (pos.x + m.vx * dt * motionMul + 1) % 1
          pos.y = (pos.y + m.vy * dt * motionMul + 1) % 1
        }
        const px = pos.x * width + smoothPx * m.z
        const py = pos.y * height + smoothPy * m.z
        const twinkle = 0.72 + 0.28 * Math.sin(simTime * 1.4 + i * 0.7)
        const a = m.alpha * twinkle * dimFactor
        context.fillStyle = m.tint === 'cyan'
          ? `rgba(103, 232, 249, ${a.toFixed(3)})`
          : m.tint === 'indigo'
            ? `rgba(165, 180, 252, ${a.toFixed(3)})`
            : `rgba(226, 232, 240, ${(a * 0.75).toFixed(3)})`
        context.beginPath()
        context.arc(px, py, m.radius, 0, Math.PI * 2)
        context.fill()
      }
      context.restore()

      // 4. Localized floor hover pools + Dynamic Holographic Neural Relays (desktop / immersive only)
      const showFieldNodes = md === 'immersive' || (typeof window === 'undefined' ? true : window.innerWidth > 960)
      if (md !== 'conversation' && showFieldNodes && relayNodes.length > 0) {
        context.save()
        for (let i = 0; i < relayNodes.length; i++) {
          const n = relayNodes[i]!
          const nx = (n.xPct / 100) * width
          const ny = (n.yPct / 100) * height
          const rgb = n.pendingGate ? [251, 191, 36] as [number, number, number] : hexToRgb(n.color)

          // Localized subtle hovering floor repulsor reflection under every robot
          const poolY = ny + (md === 'immersive' ? 76 : 58)
          const poolW = md === 'immersive' ? 68 : 52
          const poolH = md === 'immersive' ? 15 : 11
          const poolGrad = context.createRadialGradient(nx, poolY, 2, nx, poolY, poolW)
          const poolAlpha = n.isSelected ? 0.36 : n.isHovered ? 0.28 : n.isWorking ? 0.22 : 0.09
          poolGrad.addColorStop(0, `rgba(${rgb[0]}, ${rgb[1]}, ${rgb[2]}, ${poolAlpha})`)
          poolGrad.addColorStop(1, `rgba(${rgb[0]}, ${rgb[1]}, ${rgb[2]}, 0)`)
          context.fillStyle = poolGrad
          context.beginPath()
          context.ellipse(nx, poolY, poolW, poolH, 0, 0, Math.PI * 2)
          context.fill()

          // Dynamic holographic relay ONLY appears for verified active work, hover, or selected agent
          const showRelay = n.isSelected || n.isHovered || n.isWorking || pulseOn
          if (!showRelay) continue

          // Stop lines gracefully at Jarvis perimeter & robot perimeter instead of touching centers awkwardly
          const dx = coreX - nx
          const dy = coreY - ny
          const dist = Math.hypot(dx, dy) || 1
          const ux = dx / dist
          const uy = dy / dist
          const startPad = md === 'immersive' ? 64 : 50
          const endPad = md === 'immersive' ? 148 : 108
          if (dist <= startPad + endPad + 16) continue

          const sx = nx + ux * startPad
          const sy = ny + uy * startPad
          const ex = coreX - ux * endPad
          const ey = coreY - uy * endPad
          // Curved offset perpendicular toward mid chamber (no straight rigid lines!)
          const mx = (sx + ex) * 0.5 - uy * Math.min(48, dist * 0.09) * (nx < coreX ? 1 : -1)
          const my = (sy + ey) * 0.5 + ux * 18

          const relayAlpha = n.isSelected ? 0.72 : n.isHovered ? 0.58 : 0.34
          // Segmented faint holographic guide arc
          context.save()
          context.strokeStyle = `rgba(${rgb[0]}, ${rgb[1]}, ${rgb[2]}, ${relayAlpha * 0.55})`
          context.lineWidth = n.isSelected ? 1.5 : 1.15
          context.setLineDash([6, 8])
          context.beginPath()
          context.moveTo(sx, sy)
          context.quadraticCurveTo(mx, my, ex, ey)
          context.stroke()
          context.restore()

          // Mid-air holographic relay junction node
          const jx = 0.25 * sx + 0.5 * mx + 0.25 * ex
          const jy = 0.25 * sy + 0.5 * my + 0.25 * ey
          context.fillStyle = `rgba(${rgb[0]}, ${rgb[1]}, ${rgb[2]}, ${relayAlpha * 0.78})`
          context.beginPath()
          context.arc(jx, jy, 2.2, 0, Math.PI * 2)
          context.fill()

          // Directional luminous energy packet chevrons streaming along the Bezier conduit
          if (!reducedMotion && (n.isWorking || n.isSelected || n.isHovered || pulseOn)) {
            context.globalCompositeOperation = 'lighter'
            const packetCount = n.isSelected || n.isHovered ? 3 : 2
            for (let p = 0; p < packetCount; p++) {
              const t = ((simTime * (n.isSelected ? 0.62 : 0.44) + p / packetCount + i * 0.17) % 1)
              const omt = 1 - t
              const px = omt * omt * sx + 2 * omt * t * mx + t * t * ex
              const py = omt * omt * sy + 2 * omt * t * my + t * t * ey
              const tangX = 2 * omt * (mx - sx) + 2 * t * (ex - mx)
              const tangY = 2 * omt * (my - sy) + 2 * t * (ey - my)
              const ang = Math.atan2(tangY, tangX)
              const pFade = Math.sin(t * Math.PI)

              context.save()
              context.translate(px, py)
              context.rotate(ang)
              context.strokeStyle = `rgba(${rgb[0]}, ${rgb[1]}, ${rgb[2]}, ${(pFade * 0.92).toFixed(3)})`
              context.lineWidth = 1.6
              context.beginPath()
              context.moveTo(-5, -3.5)
              context.lineTo(1, 0)
              context.lineTo(-5, 3.5)
              context.stroke()

              context.fillStyle = `rgba(240, 253, 255, ${(pFade * 0.85).toFixed(3)})`
              context.beginPath()
              context.arc(2, 0, 2, 0, Math.PI * 2)
              context.fill()
              context.restore()
            }
            context.globalCompositeOperation = 'source-over'
          }
        }
        context.restore()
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
        redrawRef.current = () => drawFrame(0)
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
        redrawRef.current = () => drawFrame(0)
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
