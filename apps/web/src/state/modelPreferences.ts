import { useSyncExternalStore } from 'react'

type ModelPreferences = {
  favorites: string[]
  inspectedModel: string
  favoritesFirst: boolean
}

const defaults: ModelPreferences = { favorites: [], inspectedModel: '', favoritesFirst: false }
const changed = 'jarvis:model-preferences'
const preferenceKey = (operator: string, provider: string, integration: string) =>
  'jarvis.model-preferences.v1:' + JSON.stringify([operator, provider, integration])
const validModel = (value: unknown): value is string =>
  typeof value === 'string' && value.length > 0 && value.length <= 200
export const maxFavorites = 100

function parse(raw: string | null): ModelPreferences {
  try {
    const value = JSON.parse(raw ?? '{}')
    return {
      favorites: Array.isArray(value?.favorites)
        ? [...new Set<string>(value.favorites.filter(validModel))].slice(0, maxFavorites)
        : [],
      inspectedModel: validModel(value?.inspectedModel) ? value.inspectedModel : '',
      favoritesFirst: value?.favoritesFirst === true,
    }
  } catch {
    return defaults
  }
}

function subscribe(onChange: () => void) {
  window.addEventListener('storage', onChange)
  window.addEventListener(changed, onChange)
  return () => {
    window.removeEventListener('storage', onChange)
    window.removeEventListener(changed, onChange)
  }
}

function read(key: string): string | null {
  try { return localStorage.getItem(key) }
  catch { return null }
}

export function useModelPreferences(operator: string, provider: string, integration: string) {
  const key = preferenceKey(operator, provider, integration)
  const raw = useSyncExternalStore(subscribe, () => operator ? read(key) : null, () => null)
  const preferences = parse(raw)

  function update(edit: (current: ModelPreferences) => ModelPreferences): boolean {
    if (!operator) return false
    try {
      localStorage.setItem(key, JSON.stringify(edit(parse(read(key)))))
    } catch {
      return false
    }
    window.dispatchEvent(new Event(changed))
    return true
  }

  return { preferences, update }
}
