import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, it, vi } from 'vitest'
import type { LiveScreeningApprovalProposal } from '../state/screeningBenchmark'
import type { ProviderProfile } from '../state/useProviderConfigurationState'
import { LiveScreeningApproval } from './LiveScreeningApproval'

it('reveals the exact request before asking for a separate execution action', async () => {
  const profile: ProviderProfile = {
    provider_name: 'groq', integration: 'groq', selected_model: 'sample',
    priority: 50, model_assignments: {}, enabled: false, revision: 4,
    credential_configured: true, credential_evidence_matches: false, state: 'disabled',
  }
  const evidence = { provider: 'groq', integration: 'groq', models: ['sample'] }
  const props = {
    profiles: [profile], prepare: vi.fn().mockResolvedValue(undefined),
    execute: vi.fn().mockResolvedValue('completed'), discard: vi.fn(),
  }
  const proposal: LiveScreeningApprovalProposal = {
    plan_hash: 'exact-plan-hash',
    plan: { run_id: 'review-sample', provider_name: 'groq', model: 'sample', endpoint: 'https://example.invalid/chat/completions',
      dataset_version: 'jarvis-screening/1', scoring_version: 'deterministic/1', expires_at: '2099-12-17T18:01:00Z',
      maximum_requests: 5, maximum_output_tokens_per_request: 256, timeout_seconds_per_request: 5, concurrency: 1,
      paid_ceiling_usd: 0, requests: [{ model: 'sample' }],
    },
  }
  const { rerender } = render(<LiveScreeningApproval {...props} proposal={null} />)
  fireEvent.change(screen.getByLabelText('Saved provider and model'), { target: { value: 'groq' } })
  const file = new File([JSON.stringify(evidence)], 'evidence.json', { type: 'application/json' })
  const fileText = vi.spyOn(File.prototype, 'text').mockResolvedValue(JSON.stringify(evidence))
  try {
    await userEvent.upload(screen.getByLabelText('Verified free-tier evidence (JSON)'), file)
    fireEvent.submit(screen.getByRole('button', { name: 'Prepare live screening plan' }).closest('form')!)
    await waitFor(() => expect(props.prepare).toHaveBeenCalledWith({
      provider_name: 'groq', expected_revision: 4, evidence, paid_ceiling_usd: 0,
    }))
    expect(props.execute).not.toHaveBeenCalled()
    rerender(<LiveScreeningApproval {...props} proposal={proposal} />)
    expect(screen.getByText('exact-plan-hash')).toBeInTheDocument()
    expect(screen.getByText(/5 requests maximum/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Approve and run exact plan' }))
    await waitFor(() => expect(props.execute).toHaveBeenCalledWith('exact-plan-hash', expect.objectContaining({ expected_revision: 4 })))
  } finally {
    fileText.mockRestore()
  }
})

it.each([
  {
    integration: 'gemini', model: 'gemini-3.5-flash-lite', dataset: 'jarvis-gemini-json-diagnostic/1',
    label: /Gemini structured JSON diagnostic/, count: 2, bound: /2 requests maximum/,
    description: /Two-case diagnostic for coding and debugging/,
  },
  {
    integration: 'groq', model: 'openai/gpt-oss-120b', dataset: 'jarvis-groq-low-reasoning/1',
    label: /Groq low-reasoning diagnostic/, count: 1, bound: /1 request maximum/,
    description: /One quota-reasoning case with low reasoning effort/,
  },
] as const)('requires a separate $integration diagnostic approval', async ({ integration, model, dataset, label, count, bound, description }) => {
  const profile: ProviderProfile = {
    provider_name: integration, integration, selected_model: model,
    priority: 50, model_assignments: {}, enabled: false, revision: 3,
    credential_configured: true, credential_evidence_matches: false, state: 'disabled',
  }
  const evidence = { provider: integration, integration, models: [model] }
  const props = {
    profiles: [profile, { ...profile, provider_name: 'other', selected_model: 'other' }],
    prepare: vi.fn().mockResolvedValue(undefined),
    execute: vi.fn().mockResolvedValue('completed'), discard: vi.fn(),
  }
  const proposal: LiveScreeningApprovalProposal = {
    plan_hash: 'diagnostic-plan-hash',
    plan: {
      run_id: 'diagnostic-sample', provider_name: integration, model,
      endpoint: 'https://example.invalid/chat/completions', expires_at: '2099-12-17T18:01:00Z',
      dataset_version: dataset, scoring_version: 'deterministic/2',
      maximum_requests: count, maximum_output_tokens_per_request: 256, timeout_seconds_per_request: 30,
      concurrency: 1, paid_ceiling_usd: 0, requests: Array.from({ length: count }, () => ({ model })),
    },
  }
  const { rerender } = render(<LiveScreeningApproval {...props} proposal={null} />)
  const selector = screen.getByLabelText('Saved provider and model')
  fireEvent.change(selector, { target: { value: 'other' } })
  expect(screen.queryByLabelText(label)).not.toBeInTheDocument()
  fireEvent.change(selector, { target: { value: integration } })
  const toggle = screen.getByRole('checkbox', { name: label })
  expect(toggle).not.toBeChecked()
  fireEvent.click(toggle)
  const fileText = vi.spyOn(File.prototype, 'text').mockResolvedValue(JSON.stringify(evidence))
  try {
    await userEvent.upload(screen.getByLabelText('Verified free-tier evidence (JSON)'),
      new File([JSON.stringify(evidence)], 'evidence.json', { type: 'application/json' }))
    fireEvent.submit(screen.getByRole('button', { name: 'Prepare live screening plan' }).closest('form')!)
    await waitFor(() => expect(props.prepare).toHaveBeenCalledWith(expect.objectContaining({
      dataset_version: dataset,
    })))
    expect(props.execute).not.toHaveBeenCalled()
    rerender(<LiveScreeningApproval {...props} proposal={proposal} />)
    expect(screen.getByText(bound)).toBeInTheDocument()
    expect(screen.getByText(description)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Approve and run exact plan' }))
    await waitFor(() => expect(props.execute).toHaveBeenCalledWith('diagnostic-plan-hash', expect.objectContaining({
      dataset_version: dataset,
    })))
  } finally {
    fileText.mockRestore()
  }
})

it('reviews a single prompt, then displays the response and usage', async () => {
  const profile: ProviderProfile = {
    provider_name: 'gemini', integration: 'gemini', selected_model: 'sample',
    priority: 50, model_assignments: {}, enabled: false, revision: 3,
    credential_configured: true, credential_evidence_matches: false, state: 'disabled',
  }
  const evidence = { provider: 'gemini', integration: 'gemini', models: ['sample'] }
  const props = {
    mode: 'manual' as const, profiles: [profile], prepare: vi.fn().mockResolvedValue(undefined),
    execute: vi.fn().mockResolvedValue(undefined), discard: vi.fn(),
  }
  const proposal = {
    plan_hash: 'manual-plan-hash',
    plan: { run_id: 'manual-one', provider_name: 'gemini', model: 'sample',
      endpoint: 'https://example.invalid/chat/completions', expires_at: '2099-12-17T18:01:00Z',
      maximum_requests: 1, maximum_output_tokens_per_request: 256, timeout_seconds_per_request: 5,
      concurrency: 1, paid_ceiling_usd: 0 as const,
    },
  }
  const { rerender } = render(<LiveScreeningApproval {...props} proposal={null} result={null} />)
  fireEvent.change(screen.getByLabelText('Saved provider and model'), { target: { value: 'gemini' } })
  fireEvent.change(screen.getByLabelText('Test prompt'), { target: { value: 'Say hello.' } })
  const file = new File([JSON.stringify(evidence)], 'evidence.json', { type: 'application/json' })
  const fileText = vi.spyOn(File.prototype, 'text').mockResolvedValue(JSON.stringify(evidence))
  try {
    await userEvent.upload(screen.getByLabelText('Verified free-tier evidence (JSON)'), file)
    fireEvent.submit(screen.getByRole('button', { name: 'Prepare one-request model test' }).closest('form')!)
    await waitFor(() => expect(props.prepare).toHaveBeenCalledWith(expect.objectContaining({ prompt: 'Say hello.' })))
    expect(props.execute).not.toHaveBeenCalled()
    rerender(<LiveScreeningApproval {...props} proposal={proposal} result={null} />)
    expect(screen.getByText(/1 request maximum/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Approve and run exact plan' }))
    await waitFor(() => expect(props.execute).toHaveBeenCalledWith('manual-plan-hash', expect.objectContaining({ prompt: 'Say hello.' })))
    rerender(<LiveScreeningApproval {...props} proposal={null} result={{
      provider_name: 'gemini', model: 'sample', response: 'Hello!', latency_ms: 87,
      input_tokens: 4, output_tokens: 2, usage_quality: 'reported', error_category: null,
    }} />)
    expect(screen.getByText('Hello!')).toBeInTheDocument()
    expect(screen.getByText('87 ms')).toBeInTheDocument()
    expect(screen.getByText(/Input tokens 4/)).toBeInTheDocument()
  } finally {
    fileText.mockRestore()
  }
})


it('offers only exact Kilo free variants in manual mode and requires external billing evidence', async () => {
  const profile: ProviderProfile = {
    provider_name: 'kilo-operator', integration: 'kilo', selected_model: 'vendor/sample:free',
    priority: 50, model_assignments: {}, enabled: false, revision: 3,
    credential_configured: true, credential_evidence_matches: false, state: 'disabled',
  }
  const profiles = [profile, { ...profile, provider_name: 'auto', selected_model: 'kilo-auto/free' },
    { ...profile, provider_name: 'paid', selected_model: 'vendor/paid' }]
  const prepare = vi.fn().mockResolvedValue(undefined)
  const { rerender } = render(<LiveScreeningApproval profiles={profiles} prepare={prepare}
    execute={vi.fn()} proposal={null} discard={vi.fn()} />)
  expect(screen.queryByRole('option', { name: /kilo-operator/ })).not.toBeInTheDocument()
  rerender(<LiveScreeningApproval mode="manual" profiles={profiles} prepare={prepare}
    execute={vi.fn()} proposal={null} result={null} discard={vi.fn()} />)
  expect(screen.getByRole('option', { name: /kilo-operator/ })).toBeInTheDocument()
  expect(screen.queryByRole('option', { name: /auto/ })).not.toBeInTheDocument()
  expect(screen.queryByRole('option', { name: /paid/ })).not.toBeInTheDocument()
  fireEvent.change(screen.getByLabelText('Saved provider and model'), { target: { value: 'kilo-operator' } })
  fireEvent.change(screen.getByLabelText('Test prompt'), { target: { value: 'Test prompt.' } })
  const evidence = { provider: 'kilo-operator', integration: 'kilo', models: ['vendor/sample:free'] }
  const control = screen.getByLabelText('Verified free-tier evidence (JSON)')
  const form = screen.getByRole('button', { name: 'Prepare one-request model test' }).closest('form')!
  const fileText = vi.spyOn(File.prototype, 'text').mockResolvedValue(JSON.stringify(evidence))
  try {
    await userEvent.upload(control, new File([JSON.stringify(evidence)], 'evidence.json', { type: 'application/json' }))
    fireEvent.submit(form)
    expect(await screen.findByRole('alert')).toHaveTextContent(/no upstream keys or linked billing/)
    expect(prepare).not.toHaveBeenCalled()
    const verifiedEvidence = { ...evidence, external_billing_enabled: false }
    fileText.mockResolvedValue(JSON.stringify(verifiedEvidence))
    await userEvent.upload(control, new File([JSON.stringify(verifiedEvidence)], 'verified.json', { type: 'application/json' }))
    fireEvent.submit(form)
    await waitFor(() => expect(prepare).toHaveBeenCalledWith(expect.objectContaining({ evidence: verifiedEvidence })))
  } finally {
    fileText.mockRestore()
  }
})


it.each([
  ['typhoon', 'typhoon-v2.1-12b-instruct'],
  ['cohere', 'command-a-03-2025'],
  ['aihubmix', 'sample-free'],
])('uses the isolated test registry to offer %s in both test forms', (integration, model) => {
  const profile: ProviderProfile = {
    provider_name: integration, integration, selected_model: model, priority: 50,
    model_assignments: {}, enabled: false, revision: 1, credential_configured: true,
    credential_evidence_matches: false, state: 'disabled',
  }
  const props = { profiles: [profile], prepare: vi.fn(), execute: vi.fn(), proposal: null, discard: vi.fn() }
  const { rerender } = render(<LiveScreeningApproval {...props} />)
  expect(screen.queryByRole('option', { name: new RegExp(integration) })).not.toBeInTheDocument()
  rerender(<LiveScreeningApproval {...props} testIntegrations={[integration]} />)
  expect(screen.getByRole('option', { name: new RegExp(integration) })).toBeInTheDocument()
  rerender(<LiveScreeningApproval {...props} mode="manual" result={null} testIntegrations={[integration]} />)
  expect(screen.getByRole('option', { name: new RegExp(integration) })).toBeInTheDocument()
})

it('shortlists several exact profiles without preparing or running any model', () => {
  const profiles: ProviderProfile[] = ['groq', 'gemini', 'openrouter'].map(integration => ({
    provider_name: integration, integration, selected_model: integration + '-sample',
    priority: 50, model_assignments: {}, enabled: false, revision: 4,
    credential_configured: true, credential_evidence_matches: false, state: 'disabled',
  }))
  const props = { profiles, prepare: vi.fn(), execute: vi.fn(), discard: vi.fn(), proposal: null }
  render(<LiveScreeningApproval {...props} />)
  fireEvent.click(screen.getByRole('checkbox', { name: /groq-sample/ }))
  fireEvent.click(screen.getByRole('checkbox', { name: /gemini-sample/ }))
  expect(screen.queryByRole('option', { name: /openrouter-sample/ })).not.toBeInTheDocument()
  const select = screen.getByRole('combobox', { name: 'Saved provider and model' })
  fireEvent.change(select, { target: { value: 'groq' } })
  props.discard.mockClear()
  fireEvent.click(screen.getByRole('checkbox', { name: /groq-sample/ }))
  expect(select).toHaveValue('')
  expect(props.discard).toHaveBeenCalledOnce()
  expect(props.prepare).not.toHaveBeenCalled()
  expect(props.execute).not.toHaveBeenCalled()
})
