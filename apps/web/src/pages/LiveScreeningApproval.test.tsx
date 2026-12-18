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
