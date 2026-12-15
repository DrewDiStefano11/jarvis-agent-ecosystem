import { useId, type CSSProperties } from 'react'

interface AgentConstructProps {
  agentId: string
  name: string
  roleTag: string
  color: string
  status: string
  active: boolean
  selected?: boolean
  compact?: boolean
}

function renderSilhouette(key: string, color: string, uid: string) {
  const norm = key.trim().toLowerCase()

  // Architect (Atlas): Multi-layered holographic icosahedron & inner octahedron core
  if (norm.includes('atlas') || norm.includes('arch')) {
    return (
      <g>
        <polygon
          points="40,12 64,26 64,54 40,68 16,54 16,26"
          fill={`url(#${uid}-fill)`}
          stroke={color}
          strokeWidth="1.6"
        />
        <polygon
          points="40,18 57,30 51,54 29,54 23,30"
          fill="none"
          stroke="#e0e7ff"
          strokeOpacity="0.6"
          strokeWidth="1.1"
        />
        <polygon
          points="40,24 52,40 40,56 28,40"
          fill={color}
          fillOpacity="0.22"
          stroke={color}
          strokeWidth="1.2"
        />
        <line x1="40" y1="12" x2="40" y2="68" stroke={color} strokeOpacity="0.35" strokeWidth="0.9" />
        <line x1="16" y1="26" x2="64" y2="54" stroke={color} strokeOpacity="0.28" strokeWidth="0.9" />
        <line x1="64" y1="26" x2="16" y2="54" stroke={color} strokeOpacity="0.28" strokeWidth="0.9" />
        <circle cx="40" cy="40" r="4.5" fill="#ffffff" />
      </g>
    )
  }

  // Forge (Engineering): Articulated armored robotic fabricator torso & servo arms
  if (norm.includes('forge') || norm.includes('eng')) {
    return (
      <g>
        {/* Head visor */}
        <polygon points="31,14 49,14 52,25 28,25" fill={`url(#${uid}-fill)`} stroke={color} strokeWidth="1.5" />
        <line x1="33" y1="20" x2="47" y2="20" stroke="#fef3c7" strokeWidth="2.2" strokeLinecap="round" />
        {/* Armored chest chassis */}
        <polygon points="24,28 56,28 52,50 28,50" fill={`url(#${uid}-fill)`} stroke={color} strokeWidth="1.6" />
        <circle cx="40" cy="39" r="5.5" fill="#fef3c7" fillOpacity="0.28" stroke={color} strokeWidth="1.3" />
        <circle cx="40" cy="39" r="2.4" fill="#ffffff" />
        {/* Articulated servo manipulator arms */}
        <path d="M 24 31 L 14 38 L 16 53 L 22 57" fill="none" stroke={color} strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" />
        <path d="M 56 31 L 66 38 L 64 53 L 58 57" fill="none" stroke={color} strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" />
        <circle cx="14" cy="38" r="2.3" fill="#fef3c7" />
        <circle cx="66" cy="38" r="2.3" fill="#fef3c7" />
        {/* Stabilizer base */}
        <path d="M 32 50 L 30 63 M 48 50 L 50 63 M 26 63 L 54 63" fill="none" stroke={color} strokeOpacity="0.7" strokeWidth="1.5" strokeLinecap="round" />
      </g>
    )
  }

  // Scout (Research): Sleek swept-wing stealth reconnaissance drone construct
  if (norm.includes('scout') || norm.includes('res')) {
    return (
      <g>
        {/* Swept aero wings */}
        <polygon
          points="40,18 69,48 52,44 40,56 28,44 11,48"
          fill={`url(#${uid}-fill)`}
          stroke={color}
          strokeWidth="1.5"
          strokeLinejoin="round"
        />
        {/* Tail stabilizer & central fuselage */}
        <polygon points="40,13 46,35 40,62 34,35" fill={color} fillOpacity="0.24" stroke="#cffafe" strokeWidth="1.2" />
        <line x1="20" y1="45" x2="60" y2="45" stroke={color} strokeOpacity="0.45" strokeWidth="1" strokeDasharray="2 3" />
        {/* Sensor canopy */}
        <ellipse cx="40" cy="33" rx="4.2" ry="6.5" fill="#ecfeff" fillOpacity="0.88" />
        <circle cx="40" cy="32" r="2.2" fill="#0891b2" />
      </g>
    )
  }

  // Venture (Strategy / Business Lab): Ascending faceted quantum prism construct
  if (norm.includes('venture') || norm.includes('biz')) {
    return (
      <g>
        <polygon points="40,11 63,36 40,67 17,36" fill={`url(#${uid}-fill)`} stroke={color} strokeWidth="1.6" strokeLinejoin="round" />
        <polygon points="40,19 54,36 40,58 26,36" fill="none" stroke="#d1fae5" strokeOpacity="0.7" strokeWidth="1.1" />
        <line x1="17" y1="36" x2="63" y2="36" stroke={color} strokeOpacity="0.55" strokeWidth="1.1" />
        <line x1="40" y1="11" x2="40" y2="67" stroke={color} strokeOpacity="0.45" strokeWidth="1" />
        <polygon points="40,28 47,36 40,47 33,36" fill="#ecfdf5" fillOpacity="0.88" />
      </g>
    )
  }

  // Sentinel (Security / QA): Hexagonal holographic shield-aegis chassis
  if (norm.includes('sentinel') || norm.includes('qa')) {
    return (
      <g>
        <path
          d="M 40 12 L 62 21 L 59 46 C 57 57 48 64 40 68 C 32 64 23 57 21 46 L 18 21 Z"
          fill={`url(#${uid}-fill)`}
          stroke={color}
          strokeWidth="1.6"
          strokeLinejoin="round"
        />
        <path
          d="M 40 19 L 55 26 L 53 44 C 51 52 45 57 40 60 C 35 57 29 52 27 44 L 25 26 Z"
          fill="none"
          stroke="#ffe4e6"
          strokeOpacity="0.65"
          strokeWidth="1.1"
        />
        <polygon points="40,28 49,39 40,50 31,39" fill={color} fillOpacity="0.32" stroke="#ffffff" strokeWidth="1.2" />
        <circle cx="40" cy="39" r="3" fill="#ffffff" />
      </g>
    )
  }

  // Fallback / additional specialists (Pulse, Nova, Archive, Ledger): Geometric core drone
  return (
    <g>
      <circle cx="40" cy="40" r="22" fill={`url(#${uid}-fill)`} stroke={color} strokeWidth="1.5" strokeDasharray="10 4" />
      <polygon points="40,21 56,40 40,59 24,40" fill="none" stroke="#f8fafc" strokeOpacity="0.72" strokeWidth="1.3" />
      <circle cx="40" cy="40" r="6" fill={color} fillOpacity="0.45" stroke="#ffffff" strokeWidth="1.3" />
      <circle cx="40" cy="40" r="2.6" fill="#ffffff" />
    </g>
  )
}

