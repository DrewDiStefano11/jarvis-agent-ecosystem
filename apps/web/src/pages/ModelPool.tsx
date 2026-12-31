import { useState } from 'react'
import type { ProviderConfiguration, ProviderLiveTest, ProviderQuotaObservation } from '../state/useProviderConfigurationState'

import type { Activity, ModelPoolEntry } from '../state/modelPool'
import { quotaObservationExpired } from './providerQuota'

const words = (value: string) => value.replaceAll('_', ' ')
const quantity = (value: number | null | undefined) => value == null ? 'Unknown' : value.toLocaleString()
const date = (value: string | null | undefined) => value ? new Date(value).toLocaleString() : 'Unknown'

function ActivityTable({ rows }: { rows: Activity[] }) {
  if (!rows.length) return <p>No activity in the included ledgers.</p>
  return (
    <div className="res-pool-table" role="region" aria-label="Recorded model activity" tabIndex={0}>
      <table>
        <thead><tr><th scope="col">Source and window</th><th scope="col">Recorded</th><th scope="col">Succeeded</th>
          <th scope="col">Failed</th><th scope="col">Unsettled</th><th scope="col">Failure rate (settled)</th><th scope="col">Mean latency</th></tr></thead>
        <tbody>{rows.map(row => (
          <tr key={`${row.source}-${row.window_days}`}>
            <th scope="row">{row.source === 'manual_test' ? 'Manual tests' : 'Native execution'} · {row.window_days}d</th>
            <td>{quantity(row.recorded)}</td><td>{quantity(row.succeeded)}</td><td>{quantity(row.failed)}</td>
            <td>{quantity(row.unsettled)}</td>
            <td>{row.succeeded + row.failed === 0 ? 'Unknown'
              : `${Math.round(100 * row.failed / (row.succeeded + row.failed))}%`}</td>
            <td>{row.mean_latency_ms == null ? 'Unknown'
              : `${quantity(Math.round(row.mean_latency_ms))} ms (${row.latency_samples})`}</td>
          </tr>
        ))}</tbody>
      </table>
    </div>
  )
}

const quotaSources = {
  provider: 'Provider reported', estimated: 'Locally estimated', documented: 'Documented',
  observed: 'Observed', local: 'Local ledger',
}

function QuotaDetails({ quotas, now }: { quotas: ProviderQuotaObservation[]; now: number }) {
  if (!quotas.length) return <p>Remaining quota and reset are unknown for this model.</p>
  return (
    <ul className="res-pool-quotas">
      {quotas.map((quota, index) => {
        const expired = quotaObservationExpired(quota, now)
        return <li key={index}>
          {quotaSources[quota.source]} · {quota.scope ?? 'model'} · {words(quota.label ?? 'quota')} · {words(quota.unit)} / {words(quota.window)}.
          {' '}{expired ? 'Expired observation. Remaining unknown.' : `Remaining ${quantity(quota.remaining)}.`}
          {' '}{quota.used != null && `Observed usage ${quantity(quota.used)}. `}Limit {quantity(quota.limit)}. Observed {date(quota.observed_at)}. Reset {date(quota.resets_at)}.
        </li>
      })}
    </ul>
  )
}

function ModelDetails({ entry, selected, quotas, measurement, now }: {
  entry: ModelPoolEntry
  selected: boolean
  quotas: ProviderQuotaObservation[]
  measurement?: ProviderLiveTest
  now: number
}) {
  return (
    <details className="res-pool-model">
      <summary>
        <strong>{entry.model}</strong>
        <span>{entry.kind === 'unknown' ? 'Hosting unknown' : entry.kind} · {selected ? 'Selected in profile' : entry.configured ? 'Configured' : entry.discovered ? 'Discovered' : 'Observed'}</span>
        <span>{entry.route_state === 'excluded' ? entry.route_reason : words(entry.route_state)}</span>
      </summary>
      <div className="res-provider-details">
        <dl className="res-pool-facts">
          <div><dt>Catalog availability</dt><dd>{entry.catalog_available === true ? 'Listed' : entry.catalog_available === false ? 'Reported absent' : 'Unknown'}</dd></div>
          <div><dt>Catalog check</dt><dd>{entry.catalog_state ? `${words(entry.catalog_state)} · ${date(entry.catalog_checked_at)}` : 'Unknown'}</dd></div>
          <div><dt>Connection evidence</dt><dd>{entry.authenticated_catalog === true ? 'Authenticated catalog' : entry.authenticated_catalog === false ? 'Catalog without credential verification' : 'Unknown'}</dd></div>
          <div><dt>Configuration</dt><dd>{entry.enabled === false ? 'Disabled' : entry.profile_state ? words(entry.profile_state) : entry.configured ? 'Registered' : 'Unknown'}</dd></div>
          <div><dt>Routing</dt><dd>{entry.route_reason}</dd></div>
          <div><dt>Configured tasks</dt><dd>{entry.configured_capabilities.map(words).join(', ') || 'No explicit assignment'}</dd></div>
          {entry.adapter_capabilities.length > 0 && <div><dt>Adapter capabilities</dt><dd>{entry.adapter_capabilities.map(words).join(', ')}</dd></div>}
          <div><dt>Recorded screening</dt><dd>{entry.screening_passed_at
            ? `Passed ${date(entry.screening_passed_at)} · ${entry.screened_roles.map(words).join(', ') || 'roles unavailable'}${entry.screening_quality_percent == null ? '' : ` · ${entry.screening_quality_percent}% fixture score`}`
            : 'No matching pass recorded'}</dd></div>
        </dl>
        <QuotaDetails quotas={quotas} now={now} />
        {measurement && <p>
          Latest saved provider test · {words(measurement.status)} · {date(measurement.finished_at ?? measurement.requested_at)}.
          {' '}Mean latency {measurement.mean_latency_ms == null ? 'Unknown' : `${quantity(measurement.mean_latency_ms)} ms`}.
          {' '}Reported tokens {quantity(measurement.reported_input_tokens)} input / {quantity(measurement.reported_output_tokens)} output.
        </p>}
        <ActivityTable rows={entry.activity} />
        {entry.activity.filter(row => row.window_days === 7).map(row => (
          <div key={row.source}>
            <p>{row.source === 'manual_test' ? 'Manual tests' : 'Native execution (record update time)'} · 7d.
              {' '}Last success {date(row.last_success_at)}. Last failure {date(row.last_failure_at)}.
              {' '}Last rate-limit or quota error {date(row.last_rate_limit_at)}.
            </p>
            <p>{row.source === 'manual_test'
              ? `Reported tokens ${quantity(row.reported_input_tokens)} input / ${quantity(row.reported_output_tokens)} output. Estimated tokens ${quantity(row.estimated_input_tokens)} input / ${quantity(row.estimated_output_tokens)} output.`
              : `Recorded tokens ${quantity(row.recorded_input_tokens)} input / ${quantity(row.recorded_output_tokens)} output.`}</p>
          </div>
        ))}
      </div>
    </details>
  )
}

