import { fireEvent, render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { request } from '../api/client'
import { LocalQualificationReview } from './LocalQualificationReview'

vi.mock('../api/client', () => ({ request: vi.fn() }))

it('reviews an exact digest and displays role policy separately from qualification', async () => {
  const digest = 'a'.repeat(64)
  vi.mocked(request).mockResolvedValue({
    profile_sha256: digest, provider: 'ollama', model: 'sample',
    model_digest: 'b'.repeat(64), evaluated_at: '2026-12-18T18:01:00Z',
    suite_version: '1.3', policy_version: '1.2',
    roles: [{
      role: 'coding', qualification: 'qualified', score: 1, meets_current_policy: true,
      p95_latency_ms: 34, input_tokens: 20, output_tokens: 8,
      approval: 'development_admission_required',
    }],
  })
  render(<LocalQualificationReview actorId="local-actor" />)
  fireEvent.change(screen.getByLabelText('Saved profile SHA-256'), { target: { value: digest } })
  fireEvent.click(screen.getByRole('button', { name: 'Review qualification' }))
  expect(await screen.findByText(/Exact development admission approval required/)).toBeInTheDocument()
  expect(screen.getByText(/p95 latency 34 ms/)).toBeInTheDocument()
  expect(request).toHaveBeenCalledExactlyOnceWith('/api/local-model-qualification/' + digest, {
    headers: { 'X-Jarvis-Actor-Id': 'local-actor' },
  })
})
