import { useEffect, useRef } from 'react'
import '../styles/workspace-atmosphere.css'

export type AtmosphereVariant = 'orbital' | 'lattice' | 'telemetry' | 'flow' | 'aura'

interface WorkspaceAtmosphereCanvasProps {
  variant?: AtmosphereVariant
  accentHex?: string
  secondaryHex?: string
  /** Real operational activity intensity in [0, 1]; never fabricates metrics when omitted. */
  intensity?: number
  className?: string
}

interface DriftParticle {
  x: number
  y: number
  z: number
  vx: number
  vy: number
  phase: number
  radius: number
  alpha: number
  tint: 'accent' | 'secondary' | 'violet'
}

function hash01(seed: number): number {
  return ((seed * 2654435761) >>> 0) / 4294967295
}

function hexToRgb(hex: string): [number, number, number] {
  const clean = hex.replace('#', '')
  if (clean.length === 6) {
    const num = parseInt(clean, 16)
    if (Number.isFinite(num)) {
      return [(num >> 16) & 255, (num >> 8) & 255, num & 255]
    }
  }
  return [167, 139, 250]
}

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

function createParticles(count: number): DriftParticle[] {
  const out: DriftParticle[] = []
  for (let i = 0; i < count; i++) {
    const s1 = hash01(i + 31)
    const s2 = hash01(i * 13 + 47)
    const s3 = hash01(i * 29 + 97)
    const z = i % 2 === 0 ? 0.5 : 0.9
    out.push({
      x: s1,
      y: s2,
      z,
      vx: (s3 - 0.5) * 0.0052 * z,
      vy: (-0.0024 - s1 * 0.0032) * z,
      phase: s3 * Math.PI * 2,
      radius: (0.65 + s2 * 0.95) * z,
      alpha: (0.055 + s1 * 0.13) * z,
      tint: i % 4 === 0 ? 'accent' : i % 3 === 0 ? 'secondary' : 'violet',
    })
  }
  return out
}

const PARTICLES = createParticles(42)

function safeGetContext2d(canvas: HTMLCanvasElement): CanvasRenderingContext2D | null {
  try {
    return canvas.getContext('2d')
  } catch {
    return null
  }
}

