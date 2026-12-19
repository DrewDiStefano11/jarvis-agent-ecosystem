import { fireEvent, render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { request } from '../api/client'
import { LocalQualificationReview } from './LocalQualificationReview'

vi.mock('../api/client', () => ({ request: vi.fn() }))

it('reviews an exact digest and displays role policy separately from qualification', async () => {
  const digest = 'a'.repeat(64)
  const profile = {
    profile_sha256: digest, provider: 'ollama', model: 'sample',
    model_digest: 'b'.repeat(64), evaluated_at: '2026-12-18T18:01:00Z',
    suite_version: '1.3', policy_version: '1.2', staged_for_approval: true,
    roles: [{
      role: 'coding', qualification: 'qualified', score: 1, meets_current_policy: true,
      p95_latency_ms: 34, input_tokens: 20, output_tokens: 8,
      approval: 'development_admission_required',
    }],
  }
  vi.mocked(request).mockResolvedValueOnce(profile).mockResolvedValueOnce({
    ...profile, roles: [{ ...profile.roles[0], role_approved: true }],
  })
  render(<LocalQualificationReview actorId="local-actor" />)
  fireEvent.change(screen.getByLabelText('Saved profile SHA-256'), { target: { value: digest } })
  fireEvent.click(screen.getByRole('button', { name: 'Review qualification' }))
  expect(await screen.findByText(/Exact development admission approval required/)).toBeInTheDocument()
  expect(screen.getByText(/p95 latency 34 ms/)).toBeInTheDocument()
  expect(request).toHaveBeenCalledExactlyOnceWith('/api/local-model-qualification/' + digest, {
    headers: { 'X-Jarvis-Actor-Id': 'local-actor' },
  })
  fireEvent.click(screen.getByRole('button', { name: 'Approve this model for coding' }))
  expect(await screen.findByText('Role approved')).toBeInTheDocument()
  expect(request).toHaveBeenLastCalledWith('/api/local-model-qualification/roles/approve', {
    method: 'POST',
    headers: { 'X-Jarvis-Actor-Id': 'local-actor' },
    body: JSON.stringify({ profile_sha256: digest, role: 'coding', confirmation: 'approve_exact_local_qualification' }),
  })
})
