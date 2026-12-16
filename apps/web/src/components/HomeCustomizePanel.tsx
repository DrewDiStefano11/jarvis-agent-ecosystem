import {
  DEFAULT_HOME_PREFS,
  type HomeCustomization,
  type HomeDensity,
  type HomeLayoutPreset,
  type HomeMotionLevel,
} from '../state/homePreferences'
import { NavIcon } from './NavIcon'

interface HomeCustomizePanelProps {
  open: boolean
  prefs: HomeCustomization
  onUpdate: (patch: Partial<HomeCustomization>) => void
  onApplyPreset: (preset: HomeLayoutPreset) => void
  onReset: () => void
  onClose: () => void
}

const PRESETS: { id: HomeLayoutPreset; label: string; hint: string }[] = [
  { id: 'chamber', label: 'Command Chamber', hint: 'Jarvis Core + 5 live agent constructs' },
  { id: 'focus', label: 'Focus Chat', hint: 'Minimal obsidian stage for conversation' },
  { id: 'companion', label: 'Companion', hint: 'Spacious ambient hub with collapsed rail' },
]

const DENSITIES: { id: HomeDensity; label: string }[] = [
  { id: 'spacious', label: 'Spacious' },
  { id: 'balanced', label: 'Balanced' },
  { id: 'compact', label: 'Compact' },
]

const MOTIONS: { id: HomeMotionLevel; label: string }[] = [
  { id: 'high', label: 'High' },
  { id: 'subtle', label: 'Subtle' },
  { id: 'minimal', label: 'Minimal' },
]

export function HomeCustomizePanel({
  open,
  prefs,
  onUpdate,
  onApplyPreset,
  onReset,
  onClose,
}: HomeCustomizePanelProps) {
  if (!open) return null

  const isDefault =
    prefs.preset === DEFAULT_HOME_PREFS.preset
    && prefs.density === DEFAULT_HOME_PREFS.density
    && prefs.motionLevel === DEFAULT_HOME_PREFS.motionLevel
    && prefs.showEcosystemField === DEFAULT_HOME_PREFS.showEcosystemField
    && prefs.showProactiveSignal === DEFAULT_HOME_PREFS.showProactiveSignal
    && prefs.showPulseStrip === DEFAULT_HOME_PREFS.showPulseStrip
    && prefs.showStarters === DEFAULT_HOME_PREFS.showStarters
    && prefs.defaultRailCollapsed === DEFAULT_HOME_PREFS.defaultRailCollapsed

  return (
    <section
      className="home-customize-panel"
      role="dialog"
      aria-label="Customize Home workspace"
    >
      <header className="home-customize-head">
        <div>
          <h3>Customize Home</h3>
          <small>Saved locally to this browser</small>
        </div>
        <button
          type="button"
          className="ghost"
          aria-label="Close customize panel"
          onClick={onClose}
        >
          <NavIcon name="close" />
        </button>
      </header>

      <div className="home-customize-group">
        <span className="home-customize-label">Workspace Preset</span>
        <div className="home-customize-seg" role="group" aria-label="Workspace preset">
          {PRESETS.map(p => (
            <button
              key={p.id}
              type="button"
              aria-pressed={prefs.preset === p.id}
              title={p.hint}
              onClick={() => onApplyPreset(p.id)}
            >
              {p.label}
            </button>
          ))}
        </div>
      </div>

      <div className="home-customize-row">
        <div className="home-customize-group">
          <span className="home-customize-label">Density</span>
          <div className="home-customize-seg" role="group" aria-label="Information density">
            {DENSITIES.map(d => (
              <button
                key={d.id}
                type="button"
                aria-pressed={prefs.density === d.id}
                onClick={() => onUpdate({ density: d.id })}
              >
                {d.label}
              </button>
            ))}
          </div>
        </div>

        <div className="home-customize-group">
          <span className="home-customize-label">Motion</span>
          <div className="home-customize-seg" role="group" aria-label="Animation intensity">
            {MOTIONS.map(m => (
              <button
                key={m.id}
                type="button"
                aria-pressed={prefs.motionLevel === m.id}
                onClick={() => onUpdate({ motionLevel: m.id })}
              >
                {m.label}
              </button>
            ))}
          </div>
        </div>
      </div>

      <div className="home-customize-group">
        <span className="home-customize-label">Visible Layers</span>
        <div className="home-customize-toggles">
          <label className="home-toggle-row">
            <span>Ecosystem Agent Field</span>
            <input
              type="checkbox"
              checked={prefs.showEcosystemField}
              onChange={e => onUpdate({ showEcosystemField: e.target.checked })}
            />
          </label>
          <label className="home-toggle-row">
            <span>Proactive Intelligence Signal</span>
            <input
              type="checkbox"
              checked={prefs.showProactiveSignal}
              onChange={e => onUpdate({ showProactiveSignal: e.target.checked })}
            />
          </label>
          <label className="home-toggle-row">
            <span>Telemetry Pulse Strip</span>
            <input
              type="checkbox"
              checked={prefs.showPulseStrip}
              onChange={e => onUpdate({ showPulseStrip: e.target.checked })}
            />
          </label>
          <label className="home-toggle-row">
            <span>Quick Prompt Starters</span>
            <input
              type="checkbox"
              checked={prefs.showStarters}
              onChange={e => onUpdate({ showStarters: e.target.checked })}
            />
          </label>
          <label className="home-toggle-row">
            <span>Start with Rail Collapsed</span>
            <input
              type="checkbox"
              checked={prefs.defaultRailCollapsed}
              onChange={e => onUpdate({ defaultRailCollapsed: e.target.checked })}
            />
          </label>
        </div>
      </div>

      <footer className="home-customize-foot">
        <button
          type="button"
          className="secondary"
          disabled={isDefault}
          onClick={onReset}
        >
          Restore defaults
        </button>
        <button type="button" className="primary" onClick={onClose}>
          Done
        </button>
      </footer>
    </section>
  )
}
