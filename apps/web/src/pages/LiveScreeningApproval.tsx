import { useRef, useState, type FormEvent } from 'react'
import { ApiError } from '../api/client'
import type { LiveScreeningApprovalProposal, LiveScreeningEvidenceInput } from '../state/screeningBenchmark'
import type { ProviderProfile } from '../state/useProviderConfigurationState'

const supported = new Set(['groq', 'gemini', 'openrouter'])

export function LiveScreeningApproval({ profiles, proposal, prepare, execute, discard }: {
  profiles: ProviderProfile[]
  proposal: LiveScreeningApprovalProposal | null
  prepare: (input: LiveScreeningEvidenceInput) => Promise<void>
  execute: (hash: string, input: LiveScreeningEvidenceInput) => Promise<'completed' | 'partial'>
  discard: () => void
}) {
  const [selection, setSelection] = useState('')
  const [phase, setPhase] = useState<'prepare' | 'execute' | null>(null)
  const [notice, setNotice] = useState('')
  const [error, setError] = useState('')
  const form = useRef<HTMLFormElement>(null)
  const active = useRef(false)
  const eligible = profiles.filter(profile => supported.has(profile.integration) && profile.selected_model && !profile.enabled && profile.credential_configured)
  const selected = eligible.find(profile => profile.provider_name === selection)

  function resetPlan() {
    discard()
    setNotice('')
    setError('')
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
    return {
      provider_name: selected.provider_name, expected_revision: selected.revision, evidence, paid_ceiling_usd: 0,
      ...(selected.integration === 'openrouter' ? { openrouter_byok_disabled: true as const } : {}),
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
      if (step === 'prepare') await prepare(input)
      if (step === 'execute' && proposal) {
        const outcome = await execute(proposal.plan_hash, input)
        setNotice(outcome === 'completed' ? 'Run completed. Open Live benchmark history to review it.' : 'Run ended with partial results. Open Live benchmark history to review it.')
      }
    } catch (failure) {
      if (step === 'execute') {
        discard()
        setError('The run could not be confirmed. Review Live benchmark history before preparing a new approval.')
      } else if (failure instanceof ApiError) {
        const code = failure.code
        setError(code === 'GROQ_CAPACITY_UNINITIALIZED' || code === 'LIVE_SCREENING_GROQ_ACCEPTANCE_REQUIRED'
          ? 'Complete the separately approved Groq smoke test for this saved key before screening.'
          : code === 'LIVE_SCREENING_EVIDENCE_EXPIRED'
            ? 'The evidence expired. Verify the account and quota again before preparing a run.'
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

  return <section className="panel" aria-label="Live benchmark approval">
    <h2>Live benchmark approval</h2>
    {!eligible.length ? <p>Save a credential and exact model in a disabled Groq, Gemini, or OpenRouter profile to prepare screening.</p> :
      <form ref={form} onSubmit={preparePlan}>
        <label>Saved provider and model
          <select required value={selection} disabled={phase !== null} onChange={event => {
            setSelection(event.target.value)
            const evidence = form.current?.elements.namedItem('evidence')
            if (evidence instanceof HTMLInputElement) evidence.value = ''
            resetPlan()
          }}>
            <option value="">Select a saved profile</option>
            {eligible.map(profile => <option key={profile.provider_name} value={profile.provider_name}>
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
        <button type="submit" disabled={!selected || phase !== null}>{phase === 'prepare' ? 'Preparing…' : 'Prepare live screening plan'}</button>
      </form>}
    {proposal && selected?.provider_name === proposal.plan.provider_name && <section aria-label="Exact live benchmark plan">
      <h3>Review the exact run</h3>
      <p>{proposal.plan.model} · {proposal.plan.dataset_version} · {proposal.plan.scoring_version}</p>
      <p>{proposal.plan.maximum_requests} requests maximum · {proposal.plan.maximum_output_tokens_per_request} completion tokens per request · ${proposal.plan.paid_ceiling_usd} paid ceiling</p>
      <p>{proposal.plan.timeout_seconds_per_request} seconds per request · {proposal.plan.concurrency} concurrent request · expires <time dateTime={proposal.plan.expires_at}>{new Date(proposal.plan.expires_at).toLocaleString()}</time></p>
      <p><code>{proposal.plan.endpoint}</code></p>
      <p>Approval hash <code>{proposal.plan_hash}</code></p>
      <details open>
        <summary>Exact request bodies</summary>
        <pre>{JSON.stringify(proposal.plan.requests, null, 2)}</pre>
      </details>
      <div className="res-btn-row">
        <button type="button" disabled={phase !== null} onClick={() => void submit('execute')}>Approve and run exact plan</button>
        <button type="button" className="secondary" disabled={phase !== null} onClick={resetPlan}>Discard plan</button>
      </div>
    </section>}
    {phase === 'execute' && <p role="status">Approved screening is running. Results will appear in Live benchmark history.</p>}
    {notice && <p role="status">{notice}</p>}
    {error && <p role="alert">{error}</p>}
  </section>
}
