import { useState } from 'react'
import { Link } from 'react-router-dom'
import { NavIcon } from '../components/NavIcon'
import { useAppStore } from '../state/AppStore'
import '../styles/settings.css'

type SectionKey = 'appearance' | 'autonomy' | 'guardrails' | 'resources' | 'briefings'

const PREFS_KEY = 'jarvis.preferences.v1'

interface LocalPrefs {
  density: 'comfortable' | 'compact'
  defaultMode: 'auto' | 'goal' | 'draft'
  briefingCompact: boolean
}

function readPrefs(): LocalPrefs {
  try {
    const raw = JSON.parse(localStorage.getItem(PREFS_KEY) ?? '{}') as Partial<LocalPrefs>
    return {
      density: raw.density === 'compact' ? 'compact' : 'comfortable',
      defaultMode: raw.defaultMode === 'goal' || raw.defaultMode === 'draft' ? raw.defaultMode : 'auto',
      briefingCompact: raw.briefingCompact !== false,
    }
  } catch {
    return { density: 'comfortable', defaultMode: 'auto', briefingCompact: true }
  }
}

const sections: { key: SectionKey; label: string; icon: string }[] = [
  { key: 'appearance', label: 'Appearance & Motion', icon: 'sparkles' },
  { key: 'autonomy', label: 'Conversation & Autonomy', icon: 'agents' },
  { key: 'guardrails', label: 'Permissions & Guardrails', icon: 'shield' },
  { key: 'resources', label: 'Resources & Zero-Cost', icon: 'provider' },
  { key: 'briefings', label: 'Notifications & Briefings', icon: 'inbox' },
]

