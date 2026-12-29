import { fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it } from 'vitest'
import { ProviderModelDetails } from './ProviderModelDetails'
import type { ManualModelTestSummary } from '../state/screeningBenchmark'
import type { ProviderMetadata, ProviderProfile } from '../state/useProviderConfigurationState'

const profile: ProviderProfile = {
  provider_name: 'fixture', integration: 'groq', selected_model: 'configured',
  priority: 1, model_assignments: {}, enabled: false, revision: 1,
  credential_configured: false, credential_evidence_matches: false, state: 'disabled',
}
const catalog: ProviderMetadata = {
  provider_name: 'fixture', profile_revision: 1, state: 'catalog_confirmed',
  exact_model_available: true, models: ['configured', 'alternate'],
}
function run(id: string, model: string, latency: number, usage: string, status: ManualModelTestSummary['status'] = 'completed'): ManualModelTestSummary {
  return {
    run_id: id, provider_name: 'fixture', integration: 'groq', model,
    status, started_at: '2026-12-28T12:00:00Z', finished_at: '2026-12-28T12:00:01Z',
    measurement: { latency_ms: latency, input_tokens: 10, output_tokens: 20, usage_quality: usage, error_category: null },
  }
}

afterEach(() => localStorage.clear())

it('restores favorite, inspected model, and sort only for the same local operator and provider', () => {
  const view = (operator: string, provider = profile) =>
    <ProviderModelDetails operator={operator} profile={provider} catalog={catalog} runs={[]} />
  const first = render(view('operator-a'))
  fireEvent.change(screen.getByLabelText('Inspect model'), { target: { value: 'alternate' } })
  fireEvent.click(screen.getByRole('button', { name: 'Favorite model' }))
  fireEvent.click(screen.getByLabelText('Show favorites first'))
  first.unmount()

  const saved = render(view('operator-a'))
  expect(screen.getByLabelText('Inspect model')).toHaveValue('alternate')
  expect(screen.getByRole('option', { name: '★ alternate' })).toBeInTheDocument()
  expect(screen.getByLabelText('Show favorites first')).toBeChecked()
  saved.rerender(view('operator-b'))
  expect(screen.getByLabelText('Inspect model')).toHaveValue('configured')
  expect(screen.queryByRole('option', { name: '★ alternate' })).toBeNull()
  saved.rerender(view('operator-a', { ...profile, provider_name: 'other' }))
  expect(screen.getByLabelText('Inspect model')).toHaveValue('configured')
  saved.rerender(view(''))
  expect(screen.queryByRole('button', { name: 'Favorite model' })).toBeNull()
})

it('reports exact model performance separately from failed and estimated throughput evidence', () => {
  const runs = [
    run('one', 'configured', 1000, 'exact'),
    run('two', 'configured', 3000, 'estimated'),
    run('failed', 'configured', 9000, 'exact', 'failed'),
    run('other', 'alternate', 100, 'exact'),
    { ...run('different-provider', 'configured', 80, 'exact'), provider_name: 'unrelated' },
  ]
  const { rerender } = render(<ProviderModelDetails operator="operator" profile={profile} catalog={catalog} runs={runs} />)
  expect(screen.getByText('Median 2000 ms across 2 successful measurements')).toBeInTheDocument()
  expect(screen.getByText('20 reported output tokens/s across 1 successful request')).toBeInTheDocument()
  expect(screen.getByText('2 completed · 1 failed · 0 interrupted · 0 running')).toBeInTheDocument()
  expect(screen.getByText('Listed in the saved catalog · Configured')).toBeInTheDocument()
  rerender(<ProviderModelDetails operator="operator" profile={{ ...profile, revision: 2 }} catalog={catalog} runs={runs} />)
  expect(screen.getByText('No matching catalog observation · Configured')).toBeInTheDocument()
  fireEvent.change(screen.getByLabelText('Inspect model'), { target: { value: 'alternate' } })
  expect(screen.getByText('Median 100 ms across 1 successful measurement')).toBeInTheDocument()
})


it('reports p95 only when there are at least twenty successful measurements', () => {
  const runs = Array.from({ length: 20 }, (_, index) =>
    run(String(index), 'configured', (index + 1) * 100, 'estimated'))
  const { rerender } = render(<ProviderModelDetails operator="" profile={profile} catalog={catalog} runs={runs.slice(0, 19)} />)
  expect(screen.queryByText(/p95/)).toBeNull()
  rerender(<ProviderModelDetails operator="" profile={profile} catalog={catalog} runs={runs} />)
  expect(screen.getByText('Median 1050 ms across 20 successful measurements · p95 1900 ms')).toBeInTheDocument()
  expect(screen.queryByText(/reported output tokens\/s/)).toBeNull()
})
