import { useState } from 'react'
import { motion } from 'motion/react'
import { Link } from 'react-router-dom'
import { NavIcon } from '../components/NavIcon'
import { SelectMenu } from '../components/SelectMenu'
import { WorkspaceAtmosphereCanvas } from '../components/WorkspaceAtmosphereCanvas'
import { useAppStore } from '../state/AppStore'
import { PREFS_KEY, useLocalPrefs, type LocalPrefs } from '../state/preferences'
import '../styles/settings.css'

type SectionKey = 'appearance' | 'autonomy' | 'guardrails' | 'resources' | 'briefings'

const sections: { key: SectionKey; label: string; icon: string }[] = [
  { key: 'appearance', label: 'Appearance & Motion', icon: 'sparkles' },
  { key: 'autonomy', label: 'Conversation & Autonomy', icon: 'agents' },
  { key: 'guardrails', label: 'Permissions & Guardrails', icon: 'shield' },
  { key: 'resources', label: 'Resources & Zero-Cost', icon: 'provider' },
  { key: 'briefings', label: 'Notifications & Briefings', icon: 'inbox' },
]

const modeMenuOptions = [
  { value: 'auto', label: 'Automatic routing', icon: 'sparkles', description: 'Detect conversational reply vs goal admission' },
  { value: 'goal', label: 'Goal planning', icon: 'planning', description: 'Submit authorized objectives into queue' },
  { value: 'draft', label: 'Draft only', icon: 'file', description: 'Stage objective notes without queuing' },
]

const modeLabels: Record<LocalPrefs['defaultMode'], string> = {
  auto: 'Automatic',
  goal: 'Goal',
  draft: 'Draft only',
}

