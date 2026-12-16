import { Activity, Compass, FolderKanban, Hexagon, TrendingUp, Zap, type LucideIcon } from 'lucide-react'

export interface ProjectVisual {
  color: string
  glow: string
  softBg: string
  icon: LucideIcon
}

export const KNOWN_PROJECT_VISUALS: Record<string, ProjectVisual> = {
  'jarvis-platform': {
    color: '#a78bfa',
    glow: 'rgba(139, 92, 246, 0.48)',
    softBg: 'rgba(139, 92, 246, 0.16)',
    icon: Hexagon,
  },
  'fitcore-app': {
    color: '#34d399',
    glow: 'rgba(16, 185, 129, 0.44)',
    softBg: 'rgba(16, 185, 129, 0.15)',
    icon: Activity,
  },
  'business-lab': {
    color: '#fbbf24',
    glow: 'rgba(245, 158, 11, 0.45)',
    softBg: 'rgba(245, 158, 11, 0.16)',
    icon: TrendingUp,
  },
  'electrical-ops': {
    color: '#22d3ee',
    glow: 'rgba(6, 182, 212, 0.44)',
    softBg: 'rgba(6, 182, 212, 0.15)',
    icon: Zap,
  },
  research: {
    color: '#38bdf8',
    glow: 'rgba(56, 189, 248, 0.44)',
    softBg: 'rgba(56, 189, 248, 0.15)',
    icon: Compass,
  },
}

const FALLBACK_PROJECT_VISUALS = Object.values(KNOWN_PROJECT_VISUALS)

const KNOWN_PROJECT_TITLES: Record<string, string> = {
  'jarvis-platform': 'Jarvis Platform',
  'fitcore-app': 'FitCore App',
  'business-lab': 'Business Lab',
  'electrical-ops': 'Electrical Ops',
  research: 'Research',
}

export function projectTitle(key: string): string {
  const norm = key.trim().toLowerCase()
  if (KNOWN_PROJECT_TITLES[norm]) return KNOWN_PROJECT_TITLES[norm]
  return key
    .trim()
    .replace(/[-_]+/g, ' ')
    .replace(/\b\w/g, c => c.toUpperCase())
}

export function projectVisual(key: string): ProjectVisual {
  const norm = key.trim().toLowerCase()
  if (norm && KNOWN_PROJECT_VISUALS[norm]) return KNOWN_PROJECT_VISUALS[norm]
  let hash = 0
  for (let i = 0; i < norm.length; i += 1) hash = (hash * 31 + norm.charCodeAt(i)) >>> 0
  const base = FALLBACK_PROJECT_VISUALS[hash % FALLBACK_PROJECT_VISUALS.length]!
  return { ...base, icon: FolderKanban }
}
