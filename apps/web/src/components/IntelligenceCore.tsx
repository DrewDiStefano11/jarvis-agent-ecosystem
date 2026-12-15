import { useId } from 'react'
import type { HomeMotionLevel } from '../state/homePreferences'

export type IntelligenceState =
  | 'idle'
  | 'listening'
  | 'thinking'
  | 'responding'
  | 'working'
  | 'alerting'
  | 'success'
  | 'warning'
  | 'stopped'
  | 'active'

interface IntelligenceCoreProps {
  state: IntelligenceState
  activeAgents?: number
  size?: 'xs' | 'sm' | 'lg' | 'xl'
  motionLevel?: HomeMotionLevel
}

type CanonicalState = Exclude<IntelligenceState, 'active'>

const PALETTES: Record<CanonicalState, { primary: string; bright: string; secondary: string; cyan: string; coreDark: string }> = {
  idle: {
    primary: '#38bdf8',
    bright: '#e0f7ff',
    secondary: '#0284c7',
    cyan: '#22d3ee',
    coreDark: '#041428',
  },
  listening: {
    primary: '#67e8f9',
    bright: '#f0fdff',
    secondary: '#06b6d4',
    cyan: '#38bdf8',
    coreDark: '#041c30',
  },
  thinking: {
    primary: '#7dd3fc',
    bright: '#ffffff',
    secondary: '#2563eb',
    cyan: '#22d3ee',
    coreDark: '#061938',
  },
  responding: {
    primary: '#22d3ee',
    bright: '#ecfeff',
    secondary: '#0ea5e9',
    cyan: '#5eead4',
    coreDark: '#041b2c',
  },
  working: {
    primary: '#38bdf8',
    bright: '#e0f2fe',
    secondary: '#0ea5e9',
    cyan: '#34d399',
    coreDark: '#051a2e',
  },
  alerting: {
    primary: '#38bdf8',
    bright: '#fef3c7',
    secondary: '#0284c7',
    cyan: '#fbbf24',
    coreDark: '#101829',
  },
  success: {
    primary: '#34d399',
    bright: '#ecfdf5',
    secondary: '#059669',
    cyan: '#22d3ee',
    coreDark: '#041f1c',
  },
  warning: {
    primary: '#fbbf24',
    bright: '#fef3c7',
    secondary: '#d97706',
    cyan: '#38bdf8',
    coreDark: '#231607',
  },
  stopped: {
    primary: '#fb7185',
    bright: '#ffe4e6',
    secondary: '#e11d48',
    cyan: '#fda4af',
    coreDark: '#260812',
  },
}

const SIZE_PX: Record<NonNullable<IntelligenceCoreProps['size']>, number> = {
  xs: 42,
  sm: 84,
  lg: 198,
  xl: 256,
}

const SATELLITE_POSITIONS = [
  { orbit: 1, cx: 149, cy: 100, r: 2.8, fill: '#bae6fd' },
  { orbit: 2, cx: 63, cy: 132, r: 2.5, fill: '#22d3ee' },
  { orbit: 3, cx: 100, cy: 52, r: 2.4, fill: '#e0f7ff' },
  { orbit: 1, cx: 51, cy: 100, r: 2.2, fill: '#67e8f9' },
  { orbit: 2, cx: 137, cy: 68, r: 2.4, fill: '#38bdf8' },
]

const TICKS = Array.from({ length: 36 }, (_, idx) => {
  const angle = (idx * 10 * Math.PI) / 180
  const major = idx % 3 === 0
  const r1 = major ? 85 : 88
  const r2 = 93
  return {
    key: idx,
    major,
    x1: Number((100 + Math.cos(angle) * r1).toFixed(2)),
    y1: Number((100 + Math.sin(angle) * r1).toFixed(2)),
    x2: Number((100 + Math.cos(angle) * r2).toFixed(2)),
    y2: Number((100 + Math.sin(angle) * r2).toFixed(2)),
  }
})

