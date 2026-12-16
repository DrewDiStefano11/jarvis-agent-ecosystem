import { useEffect, useMemo, useState, type ReactNode } from 'react'
import { Link, useInRouterContext } from 'react-router-dom'
import { ArrowRight, Cpu, Layers, Server, ShieldCheck, Sparkles, Zap } from 'lucide-react'
import { showcaseProvidersCatalog, type ShowcaseProviderCatalogEntry } from '../api/showcase'
import { Status } from '../components/Status'
import { useAppStore } from '../state/AppStore'
import { ProviderSettings } from '../components/ProviderSettings'
import '../styles/providers.css'

type RoutingTierId = 'chat' | 'code' | 'reasoning' | 'edge'

interface RoutingTierMeta {
  id: RoutingTierId
  label: string
  sub: string
  color: string
  y: number
  capabilities: string[]
}

const ROUTING_TIERS: RoutingTierMeta[] = [
  { id: 'chat', label: 'Chat', sub: 'Briefing & Q&A', color: '#a78bfa', y: 68, capabilities: ['chat'] },
  { id: 'code', label: 'Code', sub: 'Synthesis & audit', color: '#34d399', y: 158, capabilities: ['code_generation', 'code_editing'] },
  { id: 'reasoning', label: 'Reasoning', sub: 'Long context plans', color: '#60a5fa', y: 248, capabilities: ['reasoning', 'long_context'] },
  { id: 'edge', label: 'Edge', sub: 'Structured tagging', color: '#f472b6', y: 338, capabilities: ['structured_output', 'text_generation'] },
]

function SafeModelsLink({ to, className, children }: { to: string; className?: string; children: ReactNode }) {
  const inRouter = useInRouterContext()
  if (!inRouter) {
    return <a href={to} className={className} onClick={e => e.preventDefault()}>{children}</a>
  }
  return <Link to={to} className={className}>{children}</Link>
}

function SemiGaugeArc({ title, valueText, sub, pct, color }: { title: string; valueText: string; sub: string; pct: number | null; color: string }) {
  const safe = pct == null ? 0 : Math.max(0, Math.min(100, pct))
  const arcLen = Math.PI * 38
  const dash = (safe / 100) * arcLen
  return (
    <div className="res-arc-card">
      <span className="res-arc-title">{title}</span>
      <svg className="res-arc-svg" viewBox="0 0 100 56" aria-hidden="true">
        <path d="M 12 50 A 38 38 0 0 1 88 50" fill="none" stroke="rgba(255,255,255,0.09)" strokeWidth="7" strokeLinecap="round" />
        <path
          d="M 12 50 A 38 38 0 0 1 88 50"
          fill="none"
          stroke={color}
          strokeWidth="7"
          strokeLinecap="round"
          strokeDasharray={`${dash} ${arcLen}`}
        />
      </svg>
      <strong className="res-arc-value">{valueText}</strong>
      <small className="res-arc-sub">{sub}</small>
    </div>
  )
}

function integrationEmblem(integration: string) {
  if (integration === 'gemini') return <Sparkles size={17} />
  if (integration === 'groq') return <Zap size={17} />
  if (integration === 'cloudflare') return <Layers size={17} />
  if (integration === 'ollama') return <Server size={17} />
  return <Cpu size={17} />
}

function stateAccent(state: ShowcaseProviderCatalogEntry['state']) {
  if (state === 'ready') return '#34d399'
  if (state === 'standby') return '#fbbf24'
  return '#64748b'
}

