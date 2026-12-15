import { useRef, useState } from 'react'
import { RotateCcw } from 'lucide-react'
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
  interactive?: boolean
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
  interactive = false,
}: IntelligenceCoreProps) {
  const canonical: CanonicalCoreState = state === 'active' ? 'working' : state
  const hostRef = useRef<HTMLDivElement | null>(null)
  const [isManipulated, setIsManipulated] = useState(false)
  const [resetSeq, setResetSeq] = useState(0)

  return (
    <div
      ref={hostRef}
      className={`intelligence-core intelligence-core--${size} is-${canonical}${interactive ? ' is-interactive' : ''}`}
      data-state={canonical}
      data-size={size}
      data-motion={motionLevel}
      data-engine="canvas-3d"
      data-interactive={interactive ? 'true' : 'false'}
      role={interactive ? undefined : 'img'}
      aria-label={interactive ? undefined : `Jarvis holographic core, ${STATE_LABELS[canonical]}`}
    >
      <JarvisCoreCanvas
        state={canonical}
        activeAgents={activeAgents}
        size={size}
        motionLevel={motionLevel}
        interactive={interactive}
        hostRef={hostRef}
        resetSeq={resetSeq}
        onManipulatedChange={setIsManipulated}
      />
      {interactive && isManipulated && (
        <button
          type="button"
          className="jarvis-core-reset-btn"
          aria-label="Reset Jarvis core orientation and zoom"
          onClick={() => setResetSeq(seq => seq + 1)}
        >
          <RotateCcw size={11} aria-hidden="true" />
          <span>Reset view</span>
        </button>
      )}
    </div>
  )
}

export function HomeHorizonBackdrop() {
  return <div className="home-horizon-backdrop" aria-hidden="true" />
}
