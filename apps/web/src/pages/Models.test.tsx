import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { Models } from './Models'
import { useAppStore } from '../state/AppStore'
import type { ManualModelTestSummary } from '../state/screeningBenchmark'

vi.mock('../state/AppStore', () => ({ useAppStore: vi.fn() }))
const providers = {
  setActive: vi.fn(), configureOperator: vi.fn(), saveProvider: vi.fn(), onboardProvider: vi.fn(), refreshProviders: vi.fn(),
  loading: false, error: null,
  data: { integrations: [
    { id: 'groq', label: 'Groq', metadata_check: 'credentialed', inference_supported: true },
    { id: 'sentio_gate', label: 'Sentio Gate', metadata_check: 'credentialed', inference_supported: false },
  ], profiles: [], execution_mode: 'disabled', cloud_execution_enabled: false, credential_storage: 'windows_dpapi' },
}

beforeEach(() => {
  vi.clearAllMocks()
  providers.saveProvider.mockResolvedValue(undefined)
  providers.onboardProvider.mockResolvedValue({ provider_name: 'sentio_gate' })
  vi.mocked(useAppStore).mockReturnValue({ providers, runtime: { actorId: 'model-operator' } } as unknown as ReturnType<typeof useAppStore>)
})

describe('AI provider configuration', () => {
  it('shows a prepared request without sending until its explicit one-request approval', async () => {
    const approve=vi.fn().mockResolvedValue(undefined)
    const profile={provider_name:'groq',integration:'groq',selected_model:'openai/gpt-oss-120b',priority:50,model_assignments:{},enabled:false,revision:2,credential_configured:true,credential_evidence_matches:false,state:'evidence_required'}
    const acceptance={id:'acceptance-1',plan_hash:'a'.repeat(64),status:'prepared',initialized_capacity:false,result_code:null,
      plan:{provider_name:'groq',profile_revision:2,expires_at:'2099-01-01T00:00:00Z',endpoint:'https://api.groq.com/openai/v1/chat/completions',maximum_requests:1,paid_ceiling_usd:0,ongoing_activation:false,token_reservation:8000,
        evidence:{account_id:'fixture-account',model:profile.selected_model,limits:{rpm:30,rpd:1000,tpm:8000,tpd:200000}},request_body:{model:profile.selected_model,max_completion_tokens:512}}}
    vi.mocked(useAppStore).mockReturnValue({providers:{...providers,data:{...providers.data,profiles:[profile]},acceptance,
      approveAndExecuteGroqAcceptance:approve,refreshGroqAcceptance:vi.fn()},runtime:{actorId:'model-operator'}} as unknown as ReturnType<typeof useAppStore>)
    render(<Models/>)
    fireEvent.click(screen.getByText('Advanced settings'))
    expect(approve).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button',{name:'Approve and send exactly one Groq request'}))
    await waitFor(()=>expect(approve).toHaveBeenCalledWith('acceptance-1','a'.repeat(64)))
    expect(providers.saveProvider).not.toHaveBeenCalled()
    expect(screen.getByText(/Hosted execution: inactive/)).toBeInTheDocument()
  })
  it('submits a write-only key, clears the field, and keeps activation separate', async () => {
    render(<Models/>)
    expect(providers.setActive).toHaveBeenCalledWith(true)
    expect(screen.getByText(/Hosted execution: inactive/)).toBeInTheDocument()
    const input = screen.getByLabelText('Advanced API key') as HTMLInputElement
    fireEvent.change(input, { target: { value: 'gsk_synthetic_secret_for_form' } })
    fireEvent.change(screen.getByLabelText('Exact model'), { target: { value: 'vendor/model' } })
    fireEvent.change(screen.getByLabelText('code generation'), { target: { value: 'vendor/code' } })
    fireEvent.submit(input.form!)
    expect(input.value).toBe('')
    await waitFor(() => expect(providers.saveProvider).toHaveBeenCalledTimes(1))
    expect(providers.saveProvider).toHaveBeenCalledWith(expect.objectContaining({
      provider_name: 'groq', api_key: 'gsk_synthetic_secret_for_form', enabled: false,
      model_assignments: { code_generation: 'vendor/code' }, expected_revision: 0,
    }))
    expect(document.body.textContent).not.toContain('gsk_synthetic_secret_for_form')
    expect(providers.configureOperator).not.toHaveBeenCalled()
    await screen.findByText(/Provider saved/)
  })

  it('uses the server catalog and saves a credential without guessing a model', async () => {
    render(<Models />)
    fireEvent.change(screen.getByLabelText('Provider'), { target: { value: 'sentio_gate' } })
    const key = screen.getByLabelText('API key') as HTMLInputElement
    fireEvent.change(key, { target: { value: 'synthetic-form-input' } })
    fireEvent.submit(key.form!)
    await waitFor(() => expect(providers.onboardProvider).toHaveBeenCalledExactlyOnceWith({
      integration: 'sentio_gate', api_key: 'synthetic-form-input',
    }, 'model-operator'))
    expect(key.value).toBe('')
    expect(screen.getByText('Connection verified and provider saved.')).toBeInTheDocument()
    expect(providers.saveProvider).not.toHaveBeenCalled()
  })

  it('does not echo secret-bearing request errors', async () => {
    providers.onboardProvider.mockRejectedValueOnce(new Error('gsk_error_must_remain_private'))
    render(<Models/>)
    fireEvent.submit(screen.getByLabelText('API key').closest('form')!)
    await screen.findByText(/Could not test and save/)
    expect(document.body.textContent).not.toContain('gsk_error_must_remain_private')
  })

  it('shows honest empty routing state in live mode when no providers are configured', () => {
    render(<Models />)
    fireEvent.click(screen.getByRole('button', { name: 'Routing & Capacity' }))
    expect(screen.getByText('No live provider profiles configured yet')).toBeInTheDocument()
  })

  it('shows a persisted live planning observation in the existing inspector', () => {
    const profile = {
      provider_name: 'groq', integration: 'groq', selected_model: 'fixture-model',
      priority: 50, model_assignments: {}, enabled: true, revision: 1,
      credential_configured: true, state: 'configured',
    }
    const live_test = {
      status: 'passed', model: profile.selected_model, planning_passed: true, prompt: 'Synthetic planning prompt',
      response: 'Sanitized planning response', latency_ms: 240,
      input_tokens: 120, output_tokens: 23, last_successful_at: '2026-12-23T15:00:00Z',
    }
    vi.mocked(useAppStore).mockReturnValue({
      providers: { ...providers, data: {
        ...providers.data,
        profiles: [profile],
        onboarding: { groq: { status: 'checked', live_test } },
      } },
      runtime: { actorId: 'model-operator' },
    } as unknown as ReturnType<typeof useAppStore>)
    render(<Models />)
    fireEvent.click(screen.getByRole('button', { name: 'Routing & Capacity' }))
    const inspector = within(screen.getByRole('complementary', { name: 'Provider and quota inspector' }))
    expect(inspector.getByText('240 ms')).toBeInTheDocument()
    expect(inspector.getByText('Recorded qualification or inference')).toBeInTheDocument()
    expect(inspector.getByText('143')).toBeInTheDocument()
    fireEvent.click(inspector.getByText('Latest live test · passed'))
    expect(inspector.getByText('Sanitized planning response')).toBeInTheDocument()
  })

  it('attributes recent manual observations only to the exact provider and model', () => {
    const profile = {
      provider_name: 'primary', integration: 'groq', selected_model: 'model-a',
      model_assignments: {}, enabled: true, revision: 1, credential_configured: true, state: 'configured',
    }
    const other = { ...profile, provider_name: 'secondary', credential_configured: false, state: 'credential_required' }
    const measurement = { latency_ms: 124, input_tokens: 20, output_tokens: 4, error_category: null, usage_quality: 'reported' }
    const successfulAt = '2026-12-19T12:30:00Z'
    const successful: ManualModelTestSummary = {
      run_id: 'latest-success', started_at: '2026-12-19T12:29:00Z',
      provider_name: 'primary', integration: 'groq', model: 'model-a',
      finished_at: successfulAt, status: 'completed', measurement,
    }
    const refreshManualTestHistory = vi.fn().mockResolvedValue(undefined)
    vi.mocked(useAppStore).mockReturnValue({
      providers: {
        ...providers, data: { ...providers.data, profiles: [profile, other] }, refreshManualTestHistory,
        manualTestRuns: [
          { ...successful, run_id: 'earlier-success', started_at: '2026-12-18T08:59:00Z', finished_at: '2026-12-18T09:00:00Z', measurement: { ...measurement, latency_ms: 76, input_tokens: 10 } },
          successful,
          { ...successful, run_id: 'failed', status: 'failed', measurement: { ...measurement, latency_ms: 800, input_tokens: null, output_tokens: null, error_category: 'request_timeout' } },
          { ...successful, run_id: 'interrupted', status: 'interrupted', measurement: null },
          { ...successful, run_id: 'other-model', model: 'model-b', finished_at: '2026-12-19T15:00:00Z' },
          { ...successful, run_id: 'other-integration', integration: 'gemini', finished_at: '2026-12-19T15:00:00Z' },
        ] satisfies ManualModelTestSummary[],
      },
      runtime: { actorId: 'model-operator' },
      system: { autonomousWorker: { inferenceMetrics: {
        meanRecordedLatencyMs: 321, successfulExecutionRate: 0.98, recordedInputTokens: 2000, recordedOutputTokens: 1000,
      } } },
    } as unknown as ReturnType<typeof useAppStore>)
    render(<Models />)
    fireEvent.click(screen.getByRole('button', { name: 'Routing & Capacity' }))
    expect(refreshManualTestHistory).toHaveBeenCalledOnce()
    const inspector = within(screen.getByRole('complementary', { name: 'Provider and quota inspector' }))
    expect(inspector.getByText('configured')).toBeInTheDocument()
    expect(inspector.getByText('100 ms')).toBeInTheDocument()
    expect(inspector.getByText('2 successful manual tests')).toBeInTheDocument()
    expect(inspector.getByText('67%')).toBeInTheDocument()
    expect(inspector.getByText('38')).toBeInTheDocument()
    expect(inspector.getByText(new Date(successfulAt).toLocaleString())).toHaveAttribute('datetime', successfulAt)
    expect(inspector.queryByText('321 ms')).not.toBeInTheDocument()
    expect(inspector.queryByText(/\/ mo/)).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Inspect provider secondary' }))
    expect(inspector.getByText('credential required')).toBeInTheDocument()
    expect(inspector.getByText('No successful test recorded')).toBeInTheDocument()
    expect(inspector.queryByText('100 ms')).not.toBeInTheDocument()
    expect(inspector.queryByText('Offline')).not.toBeInTheDocument()
  })
})