export function AgentConstruct({
  agentId,
  name,
  roleTag,
  color,
  status,
  active,
  selected = false,
  compact = false,
}: AgentConstructProps) {
  const uid = useId().replace(/[^a-zA-Z0-9_-]/g, '')
  const size = compact ? 54 : 68
  const isError = status === 'failed'
  const isWaiting = status === 'waiting_for_approval' || status === 'paused' || status === 'under_review'
  const ledColor = isError ? '#fb7185' : isWaiting ? '#fbbf24' : active ? '#34d399' : color

  const style = {
    '--construct-color': color,
    '--construct-led': ledColor,
  } as CSSProperties

  return (
    <span
      className={`agent-construct${active ? ' is-active' : ''}${selected ? ' is-selected' : ''}${isWaiting ? ' is-waiting' : ''}${isError ? ' is-error' : ''}`}
      style={style}
      aria-label={`${name} (${roleTag})`}
    >
      <svg
        width={size}
        height={size}
        viewBox="0 0 80 80"
        className="agent-construct-svg"
        aria-hidden="true"
      >
        <defs>
          <radialGradient id={`${uid}-glow`} cx="50%" cy="50%" r="50%">
            <stop offset="0%" stopColor={color} stopOpacity={active || selected ? '0.38' : '0.2'} />
            <stop offset="68%" stopColor={color} stopOpacity="0.06" />
            <stop offset="100%" stopColor={color} stopOpacity="0" />
          </radialGradient>
          <linearGradient id={`${uid}-fill`} x1="0%" y1="0%" x2="100%" y2="100%">
            <stop offset="0%" stopColor={color} stopOpacity="0.34" />
            <stop offset="100%" stopColor="#07101f" stopOpacity="0.88" />
          </linearGradient>
        </defs>

        <circle cx="40" cy="40" r="38" fill={`url(#${uid}-glow)`} />
        <circle
          cx="40"
          cy="40"
          r="33"
          fill="none"
          stroke={color}
          strokeOpacity={selected ? '0.78' : active ? '0.45' : '0.24'}
          strokeWidth={selected ? '1.5' : '1'}
          strokeDasharray="6 4 2 4"
          className="agent-construct-ring"
        />
        {renderSilhouette(agentId || name, color, uid)}
      </svg>
      <span className="agent-construct-led" aria-hidden="true" />
    </span>
  )
}
