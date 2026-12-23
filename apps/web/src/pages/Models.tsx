import { LocalQualificationReview } from './LocalQualificationReview'
import { BenchmarkHistory } from './BenchmarkHistory'
import { LiveScreeningApproval } from './LiveScreeningApproval'
import { ManualModelTestHistory } from './ManualModelTestHistory'
import { LiveScreeningHistory } from './LiveScreeningHistory'
import { ScreeningBenchmarks } from './ScreeningBenchmarks'
import { useEffect, useMemo, useState, type FormEvent, type ReactNode } from 'react'
import { Link, useInRouterContext } from 'react-router-dom'
import { ArrowRight, Cpu, Layers, Server, ShieldCheck, Sparkles, Zap } from 'lucide-react'
import { hostedResources } from '../api/resourcesSession'
import { showcaseProvidersCatalog, type ShowcaseProviderCatalogEntry } from '../api/showcase'
import { Status } from '../components/Status'
import { useAppStore } from '../state/AppStore'
import { textCapabilities } from '../state/useProviderConfigurationState'
import '../styles/providers.css'

type RoutingTierId = 'chat' | 'code' | 'reasoning' | 'edge'

type ProviderCatalogEntry = Omit<ShowcaseProviderCatalogEntry,
  'integration' | 'state' | 'avgLatencyMs' | 'reliabilityPct' | 'tokensRecorded' | 'costCeiling' | 'quotaRemainingPct'
> & {
  integration: string
  state: string
  avgLatencyMs: number | null
  reliabilityPct: number | null
  tokensRecorded: number | null
  quotaRemainingPct: number | null
  lastSuccessfulTest?: string
  costCeiling?: string
}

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

function stateAccent(state: string) {
  if (state === 'ready') return '#34d399'
  if (state === 'standby') return '#fbbf24'
  return '#64748b'
}