export function Settings() {
  const reducedMotion = typeof window !== 'undefined' && typeof window.matchMedia === 'function'
    ? Boolean(window.matchMedia('(prefers-reduced-motion: reduce)').matches)
    : false
  const { system, approvals } = useAppStore()
  const [tab, setTab] = useState<SectionKey>('appearance')
  const [hoveredStageId, setHoveredStageId] = useState<string | null>(null)
  const { prefs, updatePrefs: savePrefs, resetPrefs } = useLocalPrefs()
  const [savedNotice, setSavedNotice] = useState('')

  const updatePrefs = (patch: Partial<LocalPrefs>) => {
    const ok = savePrefs(patch)
    setSavedNotice(
      ok
        ? 'Preference saved locally for this browser session.'
        : 'Preference applied for current view (localStorage unavailable).',
    )
  }

  const resetDefaults = () => {
    const ok = resetPrefs()
    setSavedNotice(
      ok
        ? 'Preferences reset to defaults locally.'
        : 'Defaults applied for current view (localStorage unavailable).',
    )
  }

  const pendingApprovals = approvals.filter(a => a.status === 'pending').length
  const emergencyActive = Boolean(system?.emergencyStop)
  const workerStatus = system?.autonomousWorker?.status ?? 'unavailable'
  const workerMode = system?.autonomousWorker?.modelExecutionMode?.replaceAll('_', ' ') ?? 'unconfigured'

  const diagramNodes: { id: string; y: number; label: string; meta: string; section: SectionKey; accent: string }[] = [
    { id: 'composer', y: 14, label: 'Composer Mode', meta: modeLabels[prefs.defaultMode], section: 'autonomy', accent: '#a78bfa' },
    { id: 'guardrail', y: 74, label: 'Guardrail & Scope Check', meta: 'Server-enforced', section: 'guardrails', accent: '#818cf8' },
    { id: 'approval', y: 134, label: 'Human Approval Gate', meta: `${pendingApprovals} pending`, section: 'guardrails', accent: pendingApprovals > 0 ? '#fbbf24' : '#34d399' },
    { id: 'router', y: 194, label: '$0.00 Free Provider Router', meta: 'Zero paid billing', section: 'resources', accent: '#34d399' },
    { id: 'estop', y: 254, label: 'Emergency Stop Override', meta: emergencyActive ? 'ACTIVE HALT' : 'Standby ready', section: 'guardrails', accent: emergencyActive ? '#f87171' : '#34d399' },
  ]

  return (
    <motion.div
      className="settings-workspace ws-obsidian-shell"
      initial={reducedMotion ? undefined : { opacity: 0 }}
      animate={{ opacity: 1 }}
      transition={{ duration: 0.22 }}
    >
      <WorkspaceAtmosphereCanvas variant="aura" intensity={0.25} />
      <header className="set-command-bar">
        <div className="set-bar-left">
          <div>
            <p className="eyebrow">Workspace &amp; Policy Governance</p>
            <h1>Settings</h1>
          </div>
          <div className="set-bar-pills" aria-label="Governance posture summary">
            <span className="set-pill is-emerald">
              <i className={!reducedMotion ? 'ws-live-pulse' : undefined} aria-hidden="true" />
              $0.00 Ceiling Active
            </span>
            <span className={`set-pill ${emergencyActive ? 'is-bad' : 'is-warn'}`}>
              <i aria-hidden="true" />
              {emergencyActive ? 'Emergency Stop ACTIVE' : 'Standby Guardrails'}
            </span>
            <span className="set-pill">
              <i aria-hidden="true" />
              {reducedMotion ? 'Reduced Motion Active' : 'Synced to OS Motion'}
            </span>
            {savedNotice ? (
              <span className="set-pill is-emerald" role="status"><i aria-hidden="true" />Saved Locally</span>
            ) : null}
          </div>
        </div>

        <div className="set-bar-right">
          <button type="button" className="secondary" onClick={resetDefaults}>
            Reset Defaults
          </button>
        </div>
      </header>

      <div className="set-workspace-grid">
        {/* Left Navigation & Operating Envelope */}
        <aside className="set-nav-column">
          <nav className="set-nav" aria-label="Settings categories">
            {sections.map(sec => (
              <button
                key={sec.key}
                type="button"
                aria-current={tab === sec.key ? 'true' : undefined}
                onClick={() => setTab(sec.key)}
              >
                <NavIcon name={sec.icon} />
                <span className="set-nav-label">{sec.label}</span>
                {sec.key === 'guardrails' && pendingApprovals > 0 ? (
                  <span className="set-nav-count">{pendingApprovals}</span>
                ) : null}
              </button>
            ))}
          </nav>

          <div className="set-envelope-card" aria-label="Operating envelope summary">
            <div className="set-envelope-head">
              <strong>Operating Envelope</strong>
              <span className={`status ${emergencyActive ? 'status-failed' : 'status-completed'}`}>
                {emergencyActive ? 'Halted' : 'Nominal'}
              </span>
            </div>
            <div className="set-envelope-rows">
              <div className="set-envelope-row">
                <span>Spend limit</span>
                <strong>$0.00 Cap</strong>
              </div>
              <div className="set-envelope-row">
                <span>Interface density</span>
                <strong>{prefs.density === 'compact' ? 'Compact' : 'Comfortable'}</strong>
              </div>
              <div className="set-envelope-row">
                <span>Composer default</span>
                <strong>{modeLabels[prefs.defaultMode]}</strong>
              </div>
            </div>
          </div>
        </aside>

        {/* Center Active Preferences Panel */}
        <section className="set-main-panel" aria-live="polite">
          {tab === 'appearance' && (
            <>
              <div className="set-panel-head">
                <h2>Appearance &amp; Motion</h2>
                <p>Dark obsidian theme with strategic violet accents and reduced-motion accessibility.</p>
              </div>
              <div className="set-panel-scroll">
                <div className="set-row">
                  <div className="set-row-copy">
                    <strong>Interface Density</strong>
                    <small>Adjust padding across cards, panels, and task lists without altering navigation landmarks.</small>
                  </div>
                  <div className="set-segment" role="group" aria-label="Interface density">
                    <button type="button" aria-pressed={prefs.density === 'comfortable'} onClick={() => updatePrefs({ density: 'comfortable' })}>Comfortable</button>
                    <button type="button" aria-pressed={prefs.density === 'compact'} onClick={() => updatePrefs({ density: 'compact' })}>Compact</button>
                  </div>
                </div>

                <div className="set-row">
                  <div className="set-row-copy">
                    <strong>Default Composer Routing</strong>
                    <small>Choose whether new Home conversations open with automatic routing, direct goal admission, or draft staging.</small>
                  </div>
                  <SelectMenu
                    ariaLabel="Default composer profile"
                    value={prefs.defaultMode}
                    options={modeMenuOptions}
                    onChange={value => updatePrefs({ defaultMode: value as LocalPrefs['defaultMode'] })}
                  />
                </div>

                <div className="set-row">
                  <div className="set-row-copy">
                    <strong>Briefing &amp; Output Disclosure</strong>
                    <small>Start risk and assumption accordions collapsed in Inbox and Library triage views.</small>
                  </div>
                  <div className="set-segment" role="group" aria-label="Briefing disclosure preference">
                    <button type="button" aria-pressed={prefs.briefingCompact} onClick={() => updatePrefs({ briefingCompact: true })}>Compact</button>
                    <button type="button" aria-pressed={!prefs.briefingCompact} onClick={() => updatePrefs({ briefingCompact: false })}>Expanded</button>
                  </div>
                </div>

                <div className="set-row">
                  <div className="set-row-copy">
                    <strong>Reduced Motion Support</strong>
                    <small>Automatically follows your OS `prefers-reduced-motion` accessibility setting across charts, topology flows, and transitions.</small>
                  </div>
                  <span className="status status-connected">{reducedMotion ? 'Reduced Active' : 'Synced to OS'}</span>
                </div>
              </div>
            </>
          )}

          {tab === 'autonomy' && (
            <>
              <div className="set-panel-head">
                <h2>Conversation &amp; Autonomy</h2>
                <p>Configure default composer workflow routing and jump directly to native planning setup.</p>
              </div>
              <div className="set-panel-scroll">
                <div className="set-row">
                  <div className="set-row-copy">
                    <strong>Default Composer Mode</strong>
                    <small>Controls whether new threads start with automatic detection, planning consent, or draft-only saving.</small>
                  </div>
                  <div className="set-segment" role="group" aria-label="Default composer mode">
                    <button type="button" aria-pressed={prefs.defaultMode === 'auto'} onClick={() => updatePrefs({ defaultMode: 'auto' })}>Automatic</button>
                    <button type="button" aria-pressed={prefs.defaultMode === 'goal'} onClick={() => updatePrefs({ defaultMode: 'goal' })}>Goal</button>
                    <button type="button" aria-pressed={prefs.defaultMode === 'draft'} onClick={() => updatePrefs({ defaultMode: 'draft' })}>Draft only</button>
                  </div>
                </div>
                <div className="set-row">
                  <div className="set-row-copy">
                    <strong>Runtime Worker &amp; Planning Identity</strong>
                    <small>Execution worker status: {workerStatus} ({workerMode}).</small>
                  </div>
                  <Link to="/runtime" className="secondary">Open Planning →</Link>
                </div>
              </div>
            </>
          )}

          {tab === 'guardrails' && (
            <>
              <div className="set-panel-head">
                <h2>Permissions &amp; Guardrails</h2>
                <p>Protected execution gates, emergency stop, and explicit human approvals remain authoritative.</p>
              </div>
              <div className="set-panel-scroll">
                <div className="set-row">
                  <div className="set-row-copy">
                    <strong>Emergency Stop Authority</strong>
                    <small>Current status: {emergencyActive ? 'ACTIVE — execution halted' : 'Standby — available in topbar and System controls'}.</small>
                  </div>
                  <Link to="/system" className="secondary">System Controls →</Link>
                </div>
                <div className="set-row">
                  <div className="set-row-copy">
                    <strong>Action Approval Queue</strong>
                    <small>{pendingApprovals} pending operator decision{pendingApprovals === 1 ? '' : 's'} requiring explicit review.</small>
                  </div>
                  <Link to="/approvals" className="secondary">Open Approvals →</Link>
                </div>
              </div>
            </>
          )}

          {tab === 'resources' && (
            <>
              <div className="set-panel-head">
                <h2>Resources &amp; Zero-Cost Enforcement</h2>
                <p>Recurring operating ceiling remains strictly $0.00 across hosted and local capabilities.</p>
              </div>
              <div className="set-panel-scroll">
                <div className="set-row">
                  <div className="set-row-copy">
                    <strong>Zero-Cost Boundary</strong>
                    <small>Paid inference and metered billing endpoints are disabled by default policy.</small>
                  </div>
                  <span className="status status-completed">$0.00 Ceiling Active</span>
                </div>
                <div className="set-row">
                  <div className="set-row-copy">
                    <strong>Provider Profiles &amp; Quotas</strong>
                    <small>Manage Personal Free credentials, model assignments, and concurrency limits cleanly.</small>
                  </div>
                  <Link to="/models" className="secondary">Open AI Providers →</Link>
                </div>
              </div>
            </>
          )}

          {tab === 'briefings' && (
            <>
              <div className="set-panel-head">
                <h2>Notifications &amp; Briefings</h2>
                <p>Control compact summary behavior in Inbox and Library triage views.</p>
              </div>
              <div className="set-panel-scroll">
                <div className="set-row">
                  <div className="set-row-copy">
                    <strong>Compact Analysis Disclosure in Inbox</strong>
                    <small>Collapse deep risk/assumption sections behind a single toggle so primary recommendations remain crisp.</small>
                  </div>
                  <div className="set-segment" role="group" aria-label="Compact Inbox analysis">
                    <button type="button" aria-pressed={prefs.briefingCompact} onClick={() => updatePrefs({ briefingCompact: true })}>Compact</button>
                    <button type="button" aria-pressed={!prefs.briefingCompact} onClick={() => updatePrefs({ briefingCompact: false })}>Expanded</button>
                  </div>
                </div>
                <div className="set-row">
                  <div className="set-row-copy">
                    <strong>Operational Inbox &amp; Audit History</strong>
                    <small>Inspect daily work summaries, pending reviews, and immutable sequence logs.</small>
                  </div>
                  <Link to="/inbox" className="secondary">Open Inbox →</Link>
                </div>
              </div>
            </>
          )}

          <div className="set-quick-strip">
            <span>{savedNotice || 'Local session prefs apply without modifying server guardrails.'}</span>
            <div className="set-quick-links">
              <Link to="/models">AI Providers →</Link>
              <Link to="/system">System Controls →</Link>
            </div>
          </div>
        </section>

        {/* Right Authoritative Boundary & Policy Matrix */}
        <aside className="set-right-column">
          <div className="set-boundary-card">
            <div className="set-boundary-head">
              <h3>Authoritative Boundary Matrix</h3>
              <span>Click stage to inspect</span>
            </div>

            <div className="set-diagram-wrap">
              <svg viewBox="0 0 340 310" role="img" aria-label="Authoritative governance and execution boundary diagram">
                <defs>
                  <pattern id="setGrid" width="22" height="22" patternUnits="userSpaceOnUse">
                    <path d="M 22 0 L 0 0 0 22" fill="none" stroke="rgba(167,139,250,0.07)" strokeWidth="1" />
                  </pattern>
                  <filter id="setNodeGlow" x="-20%" y="-20%" width="140%" height="140%">
                    <feGaussianBlur stdDeviation="2.4" result="blur" />
                    <feMerge>
                      <feMergeNode in="blur" />
                      <feMergeNode in="SourceGraphic" />
                    </feMerge>
                  </filter>
                </defs>
                <rect width="340" height="310" fill="url(#setGrid)" pointerEvents="none" />

                {/* Main vertical pipeline spine */}
                <path
                  id="gov-flow-path"
                  d="M 170 36 L 170 276"
                  fill="none"
                  stroke="rgba(167, 139, 250, 0.38)"
                  strokeWidth="2"
                  pointerEvents="none"
                />
                {/* Left policy feedback arc */}
                <path
                  d="M 30 36 L 16 36 L 16 96 L 30 96"
                  fill="none"
                  stroke="rgba(167, 139, 250, 0.42)"
                  strokeWidth="1.6"
                  pointerEvents="none"
                />
                {/* Right emergency override bypass branch */}
                <path
                  d="M 294 156 L 322 156 L 322 276 L 294 276"
                  fill="none"
                  stroke={emergencyActive ? 'rgba(248, 113, 113, 0.7)' : 'rgba(251, 191, 36, 0.42)'}
                  strokeWidth="1.6"
                  strokeDasharray="4 4"
                  pointerEvents="none"
                />
                {!reducedMotion && (
                  <circle r="3.5" fill={emergencyActive ? '#f87171' : '#34d399'} pointerEvents="none">
                    <animateMotion dur="3.4s" repeatCount="indefinite" path="M 170 36 L 170 276" />
                  </circle>
                )}

                {diagramNodes.map(node => {
                  const isActive = tab === node.section
                  const isHovered = hoveredStageId === node.id
                  const scopeTag = node.id === 'composer' ? 'LOCAL' : 'ENFORCED'
                  return (
                    <g
                      key={node.id}
                      className="set-svg-node"
                      role="button"
                      tabIndex={0}
                      aria-label={`Inspect governance stage ${node.label}`}
                      onClick={() => setTab(node.section)}
                      onMouseEnter={() => setHoveredStageId(node.id)}
                      onMouseLeave={() => setHoveredStageId(null)}
                      onKeyDown={event => {
                        if (event.key === 'Enter' || event.key === ' ') {
                          event.preventDefault()
                          setTab(node.section)
                        }
                      }}
                    >
                      <rect
                        x="30"
                        y={node.y}
                        width="264"
                        height="44"
                        rx="10"
                        fill={isActive ? 'rgba(32, 25, 62, 0.96)' : isHovered ? 'rgba(20, 21, 36, 0.96)' : 'rgba(13, 14, 24, 0.94)'}
                        stroke={isActive || isHovered ? node.accent : 'rgba(255, 255, 255, 0.14)'}
                        strokeWidth={isActive ? 1.6 : isHovered ? 1.35 : 1}
                        filter={isActive || isHovered ? 'url(#setNodeGlow)' : undefined}
                      />
                      <circle cx="48" cy={node.y + 22} r="4.5" fill={node.accent} pointerEvents="none" />
                      <text
                        x="62"
                        y={node.y + 19}
                        fill="#f3f4f6"
                        fontSize="11.5"
                        fontWeight="600"
                        pointerEvents="none"
                      >
                        {node.label}
                      </text>
                      <text
                        x="62"
                        y={node.y + 34}
                        fill="#9ca3af"
                        fontSize="9.8"
                        pointerEvents="none"
                      >
                        {node.meta}
                      </text>
                      <text
                        x="284"
                        y={node.y + 25}
                        textAnchor="end"
                        fill={scopeTag === 'LOCAL' ? '#c4b5fd' : '#6ee7b7'}
                        fontSize="8.2"
                        fontWeight="650"
                        fontFamily="var(--font-mono)"
                        pointerEvents="none"
                      >
                        {scopeTag}
                      </text>
                    </g>
                  )
                })}
              </svg>
            </div>

            <div className="set-boundary-footer">
              <span>Pending Approvals: <strong>{pendingApprovals}</strong></span>
              <span>Worker: <strong>{workerStatus}</strong></span>
            </div>
          </div>

          <details className="set-storage-card">
            <summary>
              <span>Local Session Storage &amp; Scope</span>
              <small>v1 JSON · Browser only</small>
            </summary>
            <div className="set-storage-body">
              <div>Storage key: <code>{PREFS_KEY}</code></div>
              <div>
                Stores density, default composer routing, and triage disclosure locally. Protected tool execution,
                emergency stops, and the $0.00 provider cap remain enforced by the API backend.
              </div>
            </div>
          </details>
        </aside>
      </div>
    </motion.div>
  )
}