export function Settings() {
  const { system, approvals } = useAppStore()
  const [tab, setTab] = useState<SectionKey>('appearance')
  const [prefs, setPrefs] = useState<LocalPrefs>(readPrefs)
  const [savedNotice, setSavedNotice] = useState('')

  const updatePrefs = (patch: Partial<LocalPrefs>) => {
    const next = { ...prefs, ...patch }
    setPrefs(next)
    document.documentElement.dataset.density = next.density
    try {
      localStorage.setItem(PREFS_KEY, JSON.stringify(next))
      setSavedNotice('Preference saved locally for this browser session.')
    } catch {
      setSavedNotice('Preference applied for current view (localStorage unavailable).')
    }
  }

  const pendingApprovals = approvals.filter(a => a.status === 'pending').length

  return (
    <div className="settings-page">
      <header className="page-title">
        <div>
          <p className="eyebrow">Workspace configuration</p>
          <h1>Settings</h1>
          <p>UI preferences and direct links to authoritative runtime, provider, and safety controls.</p>
        </div>
        {savedNotice && <span className="status status-completed" role="status">{savedNotice}</span>}
      </header>

      <div className="settings-layout">
        <nav className="settings-nav" aria-label="Settings categories">
          {sections.map(sec => (
            <button
              key={sec.key}
              type="button"
              aria-current={tab === sec.key ? 'true' : undefined}
              onClick={() => setTab(sec.key)}
            >
              <NavIcon name={sec.icon} />
              <span>{sec.label}</span>
            </button>
          ))}
        </nav>

        <section className="settings-panel" aria-live="polite">
          {tab === 'appearance' && (
            <>
              <div className="settings-panel-head">
                <h2>Appearance &amp; Motion</h2>
                <p>Dark obsidian theme with strategic violet accents and reduced-motion accessibility.</p>
              </div>
              <div className="settings-row">
                <div>
                  <strong>Interface Density</strong>
                  <small>Adjust padding across cards, panels, and task lists without altering navigation landmarks.</small>
                </div>
                <div className="settings-segment" role="group" aria-label="Interface density">
                  <button type="button" aria-pressed={prefs.density === 'comfortable'} onClick={() => updatePrefs({ density: 'comfortable' })}>Comfortable</button>
                  <button type="button" aria-pressed={prefs.density === 'compact'} onClick={() => updatePrefs({ density: 'compact' })}>Compact</button>
                </div>
              </div>
              <div className="settings-row">
                <div>
                  <strong>Reduced Motion Support</strong>
                  <small>Automatically follows your OS `prefers-reduced-motion` accessibility setting across charts, topology flows, and transitions.</small>
                </div>
                <span className="status status-connected">Synced to OS</span>
              </div>
            </>
          )}

          {tab === 'autonomy' && (
            <>
              <div className="settings-panel-head">
                <h2>Conversation &amp; Autonomy</h2>
                <p>Configure default composer workflow routing and jump directly to native planning setup.</p>
              </div>
              <div className="settings-row">
                <div>
                  <strong>Default Composer Mode</strong>
                  <small>Controls whether new threads start with automatic detection, planning consent, or draft-only saving.</small>
                </div>
                <div className="settings-segment" role="group" aria-label="Default composer mode">
                  <button type="button" aria-pressed={prefs.defaultMode === 'auto'} onClick={() => updatePrefs({ defaultMode: 'auto' })}>Automatic</button>
                  <button type="button" aria-pressed={prefs.defaultMode === 'goal'} onClick={() => updatePrefs({ defaultMode: 'goal' })}>Goal</button>
                  <button type="button" aria-pressed={prefs.defaultMode === 'draft'} onClick={() => updatePrefs({ defaultMode: 'draft' })}>Draft only</button>
                </div>
              </div>
              <div className="settings-row">
                <div>
                  <strong>Runtime Worker &amp; Planning Identity</strong>
                  <small>Execution worker status: {system?.autonomousWorker?.status ?? 'unavailable'} ({system?.autonomousWorker?.modelExecutionMode?.replaceAll('_', ' ') ?? 'unconfigured'}).</small>
                </div>
                <Link to="/runtime" className="secondary">Open Planning →</Link>
              </div>
            </>
          )}

          {tab === 'guardrails' && (
            <>
              <div className="settings-panel-head">
                <h2>Permissions &amp; Guardrails</h2>
                <p>Protected execution gates, emergency stop, and explicit human approvals remain authoritative.</p>
              </div>
              <div className="settings-row">
                <div>
                  <strong>Emergency Stop Authority</strong>
                  <small>Current status: {system?.emergencyStop ? 'ACTIVE — execution halted' : 'Standby — available in topbar and System controls'}.</small>
                </div>
                <Link to="/system" className="secondary">System Controls →</Link>
              </div>
              <div className="settings-row">
                <div>
                  <strong>Action Approval Queue</strong>
                  <small>{pendingApprovals} pending operator decision{pendingApprovals === 1 ? '' : 's'} requiring explicit review.</small>
                </div>
                <Link to="/approvals" className="secondary">Open Approvals →</Link>
              </div>
            </>
          )}

          {tab === 'resources' && (
            <>
              <div className="settings-panel-head">
                <h2>Resources &amp; Zero-Cost Enforcement</h2>
                <p>Recurring operating ceiling remains strictly $0.00 across hosted and local capabilities.</p>
              </div>
              <div className="settings-row">
                <div>
                  <strong>Zero-Cost Boundary</strong>
                  <small>Paid inference and metered billing endpoints are disabled by default policy.</small>
                </div>
                <span className="status status-completed">$0.00 Ceiling Active</span>
              </div>
              <div className="settings-row">
                <div>
                  <strong>Provider Profiles &amp; Quotas</strong>
                  <small>Manage Personal Free credentials, model assignments, and concurrency limits cleanly.</small>
                </div>
                <Link to="/models" className="secondary">Open AI Providers →</Link>
              </div>
            </>
          )}

          {tab === 'briefings' && (
            <>
              <div className="settings-panel-head">
                <h2>Notifications &amp; Briefings</h2>
                <p>Control compact summary behavior in Inbox and Library triage views.</p>
              </div>
              <div className="settings-row">
                <div>
                  <strong>Compact Analysis Disclosure in Inbox</strong>
                  <small>Collapse deep risk/assumption sections behind a single toggle so primary recommendations remain crisp.</small>
                </div>
                <div className="settings-segment" role="group" aria-label="Compact Inbox analysis">
                  <button type="button" aria-pressed={prefs.briefingCompact} onClick={() => updatePrefs({ briefingCompact: true })}>Compact</button>
                  <button type="button" aria-pressed={!prefs.briefingCompact} onClick={() => updatePrefs({ briefingCompact: false })}>Expanded</button>
                </div>
              </div>
              <div className="settings-row">
                <div>
                  <strong>Operational Inbox &amp; Audit History</strong>
                  <small>Inspect daily work summaries, pending reviews, and immutable sequence logs.</small>
                </div>
                <Link to="/inbox" className="secondary">Open Inbox →</Link>
              </div>
            </>
          )}
        </section>
      </div>
    </div>
  )
}
