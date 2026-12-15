import type { CSSProperties } from 'react'
import { BEHAVIOR_ROW, SPRITE_COLS, type PixelAgentBehavior } from '../state/workforceSimulation'

export type PixelCrewId =
  | 'jarvis'
  | 'atlas'
  | 'forge'
  | 'scout'
  | 'venture'
  | 'sentinel'
  | 'pulse'
  | 'nova'
  | 'archive'
  | 'ledger'

export interface AgentConstructProps {
  agentId: string
  name: string
  roleTag: string
  color: string
  status?: string
  behavior?: PixelAgentBehavior
  frameCol?: number
  facing?: 1 | -1
  active?: boolean
  selected?: boolean
  size?: 'sm' | 'md' | 'lg'
  depthScale?: number
}

const KNOWN_CREW: ReadonlySet<PixelCrewId> = new Set([
  'jarvis',
  'atlas',
  'forge',
  'scout',
  'venture',
  'sentinel',
  'pulse',
  'nova',
  'archive',
  'ledger',
])

export function resolvePixelCrewId(agentId: string): PixelCrewId {
  const key = agentId.trim().toLowerCase()
  if (KNOWN_CREW.has(key as PixelCrewId)) return key as PixelCrewId
  if (key.includes('jarvis') || key.includes('exec')) return 'jarvis'
  if (key.includes('forge') || key.includes('eng') || key.includes('build')) return 'forge'
  if (key.includes('scout') || key.includes('research')) return 'scout'
  if (key.includes('venture') || key.includes('biz') || key.includes('market')) return 'venture'
  if (key.includes('pulse') || key.includes('ops') || key.includes('obs')) return 'pulse'
  if (key.includes('sentinel') || key.includes('guard') || key.includes('sec')) return 'sentinel'
  if (key.includes('nova') || key.includes('ux') || key.includes('ui')) return 'nova'
  if (key.includes('archive') || key.includes('mem') || key.includes('doc')) return 'archive'
  if (key.includes('ledger') || key.includes('fin') || key.includes('cost')) return 'ledger'
  return 'atlas'
}

export function AgentConstruct({
  agentId,
  name,
  roleTag,
  color,
  status = 'idle',
  behavior = 'idle',
  frameCol = 0,
  facing = 1,
  active = false,
  selected = false,
  size = 'md',
  depthScale = 1,
}: AgentConstructProps) {
  const kind = resolvePixelCrewId(agentId)
  const isStopped = status === 'stopped' || status === 'offline' || status === 'error'
  const isWaiting = status === 'waiting_for_approval' || status === 'blocked'
  const ledColor = isStopped ? '#fb7185' : isWaiting ? '#fbbf24' : active ? '#34d399' : color
  const rowIdx = BEHAVIOR_ROW[behavior] ?? 0
  const colIdx = ((frameCol % SPRITE_COLS) + SPRITE_COLS) % SPRITE_COLS

  const style: CSSProperties = {
    ['--construct-color' as string]: color,
    ['--construct-led' as string]: ledColor,
    ['--construct-depth' as string]: String(depthScale),
    ['--sprite-col' as string]: String(colIdx),
    ['--sprite-row' as string]: String(rowIdx),
    ['--sprite-flip' as string]: String(facing),
  }

  return (
    <span
      className={`agent-sprite-rig kind-${kind} size-${size}${active ? ' is-active' : ''}${selected ? ' is-selected' : ''}${isStopped ? ' is-offline' : ''}`}
      data-agent-kind={kind}
      data-agent-id={agentId}
      data-role-tag={roleTag}
      data-behavior={behavior}
      data-facing={facing}
      style={style}
    >
      <span className="sprite-floor-shadow" aria-hidden="true" />
      <span className="agent-sprite-viewport">
        <img
          className="agent-pixel-sheet"
          src={`/sprites/crew/${kind}.webp`}
          alt={`${name} pixel specialist`}
          width={384}
          height={384}
          loading="eager"
          decoding="async"
          draggable={false}
        />
      </span>
    </span>
  )
}
