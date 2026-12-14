import { useId } from 'react'

export type IntelligenceState = 'idle' | 'active' | 'warning' | 'stopped'

interface IntelligenceCoreProps {
  state: IntelligenceState
  activeAgents?: number
  size?: 'lg' | 'sm'
}

const PALETTES: Record<IntelligenceState, { primary: string; secondary: string; cyan: string; coreDark: string }> = {
  idle: {
    primary: '#a78bfa',
    secondary: '#7c3aed',
    cyan: '#38bdf8',
    coreDark: '#120b28',
  },
  active: {
    primary: '#c4b5fd',
    secondary: '#8b5cf6',
    cyan: '#34d399',
    coreDark: '#140c30',
  },
  warning: {
    primary: '#fcd34d',
    secondary: '#d97706',
    cyan: '#fbbf24',
    coreDark: '#231607',
  },
  stopped: {
    primary: '#fda4af',
    secondary: '#e11d48',
    cyan: '#fb7185',
    coreDark: '#260812',
  },
}

const SATELLITE_POSITIONS = [
  { orbit: 1, cx: 148, cy: 100, r: 2.8, fill: '#c4b5fd' },
  { orbit: 2, cx: 64, cy: 132, r: 2.5, fill: '#38bdf8' },
  { orbit: 3, cx: 100, cy: 52, r: 2.3, fill: '#e9d5ff' },
  { orbit: 1, cx: 52, cy: 100, r: 2.1, fill: '#67e8f9' },
  { orbit: 2, cx: 136, cy: 68, r: 2.4, fill: '#a78bfa' },
]

export function IntelligenceCore({ state, activeAgents = 0, size = 'lg' }: IntelligenceCoreProps) {
  const uid = useId().replace(/[^a-zA-Z0-9_-]/g, '')
  const palette = PALETTES[state]
  const px = size === 'lg' ? 162 : 88
  const visibleSatellites = Math.max(2, Math.min(5, activeAgents || 3))

  return (
    <div
      className={`intelligence-core intelligence-core--${size}`}
      data-state={state}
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
            <stop offset="0%" stopColor={palette.primary} stopOpacity="0.45" />
            <stop offset="45%" stopColor={palette.secondary} stopOpacity="0.18" />
            <stop offset="100%" stopColor={palette.secondary} stopOpacity="0" />
          </radialGradient>

          <radialGradient id={`${uid}-sphere`} cx="38%" cy="32%" r="65%">
            <stop offset="0%" stopColor="#f5f3ff" stopOpacity="0.92" />
            <stop offset="28%" stopColor={palette.primary} stopOpacity="0.82" />
            <stop offset="68%" stopColor={palette.secondary} stopOpacity="0.58" />
            <stop offset="100%" stopColor={palette.coreDark} stopOpacity="0.96" />
          </radialGradient>

          <linearGradient id={`${uid}-ring-violet`} x1="0%" y1="0%" x2="100%" y2="100%">
            <stop offset="0%" stopColor="#f5f3ff" stopOpacity="0.9" />
            <stop offset="50%" stopColor={palette.primary} stopOpacity="0.72" />
            <stop offset="100%" stopColor={palette.cyan} stopOpacity="0.28" />
          </linearGradient>

          <linearGradient id={`${uid}-ring-cyan`} x1="100%" y1="0%" x2="0%" y2="100%">
            <stop offset="0%" stopColor={palette.cyan} stopOpacity="0.85" />
            <stop offset="55%" stopColor={palette.primary} stopOpacity="0.45" />
            <stop offset="100%" stopColor={palette.secondary} stopOpacity="0.15" />
          </linearGradient>
        </defs>

        {/* Volumetric backdrop */}
        <circle cx="100" cy="100" r="88" fill={`url(#${uid}-halo)`} />

        {/* Subtle equatorial dashed telemetry ring */}
        <circle
          cx="100"
          cy="100"
          r="76"
          fill="none"
          stroke={palette.primary}
          strokeOpacity="0.14"
          strokeWidth="1"
          strokeDasharray="3 8"
          className="core-orbit-ring core-orbit-telemetry"
        />

        {/* Inclined orbital ellipse 1 */}
        <g transform="rotate(-24 100 100)">
          <g className="core-orbit-ring core-orbit-1">
            <ellipse
              cx="100"
              cy="100"
              rx="74"
              ry="28"
              fill="none"
              stroke={`url(#${uid}-ring-violet)`}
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
              rx="69"
              ry="26"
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
              rx="58"
              ry="22"
              fill="none"
              stroke={palette.primary}
              strokeOpacity="0.52"
              strokeWidth="1.25"
            />
            {SATELLITE_POSITIONS.slice(0, visibleSatellites)
              .filter(sat => sat.orbit === 3)
              .map((sat, idx) => (
                <circle key={idx} cx={sat.cx} cy={sat.cy} r={sat.r} fill={sat.fill} />
              ))}
          </g>
        </g>

        {/* Crystalline holographic sphere */}
        <circle
          cx="100"
          cy="100"
          r="34"
          fill={`url(#${uid}-sphere)`}
          stroke="#e9d5ff"
          strokeOpacity="0.58"
          strokeWidth="1.35"
          className="core-sphere-body"
        />

        {/* Geodesic inner lattice filaments */}
        <g stroke="#f5f3ff" strokeOpacity="0.46" strokeWidth="1" fill="none" className="core-lattice">
          <polygon points="100,71 125,87 116,119 84,119 75,87" />
          <polygon points="100,79 117,106 83,106" stroke={palette.cyan} strokeOpacity="0.62" />
          <line x1="100" y1="71" x2="100" y2="129" strokeOpacity="0.3" />
          <line x1="75" y1="87" x2="125" y2="87" strokeOpacity="0.3" />
        </g>

        {/* Central luminous singularity point */}
        <circle cx="100" cy="100" r="7" fill="#ffffff" fillOpacity="0.94" className="core-singularity" />
        <circle cx="90" cy="88" r="5.5" fill="#ffffff" fillOpacity="0.28" />
      </svg>
    </div>
  )
}