export function IntelligenceCore({
  state,
  activeAgents = 0,
  size = 'lg',
  motionLevel = 'high',
}: IntelligenceCoreProps) {
  const uid = useId().replace(/[^a-zA-Z0-9_-]/g, '')
  const canonical: CanonicalState = state === 'active' ? 'working' : state
  const palette = PALETTES[canonical]
  const px = SIZE_PX[size]
  const visibleSatellites = Math.max(2, Math.min(5, activeAgents || 3))
  const showRipple = canonical === 'listening' || canonical === 'thinking' || canonical === 'responding'

  return (
    <div
      className={`intelligence-core intelligence-core--${size}`}
      data-state={canonical}
      data-motion={motionLevel}
      aria-hidden="true"
    >
      <span className="intelligence-core-nebula" />
      <svg
        viewBox="0 0 200 200"
        width={px}
        height={px}
        className="intelligence-core-svg"
      >
        <defs>
          <radialGradient id={`${uid}-halo`} cx="50%" cy="50%" r="50%">
            <stop offset="0%" stopColor={palette.primary} stopOpacity="0.46" />
            <stop offset="46%" stopColor={palette.secondary} stopOpacity="0.18" />
            <stop offset="100%" stopColor={palette.secondary} stopOpacity="0" />
          </radialGradient>

          <radialGradient id={`${uid}-sphere`} cx="38%" cy="32%" r="66%">
            <stop offset="0%" stopColor={palette.bright} stopOpacity="0.94" />
            <stop offset="30%" stopColor={palette.primary} stopOpacity="0.82" />
            <stop offset="68%" stopColor={palette.secondary} stopOpacity="0.56" />
            <stop offset="100%" stopColor={palette.coreDark} stopOpacity="0.97" />
          </radialGradient>

          <linearGradient id={`${uid}-ring-primary`} x1="0%" y1="0%" x2="100%" y2="100%">
            <stop offset="0%" stopColor={palette.bright} stopOpacity="0.92" />
            <stop offset="50%" stopColor={palette.primary} stopOpacity="0.72" />
            <stop offset="100%" stopColor={palette.cyan} stopOpacity="0.28" />
          </linearGradient>

          <linearGradient id={`${uid}-ring-cyan`} x1="100%" y1="0%" x2="0%" y2="100%">
            <stop offset="0%" stopColor={palette.cyan} stopOpacity="0.88" />
            <stop offset="55%" stopColor={palette.primary} stopOpacity="0.48" />
            <stop offset="100%" stopColor={palette.secondary} stopOpacity="0.15" />
          </linearGradient>
        </defs>

        {/* Volumetric backdrop */}
        <circle cx="100" cy="100" r="95" fill={`url(#${uid}-halo)`} />

        {/* Listening / thinking / responding reactive pulse rings */}
        {showRipple && (
          <g className="core-ripple-group">
            <circle cx="100" cy="100" r="56" fill="none" stroke={palette.bright} strokeWidth="1.2" className="core-ripple-ring" />
            <circle cx="100" cy="100" r="68" fill="none" stroke={palette.cyan} strokeWidth="0.9" className="core-ripple-ring is-delayed" />
          </g>
        )}

        {/* Outer calibrated HUD degree tick ring (for lg / xl / sm) */}
        {size !== 'xs' && (
          <g className="core-orbit-ring core-hud-outer">
            <circle
              cx="100"
              cy="100"
              r="93"
              fill="none"
              stroke={palette.primary}
              strokeOpacity="0.18"
              strokeWidth="0.9"
            />
            {TICKS.map(tick => (
              <line
                key={tick.key}
                x1={tick.x1}
                y1={tick.y1}
                x2={tick.x2}
                y2={tick.y2}
                stroke={tick.major ? palette.bright : palette.primary}
                strokeOpacity={tick.major ? '0.45' : '0.2'}
                strokeWidth={tick.major ? '1.3' : '0.8'}
              />
            ))}
          </g>
        )}

        {/* Counter-rotating segmented telemetry HUD arcs */}
        <circle
          cx="100"
          cy="100"
          r="80"
          fill="none"
          stroke={palette.cyan}
          strokeOpacity="0.34"
          strokeWidth="2.1"
          strokeDasharray="44 16 14 20 56 18"
          strokeLinecap="round"
          className="core-orbit-ring core-orbit-telemetry"
        />

        <circle
          cx="100"
          cy="100"
          r="72"
          fill="none"
          stroke={palette.bright}
          strokeOpacity="0.24"
          strokeWidth="1.1"
          strokeDasharray="18 10 4 10"
          className="core-orbit-ring core-hud-inner"
        />

        {/* Inclined orbital ellipse 1 */}
        <g transform="rotate(-24 100 100)">
          <g className="core-orbit-ring core-orbit-1">
            <ellipse
              cx="100"
              cy="100"
              rx="71"
              ry="26"
              fill="none"
              stroke={`url(#${uid}-ring-primary)`}
              strokeWidth="1.8"
            />
            {SATELLITE_POSITIONS.slice(0, visibleSatellites)
              .filter(sat => sat.orbit === 1)
              .map((sat, idx) => (
                <circle key={idx} cx={sat.cx} cy={sat.cy} r={sat.r} fill={sat.fill} />
              ))}
          </g>
        </g>

        {/* Inclined orbital ellipse 2 */}
        <g transform="rotate(32 100 100)">
          <g className="core-orbit-ring core-orbit-2">
            <ellipse
              cx="100"
              cy="100"
              rx="66"
              ry="24"
              fill="none"
              stroke={`url(#${uid}-ring-cyan)`}
              strokeWidth="1.55"
            />
            {SATELLITE_POSITIONS.slice(0, visibleSatellites)
              .filter(sat => sat.orbit === 2)
              .map((sat, idx) => (
                <circle key={idx} cx={sat.cx} cy={sat.cy} r={sat.r} fill={sat.fill} />
              ))}
          </g>
        </g>

        {/* Near-vertical gyroscope ring 3 */}
        <g transform="rotate(86 100 100)">
          <g className="core-orbit-ring core-orbit-3">
            <ellipse
              cx="100"
              cy="100"
              rx="56"
              ry="21"
              fill="none"
              stroke={palette.primary}
              strokeOpacity="0.54"
              strokeWidth="1.25"
            />
            {SATELLITE_POSITIONS.slice(0, visibleSatellites)
              .filter(sat => sat.orbit === 3)
              .map((sat, idx) => (
                <circle key={idx} cx={sat.cx} cy={sat.cy} r={sat.r} fill={sat.fill} />
              ))}
          </g>
        </g>

        {/* Crystalline holographic energy sphere */}
        <circle
          cx="100"
          cy="100"
          r="33"
          fill={`url(#${uid}-sphere)`}
          stroke={palette.bright}
          strokeOpacity="0.65"
          strokeWidth="1.35"
          className="core-sphere-body"
        />

        {/* Geodesic inner lattice filaments */}
        <g stroke={palette.bright} strokeOpacity="0.54" strokeWidth="1.05" fill="none" className="core-lattice">
          <polygon points="100,71 125,87 116,118 84,118 75,87" />
          <polygon points="100,77 118,108 82,108" stroke={palette.cyan} strokeOpacity="0.72" />
          <polygon points="100,123 118,92 82,92" stroke={palette.bright} strokeOpacity="0.34" />
          <line x1="100" y1="71" x2="100" y2="129" strokeOpacity="0.35" />
          <line x1="75" y1="87" x2="125" y2="87" strokeOpacity="0.35" />
        </g>

        {/* Central luminous singularity point */}
        <circle cx="100" cy="100" r="6.8" fill="#ffffff" fillOpacity="0.96" className="core-singularity" />
        <circle cx="89" cy="88" r="5" fill="#ffffff" fillOpacity="0.3" />
      </svg>
    </div>
  )
}

