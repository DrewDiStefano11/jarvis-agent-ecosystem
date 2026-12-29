import { LocalQualificationReview } from './LocalQualificationReview'
import { BenchmarkHistory } from './BenchmarkHistory'
import { LiveScreeningApproval } from './LiveScreeningApproval'
import { ManualModelTestHistory } from './ManualModelTestHistory'
import { LiveScreeningHistory } from './LiveScreeningHistory'
import { ScreeningBenchmarks } from './ScreeningBenchmarks'
import { ProviderModelDetails } from './ProviderModelDetails'
import { useEffect, useMemo, useState, type FormEvent, type ReactNode } from 'react'
import { Link, useInRouterContext } from 'react-router-dom'
import { ArrowRight, ChevronDown, Cpu, Ellipsis, Layers, Server, ShieldCheck, Sparkles, Zap } from 'lucide-react'
import { ApiError } from '../api/client'
import { hostedResources } from '../api/resourcesSession'
import { showcaseProvidersCatalog, type ShowcaseProviderCatalogEntry } from '../api/showcase'
import { Status } from '../components/Status'
import { useAppStore } from '../state/AppStore'
import { textCapabilities, type ProviderConfiguration, type ProviderLiveTest, type ProviderProfile, type ProviderQuotaObservation } from '../state/useProviderConfigurationState'
import type { LiveScreeningSummary } from '../state/screeningBenchmark'
import '../styles/providers.css'

type RoutingTierId = 'chat' | 'code' | 'reasoning' | 'edge'

type ProviderCatalogEntry = Omit<ShowcaseProviderCatalogEntry,
  'integration' | 'state' | 'avgLatencyMs' | 'reliabilityPct' | 'tokensRecorded' | 'costCeiling' | 'quotaRemainingPct'
