import { useEffect, useRef } from 'react'

interface ProjectsAtmosphereCanvasProps {
  accentHex: string
  activeCount: number
  blockedCount: number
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
  tint: 'accent' | 'violet' | 'cyan'
}

function hash01(seed: number): number {
  return ((seed * 2654435761) >>> 0) / 4294967295
}

function hexToRgb(hex: string): [number, number, number] {
  const clean = hex.replace('#', '')
  if (clean.length === 6) {
    const num = parseInt(clean, 16)
    return [(num >> 16) & 255, (num >> 8) & 255, num & 255]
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
    const s1 = hash01(i + 17)
    const s2 = hash01(i * 11 + 43)
    const s3 = hash01(i * 23 + 89)
    const z = i % 2 === 0 ? 0.45 : 0.85
    out.push({
      x: s1,
      y: s2,
      z,
      vx: (s3 - 0.5) * 0.006 * z,
      vy: (-0.0028 - s1 * 0.0035) * z,
      phase: s3 * Math.PI * 2,
      radius: (0.65 + s2 * 0.95) * z,
      alpha: (0.06 + s1 * 0.14) * z,
      tint: i % 4 === 0 ? 'accent' : i % 3 === 0 ? 'cyan' : 'violet',
    })
  }
  return out
}

const PARTICLES = createParticles(44)

function safeGetContext2d(canvas: HTMLCanvasElement): CanvasRenderingContext2D | null {
  try {
    return canvas.getContext('2d')
  } catch {
    return null
  }
}