export function Models() {
  const { providers, runtime, system, demoPulse } = useAppStore()
  const { setActive } = providers
  const isShowcase = Boolean(import.meta.env?.VITE_SHOWCASE)
  const [view, setView] = useState<'routing' | 'config'>(() => (!isShowcase && Boolean(providers.data) ? 'config' : 'routing'))
  const [activeTier, setActiveTier] = useState<RoutingTierId | null>(null)
  const [selectedProviderId, setSelectedProviderId] = useState(isShowcase ? (showcaseProvidersCatalog[0]?.provider_name ?? '') : '')
  useEffect(() => {
    if (isShowcase) return
    setActive(true)
    return () => setActive(false)
  }, [setActive, isShowcase])
  const acceptance = providers.acceptance
  const inference = system?.autonomousWorker?.inferenceMetrics
  const slots = system?.inferenceCapacity
  const totalTokens = (inference?.recordedInputTokens ?? 0) + (inference?.recordedOutputTokens ?? 0)
  const useShowcaseCatalog = isShowcase

  const catalogEntries = useMemo<ShowcaseProviderCatalogEntry[]>(() => {
    if (!useShowcaseCatalog) {
      return (providers.data?.profiles ?? []).map(profile => {
        const matchesAcceptance = acceptance?.plan.provider_name === profile.provider_name ? acceptance : null
        const obs = matchesAcceptance?.quota_observation
        const limitRpd = matchesAcceptance?.plan.evidence.limits.rpd ?? 0
        const quotaRemainingPct = obs && limitRpd > 0
          ? Math.min(100, Math.max(0, Math.round((obs.rpd_remaining / limitRpd) * 100)))
          : 0
        return {
          provider_name: profile.provider_name,
          integration: profile.integration,
          selected_model: profile.selected_model,
          role: profile.enabled ? 'Configured local operator provider profile' : 'Disabled profile awaiting acceptance / activation',
          state: profile.enabled ? 'ready' : profile.credential_configured ? 'standby' : 'local_offline',
          quotaLabel: obs
            ? `${obs.rpd_remaining}${limitRpd > 0 ? ` / ${limitRpd}` : ''} RPD remaining`
            : 'Measured after executed requests',
          quotaRemainingPct,
          resetWindow: obs?.rpd_resets_at ?? 'Unmeasured until live request',
          avgLatencyMs: inference?.meanRecordedLatencyMs ? Math.round(inference.meanRecordedLatencyMs) : 0,
          reliabilityPct: inference?.successfulExecutionRate != null ? Math.round(inference.successfulExecutionRate * 100) : 0,
          tokensRecorded: totalTokens,
          capabilities: Object.keys(profile.model_assignments).length ? Object.keys(profile.model_assignments) : ['chat'],
          costCeiling: '$0.00 / mo',
        }
      })
    }
    return showcaseProvidersCatalog
  }, [useShowcaseCatalog, providers.data, acceptance, inference, totalTokens])

  const inspectedProvider = useMemo(
    () => catalogEntries.find(item => item.provider_name === selectedProviderId) ?? catalogEntries[0],
    [catalogEntries, selectedProviderId],
  )

  const tierMatchSet = useMemo(() => {
    if (!activeTier) return null
    const tierMeta = ROUTING_TIERS.find(t => t.id === activeTier)
    if (!tierMeta) return null
    return new Set(
      catalogEntries
        .filter(entry => entry.capabilities.some(cap => tierMeta.capabilities.includes(cap)))
        .map(entry => entry.provider_name),
    )
  }, [activeTier, catalogEntries])

  const demoTokenSum = useMemo(
    () => Math.max(1, catalogEntries.reduce((sum, entry) => sum + entry.tokensRecorded, 0)),
    [catalogEntries],
  )

  const slotLabel = slots?.occupiedSlots != null && slots?.maximumConcurrentRequests
    ? `${slots.occupiedSlots}/${slots.maximumConcurrentRequests}`
    : '—'
  const meanLatencyLabel = inference?.meanRecordedLatencyMs != null
    ? `${Math.round(inference.meanRecordedLatencyMs)} ms`
    : '—'
  const animatePackets = !isShowcase || Boolean(demoPulse)

  return (
    <div className="providers-workspace">
      <header className="res-command-bar">
        <div className="res-bar-left">
          <div>
            <p className="eyebrow">Intelligence capacity &amp; cost boundary</p>
            <h1>Resources &amp; AI Providers</h1>
          </div>
          <span className="res-zero-pill"><i aria-hidden="true" /> $0.00 Zero-Cost Active</span>
        </div>

        <nav className="res-view-switch" aria-label="Resources workspace mode">
          <button
            type="button"
            className={`res-view-tab${view === 'routing' ? ' is-active' : ''}`}
            aria-pressed={view === 'routing'}
            onClick={() => setView('routing')}
          >
            Routing &amp; Capacity
          </button>
          <button
            type="button"
            className={`res-view-tab${view === 'config' ? ' is-active' : ''}`}
            aria-pressed={view === 'config'}
            onClick={() => setView('config')}
          >
            Operator Config
          </button>
        </nav>

        <div className="res-bar-right">
          <span className="res-metric-chip">Slots <strong>{slotLabel}</strong></span>
          <span className="res-metric-chip">Latency <strong>{meanLatencyLabel}</strong></span>
          <span className="res-metric-chip">Vol <strong>{totalTokens > 0 ? `${(totalTokens / 1000).toFixed(1)}k` : '—'}</strong></span>
          <SafeModelsLink to="/system" className="res-system-link">System Health →</SafeModelsLink>
        </div>
      </header>

      {view === 'routing' ? (
        <div className="res-workspace-grid">
          <div className="res-left-stage">
            <section className="res-flow-stage" aria-label="Intelligence routing flow diagram">
              <div className="res-flow-header">
                <div className="res-flow-header-title">
                  <ShieldCheck size={15} color="#a78bfa" />
                  <span>Zero-Cost Model Routing Topology</span>
                </div>
                <span className="res-flow-hint">
                  {activeTier
                    ? `Filtered by ${ROUTING_TIERS.find(t => t.id === activeTier)?.label} tier · Click again to reset`
                    : 'Click a request tier or provider module to inspect routing'}
                </span>
              </div>

              <div className="res-flow-svg-wrap">
                {!catalogEntries.length && !useShowcaseCatalog ? (
                  <div className="res-live-empty">
                    <ShieldCheck size={28} color="#a78bfa" />
                    <h3>No live provider profiles configured yet</h3>
                    <p>
                      {providers.error
                        ? providers.error
                        : runtime?.actorId
                          ? 'No provider profiles are saved for the current identity. Open Operator Config to add a free-tier profile or configure local DPAPI credentials.'
                          : 'Provider profiles require an authorized local model operator. Open Operator Config to select or configure the local model operator.'}
                    </p>
                    <button type="button" className="primary" onClick={() => setView('config')}>
                      Open Operator Config
                    </button>
                  </div>
                ) : (
                <svg className="res-flow-svg" viewBox="0 0 840 406" role="img" aria-label="Interactive zero-cost AI provider routing graph">
                  <defs>
                    <pattern id="resDotGrid" width="22" height="22" patternUnits="userSpaceOnUse">
                      <circle cx="1.5" cy="1.5" r="1" fill="rgba(255,255,255,0.06)" />
                    </pattern>
                    <radialGradient id="resRouterGlow" cx="50%" cy="50%" r="50%">
                      <stop offset="0%" stopColor="rgba(139,92,246,0.34)" />
                      <stop offset="65%" stopColor="rgba(52,211,153,0.08)" />
                      <stop offset="100%" stopColor="rgba(10,11,20,0)" />
                    </radialGradient>
                  </defs>

                  <rect width="840" height="406" fill="url(#resDotGrid)" pointerEvents="none" />
                  <circle cx="365" cy="205" r="120" fill="url(#resRouterGlow)" pointerEvents="none" />

                  {/* Tier -> Hub Curves */}
                  {ROUTING_TIERS.map(tier => {
                    const isLit = !activeTier || activeTier === tier.id
                    const pathD = `M 186 ${tier.y} C 254 ${tier.y}, 272 205, 326 205`
                    return (
                      <g key={`edge-${tier.id}`} pointerEvents="none">
                        <path
                          d={pathD}
                          fill="none"
                          stroke={isLit ? tier.color : 'rgba(255,255,255,0.14)'}
                          strokeWidth={isLit ? 2 : 1}
                          strokeOpacity={isLit ? 0.72 : 0.25}
                        />
                        {isLit && animatePackets && (
                          <circle r="3" fill={tier.color} className="res-flow-packet">
                            <animateMotion dur="2.5s" repeatCount="indefinite" path={pathD} />
                          </circle>
                        )}
                      </g>
                    )
                  })}

                  {/* Hub -> Provider Curves */}
                  {catalogEntries.slice(0, 5).map((entry, idx) => {
                    const count = Math.min(5, catalogEntries.length)
                    const gap = count <= 1 ? 0 : 300 / (count - 1)
                    const centerY = count === 1 ? 205 : 55 + idx * gap
                    const isHighlighted = (!activeTier || Boolean(tierMatchSet?.has(entry.provider_name)))
                      && (inspectedProvider?.provider_name === entry.provider_name || Boolean(activeTier))
                    const accent = stateAccent(entry.state)
                    const pathD = `M 404 205 C 458 205, 476 ${centerY}, 526 ${centerY}`
                    return (
                      <g key={`out-${entry.provider_name}`} pointerEvents="none">
                        <path
                          d={pathD}
                          fill="none"
                          stroke={isHighlighted ? accent : 'rgba(255,255,255,0.2)'}
                          strokeWidth={isHighlighted ? 2.1 : 1.1}
                          strokeOpacity={entry.state === 'local_offline' ? 0.24 : isHighlighted ? 0.84 : 0.32}
                          strokeDasharray={entry.state === 'local_offline' ? '4 4' : undefined}
                        />
                        {isHighlighted && entry.state !== 'local_offline' && animatePackets && (
                          <circle r="2.9" fill={accent} className="res-flow-packet">
                            <animateMotion dur="2.2s" begin={`${idx * 0.25}s`} repeatCount="indefinite" path={pathD} />
                          </circle>
                        )}
                      </g>
                    )
                  })}

                  {/* Request Tier Nodes (Left) */}
                  {ROUTING_TIERS.map(tier => {
                    const selectedTier = activeTier === tier.id
                    const dimmed = Boolean(activeTier && !selectedTier)
                    return (
                      <g
                        key={tier.id}
                        className={`res-svg-interactive${dimmed ? ' is-dimmed' : ''}`}
                        transform={`translate(22 ${tier.y - 26})`}
                        role="button"
                        tabIndex={0}
                        aria-label={`Filter routing tier ${tier.label}`}
                        onClick={() => setActiveTier(prev => (prev === tier.id ? null : tier.id))}
                        onKeyDown={event => {
                          if (event.key === 'Enter' || event.key === ' ') {
                            event.preventDefault()
                            setActiveTier(prev => (prev === tier.id ? null : tier.id))
                          }
                        }}
                      >
                        <rect width="164" height="52" rx="11" fill="rgba(16,18,30,0.94)" stroke={selectedTier ? tier.color : 'rgba(255,255,255,0.1)'} strokeWidth={selectedTier ? 1.6 : 1} />
                        <rect width="164" height="52" rx="11" fill="transparent" />
                        <circle cx="18" cy="26" r="5" fill={tier.color} />
                        <text x="32" y="23" fill="#eef0f6" fontSize="13" fontWeight="600" fontFamily="var(--font-sans)">{tier.label}</text>
                        <text x="32" y="38" fill="#8b8fa6" fontSize="10.5" fontFamily="var(--font-sans)">{tier.sub}</text>
                      </g>
                    )
                  })}

                  {/* Central Zero-Cost Model Router Prism Hub */}
                  <g pointerEvents="none">
                    <circle
                      cx="365"
                      cy="205"
                      r="46"
                      fill="none"
                      stroke="rgba(167,139,250,0.34)"
                      strokeWidth="1.2"
                      strokeDasharray="6 5"
                      className={animatePackets ? 'res-router-orbit' : undefined}
                    />
                    <circle cx="365" cy="205" r="36" fill="rgba(16,17,30,0.96)" stroke="#a78bfa" strokeWidth="1.6" />
                    <polygon points="365,181 384,193 384,217 365,229 346,217 346,193" fill="rgba(139,92,246,0.22)" stroke="#c4b5fd" strokeWidth="1.4" />
                    <polygon points="365,181 384,193 365,205 346,193" fill="rgba(52,211,153,0.22)" />
                    <text x="365" y="269" textAnchor="middle" fill="#e5e7eb" fontSize="12" fontWeight="650" fontFamily="var(--font-sans)">
                      Zero-Cost Router
                    </text>
                    <text x="365" y="284" textAnchor="middle" fill="#6ee7b7" fontSize="10.2" fontFamily="var(--font-mono)">
                      $0.00 Limit · Policy Guard
                    </text>
                  </g>

                  {/* Provider Modules (Right Column Inside Flow) */}
                  {catalogEntries.slice(0, 5).map((entry, idx) => {
                    const count = Math.min(5, catalogEntries.length)
                    const gap = count <= 1 ? 0 : 300 / (count - 1)
                    const centerY = count === 1 ? 205 : 55 + idx * gap
                    const isSelected = inspectedProvider?.provider_name === entry.provider_name
                    const dimmed = Boolean(activeTier && !tierMatchSet?.has(entry.provider_name))
                    const accent = stateAccent(entry.state)
                    const ringPct = entry.state === 'local_offline' ? 0 : Math.max(0, Math.min(100, entry.quotaRemainingPct))
                    const metricsText = entry.avgLatencyMs > 0 ? `${entry.avgLatencyMs} ms · ${entry.reliabilityPct}% rel` : 'Host offline · Local bound'
                    const shortModel = entry.selected_model.length > 29 ? `${entry.selected_model.slice(0, 27)}…` : entry.selected_model

                    return (
                      <g
                        key={entry.provider_name}
                        className={`res-svg-interactive${dimmed ? ' is-dimmed' : ''}`}
                        transform={`translate(526 ${centerY - 31})`}
                        role="button"
                        tabIndex={0}
                        aria-label={`Inspect provider ${entry.provider_name}`}
                        onClick={() => setSelectedProviderId(entry.provider_name)}
                        onKeyDown={event => {
                          if (event.key === 'Enter' || event.key === ' ') {
                            event.preventDefault()
                            setSelectedProviderId(entry.provider_name)
                          }
                        }}
                      >
                        <rect
                          width="292"
                          height="62"
                          rx="12"
                          fill={isSelected ? 'rgba(28, 28, 48, 0.98)' : 'rgba(15, 16, 28, 0.94)'}
                          stroke={isSelected ? '#a78bfa' : 'rgba(255,255,255,0.09)'}
                          strokeWidth={isSelected ? 1.8 : 1}
                        />
                        <rect width="292" height="62" rx="12" fill="transparent" />
                        <circle cx="17" cy="21" r="4" fill={accent} />
                        <text x="27" y="24" fill="#eef0f6" fontSize="12.5" fontWeight="600" fontFamily="var(--font-sans)">
                          {entry.provider_name}
                        </text>
                        <text x="16" y="40" fill="#a78bfa" fontSize="10.2" fontFamily="var(--font-mono)">
                          {shortModel}
                        </text>
                        <text x="16" y="54" fill="#8b8fa6" fontSize="9.8" fontFamily="var(--font-sans)">
                          {metricsText}
                        </text>

                        {/* Circular Allowance Ring Gauge */}
                        <g transform="translate(260 31)">
                          <circle r="19" fill="none" stroke="rgba(255,255,255,0.09)" strokeWidth="3.8" />
                          <circle
                            r="19"
                            fill="none"
                            stroke={accent}
                            strokeWidth="3.8"
                            strokeLinecap="round"
                            pathLength="100"
                            strokeDasharray={`${ringPct} 100`}
                            transform="rotate(-90)"
                          />
                          <text x="0" y="3.5" textAnchor="middle" fill="#eef0f6" fontSize="9.5" fontWeight="700" fontFamily="var(--font-mono)">
                            {entry.state === 'local_offline' ? 'OFF' : `${ringPct}%`}
                          </text>
                        </g>
                      </g>
                    )
                  })}
                </svg>
                )}
              </div>
            </section>

            {/* Bottom Twin Balance Strip */}
            <section className="res-bottom-strip" aria-label="Capacity and token distribution summary">
              <div className="res-balance-card">
                <div className="res-balance-head">
                  <span>Recorded Token Share {useShowcaseCatalog ? '(Showcase)' : '(Measured)'}</span>
                  <strong>{totalTokens > 0 ? `${(totalTokens / 1000).toFixed(1)}k tokens` : 'Unmeasured'}</strong>
                </div>
                <div className="res-seg-track" aria-hidden="true">
                  {catalogEntries.filter(e => e.tokensRecorded > 0).map(entry => (
                    <div
                      key={entry.provider_name}
                      className="res-seg-piece"
                      style={{
                        width: `${Math.max(4, Math.round((entry.tokensRecorded / demoTokenSum) * 100))}%`,
                        background: stateAccent(entry.state),
                      }}
                    />
                  ))}
                </div>
                <div className="res-balance-foot">
                  <span>{totalTokens > 0 ? `${inference?.recordedInputTokens ?? 0} in / ${inference?.recordedOutputTokens ?? 0} out` : 'Zero metered billing'}</span>
                  <span>{catalogEntries[0]?.provider_name ?? 'No primary'}: {catalogEntries[0]?.tokensRecorded.toLocaleString() ?? 0} tok</span>
                </div>
              </div>

              <div className="res-balance-card">
                <div className="res-balance-head">
                  <span>Queue Concurrency &amp; Latency Balance</span>
                  <strong>{slotLabel} Slots</strong>
                </div>
                <div className="res-eq-bars" aria-hidden="true">
                  {Array.from({ length: 24 }).map((_, i) => {
                    const activeThreshold = slots?.occupiedSlots != null && slots?.maximumConcurrentRequests
                      ? Math.max(4, Math.round((slots.occupiedSlots / slots.maximumConcurrentRequests) * 24))
                      : 0
                    return <span key={i} className={`res-eq-bar${i < activeThreshold ? ' is-lit' : ''}`} />
                  })}
                </div>
                <div className="res-balance-foot">
                  <span>{slots?.status === 'available' ? 'Bounded worker queue nominal' : slots?.status ?? 'Capacity unconfirmed'}</span>
                  <span>$0.00 / mo hard ceiling</span>
                </div>
              </div>
            </section>
          </div>

          {/* Right Contextual Provider & Quota Inspector */}
          <aside className="res-inspector" aria-label="Provider and quota inspector">
            <div className="res-inspector-label">
              <span>Provider &amp; Quota Inspector</span>
              <span>{useShowcaseCatalog ? 'Demo Telemetry' : 'Live State'}</span>
            </div>

            {inspectedProvider ? (
              <>
                <div className="res-insp-hero">
                  <div className="res-insp-title-wrap">
                    <div className="res-insp-emblem">{integrationEmblem(inspectedProvider.integration)}</div>
                    <div style={{ minWidth: 0 }}>
                      <h2>{inspectedProvider.provider_name}</h2>
                      <div className="res-insp-model">{inspectedProvider.selected_model}</div>
                    </div>
                  </div>
                  <Status value={inspectedProvider.state === 'ready' ? 'ready' : inspectedProvider.state === 'standby' ? 'paused' : 'offline'} />
                </div>

                <div className="res-quota-panel">
                  <div className="res-quota-meta-row">
                    <span>Free-Tier Allowance</span>
                    <span>{inspectedProvider.resetWindow}</span>
                  </div>
                  <div className="res-quota-big">{inspectedProvider.quotaLabel}</div>
                  <div className="res-quota-track" aria-hidden="true">
                    <div className="res-quota-fill" style={{ width: `${inspectedProvider.quotaRemainingPct}%` }} />
                  </div>
                </div>

                <div className="res-telemetry-arcs">
                  <SemiGaugeArc
                    title="Mean Latency"
                    valueText={inspectedProvider.avgLatencyMs ? `${inspectedProvider.avgLatencyMs} ms` : 'Offline'}
                    sub={inspectedProvider.avgLatencyMs ? 'Recorded avg' : 'Host unreachable'}
                    pct={inspectedProvider.avgLatencyMs ? Math.max(12, Math.min(100, Math.round(100 - inspectedProvider.avgLatencyMs / 15))) : 0}
                    color="#a78bfa"
                  />
                  <SemiGaugeArc
                    title="Reliability"
                    valueText={inspectedProvider.reliabilityPct ? `${inspectedProvider.reliabilityPct}%` : '—'}
                    sub={inspectedProvider.reliabilityPct ? 'Success rate' : 'No executions'}
                    pct={inspectedProvider.reliabilityPct}
                    color="#34d399"
                  />
                </div>

                <div>
                  <div className="res-inspector-label" style={{ marginBottom: 6 }}>
                    <span>Assigned Capabilities</span>
                    <span>{inspectedProvider.capabilities.length} routes</span>
                  </div>
                  <div className="res-cap-pills">
                    {inspectedProvider.capabilities.map(cap => <span key={cap}>{cap.replaceAll('_', ' ')}</span>)}
                  </div>
                </div>

                <div className="res-kv-block">
                  <div className="res-kv-row"><span>Role</span><strong>{inspectedProvider.role}</strong></div>
                  <div className="res-kv-row"><span>{useShowcaseCatalog ? 'Token volume' : 'System 24h tokens'}</span><strong>{inspectedProvider.tokensRecorded > 0 ? inspectedProvider.tokensRecorded.toLocaleString() : 'Unmeasured'}</strong></div>
                  <div className="res-kv-row"><span>Cost cap</span><strong>{inspectedProvider.costCeiling}</strong></div>
                </div>
              </>
            ) : (
              <div className="res-insp-empty">
                <p className="muted" style={{ margin: 0, fontSize: '0.8rem', lineHeight: 1.5 }}>
                  {useShowcaseCatalog
                    ? 'Select a provider node from the routing canvas.'
                    : 'No live provider profile is currently loaded for inspection. Live slot and latency telemetry above still reflects authoritative system status.'}
                </p>
              </div>
            )}

            <button type="button" className="res-config-cta" onClick={() => setView('config')}>
              <span>Open Operator &amp; Acceptance Config</span>
              <ArrowRight size={14} />
            </button>
          </aside>
        </div>
      ) : (
        <div className="res-config-scroll">
          {providers.data && (
            <section className="resource-kpi-strip" aria-label="Resource and cost enforcement summary">
              <div className="resource-kpi-card">
                <span>Execution mode</span>
                <strong>{providers.data.execution_mode.replaceAll('_', ' ')}</strong>
                <small>Zero-cost boundary active</small>
              </div>
              <div className="resource-kpi-card">
                <span>Cloud execution</span>
                <strong>{providers.data.cloud_execution_enabled ? 'Activated' : 'Inactive'}</strong>
                <small>Requires explicit owner approval</small>
              </div>
              <div className="resource-kpi-card">
                <span>Configured profiles</span>
                <strong>{providers.data.profiles.length}</strong>
                <small>{providers.data.profiles.filter(p => p.enabled).length} enabled</small>
              </div>
              <div className="resource-kpi-card">
                <span>Live quota telemetry</span>
                <strong>{acceptance?.quota_observation ? 'Measured' : 'Unavailable'}</strong>
                <small>{acceptance?.quota_observation ? `RPD rem: ${acceptance.quota_observation.rpd_remaining}` : 'Reported on executed requests'}</small>
              </div>
            </section>
          )}

          <ProviderSettings/>
        </div>
      )}
    </div>
  )
}
