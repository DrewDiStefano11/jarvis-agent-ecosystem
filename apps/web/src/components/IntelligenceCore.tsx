import type { HomeMotionLevel } from '../state/homePreferences'
import { JarvisCoreCanvas, type CanonicalCoreState } from './JarvisCoreCanvas'

export type IntelligenceState =
  | 'idle'
  | 'listening'
  | 'thinking'
  | 'responding'
  | 'working'
  | 'alerting'
  | 'success'
  | 'warning'
  | 'blocked'
  | 'stopped'
  | 'offline'
  | 'active'

interface IntelligenceCoreProps {
  state: IntelligenceState
  activeAgents?: number
  size?: 'xs' | 'sm' | 'lg' | 'xl'
  motionLevel?: HomeMotionLevel
}

const STATE_LABELS: Record<CanonicalCoreState, string> = {
  idle: 'standby',
  listening: 'listening',
  thinking: 'reasoning',
  responding: 'responding',
  working: 'executing',
  alerting: 'attention needed',
  success: 'completed',
  warning: 'warning state',
  blocked: 'blocked gate',
  stopped: 'emergency stop active',
  offline: 'offline or unavailable',
}

export function IntelligenceCore({
  state,
  activeAgents = 0,
  size = 'lg',
  motionLevel = 'high',
}: IntelligenceCoreProps) {
  const canonical: CanonicalCoreState = state === 'active' ? 'working' : state

  return (
    <div
      className={`intelligence-core intelligence-core--${size} is-${canonical}`}
      data-state={canonical}
      data-size={size}
      data-motion={motionLevel}
      data-engine="canvas-3d"
      role="img"
      aria-label={`Jarvis holographic core, ${STATE_LABELS[canonical]}`}
    >
      <JarvisCoreCanvas
        state={canonical}
        activeAgents={activeAgents}
        size={size}
        motionLevel={motionLevel}
      />
    </div>
  )
}

export function HomeHorizonBackdrop() {
  return <div className="home-horizon-backdrop" aria-hidden="true" />
}
