import { useCallback, useEffect, useRef, useState } from 'react'
import { request } from '../api/client'
import type { ModelPoolView } from './modelPool'
import type { LiveScreeningApprovalProposal, LiveScreeningEvidenceInput, LiveScreeningRecord, LiveScreeningSummary, ManualModelTestProposal, ManualModelTestResult, ManualModelTestSummary, ScreeningComparison, ScreeningConfig, ScreeningRunSummary } from './screeningBenchmark'
import { maxLiveScreeningComparisonRuns } from './screeningBenchmark'
import { hostedResources, setResourcesToken } from '../api/resourcesSession'

const liveScreeningPath = '/api/model-configuration/benchmarks/screening/live'
const manualTestPath = '/api/model-configuration/benchmarks/manual'
type ManualTestInput = LiveScreeningEvidenceInput & { prompt: string }
type SignedManualProposal = ManualModelTestProposal & { plan_signature: string }
const liveScreeningRunsPath = liveScreeningPath + '/runs'
type SignedScreeningProposal = LiveScreeningApprovalProposal & { plan_signature: string }
const screeningPath = '/api/model-configuration/benchmarks/screening/fixtures'

export const textCapabilities = ['chat', 'text_generation', 'code_generation', 'code_editing', 'reasoning', 'structured_output'] as const
export interface ProviderIntegration {
  id: string
  label: string
  metadata_check: 'unavailable' | 'public_catalog' | 'credentialed'
  inference_supported: boolean
  manual_test_supported?: boolean
  credential_test_supported?: boolean
}
export interface ProviderProfile {
  provider_name: string; integration: string
  selected_model: string; priority: number; model_assignments: Partial<Record<typeof textCapabilities[number], string>>
  enabled: boolean; revision: number; credential_configured: boolean; credential_evidence_matches: boolean; state: string
  standing_route_active?: boolean
  standing_capabilities?: typeof textCapabilities[number][]
  credential_fingerprint?: string | null
  cloudflare_account_id?: string | null
  removed?: boolean
}
export interface ProviderConfiguration {
  integrations: ProviderIntegration[]; profiles: ProviderProfile[]; execution_mode: 'disabled' | 'local_only' | 'free_only'
  cloud_execution_enabled: boolean; credential_storage: 'windows_dpapi' | 'temporary_encrypted' | 'persistent_encrypted' | 'unavailable'
  live_screening_available?: boolean
  credential_expires_at?: string | null
  removed_profiles?: ProviderProfile[]
  model_pool?: ModelPoolView | null
  onboarding?: Record<string, {
    profile_revision: number
    status: 'queued' | 'discovering' | 'checked' | 'blocked'
    catalog: ProviderMetadata | null
    quota_model?: string | null
    live_test?: ProviderLiveTest | null
    last_qualification?: ProviderLiveTest | null
    last_inference?: ProviderLiveTest | null
    quota_observations?: ProviderQuotaObservation[]
    groq_daily_quota?: { limit: number; remaining: number; observed_at: string } | null
    last_checked_at: string | null
    next_check_at: string | null
    blocker: 'verified_evidence_required' | 'credential_unavailable' | 'permission_revoked' | null
    recent_tests?: { tested_at: string; state: string; latency_ms: number | null }[]
  }>
}
export interface ProviderQuotaObservation {
  source: 'provider' | 'estimated' | 'documented' | 'observed' | 'local'
  unit: 'requests' | 'tokens' | 'input_tokens' | 'credits' | 'neurons'
  window: 'second' | 'minute' | 'hour' | 'day' | 'month' | 'lifetime' | 'last_30_days' | 'unspecified'
  scope?: 'model' | 'account' | 'gateway' | 'key' | 'project'
  label?: 'free' | 'rate_limit' | 'quest' | 'spending_cap' | 'telemetry'
  limit?: number | null
  remaining?: number | null
  used?: number | null
  resets_at?: string | null
  valid_until?: string | null
  observed_at?: string | null
}
export interface ProviderLiveTest {
  status: 'queued' | 'running' | 'passed' | 'failed' | 'blocked' | 'interrupted'
  requested_at: string
  finished_at?: string | null
  last_successful_at?: string | null
  model?: string | null
  reason?: string | null
  prompt?: string | null
  response?: string | null
  latency_ms?: number | null
  input_tokens?: number | null
  output_tokens?: number | null
  planning_passed?: boolean | null
  quality_percent?: number | null
  structured_responses?: number | null
  rescored_from_archive?: boolean
  original_quality_percent?: number | null
  qualification_checks?: Record<string, string> | null
  screened_roles?: string[]
  screened_role?: 'bounded_text_planning' | null
  qualification_authority?: 'owner_attested' | 'provider_documented' | 'verified_allowance' | null
  measured_responses?: number | null
  expected_responses?: number | null
  mean_latency_ms?: number | null
  reported_input_tokens?: number | null
  reported_output_tokens?: number | null
}
export interface ProviderMetadata {
  provider_name: string; profile_revision: number; state: string; exact_model_available: boolean | null; models: string[]
  credential_authenticated?: boolean | null; provider_key_usage_usd?: number | null
  latency_ms?: number | null
  model_count?: number | null
  catalog_complete?: boolean | null
  openrouter_daily_quota?: { limit: number; remaining: number; observed_at: string } | null
  quota_observations?: ProviderQuotaObservation[]
}
export interface GroqSmokeResult {
  id: string; provider: 'groq'; model: string; dataset_version: string; task_id: string
  category: string; difficulty: string; prompt_version: string; scoring_version: string
  prompt: string; mode: string; temperature: number; reasoning_effort: string
  maximum_output_tokens: number; maximum_requests: number; timeout_seconds: number; paid_ceiling_usd: 0
  created_at: string; plan_hash: string; policy_digest: string; status: GroqAcceptance['status']
  result_code: string | null; score: 1 | null
  measurement: { observed_at: string; latency_ms: number; input_tokens: number; output_tokens: number; response: { ok: true } } | null
  quota_observation: GroqAcceptance['quota_observation']
}

