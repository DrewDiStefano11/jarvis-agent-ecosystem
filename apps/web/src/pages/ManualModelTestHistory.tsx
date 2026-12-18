import { useState } from 'react'
import type { ManualModelTestSummary } from '../state/screeningBenchmark'

const statuses: Record<ManualModelTestSummary['status'], string> = {
  running: 'Running',
  completed: 'Completed',
  failed: 'Failed',
  interrupted: 'Interrupted',
}

export function ManualModelTestHistory({ runs, refresh }: {
  runs?: ManualModelTestSummary[] | null
  refresh?: () => Promise<void>
}) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(false)
  if (!refresh) return null

  async function load() {
    if (!refresh) return
    setBusy(true)
    setError(false)
    try {
      await refresh()
    } catch {
      setError(true)
    } finally {
      setBusy(false)
    }
  }

  return <section className="panel" aria-label="Manual model test history">
    <h2>Manual model test history</h2>
    <button type="button" disabled={busy} onClick={() => void load()}>{runs ? 'Refresh manual tests' : 'Load manual tests'}</button>
    {error && <p role="alert">Manual model test history could not be loaded.</p>}
    {runs?.length === 0 && <p>No saved manual model tests.</p>}
    {!!runs?.length && <div className="res-screening-scroll">
      <table className="res-screening-table">
        <caption>Recent manual test measurements</caption>
        <thead><tr>
          <th scope="col">Provider</th>
          <th scope="col">Model</th>
          <th scope="col">Started</th>
          <th scope="col">Status</th>
          <th scope="col">Latency</th>
          <th scope="col">Input tokens</th>
          <th scope="col">Output tokens</th>
          <th scope="col">Usage reporting</th>
          <th scope="col">Error</th>
        </tr></thead>
        <tbody>{runs.map(({ run_id, provider_name, model, started_at, status, measurement }) => <tr key={run_id}>
          <td>{provider_name}</td>
          <th scope="row">{model}</th>
          <td><time dateTime={started_at}>{new Date(started_at).toLocaleString()}</time></td>
          <td>{statuses[status]}</td>
          <td>{measurement ? Math.round(measurement.latency_ms) + ' ms' : 'Unavailable'}</td>
          <td>{measurement?.input_tokens ?? 'Unavailable'}</td>
          <td>{measurement?.output_tokens ?? 'Unavailable'}</td>
          <td>{measurement?.usage_quality.replaceAll('_', ' ') ?? 'Unavailable'}</td>
          <td>{measurement?.error_category?.replaceAll('_', ' ') ?? '—'}</td>
        </tr>)}</tbody>
      </table>
    </div>}
  </section>
}
