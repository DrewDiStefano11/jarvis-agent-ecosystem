import { useCallback, useEffect, useState } from 'react'

export const PREFS_KEY = 'jarvis.preferences.v1'
const PREFS_EVENT = 'jarvis:prefs'

export interface LocalPrefs {
  density: 'comfortable' | 'compact'
  defaultMode: 'auto' | 'goal' | 'draft'
  briefingCompact: boolean
  inboxGroupActivity: boolean
  inboxShowInformational: boolean
}

export const defaultPrefs: LocalPrefs = {
  density: 'comfortable',
  defaultMode: 'auto',
  briefingCompact: true,
  inboxGroupActivity: true,
  inboxShowInformational: true,
}

export function readPrefs(): LocalPrefs {
  try {
    const raw = JSON.parse(localStorage.getItem(PREFS_KEY) ?? '{}') as Partial<LocalPrefs>
    return {
      density: raw.density === 'compact' ? 'compact' : 'comfortable',
      defaultMode: raw.defaultMode === 'goal' || raw.defaultMode === 'draft' ? raw.defaultMode : 'auto',
      briefingCompact: raw.briefingCompact !== false,
      inboxGroupActivity: raw.inboxGroupActivity !== false,
      inboxShowInformational: raw.inboxShowInformational !== false,
    }
  } catch {
    return defaultPrefs
  }
}

export function applyDensity(density: LocalPrefs['density']) {
  if (typeof document !== 'undefined') {
    document.documentElement.dataset.density = density
  }
}

export function writePrefs(next: LocalPrefs): boolean {
  applyDensity(next.density)
  try {
    localStorage.setItem(PREFS_KEY, JSON.stringify(next))
    window.dispatchEvent(new CustomEvent(PREFS_EVENT, { detail: next }))
    return true
  } catch {
    window.dispatchEvent(new CustomEvent(PREFS_EVENT, { detail: next }))
    return false
  }
}

export function useLocalPrefs() {
  const [prefs, setPrefs] = useState<LocalPrefs>(readPrefs)

  useEffect(() => {
    const sync = () => setPrefs(readPrefs())
    const onPrefsEvent = (event: Event) => {
      const detail = (event as CustomEvent<LocalPrefs>).detail
      if (detail) setPrefs(detail)
      else sync()
    }
    window.addEventListener('storage', sync)
    window.addEventListener(PREFS_EVENT, onPrefsEvent)
    return () => {
      window.removeEventListener('storage', sync)
      window.removeEventListener(PREFS_EVENT, onPrefsEvent)
    }
  }, [])

  const updatePrefs = useCallback((patch: Partial<LocalPrefs>) => {
    const next = { ...readPrefs(), ...patch }
    setPrefs(next)
    return writePrefs(next)
  }, [])

  const resetPrefs = useCallback(() => {
    setPrefs(defaultPrefs)
    return writePrefs(defaultPrefs)
  }, [])

  return { prefs, updatePrefs, resetPrefs }
}
