import { useRef, useState, type FormEvent } from 'react'
import { ApiError } from '../api/client'
import { geminiJsonDiagnosticDataset, geminiJsonDiagnosticModel, groqReasoningDiagnosticDataset, groqReasoningDiagnosticModel, maxLiveScreeningComparisonRuns } from '../state/screeningBenchmark'
import type { LiveScreeningApprovalProposal, LiveScreeningEvidenceInput, ManualModelTestProposal, ManualModelTestResult } from '../state/screeningBenchmark'
import type { ProviderProfile } from '../state/useProviderConfigurationState'

const supported = new Set(['groq', 'gemini', 'openrouter'])

type ApprovalProps = { profiles: ProviderProfile[]; discard: () => void; testIntegrations?: string[] } & (
  | {
      mode?: 'screening'
      proposal: LiveScreeningApprovalProposal | null
      prepare: (input: LiveScreeningEvidenceInput) => Promise<void>
      execute: (hash: string, input: LiveScreeningEvidenceInput) => Promise<'completed' | 'partial'>
    }
  | {
      mode: 'manual'
      proposal: ManualModelTestProposal | null
      result: ManualModelTestResult | null
      prepare: (input: LiveScreeningEvidenceInput & { prompt: string }) => Promise<void>
      execute: (hash: string, input: LiveScreeningEvidenceInput & { prompt: string }) => Promise<void>
    }
)

const manualErrors: Record<string, string> = {
  authentication_failure: 'Check or replace the saved API key.',
  temporary_rate_limit: 'The provider rate-limited the request. Check the reset window before preparing another test.',
  hard_quota_exhausted: 'Verify fresh account quota before preparing another test.',
  model_unavailable: 'Refresh the model catalog and select an eligible model.',
  timeout: 'The provider did not respond within the approved time limit.',
  invalid_model_request: 'The provider rejected the request for this model.',
  malformed_provider_response: 'The provider response did not meet the approved model, usage, or content bounds.',
}