export function ModelPool({ data, loading, error, now }: {
  data: ProviderConfiguration | null
  loading: boolean
  error: string | null
  now: number
}) {
  const [search, setSearch] = useState('')
  const [filter, setFilter] = useState('all')
  const pool = data?.model_pool
  const profiles = new Map(data?.profiles.map(profile => [profile.provider_name, profile]))
  const groups = new Map<string, ModelPoolEntry[]>()
  for (const entry of pool?.entries ?? []) {
    const text = [entry.provider, entry.integration, entry.model].join(' ').toLowerCase()
    if (!text.includes(search.trim().toLowerCase()) || (filter !== 'all' && filter !== entry.kind)) continue
    const group = [entry.provider, entry.integration].filter(Boolean).join(' · ')
    const entries = groups.get(group) ?? []
    entries.push(entry)
    groups.set(group, entries)
  }
  return (
    <section className="res-provider-list res-model-pool" aria-label="Model pool">
      <h3>Model pool</h3>
      {error ? <p role="status">Model pool unavailable.</p> : !pool ? (
        <p role="status">{loading ? 'Loading model pool…' : 'Model pool data unavailable.'}</p>
      ) : (
        <>
          <div className="res-pool-controls">
            <label>Find models <input type="search" value={search} onChange={event => setSearch(event.target.value)} /></label>
            <label>Hosting <select value={filter} onChange={event => setFilter(event.target.value)}>
              <option value="all">All</option><option value="local">Local</option><option value="hosted">Hosted</option><option value="unknown">Unknown</option>
            </select></label>
          </div>
          <p>Snapshot {date(pool.observed_at)}. Activity covers native execution records and your manual tests. Home chat usage and provider billing are unavailable.</p>
          {!groups.size && <p>{pool.entries.length ? 'No models match these filters.' : 'No models recorded.'}</p>}
          {[...groups].map(([group, entries]) => (
            <div key={group} className="res-pool-group">
              <h4>{group}</h4>
              {entries.map(entry => {
                const profile = profiles.get(entry.provider)
                const exactProfile = entry.kind === 'hosted' && entry.profile_state
                  && profile?.integration === entry.integration ? profile : undefined
                const savedObservation = data?.onboarding?.[entry.provider]
                const onboarding = exactProfile && savedObservation?.profile_revision === exactProfile.revision
                  ? savedObservation : undefined
                const measurement = onboarding
                  ? [onboarding.live_test, onboarding.last_inference]
                    .filter((test): test is ProviderLiveTest => test?.model === entry.model)
                    .sort((left, right) => Date.parse(right.finished_at ?? right.requested_at)
                      - Date.parse(left.finished_at ?? left.requested_at))[0]
                  : undefined
                const quotas = onboarding && entry.kind === 'hosted' && onboarding.quota_model === entry.model && (entry.configured || entry.discovered)
                  ? onboarding.quota_observations ?? [] : []
                return <ModelDetails key={JSON.stringify([entry.kind, entry.model])} entry={entry} selected={exactProfile?.selected_model === entry.model} quotas={quotas} measurement={measurement} now={now} />
              })}
            </div>
          ))}
          {pool.native_unattributed?.some(row => row.recorded > 0) && <details className="res-pool-model">
            <summary>Unattributed native requests</summary>
            <p>The ledger could not verify which model handled these requests or how each settled.</p>
            <ActivityTable rows={pool.native_unattributed} />
          </details>}
        </>
      )}
    </section>
  )
}
