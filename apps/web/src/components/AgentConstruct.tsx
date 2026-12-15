import type { CSSProperties } from 'react'

export type AgentSpriteKind = 'atlas' | 'forge' | 'scout' | 'venture' | 'pulse' | 'sentinel'

export interface AgentConstructProps {
  agentId: string
  name: string
  roleTag: string
  color: string
  status?: string
  active?: boolean
  selected?: boolean
  size?: 'sm' | 'md' | 'lg'
  depthScale?: number
}

const KNOWN_SPRITES: ReadonlySet<AgentSpriteKind> = new Set([
  'atlas',
  'forge',
  'scout',
  'venture',
  'pulse',
  'sentinel',
])

export function resolveAgentSpriteKind(agentId: string): AgentSpriteKind {
  const key = agentId.trim().toLowerCase()
  if (KNOWN_SPRITES.has(key as AgentSpriteKind)) return key as AgentSpriteKind
  if (key.includes('forge') || key.includes('eng') || key.includes('nova')) return 'forge'
  if (key.includes('scout') || key.includes('research') || key.includes('archive')) return 'scout'
  if (key.includes('venture') || key.includes('biz') || key.includes('ledger')) return 'venture'
  if (key.includes('pulse') || key.includes('ops') || key.includes('sys')) return 'pulse'
  if (key.includes('sentinel') || key.includes('guard') || key.includes('sec')) return 'sentinel'
  return 'atlas'
}

export function AgentConstruct({
  agentId,
  name,
  roleTag,
  color,
  status = 'idle',
  active = false,
  selected = false,
  size = 'md',
  depthScale = 1,
}: AgentConstructProps) {
  const kind = resolveAgentSpriteKind(agentId)
  const isStopped = status === 'stopped' || status === 'offline' || status === 'error'
  const isWaiting = status === 'waiting_for_approval' || status === 'blocked'
  const ledColor = isStopped ? '#fb7185' : isWaiting ? '#fbbf24' : active ? '#34d399' : color

  const style: CSSProperties = {
    ['--construct-color' as string]: color,
    ['--construct-led' as string]: ledColor,
    ['--construct-depth' as string]: String(depthScale),
  }

  return (
    <span
      className={`agent-sprite-rig kind-${kind} size-${size}${active ? ' is-active' : ''}${selected ? ' is-selected' : ''}${isStopped ? ' is-offline' : ''}`}
      data-agent-kind={kind}
      data-agent-id={agentId}
      data-role-tag={roleTag}
      style={style}
    >
      {/* Volumetric under-chassis hover repulsor flare */}
      <span className="sprite-repulsor" aria-hidden="true" />

      {/* Subtle role-specific holographic FX layer behind sprite */}
      <span className="sprite-fx-back" aria-hidden="true">
        {kind === 'atlas' && <span className="fx-atlas-calipers" />}
        {kind === 'venture' && <span className="fx-venture-lattice" />}
        {kind === 'pulse' && <span className="fx-pulse-wave" />}
        {kind === 'sentinel' && <span className="fx-sentinel-aegis" />}
      </span>

      {/* Bespoke 512px transparent 3D robotic entity */}
      <img
        className="agent-sprite-img"
        src={`/sprites/agents/${kind}.webp`}
        alt={`${name} autonomous robotic entity`}
        width={132}
        height={132}
        loading="eager"
        decoding="async"
        draggable={false}
      />

      {/* Role-specific directional holographic FX layer in front */}
      <span className="sprite-fx-front" aria-hidden="true">
        {kind === 'scout' && <span className="fx-scout-scan" />}
        {kind === 'forge' && <span className="fx-forge-spark" />}
        {kind === 'pulse' && <span className="fx-pulse-ping" />}
      </span>
    </span>
  )
}