export interface GroqAcceptance {
  id: string; plan_hash: string; status: 'prepared' | 'approved' | 'dispatch_started' | 'succeeded' | 'failed' | 'uncertain'
  initialized_capacity: boolean; result_code: string | null
  smoke_measurement?: GroqSmokeResult['measurement']
  plan: { provider_name: string; profile_revision: number; expires_at: string; endpoint: string; maximum_requests: 1; paid_ceiling_usd: 0; ongoing_activation: false; token_reservation: number; policy_digest: string; request_body: Record<string, unknown>; evidence: { account_id: string; model: string; limits: { rpm: number; rpd: number; tpm: number; tpd: number } } }
  quota_observation: { received_at: string; rpd_remaining: number; rpd_resets_at: string; tpm_remaining: number; tpm_resets_at: string } | null
}

/** Redacted projection only. Credentials pass directly to fetch and never enter shared state. */
export function useProviderConfigurationState(localActorId: string, selectActor: (id: string) => void) {
  const [hostedActorId, setHostedActorId] = useState('')
  const actorId = hostedResources ? hostedActorId : localActorId
  const [active, setActive] = useState(false)
  const [localIntegrations, setLocalIntegrations] = useState<ProviderIntegration[]>([])
  useEffect(() => {
    if (!active || actorId || hostedResources) return
    let cancelled = false
    void request<ProviderIntegration[]>('/api/model-configuration/integrations')
      .then(data => { if (!cancelled && Array.isArray(data)) setLocalIntegrations(data) })
      .catch(() => { /* The authorized profile projection can also supply integrations. */ })
    return () => { cancelled = true }
  }, [active, actorId])
  const [projection, setProjection] = useState<{ actorId: string; data: ProviderConfiguration | null; error: string | null; loading: boolean }>({ actorId: '', data: null, error: null, loading: false })
  const generation = useRef(0)
  const [catalog, setCatalog] = useState<{ actorId: string; result: ProviderMetadata } | null>(null)
  const [acceptanceProjection, setAcceptanceProjection] = useState<{ actorId: string; result: GroqAcceptance } | null>(null)
  const [benchmarkHistory, setBenchmarkHistory] = useState<{ actorId: string; runs: GroqSmokeResult[] } | null>(null)
  const [screening, setScreening] = useState<{ actorId: string; result: ScreeningComparison } | null>(null)
  const [screeningHistory, setScreeningHistory] = useState<{
    actorId: string; runs: ScreeningRunSummary[] | null; unavailable: boolean
  } | null>(null)
  const [liveRuns, setLiveRuns] = useState<{ actorId: string; runs: LiveScreeningSummary[] } | null>(null)
  const [liveReports, setLiveReports] = useState<{ actorId: string; records: LiveScreeningRecord[] } | null>(null)
  const [liveProposal, setLiveProposal] = useState<{
    actorId: string; proposal: LiveScreeningApprovalProposal; revision: number
  } | null>(null)
  const signedProposal = useRef<{ actorId: string; approval: SignedScreeningProposal; revision: number } | null>(null)
  const manualApproval = useRef<SignedManualProposal | null>(null)
  const manualTicket = useRef(0)
  const manualHistoryTicket = useRef(0)
  const [manualRuns, setManualRuns] = useState<{ actorId: string; runs: ManualModelTestSummary[] } | null>(null)
  const [manualProjection, setManualProjection] = useState<{
    actorId: string; proposal: ManualModelTestProposal; revision: number
  } | null>(null)
  const [manualResponse, setManualResponse] = useState<{ actorId: string; result: ManualModelTestResult } | null>(null)
  const liveProposalTicket = useRef(0)
  const liveHistoryTicket = useRef(0)
  const liveReportTicket = useRef(0)
  const screeningTicket = useRef(0)
  const screeningHistoryTicket = useRef(0)
  const historyTicket = useRef(0)
  const [benchmarkHistoryStale, setBenchmarkHistoryStale] = useState(false)
  const currentActor = useRef(actorId)
  useEffect(() => { currentActor.current = actorId }, [actorId])
  const refreshProviders = useCallback(async (operator = actorId) => {
    if (!operator) return
    const ticket = ++generation.current
    setProjection(previous => ({ actorId: operator, data: previous.actorId === operator ? previous.data : null, loading: true, error: null }))
    try {
      const data = await request<ProviderConfiguration>('/api/model-configuration/profiles', { headers: { 'X-Jarvis-Actor-Id': operator } })
      if (ticket === generation.current) setProjection({ actorId: operator, data, error: null, loading: false })
    } catch {
      if (ticket === generation.current) setProjection({ actorId: operator, data: null, error: 'Provider settings could not be loaded. Sign in or select an authorized model operator.', loading: false })
    }
  }, [actorId])
  useEffect(() => {
    let cancelled = false
    if (active) void Promise.resolve().then(() => { if (!cancelled) void refreshProviders() })
    return () => { cancelled = true; generation.current += 1 }
  }, [active, refreshProviders])
  const hasPendingDiscovery = Object.values(projection.data?.onboarding ?? {}).some(
    job => job.status === 'queued' || job.status === 'discovering',
  )
  useEffect(() => {
    if (!active || !actorId) return
    const timer = window.setInterval(() => {
      if (currentActor.current === actorId && !document.hidden) void refreshProviders()
    }, hasPendingDiscovery ? 5000 : 60_000)
    return () => window.clearInterval(timer)
  }, [active, actorId, hasPendingDiscovery, refreshProviders])
  const signInHosted = useCallback(async (token: string) => {
    setResourcesToken(token.trim())
    try {
      const data = await request<ProviderConfiguration>('/api/model-configuration/profiles')
      setHostedActorId('hosted-operator')
      setProjection({ actorId: 'hosted-operator', data, error: null, loading: false })
    } catch (error) {
      setResourcesToken('')
      throw error
    }
  }, [])
  const signOutHosted = useCallback(() => {
    manualHistoryTicket.current += 1
    setManualRuns(null)
    manualTicket.current += 1
    manualApproval.current = null
    setManualProjection(null)
    setManualResponse(null)
    generation.current += 1
    currentActor.current = ''
    setResourcesToken('')
    setHostedActorId('')
    setProjection({ actorId: '', data: null, error: null, loading: false })
    setCatalog(null)
    setAcceptanceProjection(null)
    screeningTicket.current += 1
    setScreening(null)
    screeningHistoryTicket.current += 1
    setScreeningHistory(null)
    liveProposalTicket.current += 1
    signedProposal.current = null
    setLiveProposal(null)
    liveHistoryTicket.current += 1
    liveReportTicket.current += 1
    setLiveRuns(null)
    setLiveReports(null)
    historyTicket.current += 1
    setBenchmarkHistory(null)
    setBenchmarkHistoryStale(false)
  }, [])
  const configureOperator = useCallback(async () => {
    const result = await request<{ actor_id: string }>('/api/model-configuration/setup', {
      method: 'POST', body: JSON.stringify({ confirmation: 'configure_model_operator' }),
    })
    selectActor(result.actor_id)
    return result.actor_id
  }, [selectActor])
  const saveProvider = useCallback(async (body: unknown) => {
    await request<ProviderProfile>('/api/model-configuration/profiles', {
      method: 'POST', headers: { 'X-Jarvis-Actor-Id': actorId }, body: JSON.stringify(body),
    })
    if (currentActor.current === actorId) await refreshProviders()
  }, [actorId, refreshProviders])
  const onboardProvider = useCallback(async (body: {
    integration: string; api_key?: string; provider_name?: string; expected_revision?: number
    confirm_groq_free?: true
    confirm_free_model?: string
    cloudflare_account_id?: string
  }, operator = actorId) => {
    const profile = await request<ProviderProfile>('/api/model-configuration/profiles/test-and-save', {
      method: 'POST', headers: { 'X-Jarvis-Actor-Id': operator }, body: JSON.stringify(body),
    })
    if (currentActor.current === operator) await refreshProviders(operator)
    return profile
  }, [actorId, refreshProviders])
  const retestProvider = useCallback(async (profile: ProviderProfile) => {
    await request<ProviderProfile>('/api/model-configuration/profiles/retest', {
      method: 'POST', headers: { 'X-Jarvis-Actor-Id': actorId },
      body: JSON.stringify({ integration: profile.integration, provider_name: profile.provider_name, expected_revision: profile.revision }),
    })
    if (currentActor.current === actorId) await refreshProviders()
  }, [actorId, refreshProviders])
  const manageProvider = useCallback(async (
    provider: ProviderProfile, action: 'disable' | 'remove_credential' | 'remove',
  ) => {
    await request<ProviderProfile>(`/api/model-configuration/profiles/${encodeURIComponent(provider.provider_name)}/manage`, {
      method: 'POST', headers: { 'X-Jarvis-Actor-Id': actorId },
      body: JSON.stringify({ expected_revision: provider.revision, action }),
    })
    if (currentActor.current === actorId) await refreshProviders()
  }, [actorId, refreshProviders])
  const checkMetadata = useCallback(async (provider: string, revision: number) => {
    const ticket = generation.current
    const result = await request<ProviderMetadata>(`/api/model-configuration/profiles/${encodeURIComponent(provider)}/metadata`, {
      method: 'POST', headers: { 'X-Jarvis-Actor-Id': actorId }, body: JSON.stringify({ expected_revision: revision }),
    })
    if (ticket === generation.current && currentActor.current === actorId) {
      setCatalog({ actorId, result })
      if (result.quota_observations?.length) await refreshProviders()
    }
  }, [actorId, refreshProviders])
  const prepareGroqAcceptance = useCallback(async (body: unknown) => {
    const result = await request<GroqAcceptance>('/api/model-configuration/groq/acceptance/prepare', {
      method: 'POST', headers: { 'X-Jarvis-Actor-Id': actorId }, body: JSON.stringify(body),
    })
    if (currentActor.current === actorId) setAcceptanceProjection({ actorId, result })
  }, [actorId])
  const refreshBenchmarkHistory = useCallback(async () => {
    if (!actorId) return
    const ticket = ++historyTicket.current
    try {
      const runs = await request<GroqSmokeResult[]>('/api/model-configuration/benchmarks/groq-smoke', {
        headers: { 'X-Jarvis-Actor-Id': actorId },
      })
      if (historyTicket.current === ticket && currentActor.current === actorId) {
        setBenchmarkHistory({ actorId, runs })
        setBenchmarkHistoryStale(false)
      }
    } catch (error) {
      if (historyTicket.current === ticket && currentActor.current === actorId) {
        setBenchmarkHistoryStale(true)
      }
      throw error
    }
  }, [actorId])
  const recordGroqAcceptance = useCallback(async (result: GroqAcceptance) => {
    if (currentActor.current !== actorId) return
    setAcceptanceProjection({ actorId, result })
    if (['succeeded', 'failed', 'uncertain'].includes(result.status)) {
      // The acceptance outcome has already been recorded. History refresh is read-only.
      await refreshBenchmarkHistory().catch(() => undefined)
    }
  }, [actorId, refreshBenchmarkHistory])
  const refreshGroqAcceptance = useCallback(async (identifier: string) => {
    const result = await request<GroqAcceptance>(`/api/model-configuration/groq/acceptance/${encodeURIComponent(identifier)}`, {
      headers: { 'X-Jarvis-Actor-Id': actorId },
    })
    await recordGroqAcceptance(result)
  }, [actorId, recordGroqAcceptance])
  const approveAndExecuteGroqAcceptance = useCallback(async (identifier: string, hash: string) => {
    const current = acceptanceProjection?.actorId === actorId ? acceptanceProjection.result : null
    if (!current || current.id !== identifier || current.plan_hash !== hash || !['prepared', 'approved'].includes(current.status)) throw new Error('Review the current acceptance plan first')
    const base = `/api/model-configuration/groq/acceptance/${encodeURIComponent(identifier)}`
    if (current.status === 'prepared') {
      const approved = await request<GroqAcceptance>(`${base}/approve`, {
        method: 'POST', headers: { 'X-Jarvis-Actor-Id': actorId }, body: JSON.stringify({ expected_plan_hash: hash, confirmation: 'approve_exactly_one_groq_request' }),
      })
      if (currentActor.current !== actorId) throw new Error('Operator changed')
      setAcceptanceProjection({ actorId, result: approved })
    }
    if (currentActor.current !== actorId) throw new Error('Operator changed')
    const result = await request<GroqAcceptance>(`${base}/execute`, {
      method: 'POST', headers: { 'X-Jarvis-Actor-Id': actorId }, body: JSON.stringify({ expected_plan_hash: hash }),
    })
    await recordGroqAcceptance(result)
  }, [acceptanceProjection, actorId, recordGroqAcceptance])
  const refreshScreeningHistory = useCallback(async () => {
    if (!actorId) return
    const ticket = ++screeningHistoryTicket.current
    try {
      const runs = await request<ScreeningRunSummary[]>(screeningPath, { headers: { 'X-Jarvis-Actor-Id': actorId } })
      if (ticket === screeningHistoryTicket.current && currentActor.current === actorId) {
        setScreeningHistory({ actorId, runs, unavailable: false })
      }
    } catch {
      if (ticket === screeningHistoryTicket.current && currentActor.current === actorId) {
        setScreeningHistory({ actorId, runs: null, unavailable: true })
      }
    }
  }, [actorId])
  useEffect(() => {
    if (!active || !actorId) return
    let cancelled = false
    void Promise.resolve().then(() => { if (!cancelled) void refreshScreeningHistory() })
    return () => {
      cancelled = true
      screeningHistoryTicket.current += 1
    }
  }, [active, actorId, refreshScreeningHistory])
  const openScreeningRun = useCallback(async (runId: string) => {
    if (!actorId) return
    const ticket = ++screeningTicket.current
    const result = await request<ScreeningComparison>(screeningPath + '/' + encodeURIComponent(runId), {
      headers: { 'X-Jarvis-Actor-Id': actorId },
    })
    if (screeningTicket.current === ticket && currentActor.current === actorId) {
      setScreening({ actorId, result })
    }
  }, [actorId])
  const runScreeningFixtures = useCallback(async (config: ScreeningConfig) => {
    if (!actorId) return
    const ticket = ++screeningTicket.current
    const result = await request<ScreeningComparison>(screeningPath, {
      method: 'POST', headers: { 'X-Jarvis-Actor-Id': actorId }, body: JSON.stringify(config),
    })
    if (screeningTicket.current === ticket && currentActor.current === actorId) {
      setScreening({ actorId, result })
    }
    if (currentActor.current === actorId) await refreshScreeningHistory()
  }, [actorId, refreshScreeningHistory])
  const refreshLiveScreening = useCallback(async () => {
    if (!actorId) return
    const ticket = ++liveHistoryTicket.current
    const runs = await request<LiveScreeningSummary[]>(liveScreeningRunsPath, { headers: { 'X-Jarvis-Actor-Id': actorId } })
    if (ticket === liveHistoryTicket.current && currentActor.current === actorId) setLiveRuns({ actorId, runs })
  }, [actorId])
  const openLiveScreening = useCallback(async (runIds: string[]) => {
    if (!actorId) return
    if (runIds.length > maxLiveScreeningComparisonRuns) throw new Error('Too many runs selected')
    const ticket = ++liveReportTicket.current
    const records = await Promise.all(runIds.map(id =>
      request<LiveScreeningRecord>(liveScreeningRunsPath + '/' + encodeURIComponent(id), {
        headers: { 'X-Jarvis-Actor-Id': actorId },
      }),
    ))
    if (ticket === liveReportTicket.current && currentActor.current === actorId) setLiveReports({ actorId, records })
  }, [actorId])
  const discardLiveProposal = useCallback(() => {
    liveProposalTicket.current += 1
    signedProposal.current = null
    setLiveProposal(null)
  }, [])
  const prepareLiveScreening = useCallback(async (body: LiveScreeningEvidenceInput) => {
    if (!actorId || currentActor.current !== actorId) throw new Error('Operator changed')
    discardLiveProposal()
    const ticket = liveProposalTicket.current
    const approval = await request<SignedScreeningProposal>(liveScreeningPath + '/prepare', {
      method: 'POST', headers: { 'X-Jarvis-Actor-Id': actorId }, body: JSON.stringify(body),
    })
    if (ticket !== liveProposalTicket.current || currentActor.current !== actorId) return
    signedProposal.current = { actorId, approval, revision: body.expected_revision }
    setLiveProposal({ actorId, proposal: { plan: approval.plan, plan_hash: approval.plan_hash }, revision: body.expected_revision })
  }, [actorId, discardLiveProposal])
  const executeLiveScreening = useCallback(async (hash: string, body: LiveScreeningEvidenceInput) => {
    const review = signedProposal.current
    if (!review || review.actorId !== actorId || currentActor.current !== actorId ||
        hash !== review.approval.plan_hash || body.provider_name !== review.approval.plan.provider_name ||
        body.expected_revision !== review.revision || Date.now() >= Date.parse(review.approval.plan.expires_at)) {
      throw new Error('Review a current screening plan first')
    }
    const { approval } = review
    // Consume the local approval before sending, including if transport fails.
    discardLiveProposal()
    try {
      const report = await request<NonNullable<LiveScreeningRecord['report']>>(liveScreeningPath + '/execute', {
        method: 'POST', headers: { 'X-Jarvis-Actor-Id': actorId }, body: JSON.stringify({
          ...body, run_id: approval.plan.run_id, expires_at: approval.plan.expires_at,
          expected_plan_hash: approval.plan_hash, plan_signature: approval.plan_signature,
          confirmation: 'approve_exact_live_screening_at_zero_cost',
        }),
      })
      return report.result.quality_percent != null ? 'completed' : 'partial'
    } finally {
      if (currentActor.current === actorId) {
        // Reconcile the saved run after success or an uncertain transport outcome using reads only.
        await Promise.allSettled([refreshLiveScreening(), openLiveScreening([approval.plan.run_id]), refreshProviders(actorId)])
      }
    }
  }, [actorId, discardLiveProposal, openLiveScreening, refreshLiveScreening, refreshProviders])
  const refreshManualTestHistory = useCallback(async () => {
    if (!actorId || currentActor.current !== actorId) return
    const ticket = ++manualHistoryTicket.current
    const runs = await request<ManualModelTestSummary[]>(manualTestPath + '/runs', { headers: { 'X-Jarvis-Actor-Id': actorId } })
    if (ticket === manualHistoryTicket.current && currentActor.current === actorId) setManualRuns({ actorId, runs })
  }, [actorId])
  const discardManualTest = useCallback(() => {
    manualTicket.current += 1
    manualApproval.current = null
    setManualProjection(null)
    setManualResponse(null)
  }, [])
  const prepareManualTest = useCallback(async (body: ManualTestInput) => {
    if (!actorId || currentActor.current !== actorId) throw new Error('Operator changed')
    discardManualTest()
    const ticket = manualTicket.current
    const approval = await request<SignedManualProposal>(manualTestPath + '/prepare', {
      method: 'POST', headers: { 'X-Jarvis-Actor-Id': actorId }, body: JSON.stringify(body),
    })
    if (ticket !== manualTicket.current || currentActor.current !== actorId) return
    manualApproval.current = approval
    setManualProjection({ actorId, proposal: { plan: approval.plan, plan_hash: approval.plan_hash }, revision: body.expected_revision })
  }, [actorId, discardManualTest])
  const manualTestProposal = manualProjection?.actorId === actorId && projection.actorId === actorId &&
    projection.data?.live_screening_available && projection.data.profiles.some(profile =>
      !profile.enabled && profile.credential_configured && profile.revision === manualProjection.revision &&
      profile.provider_name === manualProjection.proposal.plan.provider_name &&
      profile.selected_model === manualProjection.proposal.plan.model)
    ? manualProjection.proposal : null
  const executeManualTest = useCallback(async (hash: string, body: ManualTestInput) => {
    const approval = manualApproval.current
    if (!actorId || currentActor.current !== actorId || !manualTestProposal ||
        !approval || hash !== approval.plan_hash || hash !== manualTestProposal.plan_hash ||
        body.provider_name !== approval.plan.provider_name ||
        body.expected_revision !== manualProjection?.revision ||
        Date.now() >= Date.parse(approval.plan.expires_at)) {
      throw new Error('Review a current model test plan first')
    }
    discardManualTest()
    const ticket = manualTicket.current
    const result = await request<ManualModelTestResult>(manualTestPath + '/execute', {
      method: 'POST', headers: { 'X-Jarvis-Actor-Id': actorId }, body: JSON.stringify({
        ...body, run_id: approval.plan.run_id, expires_at: approval.plan.expires_at,
        expected_plan_hash: hash, plan_signature: approval.plan_signature,
        confirmation: 'approve_exact_manual_model_test_at_zero_cost',
      }),
    })
    if (ticket === manualTicket.current && currentActor.current === actorId) {
      setManualResponse({ actorId, result })
    }
  }, [actorId, discardManualTest, manualProjection, manualTestProposal])
  const visibleLiveProposal = liveProposal?.actorId === actorId && projection.actorId === actorId &&
    projection.data?.live_screening_available && projection.data.profiles.some(profile =>
      !profile.enabled && profile.credential_configured &&
      profile.provider_name === liveProposal.proposal.plan.provider_name &&
      profile.selected_model === liveProposal.proposal.plan.model && profile.revision === liveProposal.revision)
    ? liveProposal.proposal : null
  const metadata = catalog?.actorId === actorId && projection.actorId === actorId && projection.data?.profiles.some(
    profile => profile.provider_name === catalog.result.provider_name && profile.revision === catalog.result.profile_revision,
  ) ? catalog.result : null
  return { active, setActive, configureOperator, signInHosted, signOutHosted, hostedActorId, saveProvider, onboardProvider, retestProvider, manageProvider, refreshProviders, checkMetadata, metadata, localIntegrations,
    prepareGroqAcceptance, refreshGroqAcceptance, approveAndExecuteGroqAcceptance, refreshBenchmarkHistory,
    runScreeningFixtures, openScreeningRun, refreshScreeningHistory,
    liveScreeningRuns: liveRuns?.actorId === actorId ? liveRuns.runs : null,
    liveScreeningReports: liveReports?.actorId === actorId ? liveReports.records : [],
    refreshLiveScreening, openLiveScreening,
    liveScreeningProposal: visibleLiveProposal,
    prepareLiveScreening, executeLiveScreening, discardLiveProposal,
    manualTestProposal, prepareManualTest, executeManualTest, discardManualTest,
    manualTestRuns: manualRuns?.actorId === actorId ? manualRuns.runs : null,
    refreshManualTestHistory,
    manualTestResult: manualResponse?.actorId === actorId && projection.actorId === actorId
      ? manualResponse.result : null,
    screeningRuns: screeningHistory?.actorId === actorId ? screeningHistory.runs : null,
    screeningHistoryUnavailable: screeningHistory?.actorId === actorId && screeningHistory.unavailable,
    screeningComparison: screening?.actorId === actorId ? screening.result : null,
    benchmarkHistoryStale,
    benchmarkRuns: benchmarkHistory?.actorId === actorId ? benchmarkHistory.runs : null,
    acceptance: acceptanceProjection?.actorId === actorId ? acceptanceProjection.result : null,
    data: projection.actorId === actorId ? projection.data : null,
    error: projection.actorId === actorId ? projection.error : null,
    loading: projection.actorId === actorId && projection.loading }
}