export function LiveScreeningApproval(props: ApprovalProps) {
  const { profiles, proposal, discard } = props
  const manual = props.mode === 'manual'
  const [selection, setSelection] = useState('')
  const [shortlist, setShortlist] = useState<string[]>([])
  const [phase, setPhase] = useState<'prepare' | 'execute' | null>(null)
  const [notice, setNotice] = useState('')
  const [error, setError] = useState('')
  const form = useRef<HTMLFormElement>(null)
  const active = useRef(false)
  const testIntegrations = props.testIntegrations ?? (manual ? [...supported, 'kilo'] : [...supported])
  const eligible = profiles.filter(profile => {
    if (!profile.selected_model || profile.enabled || !profile.credential_configured) return false
    if (!testIntegrations.includes(profile.integration)) return false
    if (profile.integration === 'kilo') {
      return /^[a-zA-Z0-9_.-]+\/[a-zA-Z0-9_.-]+:free$/.test(profile.selected_model) &&
        !profile.selected_model.startsWith('kilo-auto/')
    }
    return profile.integration !== 'aihubmix' || profile.selected_model.endsWith('-free')
  })
  const profileKey = (profile: ProviderProfile) => JSON.stringify([profile.provider_name, profile.selected_model, profile.revision])
  const chosenProfiles = eligible.filter(profile => shortlist.includes(profileKey(profile)))
  const options = !manual && chosenProfiles.length ? chosenProfiles : eligible
  const selected = options.find(profile => profile.provider_name === selection)
  let diagnostic: LiveScreeningEvidenceInput['dataset_version']
  if (!manual && selected?.integration === 'gemini' && selected.selected_model === geminiJsonDiagnosticModel) {
    diagnostic = geminiJsonDiagnosticDataset
  }
  if (!manual && selected?.integration === 'groq' && selected.selected_model === groqReasoningDiagnosticModel) {
    diagnostic = groqReasoningDiagnosticDataset
  }

  function resetPlan() {
    discard()
    setNotice('')
    setError('')
  }

  function selectProfile(provider: string) {
    setSelection(provider)
    const evidence = form.current?.elements.namedItem('evidence')
    if (evidence instanceof HTMLInputElement) evidence.value = ''
    const upstreamKeys = form.current?.elements.namedItem('openrouter_byok_disabled')
    if (upstreamKeys instanceof HTMLInputElement) upstreamKeys.checked = false
    resetPlan()
  }

  function shortlistProfile(profile: ProviderProfile, checked: boolean) {
    const key = profileKey(profile)
    const current = chosenProfiles.map(profileKey)
    const next = checked ? [...current, key] : current.filter(value => value !== key)
    setShortlist(next)
    if (selected && next.length && !next.includes(profileKey(selected))) selectProfile('')
  }

  async function readInput(): Promise<LiveScreeningEvidenceInput> {
    if (!selected || !form.current) throw new Error('Choose a saved provider and exact model.')
    const fields = new FormData(form.current)
    const control = form.current.elements.namedItem('evidence')
    const file = control instanceof HTMLInputElement ? control.files?.[0] : undefined
    if (!(file instanceof File) || !file.size || file.size > 16_384) throw new Error('Select a verified evidence JSON file under 16 KiB.')
    let evidence: Record<string, unknown>
    try {
      const parsed: unknown = JSON.parse(await file.text())
      if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) throw new Error()
      evidence = parsed as Record<string, unknown>
    } catch {
      throw new Error('Use a JSON object containing the verified account evidence.')
    }
    if (evidence.provider !== selected.provider_name || evidence.integration !== selected.integration ||
        !Array.isArray(evidence.models) || evidence.models.length !== 1 || evidence.models[0] !== selected.selected_model ||
        (selected.credential_fingerprint && evidence.credential_fingerprint !== selected.credential_fingerprint)) {
      throw new Error('Match the evidence to the selected provider, exact model and saved credential fingerprint.')
    }
    if (selected.integration === 'openrouter' && fields.get('openrouter_byok_disabled') !== 'on') {
      throw new Error('Verify that the OpenRouter workspace has no upstream provider keys.')
    }
    if (selected.integration === 'kilo' && evidence.external_billing_enabled !== false) {
      throw new Error('Kilo evidence must confirm that the account has no upstream keys or linked billing.')
    }
    if (selected.integration === 'cohere' && evidence.key_tier !== 'trial' && evidence.key_tier !== 'evaluation') {
      throw new Error('Cohere requires evidence for a trial or evaluation key.')
    }
    if (selected.integration === 'aihubmix' && evidence.fallback_disabled !== true) {
      throw new Error('AIHubMix requires evidence that API key model mapping and fallback are disabled.')
    }
    return {
      provider_name: selected.provider_name, expected_revision: selected.revision, evidence, paid_ceiling_usd: 0,
      ...(selected.integration === 'openrouter' ? { openrouter_byok_disabled: true as const } : {}),
      ...(diagnostic && fields.get('diagnostic') === 'on' ? { dataset_version: diagnostic } : {}),
    }
  }

  async function submit(step: 'prepare' | 'execute') {
    if (active.current || (step === 'execute' && !proposal)) return
    active.current = true
    setPhase(step)
    setError('')
    setNotice('')
    try {
      const input = await readInput()
      if (props.mode === 'manual') {
        const promptField = form.current?.elements.namedItem('prompt')
        const prompt = promptField instanceof HTMLTextAreaElement ? promptField.value : ''
        if (!prompt.trim()) throw new Error('Enter a test prompt.')
        if (step === 'prepare') await props.prepare({ ...input, prompt })
        if (step === 'execute' && proposal) await props.execute(proposal.plan_hash, { ...input, prompt })
      } else {
        if (step === 'prepare') await props.prepare(input)
        if (step === 'execute' && proposal) {
          const outcome = await props.execute(proposal.plan_hash, input)
          setNotice(outcome === 'completed' ? 'Run completed. Open Live benchmark history to review it.' : 'Run ended with partial results. Open Live benchmark history to review it.')
        }
      }
    } catch (failure) {
      if (step === 'execute') {
        discard()
        setError(manual
          ? 'The test could not be confirmed. Check the provider usage before approving another request.'
          : 'The run could not be confirmed. Review Live benchmark history before preparing a new approval.')
      } else if (failure instanceof ApiError) {
        const code = failure.code
        setError(code === 'GROQ_CAPACITY_UNINITIALIZED' || code === 'LIVE_SCREENING_GROQ_ACCEPTANCE_REQUIRED'
          ? 'Complete the separately approved Groq smoke test for this saved key before screening.'
          : code === 'LIVE_SCREENING_EVIDENCE_EXPIRED'
            ? 'The evidence expired. Verify the account and quota again before preparing a run.'
            : code === 'LIVE_SCREENING_QUOTA_UNAVAILABLE'
              ? 'The verified remaining quota must cover every request in this plan, including the model’s request weight.'
            : code === 'MANUAL_MODEL_TEST_SECRET'
              ? 'Remove credentials from the prompt.'
              : 'The server could not prepare the run. Verify the saved profile, free-tier evidence, and quota.')
      } else {
        setError(failure instanceof Error ? failure.message : 'The run could not be prepared.')
      }
    } finally {
      active.current = false
      setPhase(null)
    }
  }

  function preparePlan(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    void submit('prepare')
  }

  const title = manual ? 'Test an individual model' : 'Live benchmark approval'
  return <section className="panel" aria-label={title}>
    <h2>{title}</h2>
    {!manual && eligible.length > 1 && <fieldset disabled={phase !== null}>
      <legend>Models to benchmark</legend>
      <p>Choose up to {maxLiveScreeningComparisonRuns} profiles. Prepare and approve a separate run for each model.</p>
      {eligible.map(profile => {
        const key = profileKey(profile)
        const checked = shortlist.includes(key)
        return <label key={key}>
          <input type="checkbox" checked={checked} disabled={!checked && chosenProfiles.length >= maxLiveScreeningComparisonRuns}
            onChange={event => shortlistProfile(profile, event.target.checked)} />
          {profile.provider_name} · {profile.selected_model}
        </label>
      })}
    </fieldset>}
    {!eligible.length ? <p>Save a credential and exact model in a disabled profile {manual ? 'that supports individual model tests' : 'that supports live benchmarks'}.</p> :
      <form ref={form} onSubmit={preparePlan}>
        <label>Saved provider and model
          <select required value={selected?.provider_name ?? ''} disabled={phase !== null} onChange={event => selectProfile(event.target.value)}>
            <option value="">Select a saved profile</option>
            {options.map(profile => <option key={profile.provider_name} value={profile.provider_name}>
              {profile.provider_name} · {profile.selected_model}
            </option>)}
          </select>
        </label>
        <label>Verified free-tier evidence (JSON)
          <input type="file" name="evidence" accept=".json,application/json" required disabled={phase !== null} onChange={resetPlan} />
        </label>
        <p>Use current account evidence for the saved key and exact model. Enter the API key only in the provider credential field.</p>
        {selected?.integration === 'openrouter' && <label>
          <input type="checkbox" name="openrouter_byok_disabled" required disabled={phase !== null} onChange={resetPlan} />
          I verified that this OpenRouter workspace has no upstream provider keys
        </label>}
        {selected?.integration === 'kilo' && <p>
          Use an exact Kilo :free model and account evidence with external_billing_enabled set to false after checking for upstream keys and linked billing.
        </p>}
        {selected?.integration === 'cohere' && <p>Use a confirmed free Cohere trial or evaluation key.</p>}
        {selected?.integration === 'aihubmix' && <p>Use a free trial model with key fallback and model mapping disabled. Enter the remaining weighted quota and the selected model’s request weight.</p>}
        {selected && diagnostic && <label key={profileKey(selected)}>
          <input type="checkbox" name="diagnostic" disabled={phase !== null} onChange={resetPlan} />
          {diagnostic === geminiJsonDiagnosticDataset
            ? 'Gemini structured JSON diagnostic (two cases)'
            : 'Groq low-reasoning diagnostic (one case)'}
        </label>}
        {manual && <label>Test prompt
          <textarea name="prompt" required maxLength={2000} disabled={phase !== null} onChange={resetPlan} />
        </label>}
        <button type="submit" disabled={!selected || phase !== null}>
          {phase === 'prepare' ? 'Preparing…' : manual ? 'Prepare one-request model test' : 'Prepare live screening plan'}
        </button>
      </form>}
    {proposal && selected?.provider_name === proposal.plan.provider_name && <section aria-label={manual ? 'Exact manual test plan' : 'Exact live benchmark plan'}>
      <h3>Review the exact run</h3>
      <p>{proposal.plan.model}{'requests' in proposal.plan && ` · ${proposal.plan.dataset_version} · ${proposal.plan.scoring_version}`}</p>
      {'requests' in proposal.plan && proposal.plan.dataset_version === geminiJsonDiagnosticDataset &&
        <p>Two-case diagnostic for coding and debugging. Results appear under a separate dataset.</p>}
      {'requests' in proposal.plan && proposal.plan.dataset_version === groqReasoningDiagnosticDataset &&
        <p>One quota-reasoning case with low reasoning effort. Results appear under a separate dataset.</p>}
      <p>{proposal.plan.maximum_requests} {proposal.plan.maximum_requests === 1 ? 'request' : 'requests'} maximum · {proposal.plan.maximum_output_tokens_per_request} completion tokens per request · ${proposal.plan.paid_ceiling_usd} paid ceiling</p>
      <p>{proposal.plan.timeout_seconds_per_request} seconds per request · {proposal.plan.concurrency} concurrent request · expires <time dateTime={proposal.plan.expires_at}>{new Date(proposal.plan.expires_at).toLocaleString()}</time></p>
      <p><code>{proposal.plan.endpoint}</code></p>
      <p>Approval hash <code>{proposal.plan_hash}</code></p>
      {'requests' in proposal.plan && <details open>
        <summary>Exact request bodies</summary>
        <pre>{JSON.stringify(proposal.plan.requests, null, 2)}</pre>
      </details>}
      <div className="res-btn-row">
        <button type="button" disabled={phase !== null} onClick={() => void submit('execute')}>Approve and run exact plan</button>
        <button type="button" className="secondary" disabled={phase !== null} onClick={resetPlan}>Discard plan</button>
      </div>
    </section>}
    {phase === 'execute' && <p role="status">{manual ? 'Approved model test is running.' : 'Approved screening is running. Results will appear in Live benchmark history.'}</p>}
    {props.mode === 'manual' && props.result && <section aria-label="Model test result">
      <h3>{props.result.provider_name} · {props.result.model}</h3>
      <p>{Math.round(props.result.latency_ms)} ms</p>
      {props.result.error_category
        ? <p role="alert">{manualErrors[props.result.error_category] ?? 'The provider could not complete the test.'} ({props.result.error_category})</p>
        : <>
            <p>Input tokens {props.result.input_tokens ?? 'unreported'} · Output tokens {props.result.output_tokens ?? 'unreported'} · {props.result.usage_quality}</p>
            <pre>{props.result.response}</pre>
          </>}
    </section>}
    {notice && <p role="status">{notice}</p>}
    {error && <p role="alert">{error}</p>}
  </section>
}