export function ProjectsAtmosphereCanvas({
  accentHex,
  activeCount,
  blockedCount,
}: ProjectsAtmosphereCanvasProps) {
  const wrapRef = useRef<HTMLDivElement | null>(null)
  const canvasRef = useRef<HTMLCanvasElement | null>(null)
  const propsRef = useRef({ accentHex, activeCount, blockedCount })
  const redrawRef = useRef<(() => void) | null>(null)

  useEffect(() => {
    propsRef.current = { accentHex, activeCount, blockedCount }
    redrawRef.current?.()
  }, [accentHex, activeCount, blockedCount])

  useEffect(() => {
    const wrap = wrapRef.current
    const canvas = canvasRef.current
    if (!wrap || !canvas) return
    const context = safeGetContext2d(canvas)
    if (!context) return

    let width = 1200
    let height = 800
    let dpr = 1
    let rafId = 0
    let lastTs = 0
    let simTime = 0
    let isVisible = true
    let isDocHidden = typeof document !== 'undefined' ? document.hidden : false
    let reducedMotion = typeof window !== 'undefined' && typeof window.matchMedia === 'function'
      ? window.matchMedia('(prefers-reduced-motion: reduce)').matches
      : false

    let curRgb = hexToRgb(propsRef.current.accentHex)
    const posList = PARTICLES.map(p => ({ x: p.x, y: p.y }))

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
      const { accentHex: hex, activeCount: active, blockedCount: blocked } = propsRef.current
      const motionMul = reducedMotion ? 0 : 1
      simTime += dt * motionMul
      curRgb = lerpRgb(curRgb, hexToRgb(hex), Math.min(1, dt * 4.5 + 0.14))

      context.setTransform(dpr, 0, 0, dpr, 0, 0)
      context.clearRect(0, 0, width, height)

      // 1. Deep Obsidian base with subtle responsive project illumination
      const base = context.createLinearGradient(0, 0, 0, height)
      base.addColorStop(0, '#04050a')
      base.addColorStop(0.55, '#05060d')
      base.addColorStop(1, '#030408')
      context.fillStyle = base
      context.fillRect(0, 0, width, height)

      const r = Math.round(curRgb[0])
      const g = Math.round(curRgb[1])
      const b = Math.round(curRgb[2])

      const topAura = context.createRadialGradient(width * 0.48, height * 0.14, 16, width * 0.48, height * 0.14, width * 0.56)
      topAura.addColorStop(0, `rgba(${r}, ${g}, ${b}, 0.11)`)
      topAura.addColorStop(0.45, 'rgba(124, 58, 237, 0.055)')
      topAura.addColorStop(1, 'rgba(4, 5, 10, 0)')
      context.fillStyle = topAura
      context.fillRect(0, 0, width, height)

      const panelAura = context.createRadialGradient(width * 0.34, height * 0.6, 20, width * 0.34, height * 0.6, width * 0.46)
      panelAura.addColorStop(0, `rgba(${r}, ${g}, ${b}, 0.045)`)
      panelAura.addColorStop(0.55, 'rgba(56, 189, 248, 0.025)')
      panelAura.addColorStop(1, 'rgba(4, 5, 10, 0)')
      context.fillStyle = panelAura
      context.fillRect(0, 0, width, height)

      // 2. Very faint technical coordinate grid with micro-drift
      context.save()
      const gridStep = 64
      const shiftX = reducedMotion ? 0 : (simTime * 2.2) % gridStep
      const shiftY = reducedMotion ? 0 : (simTime * 1.1) % gridStep
      context.strokeStyle = 'rgba(148, 163, 184, 0.026)'
      context.lineWidth = 1
      context.beginPath()
      for (let gx = shiftX; gx < width; gx += gridStep) {
        context.moveTo(gx, 0)
        context.lineTo(gx, height)
      }
      for (let gy = shiftY; gy < height; gy += gridStep) {
        context.moveTo(0, gy)
        context.lineTo(width, gy)
      }
      context.stroke()

      // Subtle horizon arc line
      context.strokeStyle = `rgba(${r}, ${g}, ${b}, 0.08)`
      context.beginPath()
      context.moveTo(0, height * 0.24)
      context.quadraticCurveTo(width * 0.5, height * 0.14, width, height * 0.24)
      context.stroke()

      // Honest active execution pulse along horizon ONLY when verified active tasks exist
      if (active > 0 && !reducedMotion) {
        const t = (simTime * 0.22) % 1
        const omt = 1 - t
        const hx = omt * omt * 0 + 2 * omt * t * (width * 0.5) + t * t * width
        const hy = omt * omt * (height * 0.24) + 2 * omt * t * (height * 0.14) + t * t * (height * 0.24)
        const pulseAlpha = Math.sin(t * Math.PI) * 0.42
        context.fillStyle = `rgba(${r}, ${g}, ${b}, ${pulseAlpha.toFixed(3)})`
        context.beginPath()
        context.arc(hx, hy, 2.2, 0, Math.PI * 2)
        context.fill()
      }

      if (blocked > 0) {
        const warnGlow = context.createRadialGradient(width * 0.82, height * 0.72, 10, width * 0.82, height * 0.72, width * 0.24)
        warnGlow.addColorStop(0, 'rgba(251, 113, 133, 0.04)')
        warnGlow.addColorStop(1, 'rgba(251, 113, 133, 0)')
        context.fillStyle = warnGlow
        context.fillRect(0, 0, width, height)
      }

      // 3. Slow background particle drift
      for (let i = 0; i < PARTICLES.length; i++) {
        const p = PARTICLES[i]!
        const pos = posList[i]!
        if (motionMul > 0) {
          pos.x = (pos.x + p.vx * dt + 1) % 1
          pos.y = (pos.y + p.vy * dt + 1) % 1
        }
        const twinkle = 0.7 + 0.3 * Math.sin(simTime * 0.9 + p.phase)
        const alpha = p.alpha * twinkle
        context.fillStyle = p.tint === 'accent'
          ? `rgba(${r}, ${g}, ${b}, ${alpha.toFixed(3)})`
          : p.tint === 'cyan'
            ? `rgba(56, 189, 248, ${alpha.toFixed(3)})`
            : `rgba(167, 139, 250, ${alpha.toFixed(3)})`
        context.beginPath()
        context.arc(pos.x * width, pos.y * height, p.radius, 0, Math.PI * 2)
        context.fill()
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
    <div ref={wrapRef} className="projects-atmosphere-wrap" aria-hidden="true">
      <canvas ref={canvasRef} className="projects-atmosphere-canvas" />
    </div>
  )
}
