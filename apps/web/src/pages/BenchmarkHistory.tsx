import { useState } from 'react'
import type { GroqSmokeResult } from '../state/useProviderConfigurationState'

function quoteCsv(value: string | number | null): string {
  const text = String(value ?? '')
  const safe = /^[\s]*[=+\-@]|^[\t\r\n]/.test(text) ? "'" + text : text
  return '"' + safe.replaceAll('"', '""') + '"'
}

function downloadRuns(runs: GroqSmokeResult[], format: 'json' | 'csv') {
  const rows = runs.map(run => ({
    id: run.id,
    provider: run.provider,
    model: run.model,
    dataset_version: run.dataset_version,
    task_id: run.task_id,
    scoring_version: run.scoring_version,
    created_at: run.created_at,
    status: run.status,
    result_code: run.result_code,
    score: run.score,
    latency_ms: run.measurement?.latency_ms ?? null,
    input_tokens: run.measurement?.input_tokens ?? null,
    output_tokens: run.measurement?.output_tokens ?? null,
    response: run.measurement ? JSON.stringify(run.measurement.response) : null,
  }))
  const csv = rows.length ? [Object.keys(rows[0]!).join(','), ...rows.map(row => Object.values(row).map(quoteCsv).join(','))].join('\r\n') : ''
  const data = format === 'json' ? JSON.stringify(runs, null, 2) : csv
  const url = URL.createObjectURL(new Blob([data], { type: format === 'json' ? 'application/json' : 'text/csv;charset=utf-8' }))
  const link = document.createElement('a')
  link.href = url
  link.download = 'jarvis-groq-smoke.' + format
  link.click()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}

export function BenchmarkHistory({ runs, refresh }: { runs: GroqSmokeResult[] | null; refresh: () => Promise<void> }) {
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState(false)

  async function readHistory() {
    setLoading(true)
    setError(false)
    try {
      await refresh()
    } catch {
      setError(true)
    } finally {
      setLoading(false)
    }
  }

  return (
    <section className="panel" aria-label="Benchmark results">
      <h2>Benchmark results</h2>
      <p>Groq smoke test · Instruction following · Model only. A validated JSON response with exactly one field, <code>{'{"ok":true}'}</code>, earns 1 point.</p>
      <div className="res-btn-row">
        <button className="secondary" disabled={loading} onClick={() => void readHistory()}>{loading ? 'Loading…' : 'Refresh benchmark results'}</button>
        {runs && runs.length > 0 && (
          <>
            <button className="secondary" onClick={() => downloadRuns(runs, 'json')}>Export JSON</button>
            <button className="secondary" onClick={() => downloadRuns(runs, 'csv')}>Export CSV</button>
          </>
        )}
      </div>
      {error && <p role="alert">Benchmark results could not be loaded.</p>}
      {runs?.length === 0 && <p>No recorded Groq smoke runs.</p>}
      {runs?.map(run => (
        <details key={run.id}>
          <summary>{run.model} · {run.status.replaceAll('_', ' ')} · {run.score === 1 ? '1 / 1' : 'Unscored'} · {new Date(run.created_at).toLocaleString()}</summary>
          <p>{run.dataset_version} · {run.task_id} · Scorer v{run.scoring_version}</p>
          <p>{run.prompt}</p>
          {run.result_code && <p>{run.result_code.replaceAll('_', ' ')}</p>}
          {run.measurement && (
            <>
              <pre>{JSON.stringify(run.measurement.response)}</pre>
              <p>{run.measurement.latency_ms} ms · {run.measurement.input_tokens} input tokens · {run.measurement.output_tokens} output tokens</p>
            </>
          )}
        </details>
      ))}
    </section>
  )
}