> & {
  integration: string
  state: string
  avgLatencyMs: number | null
  latencySource?: string
  reliabilityPct: number | null
  tokensRecorded: number | null
  quotaRemainingPct: number | null
  lastSuccessfulTest?: string
  costCeiling?: string
  connection?: string
  liveTest?: ProviderLiveTest | null
  lastQualification?: ProviderLiveTest | null
  measurement?: ProviderLiveTest | null
  screenedRoles?: string[]
  quotas?: ProviderQuotaObservation[]
  screening?: LiveScreeningSummary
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

const connectionErrors: Record<string, string> = {
  MODEL_CLOUDFLARE_ACCOUNT_KEY_REQUIRED: 'Enter the API token to verify the new Cloudflare account.',
  MODEL_CLOUDFLARE_ACCOUNT_REQUIRED: 'Enter the Cloudflare Account ID from your Workers AI dashboard.',
  MODEL_CLOUDFLARE_ACCOUNT_AMBIGUOUS: 'This token can see multiple Cloudflare accounts. Enter the Account ID you want to use.',
  MODEL_CLOUDFLARE_WORKERS_AI_ACCESS: 'Check the Account ID and make sure the API token has Workers AI read access for that account.',
  MODEL_METADATA_UNSUPPORTED: 'This provider does not support this connection check.',
  MODEL_CREDENTIAL_UNAVAILABLE: 'Enter an API key, or save a replacement if the current key is unavailable.',
  MODEL_TEST_AUTHENTICATION_FAILED: 'The provider rejected the API key. Check the key and try again.',
  MODEL_TEST_PROVIDER_FORBIDDEN: 'The provider returned HTTP 403. Verify that this account has API access.',
  MODEL_TEST_RATE_LIMITED: 'The provider rate-limited the test. Try again later.',
  MODEL_TEST_INVALID_RESPONSE: 'The provider returned an invalid model catalog.',
  MODEL_TEST_UNAVAILABLE: 'The provider could not be reached or verified. Try again later.',
  MODEL_CONFIGURATION_CHANGED: 'This profile already exists or changed. Use its options to replace the key.',
  MODEL_CONFIGURATION_PERMISSION_DENIED: 'Select an authorized provider operator in Advanced settings.',
}

const connectionStates: Record<string, string> = {
  authentication_failed: 'Key rejected', rate_limited: 'Rate limited',
  provider_forbidden: 'API access forbidden (403)',
  unavailable: 'Unavailable', invalid_catalog: 'Invalid response',
}

const liveTestReasons: Record<string, string> = {
  provider_forbidden: 'The provider returned HTTP 403. Verify that this account has API access.',
  current_nonbillable_evidence_required: 'Current account or route evidence must establish that inference cannot be charged.',
  qualification_host_disabled: 'This host has not authorized this qualification pathway.',
  payment_required: 'The provider requires payment. Qualification requests have stopped for this key.',
  confirm_free_model_in_provider_settings: 'Confirm the exact free model and key settings in Test & Save.',
  verified_route_required: 'Requires an enabled, verified zero-cost route for this exact model.',
  groq_free_account_evidence_required: 'A current verified Groq Free organization receipt is required for this key.',
  groq_bootstrap_already_consumed: 'The earlier Groq bootstrap needs review before another request can be sent.',
  mistral_no_api_budget: 'Mistral reports that this developer key has no API budget configured.',
  mistral_zero_cost_api_unverified: 'Mistral’s zero-cost developer API entitlement could not be verified for this key.',
  aionlabs_free_account_unverified: 'AionLabs requires current evidence for the exact model and its no-top-up Free account.',
  sambanova_free_account_unverified: 'SambaNova requires current Free plan evidence for this key and model, with no payment method configured.',
  siliconflow_region_pricing_unverified: 'Verify a zero-priced chat model for this key on the SiliconFlow international endpoint.',
  hyperbolic_free_account_unverified: 'Hyperbolic requires verified free API access for this key and exact model.',
  cloudflare_neuron_budget_required: 'Workers AI requires a verified account and a model-specific neuron budget.',
  verified_free_route_required: 'This provider needs a verified zero-cost chat model, account, and quota before inference.',
  verified_free_allowance_expired: 'The exact model’s verified account allowance expired.',
  qualification_quota_unavailable: 'Verified free quota cannot cover the benchmark.',
  provider_key_not_verified: 'The catalog did not confirm the saved key for inference.',
  groq_free_account_evidence_expired: 'The verified Groq Free organization evidence expired.',
  groq_quota_unavailable: 'The verified Groq quota is unavailable.',
  qualification_authority_changed: 'Qualification authorization changed during the test.',
  qualification_checks_failed: 'One or more synthetic qualification checks failed.',
  cloudflare_free_account_unverified: 'The saved token could not verify a Workers Free account without billing subscriptions.',
  opencode_free_models_require_opencode: 'OpenCode restricts its free models to the OpenCode client.',
  approved_model_not_in_catalog: 'The approved model was absent from the current catalog.',
  previous_dispatch_uncertain: 'The previous dispatch was interrupted and was not replayed.',
  catalog_unavailable: 'Catalog discovery failed before inference could run.',
}

const freeQualification = {
  groq: ['openai/gpt-oss-120b', 'This key belongs to my Groq Free organization.'],
  gemini: ['gemini-3.5-flash-lite', 'This key belongs to my Gemini Free Tier project with no linked billing or credits.'],
  openrouter: ['google/gemma-4-31b-it:free', 'This OpenRouter key can use the free variant and its workspace has no upstream keys.'],
  kilo: ['minimax/minimax-m2.1:free', 'This Kilo account has no external billing or upstream key routing for this model.'],
  cohere: ['command-r7b-12-2024', 'This is my Cohere trial key.'],
  aihubmix: ['gemma-4-31b-it-free', 'This is my AIHubMix no-top-up trial. Model mapping and paid fallback are off for this key.'],
  typhoon: ['typhoon-v2.5-30b-a3b-instruct', 'This key belongs to the official Typhoon free research API.'],
} as Record<string, readonly [string, string]>

function qualificationFor(job?: NonNullable<ProviderConfiguration['onboarding']>[string]) {
  return job?.last_qualification
    ?? (job?.live_test?.status === 'passed' && job.live_test.qualification_checks ? job.live_test : null)
}

const quotaSources = {
  provider: 'Provider-reported',
  estimated: 'Estimated upper bound',
  documented: 'Documented limit',
  observed: 'JARVIS usage',
  local: 'Local qualification budget',
}
const quotaUnits = {
  requests: 'Requests', tokens: 'Tokens', input_tokens: 'Input tokens', credits: 'Credits', neurons: 'Neurons',
}

function quotaName(quota: ProviderQuotaObservation) {
  const unit = quota.label === 'quest' ? 'Quest credits (USD)' : quotaUnits[quota.unit]
  if (quota.window === 'lifetime') return `Lifetime ${unit.toLowerCase()}`
  if (quota.window === 'last_30_days') return `${unit} in last 30 days`
  return quota.window === 'unspecified' ? unit : `${unit} per ${quota.window}`
}

function currentPercent(quota: ProviderQuotaObservation, now: number) {
  if (!quota.limit || quota.remaining == null || (quota.resets_at && Date.parse(quota.resets_at) <= now)
    || (quota.valid_until && Date.parse(quota.valid_until) <= now)) return null
  if (quota.source === 'provider' && !quota.resets_at && quota.observed_at
    && ['second', 'minute', 'hour'].includes(quota.window)
    && now - Date.parse(quota.observed_at) >= (quota.window === 'second' ? 1000 : quota.window === 'minute' ? 60_000 : 3_600_000)) return null
  return Math.min(100, Math.max(0, Math.round(100 * quota.remaining / quota.limit)))
}

function routingStatus(profile: ProviderProfile, job: NonNullable<ProviderConfiguration['onboarding']>[string] | undefined, qualified: boolean, measured: boolean) {
  const catalog = job?.catalog
  const test = job?.live_test
  if (catalog?.state === 'authentication_failed' || catalog?.state === 'provider_forbidden'
    || test?.reason === 'authentication_failure' || test?.reason === 'provider_forbidden') return 'authentication failed'
  if (test?.reason === 'hard_quota_exhausted' || test?.reason === 'qualification_quota_unavailable'
    || test?.reason === 'groq_quota_unavailable') return 'quota exhausted'
  if (test?.reason === 'temporary_rate_limit' || catalog?.state === 'rate_limited') return 'rate limited'
  if (test?.reason === 'payment_required') return 'authorization required'
  if (profile.standing_route_active) return 'routing active'
  if (qualified) return 'qualified · routing inactive'
  if (test?.status === 'queued' || test?.status === 'running') return 'qualification pending'
  if (test?.reason === 'qualification_checks_failed' && measured) return 'inference verified · qualification failed'
  if (catalog?.state === 'unavailable' || test?.reason === 'provider_unavailable'
    || test?.reason === 'timeout') return measured ? 'inference verified · qualification failed' : 'provider unavailable'
  if (test?.status === 'failed') return measured ? 'inference verified · qualification failed' : 'qualification failed'
  if (test?.status === 'blocked' || job?.blocker) return measured ? 'inference verified · authorization required' : 'authorization required'
  if (measured) return 'inference verified'
  if (catalog?.state === 'catalog_confirmed') return catalog.credential_authenticated ? 'connected' : 'catalog available'
  return profile.state
}

export function Models() {
  const { providers, runtime, system, demoPulse } = useAppStore()
  const { setActive } = providers
  const isShowcase = Boolean(import.meta.env?.VITE_SHOWCASE)
  const [view, setView] = useState<'routing' | 'config'>(() => (!isShowcase || hostedResources ? 'config' : 'routing'))
  const [providerScroll, setProviderScroll] = useState(0)
  const [quotaClock, setQuotaClock] = useState(Date.now)
  useEffect(() => {
    const timer = window.setInterval(() => setQuotaClock(Date.now()), 5_000)
    return () => window.clearInterval(timer)
  }, [])
  const [onboardIntegration, setOnboardIntegration] = useState('')
  const [selection, setSelection] = useState('')
  const [expanded, setExpanded] = useState('')
  const [activeTier, setActiveTier] = useState<RoutingTierId | null>(null)
  const [selectedProviderId, setSelectedProviderId] = useState(isShowcase ? (showcaseProvidersCatalog[0]?.provider_name ?? '') : '')
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')

  useEffect(() => { setActive(true); return () => setActive(false) }, [setActive])

  const selected = providers.data?.profiles.find(profile => profile.provider_name === selection)
    ?? providers.data?.removed_profiles?.find(profile => profile.provider_name === selection)
  const qualificationScope = !hostedResources ? freeQualification[selected?.integration ?? onboardIntegration] : undefined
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
    const apiKey = String(fields.get('api_key') ?? '').trim()
    const cloudflareAccountId = String(fields.get('cloudflare_account_id') ?? '').trim()
    const integration = selected?.integration ?? String(fields.get('integration'))
    const confirmedModel = fields.get('confirm_free_model') === 'on' ? qualificationScope?.[0] : undefined
    setBusy(true); setMessage('Testing provider connection…')
    try {
      const operator = hostedResources ? providers.hostedActorId : runtime.actorId || await providers.configureOperator()
      await providers.onboardProvider({
        integration,
        ...(apiKey ? { api_key: apiKey } : {}),
        ...(confirmedModel ? { confirm_free_model: confirmedModel } : {}),
        ...(integration === 'cloudflare' && cloudflareAccountId ? { cloudflare_account_id: cloudflareAccountId } : {}),
        ...(selected ? { provider_name: selected.provider_name, expected_revision: selected.revision } : {}),
      }, operator)
      form.reset()
      setOnboardIntegration('')
      setSelection('')
      setMessage(!apiKey && !confirmedModel ? 'Connection check scheduled. See the provider status for progress.'
        : integrations.find(item => item.id === integration)?.metadata_check === 'public_catalog'
        && !integrations.find(item => item.id === integration)?.credential_test_supported
        ? 'Catalog checked and provider saved. See the provider status for key verification.'
        : confirmedModel ? 'Provider saved. Free-model qualification queued.' : 'Connection verified and provider saved.')
    } catch (error) {
      const reason = error instanceof ApiError ? connectionErrors[error.code] : undefined
      const accountNeeded = error instanceof ApiError && ['MODEL_CLOUDFLARE_ACCOUNT_REQUIRED', 'MODEL_CLOUDFLARE_ACCOUNT_AMBIGUOUS'].includes(error.code)
      if (accountNeeded) form.querySelector<HTMLInputElement>('input[name="cloudflare_account_id"]')?.focus()
      else {
        const keyInput = form.querySelector<HTMLInputElement>('input[name="api_key"]')
        if (keyInput) keyInput.value = ''
      }
      setMessage(reason ?? (error instanceof ApiError && error.code === 'REQUEST_VALIDATION_ERROR'
        ? 'Check the API key format and any required account information.'
        : 'Could not test and save the provider. Check the key and try again.'))
    } finally { setBusy(false) }
  }

  async function testSaved(profile: ProviderProfile) {
    setBusy(true); setMessage('')
    try { await providers.retestProvider(profile); setSelectedProviderId(profile.provider_name) }
    catch { setMessage('Could not queue the connection test. Check the saved key and try again.') }
    finally { setBusy(false) }
  }

  async function manage(profile: ProviderProfile, action: 'disable' | 'remove') {
    setBusy(true); setMessage('')
    try {
      await providers.manageProvider(profile, action)
      if (action === 'remove') {
        setSelection('')
        setMessage('Provider removed. Its benchmark and audit history are retained.')
      } else {
        setMessage('Provider disabled.')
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
    if ((view === 'routing' || expanded) && !isShowcase && !hostedResources && hasProfiles) {
      void refreshManualTestHistory?.().catch(() => { /* Measurements stay unavailable. */ })
    }
  }, [expanded, hasProfiles, isShowcase, refreshManualTestHistory, view])

  const { refreshLiveScreening } = providers
  useEffect(() => {
    if (expanded || (view === 'routing' && !isShowcase && hasProfiles)) void refreshLiveScreening?.().catch(() => undefined)
  }, [expanded, hasProfiles, isShowcase, refreshLiveScreening, view])

  const integrations = providers.data?.integrations ?? providers.localIntegrations ?? []
  const savedProfiles = providers.data?.profiles ?? []
  const connected = savedProfiles.filter(profile => {
    const check = providers.data?.onboarding?.[profile.provider_name]
    return qualificationFor(check) || (check?.catalog?.credential_authenticated && check.catalog.state === 'catalog_confirmed')
  }).length
  const qualified = savedProfiles.filter(profile =>
    qualificationFor(providers.data?.onboarding?.[profile.provider_name])
  ).length

  const catalogEntries = useMemo<ProviderCatalogEntry[]>(() => {
    if (!useShowcaseCatalog) {
      return (providers.data?.profiles ?? []).map(profile => {
        const onboarding = providers.data?.onboarding?.[profile.provider_name]
        const catalog = onboarding?.catalog
        const liveTest = onboarding?.live_test
        const lastQualification = qualificationFor(onboarding)
        const measurement = lastQualification ?? onboarding?.last_inference ?? liveTest
        const latestScreening = providers.liveScreeningRuns?.find(run => run.provider_name === profile.provider_name && run.integration === profile.integration && run.model === profile.selected_model)
        const quotas = onboarding?.quota_observations ?? []
        const now = quotaClock
        const gaugeQuotas = quotas.filter(quota => currentPercent(quota, now) != null)
        const allowance = (source: ProviderQuotaObservation['source'], label?: ProviderQuotaObservation['label']) =>
          gaugeQuotas.find(quota => quota.source === source && (!label || quota.label === label))
        const primaryQuota = allowance('provider', 'free') ?? allowance('estimated', 'free')
          ?? allowance('provider') ?? allowance('estimated') ?? allowance('documented') ?? allowance('local')
        const quotaRemainingPct = primaryQuota ? currentPercent(primaryQuota, now) : null
        const reportedBalance = quotas.find(quota => quota.source === 'provider' && quota.label === 'quest' && quota.remaining != null)
        const tests = (manualTestRuns ?? []).filter(run => run.provider_name === profile.provider_name
          && run.integration === profile.integration && run.model === profile.selected_model)
        const completed = tests.filter(run => run.status === 'completed')
        const liveObserved = measurement?.status === 'passed' || measurement?.status === 'failed'
        const liveResponded = liveObserved && measurement?.response != null
        const observed = completed.length + tests.filter(run => run.status === 'failed').length
        const latencies = completed.flatMap(run => run.measurement && Number.isFinite(run.measurement.latency_ms)
          && run.measurement.latency_ms >= 0 ? [run.measurement.latency_ms] : [])
        const exactMeasurement = liveObserved && measurement?.model === profile.selected_model ? measurement : null
        const qualificationLatency = exactMeasurement?.mean_latency_ms ?? exactMeasurement?.latency_ms
        const recordedLatency = qualificationLatency != null && Number.isFinite(qualificationLatency)
          && qualificationLatency >= 0 ? Math.round(qualificationLatency) : null
        const tokens = tests.flatMap(run => [run.measurement?.input_tokens, run.measurement?.output_tokens])
          .filter((value): value is number => value != null)
        const liveInputTokens = measurement?.reported_input_tokens ?? measurement?.input_tokens
        const liveOutputTokens = measurement?.reported_output_tokens ?? measurement?.output_tokens
        if (liveInputTokens != null) tokens.push(liveInputTokens)
        if (liveOutputTokens != null) tokens.push(liveOutputTokens)
        const lastSuccessfulTest = [...completed.flatMap(run => run.finished_at ? [run.finished_at] : []),
          ...(measurement?.last_successful_at ? [measurement.last_successful_at]
            : (liveResponded || measurement?.measured_responses) && measurement?.finished_at ? [measurement.finished_at] : [])]
          .sort((left, right) => Date.parse(right) - Date.parse(left))[0]
        return {
          provider_name: profile.provider_name,
          integration: profile.integration,
          selected_model: profile.selected_model || measurement?.model || '',
          role: profile.standing_route_active ? 'Qualified route active' : profile.enabled ? 'Enabled in configuration'
            : lastQualification ? 'Capability screening passed'
            : 'Disabled in configuration',
          state: routingStatus(profile, onboarding, Boolean(lastQualification), liveResponded || Boolean(measurement?.measured_responses)),
          connection: catalog?.state === 'catalog_confirmed' ? catalog.credential_authenticated || lastQualification ? 'Authenticated' : 'Public catalog available'
            : catalog ? connectionStates[catalog.state] : undefined,
          quotaLabel: primaryQuota && quotaRemainingPct != null
            ? `${quotaRemainingPct}% remaining · ${quotaName(primaryQuota)} · ${quotaSources[primaryQuota.source]}` : reportedBalance
              ? [reportedBalance.remaining?.toLocaleString(), quotaName(reportedBalance), quotaSources.provider].join(' · ')
              : 'Remaining allowance unavailable',
          quotaRemainingPct,
          resetWindow: primaryQuota?.resets_at ? `Reset ${new Date(primaryQuota.resets_at).toLocaleString()}` : '',
          quotas,
          measurement,
          avgLatencyMs: latencies.length ? Math.round(latencies.reduce((sum, value) => sum + value, 0) / latencies.length) : recordedLatency,
          latencySource: latencies.length ? `${latencies.length} successful manual tests`
            : recordedLatency == null ? 'No latency evidence' : 'Recorded qualification or inference',
          reliabilityPct: observed ? Math.round(100 * completed.length / observed)
            : exactMeasurement?.expected_responses && exactMeasurement.measured_responses != null
              ? Math.round(100 * exactMeasurement.measured_responses / exactMeasurement.expected_responses) : null,
          tokensRecorded: tokens.length ? tokens.reduce((sum, value) => sum + value, 0) : null,
          lastSuccessfulTest,
          liveTest,
          lastQualification,
          screening: latestScreening,
          screenedRoles: (measurement?.screened_roles?.length ? measurement : lastQualification)?.screened_roles,
          capabilities: profile.standing_route_active ? (profile.standing_capabilities ?? ['chat'])
            : profile.enabled ? Object.keys(profile.model_assignments) : [],
        }
      })
    }
    return showcaseProvidersCatalog
  }, [useShowcaseCatalog, providers.data, providers.liveScreeningRuns, manualTestRuns, quotaClock])

  const inspectedProvider = useMemo(
    () => catalogEntries.find(item => item.provider_name === selectedProviderId) ?? catalogEntries[0],
    [catalogEntries, selectedProviderId],
  )
  const graphEntries = useMemo(() => useShowcaseCatalog
    ? catalogEntries
    : [...catalogEntries].sort((left, right) => left.provider_name.localeCompare(right.provider_name, 'en')),
  [catalogEntries, useShowcaseCatalog])
  const providerGap = graphEntries.length > 1 ? 300 / (Math.min(graphEntries.length, 5) - 1) : 0
  const providerCenter = (index: number) => graphEntries.length === 1 ? 205 : 55 + index * providerGap
  const providerContentHeight = Math.max(362, (graphEntries.length - 1) * providerGap + 62)
  const providerOffset = Math.min(providerScroll, providerContentHeight - 362)
  const qualificationTotals = catalogEntries.reduce((totals, entry) => {
    const report = entry.measurement
    return {
      input: totals.input + (report?.reported_input_tokens ?? report?.input_tokens ?? 0),
      output: totals.output + (report?.reported_output_tokens ?? report?.output_tokens ?? 0),
    }
  }, { input: 0, output: 0 })
  const fleetInput = (inference?.recordedInputTokens ?? 0) + qualificationTotals.input
  const fleetOutput = (inference?.recordedOutputTokens ?? 0) + qualificationTotals.output
  const fleetTokens = fleetInput + fleetOutput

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
            Provider management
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
                          ? 'No provider profiles are saved for the current identity. Open Provider management to add a free-tier profile or configure local DPAPI credentials.'
                          : 'Provider profiles require an authorized local model operator. Open Provider management to select or configure the local model operator.'}
                    </p>
                    <button type="button" className="primary" onClick={() => setView('config')}>
                      Open Provider management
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
                  {graphEntries.map((entry, idx) => {
                    const centerY = providerCenter(idx) - providerOffset
                    if (centerY < 24 || centerY > 386) return null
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
                  <foreignObject x="526" y="24" width="310" height="362">
                    <div className="res-provider-graph-scroll" role="region" aria-label="Configured provider cards" tabIndex={0}
                      ref={node => { if (node && node.scrollTop !== providerOffset) node.scrollTop = providerOffset }}
                      onScroll={event => setProviderScroll(event.currentTarget.scrollTop)}>
                    <svg width="292" height={providerContentHeight} viewBox={`0 0 292 ${providerContentHeight}`}>
                  {graphEntries.map((entry, idx) => {
                    const centerY = providerCenter(idx)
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
                        transform={`translate(0 ${centerY - 55})`}
                        role="button"
                        tabIndex={0}
                        aria-label={`Inspect provider ${entry.provider_name}`}
                        aria-pressed={isSelected}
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
                          <title>{entry.quotaRemainingPct == null ? 'Remaining allowance unavailable' : entry.quotaLabel}</title>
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
                    </div>
                  </foreignObject>
                </svg>
                )}
              </div>
            </section>

            {/* Bottom Twin Balance Strip */}
            <section className="res-bottom-strip" aria-label="Capacity and token distribution summary">
              <div className="res-balance-card">
                <div className="res-balance-head">
                  <span>{useShowcaseCatalog ? 'Recorded Token Share (Showcase)' : 'Fleet Tokens'}</span>
                  <strong>{fleetTokens > 0 ? `${fleetTokens.toLocaleString()} tokens` : 'Unmeasured'}</strong>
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
                  <span>{fleetTokens > 0 ? `${fleetInput} in / ${fleetOutput} out` : useShowcaseCatalog ? 'Zero metered billing' : 'No recorded usage'}</span>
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
                  {inspectedProvider.quotas?.map((quota, index) => (
                    <div className="res-quota-meta-row res-quota-observation" key={`${quota.source}-${quota.unit}-${quota.window}-${index}`}>
                      <span>{quotaName(quota)} · {quotaSources[quota.source]}{quota.scope && quota.scope !== 'model' ? ' · ' + quota.scope : ''}</span>
                      <span>{[
                        quota.limit != null && `${quota.limit.toLocaleString()} total`,
                        quota.used != null && `${quota.used.toLocaleString()} ${quota.source === 'estimated' || quota.source === 'observed' ? 'tracked by JARVIS' : 'consumed'}`,
                        quota.remaining != null && `${quota.remaining.toLocaleString()} remaining`,
                        quota.resets_at && `reset ${new Date(quota.resets_at).toLocaleString()}`,
                        quota.observed_at && `observed ${new Date(quota.observed_at).toLocaleString()}`,
                      ].filter(Boolean).join(' · ')}</span>
                    </div>
                  ))}
                  <div className="res-quota-track" aria-hidden="true">
                    <div className="res-quota-fill" style={{ width: `${inspectedProvider.quotaRemainingPct ?? 0}%` }} />
                  </div>
                </div>

                <div className="res-telemetry-arcs">
                  <SemiGaugeArc
                    title="Mean Latency"
                    valueText={useShowcaseCatalog && !inspectedProvider.avgLatencyMs ? 'Offline' : inspectedProvider.avgLatencyMs == null ? 'Unmeasured' : `${inspectedProvider.avgLatencyMs} ms`}
                    sub={useShowcaseCatalog ? (inspectedProvider.avgLatencyMs ? 'Recorded avg' : 'Host unreachable') : inspectedProvider.latencySource ?? 'No latency evidence'}
                    pct={inspectedProvider.avgLatencyMs != null && (!useShowcaseCatalog || inspectedProvider.avgLatencyMs > 0) ? Math.max(12, Math.min(100, Math.round(100 - inspectedProvider.avgLatencyMs / 15))) : 0}
                    color="#a78bfa"
                  />
                  <SemiGaugeArc
                    title="Reliability"
                    valueText={inspectedProvider.reliabilityPct == null || (useShowcaseCatalog && !inspectedProvider.reliabilityPct) ? '—' : `${inspectedProvider.reliabilityPct}%`}
                    sub={useShowcaseCatalog ? (inspectedProvider.reliabilityPct ? 'Success rate' : 'No executions') : 'Observed test responses'}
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
                  {!!inspectedProvider.screenedRoles?.length && <div className="res-kv-row"><span>Screened roles</span><strong>{inspectedProvider.screenedRoles.map(role => role.replaceAll('_', ' ')).join(', ')}</strong></div>}
                  {!useShowcaseCatalog && <div className="res-kv-row"><span>Connection</span><strong>{inspectedProvider.connection ?? 'Untested'}</strong></div>}
                  <div className="res-kv-row"><span>{useShowcaseCatalog ? 'Token volume' : 'Reported test tokens'}</span><strong>{useShowcaseCatalog && !inspectedProvider.tokensRecorded ? 'Unmeasured' : inspectedProvider.tokensRecorded?.toLocaleString() ?? 'Unmeasured'}</strong></div>
                  {useShowcaseCatalog ? <div className="res-kv-row"><span>Cost cap</span><strong>{inspectedProvider.costCeiling}</strong></div>
                    : <div className="res-kv-row"><span>Last successful test</span><strong>{inspectedProvider.lastSuccessfulTest
                      ? <time dateTime={inspectedProvider.lastSuccessfulTest}>{new Date(inspectedProvider.lastSuccessfulTest).toLocaleString()}</time>
                      : 'No successful test recorded'}</strong></div>}
                  {inspectedProvider.screening && <div className="res-kv-row"><span>Live capability screening</span><strong>{inspectedProvider.screening.quality_percent == null ? inspectedProvider.screening.status : `${inspectedProvider.screening.quality_percent}%`}</strong></div>}
                  {inspectedProvider.lastQualification && inspectedProvider.lastQualification.finished_at !== inspectedProvider.liveTest?.finished_at && <details>
                    <summary>Last successful qualification · {inspectedProvider.lastQualification.quality_percent}%</summary>
                    {inspectedProvider.lastQualification.structured_responses != null && <p>Bare JSON responses {inspectedProvider.lastQualification.structured_responses} of {inspectedProvider.lastQualification.expected_responses}</p>}
                    {inspectedProvider.lastQualification.rescored_from_archive && <p>Rescored from stored live replies. Original score {inspectedProvider.lastQualification.original_quality_percent}%.</p>}
                    <ul>{Object.keys(inspectedProvider.lastQualification.qualification_checks ?? {}).map(check => (
                      <li key={check}>{check.replaceAll('_', ' ')} · passed</li>
                    ))}</ul>
                    {inspectedProvider.lastQualification.prompt && <><strong>Prompt</strong><pre style={{ whiteSpace: 'pre-wrap' }}>{inspectedProvider.lastQualification.prompt}</pre></>}
                    {inspectedProvider.lastQualification.response && <><strong>Response</strong><pre style={{ whiteSpace: 'pre-wrap' }}>{inspectedProvider.lastQualification.response}</pre></>}
                  </details>}
                  {inspectedProvider.measurement && !inspectedProvider.lastQualification
                    && inspectedProvider.measurement.finished_at !== inspectedProvider.liveTest?.finished_at
                    && inspectedProvider.measurement.quality_percent != null && (
                      <div className="res-kv-row"><span>Last measured qualification score</span><strong>{inspectedProvider.measurement.quality_percent}%</strong></div>
                    )}
                  {inspectedProvider.liveTest && <details>
                    <summary>Latest live test · {inspectedProvider.liveTest.status}</summary>
                    {inspectedProvider.liveTest.reason && <p>{liveTestReasons[inspectedProvider.liveTest.reason] ?? inspectedProvider.liveTest.reason.replaceAll('_', ' ')}</p>}
                    {inspectedProvider.liveTest.qualification_authority === 'owner_attested' && <p>Free-model scope confirmed by the owner.</p>}
                    {inspectedProvider.liveTest.quality_percent != null && <p>Qualification score {inspectedProvider.liveTest.quality_percent}%</p>}
                    {inspectedProvider.liveTest.structured_responses != null && <p>Bare JSON responses {inspectedProvider.liveTest.structured_responses} of {inspectedProvider.liveTest.expected_responses}</p>}
                    {inspectedProvider.liveTest.rescored_from_archive && <p>Rescored from stored live replies. Original score {inspectedProvider.liveTest.original_quality_percent}%.</p>}
                    {inspectedProvider.liveTest.qualification_checks
                      ? <ul>{Object.entries(inspectedProvider.liveTest.qualification_checks).map(([check, result]) => (
                          <li key={check}>{check.replaceAll('_', ' ')} · {result === 'ok' ? 'passed' : result.replaceAll('_', ' ')}</li>
                        ))}</ul>
                      : inspectedProvider.liveTest.planning_passed != null && <p>Planning check {inspectedProvider.liveTest.planning_passed ? 'passed' : 'failed'}</p>}
                    {inspectedProvider.liveTest.prompt && <><strong>Prompt</strong><pre style={{ whiteSpace: 'pre-wrap' }}>{inspectedProvider.liveTest.prompt}</pre></>}
                    {inspectedProvider.liveTest.response && <><strong>Response</strong><pre style={{ whiteSpace: 'pre-wrap' }}>{inspectedProvider.liveTest.response}</pre></>}
                  </details>}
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
        <main className="res-config-scroll res-provider-management" aria-label="Provider management">
          <header className="res-provider-heading">
            {hostedResources && !providers.hostedActorId ? <h2>Resources sign-in</h2> : (
              <div><h2>Providers</h2><p>{connected} connected <span aria-hidden="true">·</span> {qualified} automatically qualified</p></div>
            )}
          </header>
          {hostedResources && !providers.hostedActorId && (
            <form className="res-provider-onboard" onSubmit={event => void signIn(event)}>
              <label>Operator token<input name="operator_token" type="password" autoComplete="off" required maxLength={128} /></label>
              <button disabled={busy} type="submit">Sign in</button>
            </form>
          )}
          {(!hostedResources || providers.hostedActorId) && (
            <section aria-label="Provider settings">
              <form className="res-provider-onboard" key={selection} onSubmit={event => void onboard(event)}>
                <label>Provider<select name="integration" value={selected?.integration ?? onboardIntegration} onChange={event => setOnboardIntegration(event.target.value)} disabled={Boolean(selected)} required>
                  {!selected && <option value="">Select a provider</option>}
                  {integrations.filter(item => item.metadata_check !== 'unavailable')
                    .map(item => <option key={item.id} value={item.id}>{item.label}</option>)}
                </select></label>
                <label>API key<input name="api_key" type="password" autoComplete="new-password" maxLength={4096} required={!qualificationScope || !selected?.credential_configured || selected.enabled} placeholder={selected ? 'Enter replacement key' : 'Enter API key'} /></label>
                {(selected?.integration ?? onboardIntegration) === 'cloudflare' && (
                  <label>Cloudflare Account ID
                    <input name="cloudflare_account_id" autoComplete="off" maxLength={32} pattern="[a-fA-F0-9]{32}"
                      defaultValue={selected?.cloudflare_account_id ?? ''} placeholder="Automatically discover if blank" />
                  </label>
                )}
                <button disabled={busy || providers.data?.credential_storage === 'unavailable'} type="submit">{busy ? 'Working…' : 'Test & Save'}</button>
                {qualificationScope && (
                  <label className="res-provider-free-confirm"><input type="checkbox" name="confirm_free_model" />
                    {qualificationScope[1]} Authorize bounded $0 synthetic tests for {qualificationScope[0]}.
                  </label>
                )}
              </form>
              {selected && <button className="res-provider-link" type="button" onClick={() => { setSelection(''); setMessage('') }}>Cancel editing {selected.provider_name}</button>}
            </section>
          )}
          {providers.error && <p role="alert" className="res-provider-message">{providers.error}</p>}
          {message && <p role="status" className="res-provider-message">{message}</p>}

          <section className="res-provider-list" aria-label="Saved providers">
            <h3>Saved providers</h3>
            {savedProfiles.length === 0 && <p className="res-provider-empty">No providers connected yet.</p>}
            {savedProfiles.map(profile => {
              const integration = integrations.find(item => item.id === profile.integration)
              const label = integration?.label ?? profile.integration
              const job = providers.data?.onboarding?.[profile.provider_name]
              const metadata = job?.catalog ?? (providers.metadata?.provider_name === profile.provider_name ? providers.metadata : null)
              const testing = job?.status === 'queued' || job?.status === 'discovering'
              const status = job?.status === 'queued' ? 'Test queued' : job?.status === 'discovering' ? 'Testing connection'
                : job?.status === 'blocked' ? 'Test blocked'
                : metadata?.state === 'catalog_confirmed' ? metadata.credential_authenticated ? 'Connected' : 'Catalog available'
                : metadata ? connectionStates[metadata.state] ?? 'Check unavailable'
                : !profile.credential_configured ? 'Key needed' : profile.enabled ? 'Untested' : 'Inactive'
              const lastTest = job?.last_checked_at
              const open = expanded === profile.provider_name
              const manual = (manualTestRuns ?? []).filter(run => run.provider_name === profile.provider_name && run.integration === profile.integration)
              const screenings = (providers.liveScreeningRuns ?? []).filter(run => run.provider_name === profile.provider_name && run.integration === profile.integration)
              const completed = manual.filter(run => run.status === 'completed').length
              const measured = completed + manual.filter(run => run.status === 'failed').length
              return (
                <article key={profile.provider_name} className="res-provider-entry">
                  <div className="res-provider-row">
                    <button className="res-provider-name" type="button" aria-expanded={open}
                      onClick={() => setExpanded(open ? '' : profile.provider_name)}>
                      <span className="res-provider-icon"><Server size={15} /></span>
                      <span><strong>{label}</strong>{profile.provider_name !== profile.integration && <small>{profile.provider_name}</small>}</span>
                      <ChevronDown size={14} />
                    </button>
                    <span role="status" className={'res-provider-state' + (status === 'Connected' ? ' is-connected' : metadata && !testing ? ' is-result' : '')}>{status}</span>
                    <span className="res-provider-model-count">{metadata?.model_count ?? metadata?.models.length ?? '—'} discovered <span aria-hidden="true">·</span> {qualificationFor(job) ? 1 : 0} qualified</span>
                    {lastTest ? <time className="res-provider-tested" dateTime={lastTest}>{new Date(lastTest).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' })}</time> : <span className="res-provider-tested">Never tested</span>}
                    <button type="button" className="res-provider-secondary" aria-label={`Test ${label}`} disabled={busy || testing || !profile.credential_configured || !integration || integration.metadata_check === 'unavailable'} onClick={() => void testSaved(profile)}>Test</button>
                    <details className="res-provider-options">
                      <summary aria-label={`Options for ${label}`}><Ellipsis size={17} /></summary>
                      <div>
                        {!hostedResources && freeQualification[profile.integration] && !profile.enabled && profile.credential_configured && (
                          <button type="button" disabled={busy} onClick={event => { event.currentTarget.closest('details')?.removeAttribute('open'); setSelection(profile.provider_name); setMessage('') }}>Confirm free-model scope</button>
                        )}
                        <button type="button" disabled={busy || !integration || integration.metadata_check === 'unavailable'} onClick={event => { event.currentTarget.closest('details')?.removeAttribute('open'); setSelection(profile.provider_name); setMessage('') }}>Replace API key</button>
                        <button type="button" disabled={busy || (!profile.enabled && !job)} onClick={() => void manage(profile, 'disable')}>Disable provider</button>
                        <button type="button" disabled={busy} onClick={() => void manage(profile, 'remove')}>Remove provider</button>
                      </div>
                    </details>
                  </div>
                  {open && <div className="res-provider-details">
                    <div>
                      <h4>Models</h4>
                      <ProviderModelDetails key={runtime.actorId} operator={hostedResources ? '' : runtime.actorId}
                        profile={profile} catalog={metadata} runs={manual} />
                      {integration?.metadata_check === 'public_catalog' && <button className="res-provider-secondary" type="button" disabled={busy} onClick={() => void checkMetadata(profile.provider_name, profile.revision)}>Browse public catalog</button>}
                      {profile.integration === 'cloudflare' && profile.credential_configured && <button className="res-provider-secondary" type="button" disabled={busy} onClick={() => void checkMetadata(profile.provider_name, profile.revision)}>Check Workers AI quota</button>}
                    </div>
                    <div>
                      <h4>Qualification</h4>
                      <p>{job?.live_test?.planning_passed
                        ? 'Live planning check passed. Full qualification is pending.'
                        : job?.blocker === 'verified_evidence_required' && !profile.enabled
                          ? 'Hosted qualification awaits authorized account and model evidence.'
                          : 'No automatic qualification result recorded.'}</p>
                      {screenings.map(run => <p key={run.run_id}>{run.model} screening: {run.quality_percent == null ? run.status : `${run.quality_percent}%`}</p>)}
                      <h4>Assigned roles</h4>
                      {Object.entries(profile.model_assignments ?? {}).length ? <ul>{Object.entries(profile.model_assignments).map(([role, model]) => <li key={role}>{role.replaceAll('_', ' ')} <code>{model}</code></li>)}</ul> : <p>No roles assigned.</p>}
                    </div>
                    <div>
                      <h4>Connection and history</h4>
                      <p>Catalog latency {metadata?.latency_ms == null ? 'unavailable' : `${metadata.latency_ms} ms`}</p>
                      <p>Observed inference reliability {measured ? `${Math.round(100 * completed / measured)}% across ${measured} manual tests` : 'unavailable'}</p>
                      <p>Free requests {metadata?.openrouter_daily_quota ? `${metadata.openrouter_daily_quota.remaining} of ${metadata.openrouter_daily_quota.limit} remaining` : 'unavailable'}</p>
                      {metadata?.state === 'authentication_failed' && <p>The provider rejected the stored key. Replace it to continue.</p>}
                      {job?.blocker === 'permission_revoked' && <p>Use an authorized operator to retest.</p>}
                      {job?.blocker === 'credential_unavailable' && <p>Replace the credential to retest.</p>}
                      {job?.recent_tests?.map(test => <p key={test.tested_at}>{new Date(test.tested_at).toLocaleString()} · {test.state.replaceAll('_', ' ')}{test.latency_ms == null ? '' : ` · ${test.latency_ms} ms`}</p>)}
                    </div>
                  </div>}
                </article>
              )
            })}
          </section>

          <details className="res-provider-advanced">
            <summary>Advanced settings</summary>
            <div className="res-config-col">
              <section className="panel" aria-label="Model operator">
                {hostedResources ? (
                  <button type="button" onClick={() => { providers.signOutHosted(); setMessage('') }} disabled={!providers.hostedActorId}>Sign out</button>
                ) : <button type="button" disabled={busy} onClick={() => void setup()}>Configure and select model operator</button>}
              </section>
              {providers.data && <>
                <section className="panel" aria-label="Execution configuration">
                  <h3>Execution configuration</h3>
                  <p>Mode: {providers.data.execution_mode}. Hosted execution: {providers.data.cloud_execution_enabled ? 'activated' : 'inactive'}.</p>
                  <p>Credential storage: {providers.data.credential_storage.replaceAll('_', ' ')}.</p>
                </section>
                {!hostedResources && <LocalQualificationReview key={runtime.actorId} actorId={runtime.actorId} />}
                <section className="panel" aria-label="Advanced provider settings">
                  <h3>Provider profile</h3>
                  <label>Profile<select value={selection} onChange={event => setSelection(event.target.value)}>
                    <option value="">New profile</option>
                    {[...savedProfiles, ...(providers.data.removed_profiles ?? [])].map(profile => <option key={profile.provider_name} value={profile.provider_name}>{profile.provider_name}{profile.removed ? ' (removed)' : ''}</option>)}
                  </select></label>
                  <div key={selection}>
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
                  </div>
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

              </>}
            </div>
          </details>
        </main>

      )}
    </div>
  )
}
