import type { CSSProperties } from 'react'
import {
  Activity,
  BookMarked,
  Bot,
  Compass,
  Hammer,
  Palette,
  Radar,
  Scale,
  ShieldCheck,
  Sparkles,
  TrendingUp,
  type LucideIcon,
} from 'lucide-react'

export interface AgentVisualProfile {
  color: string
  softBg: string
  border: string
  gradient: string
  glow: string
  icon: LucideIcon
  roleTag: string
}

const KNOWN_VISUALS: Record<string, AgentVisualProfile> = {
  jarvis: {
    color: '#c4b5fd',
    softBg: 'rgba(139, 92, 246, 0.18)',
    border: 'rgba(167, 139, 250, 0.48)',
    gradient: 'linear-gradient(135deg, #8b5cf6, #5b21b6)',
    glow: 'rgba(139, 92, 246, 0.45)',
    icon: Sparkles,
    roleTag: 'EXEC',
  },
  atlas: {
    color: '#93c5fd',
    softBg: 'rgba(99, 102, 241, 0.18)',
    border: 'rgba(129, 140, 248, 0.45)',
    gradient: 'linear-gradient(135deg, #6366f1, #3730a3)',
    glow: 'rgba(99, 102, 241, 0.42)',
    icon: Compass,
    roleTag: 'ARCH',
  },
  forge: {
    color: '#fcd34d',
    softBg: 'rgba(245, 158, 11, 0.16)',
    border: 'rgba(251, 191, 36, 0.45)',
    gradient: 'linear-gradient(135deg, #f59e0b, #b45309)',
    glow: 'rgba(245, 158, 11, 0.4)',
    icon: Hammer,
    roleTag: 'ENG',
  },
  scout: {
    color: '#67e8f9',
    softBg: 'rgba(6, 182, 212, 0.16)',
    border: 'rgba(34, 211, 238, 0.44)',
    gradient: 'linear-gradient(135deg, #06b6d4, #0e7490)',
    glow: 'rgba(6, 182, 212, 0.42)',
    icon: Radar,
    roleTag: 'RES',
  },
  venture: {
    color: '#6ee7b7',
    softBg: 'rgba(16, 185, 129, 0.16)',
    border: 'rgba(52, 211, 153, 0.44)',
    gradient: 'linear-gradient(135deg, #10b981, #047857)',
    glow: 'rgba(16, 185, 129, 0.4)',
    icon: TrendingUp,
    roleTag: 'BIZ',
  },
  sentinel: {
    color: '#fda4af',
    softBg: 'rgba(244, 63, 94, 0.16)',
    border: 'rgba(251, 113, 133, 0.44)',
    gradient: 'linear-gradient(135deg, #f43f5e, #be123c)',
    glow: 'rgba(244, 63, 94, 0.4)',
    icon: ShieldCheck,
    roleTag: 'QA',
  },
  pulse: {
    color: '#5eead4',
    softBg: 'rgba(20, 184, 166, 0.16)',
    border: 'rgba(45, 212, 191, 0.44)',
    gradient: 'linear-gradient(135deg, #14b8a6, #0f766e)',
    glow: 'rgba(20, 184, 166, 0.4)',
    icon: Activity,
    roleTag: 'OPS',
  },
  nova: {
    color: '#f0abfc',
    softBg: 'rgba(217, 70, 239, 0.16)',
    border: 'rgba(232, 121, 249, 0.44)',
    gradient: 'linear-gradient(135deg, #d946ef, #86198f)',
    glow: 'rgba(217, 70, 239, 0.4)',
    icon: Palette,
    roleTag: 'UX',
  },
  archive: {
    color: '#7dd3fc',
    softBg: 'rgba(14, 165, 233, 0.16)',
    border: 'rgba(56, 189, 248, 0.44)',
    gradient: 'linear-gradient(135deg, #0ea5e9, #0369a1)',
    glow: 'rgba(14, 165, 233, 0.4)',
    icon: BookMarked,
    roleTag: 'MEM',
  },
  ledger: {
    color: '#fde047',
    softBg: 'rgba(234, 179, 8, 0.15)',
    border: 'rgba(250, 204, 21, 0.42)',
    gradient: 'linear-gradient(135deg, #eab308, #a16207)',
    glow: 'rgba(234, 179, 8, 0.36)',
    icon: Scale,
    roleTag: 'FIN',
  },
}

const FALLBACK_POOL = Object.values(KNOWN_VISUALS)

export function agentVisual(idOrName: string): AgentVisualProfile {
  const key = idOrName.trim().toLowerCase()
  if (key && KNOWN_VISUALS[key]) return KNOWN_VISUALS[key]
  let hash = 0
  for (let i = 0; i < key.length; i += 1) hash = (hash * 31 + key.charCodeAt(i)) >>> 0
  const base = FALLBACK_POOL[hash % FALLBACK_POOL.length]!
  return { ...base, icon: Bot, roleTag: 'OPS' }
}

interface AgentAvatarProps {
  id: string
  name?: string
  size?: 'xs' | 'sm' | 'md' | 'lg'
  active?: boolean
}

export function AgentAvatar({ id, name, size = 'md', active = false }: AgentAvatarProps) {
  const visual = agentVisual(id || name || 'agent')
  const Icon = visual.icon
  const style = {
    '--agent-grad': visual.gradient,
    '--agent-glow': visual.glow,
    '--agent-border': visual.border,
  } as CSSProperties

  return (
    <span
      className={`agent-emblem agent-emblem--${size}${active ? ' is-active' : ''}`}
      style={style}
      aria-hidden="true"
    >
      <Icon strokeWidth={2} />
    </span>
  )
}