export function HomeHorizonBackdrop() {
  const uid = useId().replace(/[^a-zA-Z0-9_-]/g, '')
  return (
    <svg
      className="home-horizon-backdrop"
      viewBox="0 0 1200 240"
      preserveAspectRatio="none"
      aria-hidden="true"
    >
      <defs>
        <linearGradient id={`${uid}-horizon-arc`} x1="0%" y1="0%" x2="100%" y2="0%">
          <stop offset="0%" stopColor="#0284c7" stopOpacity="0" />
          <stop offset="28%" stopColor="#38bdf8" stopOpacity="0.52" />
          <stop offset="50%" stopColor="#e0f7ff" stopOpacity="0.82" />
          <stop offset="72%" stopColor="#22d3ee" stopOpacity="0.52" />
          <stop offset="100%" stopColor="#0284c7" stopOpacity="0" />
        </linearGradient>
        <radialGradient id={`${uid}-horizon-glow`} cx="50%" cy="62%" r="50%">
          <stop offset="0%" stopColor="#38bdf8" stopOpacity="0.24" />
          <stop offset="52%" stopColor="#0284c7" stopOpacity="0.08" />
          <stop offset="100%" stopColor="#040710" stopOpacity="0" />
        </radialGradient>
      </defs>
      <ellipse cx="600" cy="142" rx="540" ry="102" fill={`url(#${uid}-horizon-glow)`} />
      <path
        d="M 40 172 Q 600 66 1160 172"
        fill="none"
        stroke={`url(#${uid}-horizon-arc)`}
        strokeWidth="2"
      />
      <path
        d="M 140 178 Q 600 84 1060 178"
        fill="none"
        stroke={`url(#${uid}-horizon-arc)`}
        strokeOpacity="0.35"
        strokeWidth="1"
      />
    </svg>
  )
}