export function WorkspaceAtmosphereCanvas({
  variant = 'aura',
  accentHex = '#a78bfa',
  secondaryHex = '#38bdf8',
  intensity = 0,
  className = '',
}: WorkspaceAtmosphereCanvasProps) {
  const wrapRef = useRef<HTMLDivElement | null>(null)
  const canvasRef = useRef<HTMLCanvasElement | null>(null)
  const propsRef = useRef({ variant, accentHex, secondaryHex, intensity })
  const redrawRef = useRef<(() => void) | null>(null)

  useEffect(() => {
    propsRef.current = { variant, accentHex, secondaryHex, intensity }
    redrawRef.current?.()
  }, [variant, accentHex, secondaryHex, intensity])

  useEffect(() => {
    const wrap = wrapRef.current
    const canvas = canvasRef.current
    if (!wrap || !canvas) return
    const ctx = safeGetContext2d(canvas)
    if (!ctx) return

    let width = 1280
    let height = 800
    let dpr = 1
    let rafId = 0
    let lastTs = 0
    let simTime = 0
    let isVisible = true
    let isDocHidden = typeof document !== 'undefined' ? document.hidden : false
    let reducedMotion =
      typeof window !== 'undefined' && typeof window.matchMedia === 'function'
        ? window.matchMedia('(prefers-reduced-motion: reduce)').matches
        : false

    let curPrimary = hexToRgb(propsRef.current.accentHex)
    let curSecondary = hexToRgb(propsRef.current.secondaryHex)
    const posList = PARTICLES.map(p => ({ x: p.x, y: p.y }))

    const syncSize = () => {
      const rect = wrap.getBoundingClientRect()
      width = Math.max(240, Math.round(rect.width))
      height = Math.max(180, Math.round(rect.height))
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
        variant: activeVariant,
        accentHex: pHex,
        secondaryHex: sHex,
        intensity: rawIntensity,
      } = propsRef.current
      const clampedIntensity = Math.max(0, Math.min(1, Number.isFinite(rawIntensity) ? rawIntensity : 0))
      const motionMul = reducedMotion ? 0 : 1
      simTime += dt * motionMul

      const lerpAmt = Math.min(1, dt * 4.5 + 0.16)
      curPrimary = lerpRgb(curPrimary, hexToRgb(pHex), lerpAmt)
      curSecondary = lerpRgb(curSecondary, hexToRgb(sHex), lerpAmt)

      const pr = Math.round(curPrimary[0])
      const pg = Math.round(curPrimary[1])
      const pb = Math.round(curPrimary[2])
      const sr = Math.round(curSecondary[0])
      const sg = Math.round(curSecondary[1])
      const sb = Math.round(curSecondary[2])

      ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
      ctx.clearRect(0, 0, width, height)

      // 1. Deep Obsidian base gradient
      const base = ctx.createLinearGradient(0, 0, 0, height)
      base.addColorStop(0, '#04050a')
      base.addColorStop(0.55, '#05060d')
      base.addColorStop(1, '#030408')
      ctx.fillStyle = base
      ctx.fillRect(0, 0, width, height)

      // 2. Restrained top & secondary ambient glow
      const topAura = ctx.createRadialGradient(
        width * 0.5,
        height * 0.12,
        12,
        width * 0.5,
        height * 0.12,
        width * 0.58,
      )
      topAura.addColorStop(0, `rgba(${pr}, ${pg}, ${pb}, ${(0.095 + clampedIntensity * 0.04).toFixed(3)})`)
      topAura.addColorStop(0.5, `rgba(${sr}, ${sg}, ${sb}, 0.035)`)
      topAura.addColorStop(1, 'rgba(4, 5, 10, 0)')
      ctx.fillStyle = topAura
      ctx.fillRect(0, 0, width, height)

      const lowAura = ctx.createRadialGradient(
        width * 0.25,
        height * 0.78,
        16,
        width * 0.25,
        height * 0.78,
        width * 0.45,
      )
      lowAura.addColorStop(0, `rgba(${sr}, ${sg}, ${sb}, 0.036)`)
      lowAura.addColorStop(1, 'rgba(4, 5, 10, 0)')
      ctx.fillStyle = lowAura
      ctx.fillRect(0, 0, width, height)

      ctx.save()

      // 3. Variant-specific architectural depth layer
      if (activeVariant === 'telemetry' || activeVariant === 'flow') {
        const step = 64
        const sx = reducedMotion ? 0 : (simTime * 1.8) % step
        const sy = reducedMotion ? 0 : (simTime * 0.9) % step
        ctx.strokeStyle = 'rgba(148, 163, 184, 0.024)'
        ctx.lineWidth = 1
        ctx.beginPath()
        for (let gx = sx; gx < width; gx += step) {
          ctx.moveTo(gx, 0)
          ctx.lineTo(gx, height)
        }
        for (let gy = sy; gy < height; gy += step) {
          ctx.moveTo(0, gy)
          ctx.lineTo(width, gy)
        }
        ctx.stroke()
      }

      if (activeVariant === 'orbital') {
        const cx = width * 0.52
        const cy = height * 0.44
        const rBase = Math.min(width, height) * 0.34
        for (let ring = 0; ring < 3; ring++) {
          const rad = rBase * (0.72 + ring * 0.34)
          const startAngle = simTime * (0.045 - ring * 0.015) + ring * 1.1
          ctx.strokeStyle =
            ring % 2 === 0
              ? `rgba(${pr}, ${pg}, ${pb}, ${(0.07 - ring * 0.015).toFixed(3)})`
              : `rgba(${sr}, ${sg}, ${sb}, 0.05)`
          ctx.lineWidth = 1
          ctx.beginPath()
          ctx.arc(cx, cy, rad, startAngle, startAngle + Math.PI * 0.85)
          ctx.stroke()
          ctx.beginPath()
          ctx.arc(cx, cy, rad, startAngle + Math.PI * 1.15, startAngle + Math.PI * 1.75)
          ctx.stroke()
        }
      } else if (activeVariant === 'flow') {
        for (let lane = 0; lane < 3; lane++) {
          const y0 = height * (0.24 + lane * 0.24)
          const cy = height * (0.14 + lane * 0.26)
          ctx.strokeStyle =
            lane === 1
              ? `rgba(${sr}, ${sg}, ${sb}, 0.065)`
              : `rgba(${pr}, ${pg}, ${pb}, 0.065)`
          ctx.lineWidth = 1
          ctx.beginPath()
          ctx.moveTo(0, y0)
          ctx.quadraticCurveTo(width * 0.5, cy, width, y0)
          ctx.stroke()

          if (clampedIntensity > 0 && !reducedMotion) {
            const t = (simTime * (0.14 + lane * 0.03) + lane * 0.33) % 1
            const omt = 1 - t
            const px = omt * omt * 0 + 2 * omt * t * (width * 0.5) + t * t * width
            const py = omt * omt * y0 + 2 * omt * t * cy + t * t * y0
            const alpha = Math.sin(t * Math.PI) * (0.18 + clampedIntensity * 0.24)
            ctx.fillStyle = `rgba(${pr}, ${pg}, ${pb}, ${alpha.toFixed(3)})`
            ctx.beginPath()
            ctx.arc(px, py, 2.1, 0, Math.PI * 2)
            ctx.fill()
          }
        }
      } else if (activeVariant === 'telemetry') {
        const scanY = reducedMotion ? height * 0.28 : ((simTime * 18) % (height + 120)) - 60
        const scanGrad = ctx.createLinearGradient(0, scanY - 36, 0, scanY + 36)
        scanGrad.addColorStop(0, 'rgba(56, 189, 248, 0)')
        scanGrad.addColorStop(0.5, `rgba(${sr}, ${sg}, ${sb}, 0.032)`)
        scanGrad.addColorStop(1, 'rgba(56, 189, 248, 0)')
        ctx.fillStyle = scanGrad
        ctx.fillRect(0, scanY - 36, width, 72)
      } else if (activeVariant === 'aura') {
        ctx.strokeStyle = `rgba(${pr}, ${pg}, ${pb}, 0.06)`
        ctx.lineWidth = 1
        ctx.beginPath()
        ctx.moveTo(0, height * 0.19)
        ctx.quadraticCurveTo(width * 0.48, height * 0.09, width, height * 0.21)
        ctx.stroke()
      }

      // 4. Organic drifting particles (and sparse lattice links)
      const count = activeVariant === 'aura' ? 28 : PARTICLES.length
      for (let i = 0; i < count; i++) {
        const p = PARTICLES[i]!
        const pos = posList[i]!
        if (motionMul > 0) {
          pos.x = (pos.x + p.vx * dt + 1) % 1
          pos.y = (pos.y + p.vy * dt + 1) % 1
        }
        const px = pos.x * width
        const py = pos.y * height
        const twinkle = 0.72 + 0.28 * Math.sin(simTime * 0.85 + p.phase)
        const alpha = p.alpha * twinkle
        ctx.fillStyle =
          p.tint === 'accent'
            ? `rgba(${pr}, ${pg}, ${pb}, ${alpha.toFixed(3)})`
            : p.tint === 'secondary'
              ? `rgba(${sr}, ${sg}, ${sb}, ${alpha.toFixed(3)})`
              : `rgba(167, 139, 250, ${alpha.toFixed(3)})`
        ctx.beginPath()
        ctx.arc(px, py, p.radius, 0, Math.PI * 2)
        ctx.fill()

        if (activeVariant === 'lattice' && i < 18) {
          const next = posList[(i + 5) % count]!
          const nx = next.x * width
          const ny = next.y * height
          const dist = Math.hypot(nx - px, ny - py)
          if (dist < 170) {
            const linkAlpha = (1 - dist / 170) * 0.065
            ctx.strokeStyle = `rgba(${pr}, ${pg}, ${pb}, ${linkAlpha.toFixed(3)})`
            ctx.lineWidth = 0.8
            ctx.beginPath()
            ctx.moveTo(px, py)
            ctx.lineTo(nx, ny)
            ctx.stroke()
          }
        }
      }

      ctx.restore()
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

    const handleVisibility = () => {
      isDocHidden = document.hidden
      if (isDocHidden) stopLoop()
      else startLoop()
    }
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
      document.removeEventListener('visibilitychange', handleVisibility)
      resizeObs?.disconnect()
      interObs?.disconnect()
      mq?.removeEventListener?.('change', handleMotionChange)
    }
  }, [])

  return (
    <div ref={wrapRef} className={`ws-atmosphere-wrap ${className}`.trim()} aria-hidden="true">
      <canvas ref={canvasRef} className="ws-atmosphere-canvas" />
    </div>
  )
}
