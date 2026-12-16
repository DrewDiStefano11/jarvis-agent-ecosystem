import { useCallback, useEffect, useState } from 'react'

export const HOME_PREFS_KEY = 'jarvis.home.layout.v1'

export type HomeDensity = 'spacious' | 'balanced' | 'compact'
export type HomeMotionLevel = 'high' | 'subtle' | 'minimal'
export type HomeLayoutPreset = 'chamber' | 'focus' | 'companion'

export interface HomeCustomization {
  preset: HomeLayoutPreset
  density: HomeDensity
  motionLevel: HomeMotionLevel
  showEcosystemField: boolean
  showProactiveSignal: boolean
  showPulseStrip: boolean
  showStarters: boolean
  defaultRailCollapsed: boolean
}

export const DEFAULT_HOME_PREFS: HomeCustomization = {
  preset: 'chamber',
  density: 'balanced',
  motionLevel: 'high',
  showEcosystemField: true,
  showProactiveSignal: true,
  showPulseStrip: true,
  showStarters: true,
  defaultRailCollapsed: false,
}

const VALID_PRESETS = new Set<HomeLayoutPreset>(['chamber', 'focus', 'companion'])
const VALID_DENSITIES = new Set<HomeDensity>(['spacious', 'balanced', 'compact'])
const VALID_MOTIONS = new Set<HomeMotionLevel>(['high', 'subtle', 'minimal'])

export function readHomePrefs(): HomeCustomization {
  try {
    const raw = JSON.parse(localStorage.getItem(HOME_PREFS_KEY) ?? '{}') as Partial<HomeCustomization>
    if (!raw || typeof raw !== 'object') return DEFAULT_HOME_PREFS
    return {
      preset: VALID_PRESETS.has(raw.preset as HomeLayoutPreset) ? (raw.preset as HomeLayoutPreset) : DEFAULT_HOME_PREFS.preset,
      density: VALID_DENSITIES.has(raw.density as HomeDensity) ? (raw.density as HomeDensity) : DEFAULT_HOME_PREFS.density,
      motionLevel: VALID_MOTIONS.has(raw.motionLevel as HomeMotionLevel)
        ? (raw.motionLevel as HomeMotionLevel)
        : DEFAULT_HOME_PREFS.motionLevel,
      showEcosystemField:
        typeof raw.showEcosystemField === 'boolean' ? raw.showEcosystemField : DEFAULT_HOME_PREFS.showEcosystemField,
      showProactiveSignal:
        typeof raw.showProactiveSignal === 'boolean' ? raw.showProactiveSignal : DEFAULT_HOME_PREFS.showProactiveSignal,
      showPulseStrip:
        typeof raw.showPulseStrip === 'boolean' ? raw.showPulseStrip : DEFAULT_HOME_PREFS.showPulseStrip,
      showStarters:
        typeof raw.showStarters === 'boolean' ? raw.showStarters : DEFAULT_HOME_PREFS.showStarters,
      defaultRailCollapsed:
        typeof raw.defaultRailCollapsed === 'boolean'
          ? raw.defaultRailCollapsed
          : DEFAULT_HOME_PREFS.defaultRailCollapsed,
    }
  } catch {
    return DEFAULT_HOME_PREFS
  }
}

export function writeHomePrefs(prefs: HomeCustomization) {
  try {
    localStorage.setItem(HOME_PREFS_KEY, JSON.stringify(prefs))
  } catch {
    /* Optional browser preference storage. */
  }
  if (typeof window !== 'undefined') {
    window.dispatchEvent(new Event('jarvis:home-prefs'))
  }
}

export function resetHomePrefs(): HomeCustomization {
  writeHomePrefs(DEFAULT_HOME_PREFS)
  return DEFAULT_HOME_PREFS
}

export function presetPatch(preset: HomeLayoutPreset): Partial<HomeCustomization> {
  if (preset === 'focus') {
    return {
      preset,
      density: 'compact',
      showEcosystemField: false,
      showProactiveSignal: true,
      showPulseStrip: false,
      showStarters: false,
    }
  }
  if (preset === 'companion') {
    return {
      preset,
      density: 'spacious',
      motionLevel: 'high',
      showEcosystemField: true,
      showProactiveSignal: true,
      showPulseStrip: true,
      showStarters: true,
      defaultRailCollapsed: true,
    }
  }
  return {
    preset: 'chamber',
    density: 'balanced',
    showEcosystemField: true,
    showProactiveSignal: true,
    showPulseStrip: true,
    showStarters: true,
    defaultRailCollapsed: false,
  }
}

export function useHomePrefs() {
  const [homePrefs, setHomePrefsState] = useState<HomeCustomization>(readHomePrefs)

  useEffect(() => {
    const sync = () => setHomePrefsState(readHomePrefs())
    window.addEventListener('jarvis:home-prefs', sync)
    window.addEventListener('storage', sync)
    return () => {
      window.removeEventListener('jarvis:home-prefs', sync)
      window.removeEventListener('storage', sync)
    }
  }, [])

  const updateHomePrefs = useCallback((patch: Partial<HomeCustomization>) => {
    setHomePrefsState(prev => {
      const next = { ...prev, ...patch }
      writeHomePrefs(next)
      return next
    })
  }, [])

  const applyPreset = useCallback((preset: HomeLayoutPreset) => {
    setHomePrefsState(prev => {
      const next = { ...prev, ...presetPatch(preset) }
      writeHomePrefs(next)
      return next
    })
  }, [])

  const resetDefaults = useCallback(() => {
    const next = resetHomePrefs()
    setHomePrefsState(next)
  }, [])

  return { homePrefs, updateHomePrefs, applyPreset, resetDefaults }
}
