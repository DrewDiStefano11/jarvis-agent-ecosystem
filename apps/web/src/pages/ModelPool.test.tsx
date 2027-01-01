import { fireEvent, render, screen, within } from '@testing-library/react'
import { expect, it } from 'vitest'
import type { ModelPoolEntry } from '../state/modelPool'
import type { ProviderConfiguration, ProviderProfile } from '../state/useProviderConfigurationState'
import { ModelPool } from './ModelPool'

const now = Date.parse('2026-12-29T12:00:00Z')

it('shows loading, unavailable, and empty states', () => {
  const { rerender } = render(<ModelPool data={null} loading error={null} now={now} />)
  expect(screen.getByRole('status')).toHaveTextContent('Loading model pool')
  rerender(<ModelPool data={null} loading={false} error="failed" now={now} />)
  expect(screen.getByRole('status')).toHaveTextContent('Model pool unavailable')
  rerender(<ModelPool data={null} loading={false} error={null} now={now} />)
  expect(screen.getByRole('status')).toHaveTextContent('Model pool data unavailable')
})

it('filters exact model identities and shows quota provenance and unknowns', () => {
  const model: ModelPoolEntry = {
    provider: 'profile', integration: 'groq', model: 'fixture/current', kind: 'hosted',
    configured: true, discovered: true, authenticated_catalog: true,
    catalog_state: 'catalog_confirmed', catalog_checked_at: null, catalog_available: true,
    profile_state: 'disabled', enabled: false, configured_capabilities: ['chat'],
    adapter_capabilities: [], screened_roles: [], screening_passed_at: null,
    screening_quality_percent: null, route_state: 'excluded', route_reason: 'Profile disabled',
    activity: [],
  }
  const profile: ProviderProfile = {
    provider_name: 'profile', integration: 'groq', selected_model: model.model,
    priority: 50, model_assignments: {}, enabled: false, revision: 1,
    credential_configured: true, credential_evidence_matches: false, state: 'disabled',
  }
  const data: ProviderConfiguration = {
    integrations: [], execution_mode: 'free_only', cloud_execution_enabled: false,
    profiles: [profile],
    credential_storage: 'unavailable',
    onboarding: { profile: {
      status: 'checked', profile_revision: 1, catalog: null, quota_model: 'fixture/current',
      quota_observations: [
        { source: 'provider', unit: 'requests', window: 'day', limit: 10, remaining: 0, used: 10 },
        { source: 'provider', unit: 'requests', window: 'minute', limit: 20, remaining: 0,
          observed_at: '2026-12-29T11:59:00Z' },
        { source: 'provider', unit: 'requests', window: 'minute', limit: 20, remaining: 7,
          observed_at: '2026-12-29T11:59:30Z' },
        { source: 'estimated', unit: 'requests', window: 'day', limit: 10, remaining: 5,
          resets_at: '2026-12-29T11:00:00Z' },
      ],
      last_checked_at: null, next_check_at: null, blocker: null,
    } },
    model_pool: { observed_at: new Date(now).toISOString(), native_unattributed: null,
      entries: [model, { ...model, model: 'fixture/other', configured: false }] },
  }
  const { rerender } = render(<ModelPool data={data} loading={false} error={null} now={now} />)
  const current = screen.getByText('fixture/current').closest('details')!
  const other = screen.getByText('fixture/other').closest('details')!
  expect(within(current).getByText(/Provider reported.*Remaining 0.*Observed usage 10/)).toBeInTheDocument()
  expect(within(current).getByText(/Selected in profile/)).toBeInTheDocument()
  expect(within(current).getByText(/Provider reported.*minute.*Expired observation.*Remaining unknown/)).toBeInTheDocument()
  expect(within(current).getByText(/Provider reported.*minute.*Remaining 7/)).toBeInTheDocument()
  expect(within(current).getByText(/Locally estimated.*Expired observation/)).toBeInTheDocument()
  expect(within(other).getByText(/Remaining quota and reset are unknown/)).toBeInTheDocument()
  expect(screen.getByText(/provider billing are unavailable/)).toBeInTheDocument()
  for (const changed of [{ ...profile, revision: 2 }, { ...profile, integration: 'openrouter' }]) {
    rerender(<ModelPool data={{ ...data, profiles: [changed] }} loading={false} error={null} now={now} />)
    expect(within(current).queryByText(/Remaining 7/)).not.toBeInTheDocument()
    expect(within(current).getByText(/Remaining quota and reset are unknown/)).toBeInTheDocument()
  }
  rerender(<ModelPool data={data} loading={false} error={null} now={now} />)
  fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'fixture/other' } })
  expect(screen.queryByText('fixture/current')).not.toBeInTheDocument()
  fireEvent.change(screen.getByRole('combobox'), { target: { value: 'local' } })
  expect(screen.getByText('No models match these filters.')).toBeInTheDocument()
})