export function HomeHorizonBackdrop() {
  const uid = useId().replace(/[^a-zA-Z0-9_-]/g, '')
  return (
    <svg
      className="home-horizon-backdrop"
      viewBox="0 0 1200 220"
      preserveAspectRatio="none"
      aria-hidden="true"
    >
      <defs>
        <linearGradient id={`${uid}-horizon-arc`} x1="0%" y1="0%" x2="100%" y2="0%">
          <stop offset="0%" stopColor="#6366f1" stopOpacity="0" />
          <stop offset="28%" stopColor="#8b5cf6" stopOpacity="0.48" />
          <stop offset="50%" stopColor="#38bdf8" stopOpacity="0.72" />
          <stop offset="72%" stopColor="#a78bfa" stopOpacity="0.48" />
          <stop offset="100%" stopColor="#6366f1" stopOpacity="0" />
        </linearGradient>
        <radialGradient id={`${uid}-horizon-glow`} cx="50%" cy="68%" r="50%">
          <stop offset="0%" stopColor="#8b5cf6" stopOpacity="0.22" />
          <stop offset="52%" stopColor="#6366f1" stopOpacity="0.07" />
          <stop offset="100%" stopColor="#090910" stopOpacity="0" />
        </radialGradient>
      </defs>
      <ellipse cx="600" cy="146" rx="520" ry="96" fill={`url(#${uid}-horizon-glow)`} />
      <path
        d="M 40 165 Q 600 68 1160 165"
        fill="none"
        stroke={`url(#${uid}-horizon-arc)`}
        strokeWidth="2"
      />
      <path
        d="M 140 170 Q 600 84 1060 170"
        fill="none"
        stroke={`url(#${uid}-horizon-arc)`}
        strokeOpacity="0.35"
        strokeWidth="1"
      />
    </svg>
  )
}