export function Models() {
  const { providers, runtime, system, demoPulse } = useAppStore()
  const { setActive } = providers
  const isShowcase = Boolean(import.meta.env?.VITE_SHOWCASE)
  const [view, setView] = useState<'routing' | 'config'>(() => (hostedResources || (!isShowcase && Boolean(providers.data)) ? 'config' : 'routing'))
  const [selection, setSelection] = useState('')
  const [activeTier, setActiveTier] = useState<RoutingTierId | null>(null)
  const [selectedProviderId, setSelectedProviderId] = useState(isShowcase ? (showcaseProvidersCatalog[0]?.provider_name ?? '') : '')
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')

  useEffect(() => { setActive(true); return () => setActive(false) }, [setActive])

  const selected = providers.data?.profiles.find(profile => profile.provider_name === selection)
    ?? providers.data?.removed_profiles?.find(profile => profile.provider_name === selection)
  const acceptance = providers.acceptance
  const preparedProfile = providers.data?.profiles.find(profile => profile.provider_name === acceptance?.plan.provider_name)
  const canSendAcceptance = Boolean(
    acceptance && ['prepared', 'approved'].includes(acceptance.status)
    && preparedProfile && !preparedProfile.enabled && preparedProfile.revision === acceptance.plan.profile_revision
    && !providers.data?.cloud_execution_enabled,
  )

  async function signIn(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const input = event.currentTarget.elements.namedItem('operator_token') as HTMLInputElement
    const token = input.value
    input.value = ''
    setBusy(true); setMessage('')
    try { await providers.signInHosted(token) }
    catch { setMessage('Resources sign-in failed. Verify the operator token and session availability.') }
    finally { setBusy(false) }
  }

  async function setup() {
    setBusy(true); setMessage('')
    try { await providers.configureOperator(); setMessage('Local model operator selected. This identity can configure providers.') }
    catch { setMessage('Operator setup failed. Existing denials and inactive identities are preserved.') }
    finally { setBusy(false) }
  }

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = event.currentTarget
    const fields = new FormData(form)
    const integration = selected?.integration ?? String(fields.get('integration'))
    const name = String(fields.get('provider_name') || integration)
    const removeCredential = fields.get('clear_credential') === 'on'
    const keyInput = form.elements.namedItem('api_key') as HTMLInputElement
    keyInput.value = ''
    setBusy(true); setMessage('')
    try {
      const evidence = fields.get('allowance') as File | null
      if (evidence && evidence.size > 65536) throw new Error('Oversized evidence')
      const apiKey = fields.get('api_key')?.toString() ?? ''
      await providers.saveProvider({
        provider_name: name,
        integration,
        selected_model: fields.get('selected_model'),
        priority: Number(fields.get('priority')),
        model_assignments: Object.fromEntries(textCapabilities.flatMap(capability => {
          const model = fields.get(capability)?.toString().trim()
          return model ? [[capability, model]] : []
        })),
        enabled: !removeCredential && fields.get('enabled') === 'on',
        clear_credential: removeCredential,
        expected_revision: selected?.revision ?? 0,
        ...(apiKey ? { api_key: apiKey } : {}),
        allowance: evidence?.size ? JSON.parse(await evidence.text()) : null,
      })
      setSelection(name)
      setMessage(hostedResources ? 'Provider saved.' : 'Provider saved. Restart local services after configuration changes.')
    } catch {
      setMessage('Provider was not saved. Check the current revision, model, protected credential and verified nonbillable allowance, then refresh and retry.')
    } finally { setBusy(false) }
  }

  async function onboard(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = event.currentTarget
    const fields = new FormData(form)
    const apiKey = String(fields.get('api_key') ?? '')
    form.reset()
    setBusy(true); setMessage('')
    try {
      const profile = await providers.onboardProvider({
        integration: selected?.integration ?? String(fields.get('integration')),
        ...(apiKey ? { api_key: apiKey } : {}),
        ...(selected ? { provider_name: selected.provider_name, expected_revision: selected.revision } : {}),
      })
      setSelection(profile.provider_name)
      setMessage('Provider saved. Model discovery is queued.')
    } catch {
      setMessage('Provider was not saved. Check the API key format, protected storage and saved profile, then retry.')
    } finally { setBusy(false) }
  }

  async function manage(action: 'disable' | 'remove_credential' | 'remove') {
    if (!selected) return
    setBusy(true); setMessage('')
    try {
      await providers.manageProvider(selected, action)
      if (action === 'remove') {
        setSelection('')
        setMessage('Provider removed. Its benchmark and audit history are retained.')
      } else {
        setMessage(action === 'disable' ? 'Provider disabled.' : 'Provider credential removed.')
      }
    } catch {
      setMessage('Provider settings changed or access expired. Refresh providers and retry.')
    } finally { setBusy(false) }
  }

  async function checkMetadata(name: string, revision: number) {
    setBusy(true); setMessage('')
    try { await providers.checkMetadata(name, revision) }
    catch { setMessage('Model metadata could not be checked. Refresh the current profile and verify operator access.') }
    finally { setBusy(false) }
  }

  async function prepareAcceptance(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = event.currentTarget
    const file = new FormData(form).get('account_evidence') as File | null
    ;(form.elements.namedItem('account_evidence') as HTMLInputElement).value = ''
    setBusy(true); setMessage('')
    try {
      if (!selected || !file?.size || file.size > 32768) throw new Error('Current account evidence is required')
      const raw = await file.text()
      if (/"(?:api_key|access_token|refresh_token|authorization)"\s*:/i.test(raw) || /\bgsk_[A-Za-z0-9]{8,}/.test(raw)) throw new Error('Keep keys out of evidence')
      await providers.prepareGroqAcceptance({ provider_name: selected.provider_name, expected_revision: selected.revision, account_evidence: JSON.parse(raw) })
      setMessage('Acceptance prepared. Review the exact request and approve separately to send it.')
    } catch {
      setMessage('Acceptance was not prepared. Verify the current Personal Free account evidence, key association, model limits and saved profile revision.')
    } finally { setBusy(false) }
  }

  async function approveAcceptance() {
    if (!acceptance || !canSendAcceptance) return
    if (Date.now() >= Date.parse(acceptance.plan.expires_at)) {
      setMessage('Acceptance expired. Prepare current account evidence and review its new plan before approving.')
      return
    }
    setBusy(true); setMessage('')
    try {
      await providers.approveAndExecuteGroqAcceptance(acceptance.id, acceptance.plan_hash)
      setMessage('Acceptance result recorded. This action does not enable ongoing inference.')
    } catch {
      setMessage('Acceptance did not complete. Refresh its recorded result before taking further action; uncertain requests are never replayed automatically.')
    } finally { setBusy(false) }
  }

  async function refreshAcceptance() {
    if (!acceptance) return
    setBusy(true)
    try { await providers.refreshGroqAcceptance(acceptance.id) }
    catch { setMessage('Acceptance result could not be refreshed. Verify operator access.') }
    finally { setBusy(false) }
  }

  const inference = system?.autonomousWorker?.inferenceMetrics
  const slots = system?.inferenceCapacity
  const totalTokens = (inference?.recordedInputTokens ?? 0) + (inference?.recordedOutputTokens ?? 0)
  const useShowcaseCatalog = isShowcase
  const { manualTestRuns, refreshManualTestHistory } = providers
  const hasProfiles = Boolean(providers.data?.profiles.length)

  useEffect(() => {
    if (view === 'routing' && !isShowcase && !hostedResources && hasProfiles) {
      void refreshManualTestHistory?.().catch(() => { /* Measurements stay unavailable. */ })
    }
  }, [hasProfiles, isShowcase, refreshManualTestHistory, view])

  const catalogEntries = useMemo<ProviderCatalogEntry[]>(() => {
    if (!useShowcaseCatalog) {
      return (providers.data?.profiles ?? []).map(profile => {
        const matchesAcceptance = profile.integration === 'groq'
          && acceptance?.plan.provider_name === profile.provider_name
          && acceptance.plan.profile_revision === profile.revision
          && acceptance.plan.evidence.model === profile.selected_model ? acceptance : null
        const obs = matchesAcceptance?.quota_observation
        const limitRpd = matchesAcceptance?.plan.evidence.limits.rpd ?? 0
        const quotaRemainingPct = obs && limitRpd > 0
          ? Math.min(100, Math.max(0, Math.round((obs.rpd_remaining / limitRpd) * 100)))
          : null
        const tests = (manualTestRuns ?? []).filter(run => run.provider_name === profile.provider_name
          && run.integration === profile.integration && run.model === profile.selected_model)
        const completed = tests.filter(run => run.status === 'completed')
        const observed = completed.length + tests.filter(run => run.status === 'failed').length
        const latencies = completed.flatMap(run => run.measurement ? [run.measurement.latency_ms] : [])
        const tokens = tests.flatMap(run => [run.measurement?.input_tokens, run.measurement?.output_tokens])
          .filter((value): value is number => value != null)
        const lastSuccessfulTest = completed.flatMap(run => run.finished_at ? [run.finished_at] : [])
          .sort((left, right) => Date.parse(right) - Date.parse(left))[0]
        return {
          provider_name: profile.provider_name,
          integration: profile.integration,
          selected_model: profile.selected_model,
          role: profile.enabled ? 'Enabled in configuration' : 'Disabled in configuration',
          state: profile.state,
          quotaLabel: obs
            ? `${obs.rpd_remaining}${limitRpd > 0 ? ` / ${limitRpd}` : ''} RPD remaining when measured`
            : 'Measured after executed requests',
          quotaRemainingPct,
          resetWindow: obs?.rpd_resets_at ?? 'Unmeasured until live request',
          avgLatencyMs: latencies.length ? Math.round(latencies.reduce((sum, value) => sum + value, 0) / latencies.length) : null,
          reliabilityPct: observed ? Math.round(completed.length / observed * 100) : null,
          tokensRecorded: tokens.length ? tokens.reduce((sum, value) => sum + value, 0) : null,
          lastSuccessfulTest,
          capabilities: Object.keys(profile.model_assignments),
        }
      })
    }
    return showcaseProvidersCatalog
  }, [useShowcaseCatalog, providers.data, acceptance, manualTestRuns])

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
    () => Math.max(1, catalogEntries.reduce((sum, entry) => sum + (entry.tokensRecorded ?? 0), 0)),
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
          <span className="res-zero-pill"><i aria-hidden="true" /> {hostedResources ? '$0 paid ceiling per smoke request' : useShowcaseCatalog ? '$0.00 Zero-Cost Active' : '$0 paid inference ceiling'}</span>
        </div>

        {!hostedResources && <nav className="res-view-switch" aria-label="Resources workspace mode">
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
        </nav>}

        {!hostedResources && <div className="res-bar-right">
          <span className="res-metric-chip">Slots <strong>{slotLabel}</strong></span>
          <span className="res-metric-chip">Latency <strong>{meanLatencyLabel}</strong></span>
          <span className="res-metric-chip">Vol <strong>{totalTokens > 0 ? `${(totalTokens / 1000).toFixed(1)}k` : '—'}</strong></span>
          <SafeModelsLink to="/system" className="res-system-link">System Health →</SafeModelsLink>
        </div>}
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
                    const ringPct = entry.state === 'local_offline' ? 0 : Math.max(0, Math.min(100, entry.quotaRemainingPct ?? 0))
                    const metricsText = useShowcaseCatalog
                      ? ((entry.avgLatencyMs ?? 0) > 0 ? `${entry.avgLatencyMs} ms · ${entry.reliabilityPct}% rel` : 'Host offline · Local bound')
                      : entry.state.replaceAll('_', ' ')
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
                            {entry.state === 'local_offline' ? 'OFF' : entry.quotaRemainingPct == null ? '—' : `${ringPct}%`}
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
                  <span>{useShowcaseCatalog ? 'Recorded Token Share (Showcase)' : 'Fleet Tokens'}</span>
                  <strong>{totalTokens > 0 ? `${(totalTokens / 1000).toFixed(1)}k tokens` : 'Unmeasured'}</strong>
                </div>
                {useShowcaseCatalog && <div className="res-seg-track" aria-hidden="true">
                  {catalogEntries.filter(e => (e.tokensRecorded ?? 0) > 0).map(entry => (
                    <div
                      key={entry.provider_name}
                      className="res-seg-piece"
                      style={{
                        width: `${Math.max(4, Math.round(((entry.tokensRecorded ?? 0) / demoTokenSum) * 100))}%`,
                        background: stateAccent(entry.state),
                      }}
                    />
                  ))}
                </div>}
                <div className="res-balance-foot">
                  <span>{totalTokens > 0 ? `${inference?.recordedInputTokens ?? 0} in / ${inference?.recordedOutputTokens ?? 0} out` : useShowcaseCatalog ? 'Zero metered billing' : 'No recorded usage'}</span>
                  {useShowcaseCatalog && <span>{catalogEntries[0]?.provider_name ?? 'No primary'}: {catalogEntries[0]?.tokensRecorded?.toLocaleString() ?? 0} tok</span>}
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
                  <span>{useShowcaseCatalog ? '$0.00 / mo hard ceiling' : '$0 paid inference ceiling'}</span>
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
                  <Status value={useShowcaseCatalog
                    ? (inspectedProvider.state === 'ready' ? 'ready' : inspectedProvider.state === 'standby' ? 'paused' : 'offline')
                    : inspectedProvider.state} />
                </div>

                <div className="res-quota-panel">
                  <div className="res-quota-meta-row">
                    <span>Free-Tier Allowance</span>
                    <span>{inspectedProvider.resetWindow}</span>
                  </div>
                  <div className="res-quota-big">{inspectedProvider.quotaLabel}</div>
                  <div className="res-quota-track" aria-hidden="true">
                    <div className="res-quota-fill" style={{ width: `${inspectedProvider.quotaRemainingPct ?? 0}%` }} />
                  </div>
                </div>

                <div className="res-telemetry-arcs">
                  <SemiGaugeArc
                    title="Mean Latency"
                    valueText={useShowcaseCatalog && !inspectedProvider.avgLatencyMs ? 'Offline' : inspectedProvider.avgLatencyMs == null ? 'Unmeasured' : `${inspectedProvider.avgLatencyMs} ms`}
                    sub={useShowcaseCatalog ? (inspectedProvider.avgLatencyMs ? 'Recorded avg' : 'Host unreachable') : 'Successful manual tests'}
                    pct={inspectedProvider.avgLatencyMs != null && (!useShowcaseCatalog || inspectedProvider.avgLatencyMs > 0) ? Math.max(12, Math.min(100, Math.round(100 - inspectedProvider.avgLatencyMs / 15))) : 0}
                    color="#a78bfa"
                  />
                  <SemiGaugeArc
                    title="Reliability"
                    valueText={inspectedProvider.reliabilityPct == null || (useShowcaseCatalog && !inspectedProvider.reliabilityPct) ? '—' : `${inspectedProvider.reliabilityPct}%`}
                    sub={useShowcaseCatalog ? (inspectedProvider.reliabilityPct ? 'Success rate' : 'No executions') : 'Manual test success rate'}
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
                  <div className="res-kv-row"><span>{useShowcaseCatalog ? 'Token volume' : 'Reported manual test tokens'}</span><strong>{useShowcaseCatalog && !inspectedProvider.tokensRecorded ? 'Unmeasured' : inspectedProvider.tokensRecorded?.toLocaleString() ?? 'Unmeasured'}</strong></div>
                  {useShowcaseCatalog ? <div className="res-kv-row"><span>Cost cap</span><strong>{inspectedProvider.costCeiling}</strong></div>
                    : <div className="res-kv-row"><span>Last successful manual test</span><strong>{inspectedProvider.lastSuccessfulTest
                      ? <time dateTime={inspectedProvider.lastSuccessfulTest}>{new Date(inspectedProvider.lastSuccessfulTest).toLocaleString()}</time>
                      : 'No successful test recorded'}</strong></div>}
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

          <div className="res-config-grid">
            <div className="res-config-col">
              <section className="panel" aria-label="Model operator">
                {hostedResources ? (
                  <>
                    <h2>Resources sign-in</h2>
                    {providers.hostedActorId ? (
                      <div className="res-btn-row">
                        <button type="button" onClick={() => { providers.signOutHosted(); setMessage('') }}>Sign out</button>
                        <button className="secondary" disabled={providers.loading} onClick={() => void providers.refreshProviders()}>Refresh providers</button>
                      </div>
                    ) : (
                      <form onSubmit={event => void signIn(event)}>
                        <label>Resources operator token<input name="operator_token" type="password" autoComplete="off" required maxLength={128} /></label>
                        <button disabled={busy} type="submit">Sign in</button>
                      </form>
                    )}
                  </>
                ) : (
                  <>
                    <h2>Local model operator</h2>
                    <p>Provider setup uses a dedicated permission. It does not grant task execution or activate inference.</p>
                    <p>Selected identity: <strong>{runtime.actorId || 'None'}</strong></p>
                    <div className="res-btn-row">
                      <button disabled={busy} onClick={() => void setup()}>Configure and select model operator</button>
                      <button className="secondary" disabled={providers.loading || !runtime.actorId} onClick={() => void providers.refreshProviders()}>Refresh providers</button>
                    </div>
                  </>
                )}
                {providers.error && <p role="alert">{providers.error}</p>}
                {message && <p role="status">{message}</p>}
              </section>

              {providers.data && (
                <>
                  <section className="panel" aria-label="Execution configuration">
                    <h2>Execution configuration</h2>
                    <p>Mode: {providers.data.execution_mode}. Hosted execution: {providers.data.cloud_execution_enabled ? 'activated' : 'inactive'}.</p>
                    <p>Credential storage: {providers.data.credential_storage === 'temporary_encrypted' ? 'Temporary server-side encryption' : providers.data.credential_storage === 'persistent_encrypted' ? 'Persistent server-side encryption' : providers.data.credential_storage === 'windows_dpapi' ? 'Windows user-bound encryption' : 'unavailable on this platform'}.</p>
                    {providers.data.credential_expires_at && <p>Credential session expires {new Date(providers.data.credential_expires_at).toLocaleString()}.</p>}
                    <p>Saving settings makes no inference requests. Account quota and a free label do not establish nonbillable eligibility.</p>
                  </section>

                  <section className="panel" aria-label="Saved providers">
                    <h2>Saved providers</h2>
                    {providers.data.profiles.length === 0 && <p>No providers configured.</p>}
                    {providers.data.profiles.map(profile => {
                      const integration = providers.data?.integrations?.find(item => item.id === profile.integration)
                      const check = integration?.metadata_check
                      const onboarding = providers.data?.onboarding?.[profile.provider_name]
                      const metadata = providers.metadata?.provider_name === profile.provider_name
                        ? providers.metadata : onboarding?.catalog
                      return (
                      <article className="res-saved-card" key={profile.provider_name}>
                        <h3>{profile.provider_name}</h3>
                        <p>{integration?.label ?? profile.integration} · {profile.selected_model || 'No model selected'} · {profile.state.replaceAll('_', ' ')} · Credential {profile.credential_configured ? 'stored' : 'missing'}</p>
                        {integration && !integration.inference_supported && <p>
                          {integration.manual_test_supported ? 'Individual model tests available with verified no-cost account evidence.' : 'Hosted inference unavailable for this integration.'}
                        </p>}
                        {check === 'unavailable' && <p>Connection and model discovery checks unavailable.</p>}
                        {onboarding?.status === 'queued' && <p role="status">Model discovery queued.</p>}
                        {onboarding?.status === 'discovering' && <p role="status">Discovering models.</p>}
                        {onboarding?.last_checked_at && <p>Last catalog check {new Date(onboarding.last_checked_at).toLocaleString()}.</p>}
                        {onboarding?.blocker === 'credential_unavailable' && <p>Replace the credential to resume discovery.</p>}
                        {onboarding?.blocker === 'permission_revoked' && <p>Save this profile as an authorized model operator to resume discovery.</p>}
                        {profile.credential_fingerprint && <p>Stored credential SHA-256 (for matching verified evidence): <code>{profile.credential_fingerprint}</code></p>}
                        <div className="res-btn-row">
                          <button className="secondary" onClick={() => { setSelection(profile.provider_name); setMessage('') }}>Edit {profile.provider_name}</button>
                          {check && check !== 'unavailable' && (
                            <button className="secondary" disabled={busy || (check === 'credentialed' && !profile.credential_configured)} onClick={() => void checkMetadata(profile.provider_name, profile.revision)}>
                              {check === 'public_catalog' ? 'Browse ' + integration?.label + ' public models' : 'Check ' + integration?.label + ' model access'}
                            </button>
                          )}
                        </div>
                        {metadata && (
                          <>
                            <p role="status">
                              {metadata.state === 'catalog_confirmed' ? 'Model catalog available' : metadata.state.replaceAll('_', ' ')}. {onboarding?.blocker === 'verified_evidence_required' && !profile.enabled ? 'Current verified account and model evidence is required before hosted qualification.' : ''}
                            </p>
                            {metadata.state === 'authentication_failed' && <p>
                              {integration?.label ?? profile.integration} rejected the saved credential. Check its model access or replace it.
                            </p>}
                            {metadata.state === 'rate_limited' && <p>
                              {integration?.label ?? profile.integration} rate-limited the metadata request. JARVIS will retry scheduled checks after a delay.
                            </p>}
                            {metadata.state === 'invalid_catalog' && <p>
                              {integration?.label ?? profile.integration} returned a catalog that Resources could not validate.
                            </p>}
                            {metadata.state === 'unavailable' && <p>
                              Check {integration?.label ?? profile.integration} availability and try the metadata check again.
                            </p>}
                            {typeof metadata.credential_authenticated === 'boolean' && (
                              <p>Credential authentication: {metadata.credential_authenticated ? 'verified' : 'failed'}.</p>
                            )}
                            {typeof metadata.provider_key_usage_usd === 'number' && (
                              <p>Provider-reported key usage: {new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD', maximumFractionDigits: 6 }).format(metadata.provider_key_usage_usd)}.</p>
                            )}
                            {metadata.openrouter_daily_quota && (
                              <p>
                                Provider-reported daily free requests: {metadata.openrouter_daily_quota.remaining} remaining of {metadata.openrouter_daily_quota.limit}.
                                {' '}Observed {new Date(metadata.openrouter_daily_quota.observed_at).toLocaleString(undefined, { timeZone: 'UTC', timeZoneName: 'short' })}. Separate billing and upstream key checks still apply.
                              </p>
                            )}
                            {metadata.models.length > 0 && (
                              <details>
                                <summary>Discovered models ({metadata.models.length})</summary>
                                <ul>{metadata.models.map(model => <li key={model}><code>{model}</code></li>)}</ul>
                              </details>
                            )}
                          </>
                        )}
                      </article>
                      )
                    })}
                    <button className="secondary" onClick={() => { setSelection(''); setMessage('') }}>Add provider</button>
                    {Boolean(providers.data.removed_profiles?.length) && <details>
                      <summary>Removed providers</summary>
                      {providers.data.removed_profiles?.map(profile => (
                        <button className="secondary" type="button" key={profile.provider_name}
                          onClick={() => { setSelection(profile.provider_name); setMessage('') }}>
                          Restore {profile.provider_name}
                        </button>
                      ))}
                    </details>}
                  </section>
                </>
              )}
            </div>

            {!providers.data && (
              <div className="res-config-col">
                <section className="panel" aria-label="Zero-cost and credential boundary">
                  <h2>Zero-Cost &amp; Credential Boundary</h2>
                  <p><strong>Cost limit:</strong> {hostedResources ? 'One explicitly approved Groq smoke request with a $0 paid ceiling.' : useShowcaseCatalog ? '$0.00 / mo hard enforcement' : '$0 paid ceiling for approved inference.'}</p>
                  <p><strong>Credential storage:</strong> {hostedResources ? 'The authenticated Resources service encrypts saved provider credentials.' : 'The local host protects provider keys with Windows DPAPI.'}</p>
                  <p><strong>Activation safety:</strong> Saving a provider profile never triggers inference. Hosted execution stays inactive until independently verified free-tier evidence and explicit approval of the exact one-request plan.</p>
                </section>
              </div>
            )}

            {providers.data && (
              <div className="res-config-col">
                {import.meta.env?.VITE_RESOURCES_HOSTED !== '1' && (
                  <LocalQualificationReview key={runtime.actorId} actorId={runtime.actorId} />
                )}
                <section className="panel" aria-label="Provider settings">
                  <h2>{selected ? `${selected.removed ? 'Restore' : 'Edit'} ${selected.provider_name}` : 'Add provider'}</h2>
                  {(!selected || providers.data.integrations.find(item => item.id === selected.integration)?.metadata_check !== 'unavailable') && (
                    <form key={selection} onSubmit={event => void onboard(event)}>
                      <label>Provider<select name="integration" defaultValue={selected?.integration} disabled={Boolean(selected)} required>
                        {!selected && <option value="">Select a provider</option>}
                        {providers.data.integrations.filter(item => item.metadata_check !== 'unavailable').map(item => <option key={item.id} value={item.id}>{item.label}</option>)}
                      </select></label>
                      <label>API key<input name="api_key" type="password" autoComplete="new-password" maxLength={4096} required={!selected?.credential_configured} placeholder={selected?.credential_configured ? 'Leave blank to use stored key' : undefined} /></label>
                      <button disabled={busy || providers.data.credential_storage === 'unavailable'} type="submit">Save</button>
                    </form>
                  )}
                  {selected && !selected.removed && <div className="res-btn-row">
                    <button className="secondary" disabled={busy || (!selected.enabled && !providers.data.onboarding?.[selected.provider_name])} type="button" onClick={() => void manage('disable')}>Disable provider</button>
                    <button className="secondary" disabled={busy || !selected.credential_configured} type="button" onClick={() => void manage('remove_credential')}>Remove credential</button>
                    <button className="secondary" disabled={busy} type="button" onClick={() => void manage('remove')}>Remove provider</button>
                  </div>}
                  <details key={selection}>
                    <summary>Advanced settings</summary>
                  <form onSubmit={event => void save(event)}>
                    <label>Integration<select name="integration" defaultValue={selected?.integration ?? 'groq'} disabled={Boolean(selected)}>{providers.data.integrations?.map(item => <option key={item.id} value={item.id}>{item.label}</option>)}</select></label>
                    <label>Profile name<input name="provider_name" pattern={'[A-Za-z0-9_\\-]+'} maxLength={120} defaultValue={selected?.provider_name ?? ''} placeholder="Defaults to the integration ID" readOnly={Boolean(selected)} /></label>
                    <label>Exact model<input name="selected_model" maxLength={200} defaultValue={selected?.selected_model ?? ''} placeholder="Optional for credential storage" list="provider-model-catalog" /></label>
                    <datalist id="provider-model-catalog">{(providers.metadata?.provider_name === selected?.provider_name ? providers.metadata : providers.data.onboarding?.[selection]?.catalog)?.models.map(model => <option key={model} value={model} />)}</datalist>
                    <label>Priority (lower first)<input name="priority" type="number" min={0} max={100} required defaultValue={selected?.priority ?? 50} /></label>
                    <label>Advanced API key<input name="api_key" type="password" autoComplete="new-password" maxLength={4096} aria-describedby="key-help" /></label>
                    <p id="key-help">Leave blank to keep the stored key. The field clears when submitted.</p>
                    <label><input name="clear_credential" type="checkbox" />Remove stored credential</label>
                    {!hostedResources && <fieldset>
                      <legend>Models by task category (optional)</legend>
                      {textCapabilities.map(capability => (
                        <label key={capability}>{capability.replaceAll('_', ' ')}<input name={capability} maxLength={200} defaultValue={selected?.model_assignments[capability] ?? ''} /></label>
                      ))}
                    </fieldset>}
                    {!hostedResources && <><label>Verified account and model allowance (JSON)<input name="allowance" type="file" accept=".json,application/json" /></label>
                    <p>Attach current independently verified nonbillable evidence for every enabled change. Uploaded evidence must contain no API keys.</p>
                    <p>For the first Groq request, keep this allowance empty and save the profile disabled. Prepare the one-request test below using account evidence. Remaining quota comes from the provider response.</p>
                    <label><input name="enabled" type="checkbox" defaultChecked={selected?.enabled ?? false} disabled={Boolean(selected) && !providers.data.integrations?.find(item => item.id === selected?.integration)?.inference_supported} />Enable this profile when separately activated</label></>}
                    <button disabled={busy || providers.data.credential_storage === 'unavailable'} type="submit">{busy ? 'Saving…' : 'Save provider'}</button>
                  </form>
                  </details>
                </section>

                <ScreeningBenchmarks
                  result={providers.screeningComparison}
                  run={providers.runScreeningFixtures}
                  runs={providers.screeningRuns}
                  historyUnavailable={providers.screeningHistoryUnavailable}
                  openRun={providers.openScreeningRun}
                  refreshHistory={providers.refreshScreeningHistory}
                />
                {providers.data.live_screening_available === true && (
                  <LiveScreeningApproval
                    profiles={providers.data.profiles}
                    testIntegrations={providers.data.integrations.filter(item => item.manual_test_supported).map(item => item.id)}
                    proposal={providers.liveScreeningProposal}
                    prepare={providers.prepareLiveScreening}
                    execute={providers.executeLiveScreening}
                    discard={providers.discardLiveProposal}
                  />
                )}
                {providers.data.live_screening_available === true && (
                  <LiveScreeningApproval
                    mode="manual"
                    testIntegrations={providers.data.integrations.filter(item => item.manual_test_supported).map(item => item.id)}
                    profiles={providers.data.profiles}
                    proposal={providers.manualTestProposal}
                    result={providers.manualTestResult}
                    prepare={providers.prepareManualTest}
                    execute={providers.executeManualTest}
                    discard={providers.discardManualTest}
                  />
                )}
                <ManualModelTestHistory runs={providers.manualTestRuns} refresh={providers.refreshManualTestHistory} />
                <LiveScreeningHistory
                  runs={providers.liveScreeningRuns}
                  records={providers.liveScreeningReports ?? []}
                  refresh={providers.refreshLiveScreening}
                  open={providers.openLiveScreening}
                />
                <BenchmarkHistory runs={providers.benchmarkRuns} refresh={providers.refreshBenchmarkHistory} stale={providers.benchmarkHistoryStale} />

                <section className="panel" aria-label="One-request Groq acceptance">
                  <h2>One-request Groq acceptance</h2>
                  <p>Preparation validates account evidence. Approval authorizes one fixed request with a $0 paid ceiling and leaves ongoing inference disabled.</p>
                  {selected?.integration === 'groq' ? (
                    <form onSubmit={event => void prepareAcceptance(event)}>
                      <label>Groq account evidence (JSON)<input name="account_evidence" type="file" accept=".json,application/json" required /></label>
                      <p>Supply the canonical Personal Free account, saved-key association, exact model, independently verified RPM/RPD/TPM/TPD limits, verification times and evidence references/digest. Unknown remaining quota is omitted from this account document. Keep API keys out of it.</p>
                      <button disabled={busy || selected.enabled || !selected.credential_configured || providers.data.cloud_execution_enabled} type="submit">Prepare one-request Groq test</button>
                    </form>
                  ) : (
                    <p>Select a saved Groq profile to prepare its acceptance test.</p>
                  )}
                  {acceptance && (
                    <article aria-label="Prepared Groq request" style={{ marginTop: 12 }}>
                      <h3>{acceptance.plan.evidence.model}</h3>
                      <p>Account: {acceptance.plan.evidence.account_id}. Profile revision: {acceptance.plan.profile_revision}. Status: {acceptance.status.replaceAll('_', ' ')}.</p>
                      <p>Limits: {acceptance.plan.evidence.limits.rpm} RPM · {acceptance.plan.evidence.limits.rpd} RPD · {acceptance.plan.evidence.limits.tpm} TPM · {acceptance.plan.evidence.limits.tpd} TPD.</p>
                      <p>POST {acceptance.plan.endpoint}. One request. Token reservation: {acceptance.plan.token_reservation}. Paid ceiling: $0. Ongoing activation: off.</p>
                      <pre aria-label="Exact Groq acceptance request">{JSON.stringify(acceptance.plan.request_body, null, 2)}</pre>
                      <p>Exact plan SHA-256: <code>{acceptance.plan_hash}</code></p>
                      <p>Expires: {acceptance.plan.expires_at}.</p>
                      <p>Runtime policy SHA-256: <code>{acceptance.plan.policy_digest}</code></p>
                      <details>
                        <summary>Account evidence used for this plan</summary>
                        <pre>{JSON.stringify(acceptance.plan.evidence, null, 2)}</pre>
                      </details>
                      <div className="res-btn-row">
                        {['prepared', 'approved'].includes(acceptance.status) && (
                          <button disabled={busy || !canSendAcceptance} onClick={() => void approveAcceptance()}>Approve and send exactly one Groq request</button>
                        )}
                        <button className="secondary" disabled={busy} onClick={() => void refreshAcceptance()}>Refresh recorded acceptance</button>
                      </div>
                      {acceptance.result_code && <p role="status">Result: {acceptance.result_code.replaceAll('_', ' ')}. Header tracking initialized: {acceptance.initialized_capacity ? 'yes' : 'no'}.</p>}
                      {acceptance.status === 'succeeded' && acceptance.smoke_measurement && (
                        <div>
                          <p>Smoke score: 1 / 1. Exact JSON response verified.</p>
                          <pre>{JSON.stringify(acceptance.smoke_measurement.response)}</pre>
                          <p>{acceptance.smoke_measurement.latency_ms} ms · {acceptance.smoke_measurement.input_tokens} input tokens · {acceptance.smoke_measurement.output_tokens} output tokens</p>
                        </div>
                      )}
                      {acceptance.quota_observation && (
                        <p>
                          First response observation ({acceptance.quota_observation.received_at}): RPD remaining {acceptance.quota_observation.rpd_remaining}, reset {acceptance.quota_observation.rpd_resets_at}; TPM remaining {acceptance.quota_observation.tpm_remaining}, reset {acceptance.quota_observation.tpm_resets_at}.
                        </p>
                      )}
                      <p>RPM and TPD track this application's usage. Unused account-wide RPM/TPD is not inferred from headers; Groq enforces usage by other clients.</p>
                    </article>
                  )}
                </section>
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  )
}
