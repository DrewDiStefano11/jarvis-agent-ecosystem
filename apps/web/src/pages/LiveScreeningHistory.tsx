import { useState, type ReactNode } from 'react'
import { geminiJsonDiagnosticDataset, groqReasoningDiagnosticDataset, liveScreeningDataset, maxLiveScreeningComparisonRuns } from '../state/screeningBenchmark'
import type { LiveScreeningRecord, LiveScreeningSummary } from '../state/screeningBenchmark'
import { downloadBenchmark, quoteCsv } from './benchmarkExport'
import { liveCandidates, percentile } from '../state/screeningRankings'
import { ScreeningRoleRankings } from './ScreeningRoleRankings'

const statusText = {
  running: 'Running',
  completed: 'Completed',
  partial: 'Partial',
  interrupted: 'Interrupted',
}

function name(run: LiveScreeningSummary) {
  return run.provider_name + ' / ' + run.model
}

function score(value: number | null | undefined) {
  return value == null ? 'Unscored' : value.toLocaleString(undefined, { maximumFractionDigits: 2 }) + '%'
}

function measurements(record: LiveScreeningRecord) {
  const attempts = record.report?.result.tasks.flatMap(task => task.attempts) ?? []
  const latency = attempts.flatMap(attempt => attempt.latency_ms !== null && attempt.response !== null ? [attempt.latency_ms] : [])
  const formatLatency = (quantile: number) => {
    const value = percentile(latency, quantile)
    return value == null ? 'Unavailable' : Math.round(value) + ' ms'
  }
  function tokens(field: 'input_tokens' | 'output_tokens') {
    const sources = [
      { quality: 'exact', label: 'reported' },
      { quality: 'estimated', label: 'estimated' },
      { quality: 'unknown', label: 'source unknown' },
    ]
    return sources.flatMap(({ quality, label }) => {
      const values = attempts.flatMap(attempt => (attempt.usage_quality ?? 'unknown') !== quality || attempt[field] == null ? [] : [attempt[field]])
      return values.length ? [`${values.reduce((sum, value) => sum + value, 0)} (${values.length}/${attempts.length} ${label})`] : []
    }).join(' · ') || 'Unavailable'
  }
  return { median: formatLatency(0.5), tail: formatLatency(0.95), input: tokens('input_tokens'), output: tokens('output_tokens') }
}

function exportLiveCsv(records: LiveScreeningRecord[]) {
  const header = ['run_id', 'started_at', 'provider', 'model', 'dataset_version', 'scoring_version', 'status', 'quality_percent',
    'task_id', 'task_quality_percent', 'result', 'failure_category', 'latency_ms', 'input_tokens', 'output_tokens',
    'checks_passed', 'checks_total', 'response', 'timeout_seconds_per_request', 'usage_quality']
  const rows = records.flatMap(({ summary, report }) => {
    const identity = [summary.run_id, summary.started_at, summary.provider_name, summary.model, summary.dataset_version,
      summary.scoring_version, summary.status, summary.quality_percent]
    if (!report) return [[...identity, ...Array<null>(header.length - identity.length).fill(null)]]
    return report.result.tasks.flatMap(task => task.attempts.map(attempt => [
      ...identity, task.task_id, task.quality_percent, attempt.result, report.failure_categories[task.task_id] ?? null,
      attempt.latency_ms, attempt.input_tokens, attempt.output_tokens, attempt.checks.filter(item => item.passed).length,
      attempt.checks.length, attempt.response, report.plan.timeout_seconds_per_request, attempt.usage_quality ?? null,
    ]))
  })
  downloadBenchmark('jarvis-live-screening.csv', 'text/csv;charset=utf-8', [
    header.join(','), ...rows.map(row => row.map(quoteCsv).join(',')),
  ].join('\r\n'))
}

export function LiveScreeningHistory({ runs, records, refresh, open }: {
  runs?: LiveScreeningSummary[] | null
  records: LiveScreeningRecord[]
  refresh?: () => Promise<void>
  open?: (ids: string[]) => Promise<void>
}) {
  const [selection, setSelection] = useState<string[]>([])
  const [provider, setProvider] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  if (!refresh || !open) return null

  const providers = [...new Set(runs?.map(item => item.provider_name))].sort()
  const visible = runs?.filter(item => !provider || provider === item.provider_name)
  const visibleSelection = selection.filter(id => visible?.some(item => item.run_id === id))
  const comparable = records.length > 1 && records.every(record =>
    record.summary.dataset_version === records[0]?.summary.dataset_version &&
    record.summary.scoring_version === records[0]?.summary.scoring_version,
  )
  const distinctModels = comparable && records[0]?.summary.dataset_version === liveScreeningDataset && new Set(records.map(({ summary }) => JSON.stringify([summary.integration, summary.model]))).size > 1
  const taskDefinitions = (comparable ? records.find(record => record.report) : records[0])?.report?.tasks ?? []
  const metrics = new Map(records.map(record => [record.summary.run_id, measurements(record)]))
  const metricRows: Array<[string, (record: LiveScreeningRecord) => ReactNode]> = [
    ['Status', record => statusText[record.summary.status]],
    ['Quality', record => score(record.summary.quality_percent)],
    ['Responses received', ({ report }) => report ? `${report.result.successful_responses} / ${report.plan.maximum_requests}` : 'Unavailable'],
    ['Timeout per request', ({ report }) => report ? report.plan.timeout_seconds_per_request + ' s' : 'Unavailable'],
    ['Median response latency', record => metrics.get(record.summary.run_id)?.median],
    ['95th percentile response latency', record => metrics.get(record.summary.run_id)?.tail],
    ['Input tokens by source', record => metrics.get(record.summary.run_id)?.input],
    ['Output tokens by source', record => metrics.get(record.summary.run_id)?.output],
  ]
  async function load(operation: () => Promise<void>, failure: string) {
    setBusy(true)
    setError('')
    try {
      await operation()
    } catch {
      setError(failure)
    } finally {
      setBusy(false)
    }
  }

  return <section className="panel" aria-label="Live benchmark history">
    <h2>Live benchmark history</h2>
    <div className="res-btn-row">
      <button type="button" disabled={busy} onClick={() => void load(refresh, 'Live benchmark history could not be loaded.')}>Load live runs</button>
      {!!providers.length && <label>Provider
        <select value={provider} onChange={event => { setProvider(event.target.value); setSelection([]) }}>
          <option value="">All providers</option>
          {providers.map(value => <option key={value}>{value}</option>)}
        </select>
      </label>}
    </div>
    {error && <p role="alert">{error}</p>}
    {visible?.length === 0 && <p>No saved live benchmark runs.</p>}
    {!!visible?.length && <fieldset>
      <legend>Select up to {maxLiveScreeningComparisonRuns} runs</legend>
      {visible.map(run => <label key={run.run_id}>
        <input type="checkbox" checked={visibleSelection.includes(run.run_id)}
          disabled={busy || (visibleSelection.length >= maxLiveScreeningComparisonRuns && !visibleSelection.includes(run.run_id))}
          onChange={event => setSelection(event.target.checked ? [...visibleSelection, run.run_id] : visibleSelection.filter(id => id !== run.run_id))}
        />
        {name(run)} · {statusText[run.status]} · {score(run.quality_percent)} · <time dateTime={run.started_at}>{new Date(run.started_at).toLocaleString()}</time>
      </label>)}
      <button type="button" disabled={busy || !visibleSelection.length} onClick={() => void load(() => open(visibleSelection), 'The selected runs could not be loaded.')}>View selected runs</button>
    </fieldset>}
    {!!records.length && <>
      <div className="res-btn-row">
        <button type="button" className="secondary" onClick={() => downloadBenchmark('jarvis-live-screening.json', 'application/json', JSON.stringify(records, null, 2))}>Export live JSON</button>
        <button type="button" className="secondary" onClick={() => exportLiveCsv(records)}>Export live CSV</button>
      </div>
      {records.length > 1 && !comparable && <p>Matching dataset and scoring versions are required for side-by-side comparison.</p>}
      {comparable || records.length === 1 ? <div className="res-screening-scroll">
        <table className="res-screening-table">
          <caption>Live benchmark measurements</caption>
          <thead><tr><th scope="col">Measure</th>{records.map(({ summary }) => <th scope="col" key={summary.run_id}>{name(summary)}</th>)}</tr></thead>
          <tbody>
            {metricRows.map(([label, value]) => <tr key={label}><th scope="row">{label}</th>
              {records.map(record => <td key={record.summary.run_id}>{value(record)}</td>)}
            </tr>)}
            {taskDefinitions.map(task => <tr key={task.id}><th scope="row">{task.title}</th>
              {records.map(({ report, summary }) => <td key={summary.run_id}>{score(report?.result.tasks.find(item => item.task_id === task.id)?.quality_percent)}</td>)}
            </tr>)}
          </tbody>
        </table>
      </div> : null}
      {distinctModels && records[0] && <ScreeningRoleRankings source="provider" datasetVersion={records[0].summary.dataset_version}
        scoringVersion={records[0].summary.scoring_version} candidates={liveCandidates(records)} />}
      {records.map(({ summary, report }) => <details key={summary.run_id}>
        <summary>{name(summary)} · {summary.dataset_version} · {summary.scoring_version}</summary>
        <p>{statusText[summary.status]} · {score(summary.quality_percent)}</p>
        {summary.dataset_version === geminiJsonDiagnosticDataset &&
          <p>Gemini structured JSON diagnostic. Results cover two cases and confer no routing eligibility.</p>}
        {summary.dataset_version === groqReasoningDiagnosticDataset &&
          <p>Groq low-reasoning diagnostic. Results cover one case and confer no routing eligibility.</p>}
        {report && <>
          <p>${report.plan.paid_ceiling_usd} paid ceiling · {report.plan.maximum_output_tokens_per_request} completion tokens per request</p>
          {report.tasks.map(task => <details key={task.id}>
            <summary>{task.title}</summary>
            <p>{task.instructions} {task.prompt}</p>
            <p>{task.scoring}</p>
            {report.failure_categories[task.id] && <p>{report.failure_categories[task.id]?.replaceAll('_', ' ')}</p>}
            {report.result.tasks.find(item => item.task_id === task.id)?.attempts.map(attempt => <div key={attempt.repetition}>
              {attempt.result !== 'ok' && !report.failure_categories[task.id] && <p>{attempt.result.replaceAll('_', ' ')}</p>}
              {attempt.result === 'response_format_invalid' &&
                [...new Set(attempt.checks.filter(check => !check.passed).map(check => check.detail))]
                  .filter(Boolean).map(detail => <p key={detail}>{detail}</p>)}
              {attempt.response !== null && <pre>{attempt.response}</pre>}
              <ul>{attempt.checks.map(check => <li key={check.name}>{check.name} · {check.passed ? 'Pass' : 'Fail'}</li>)}</ul>
            </div>)}
          </details>)}
        </>}
      </details>)}
    </>}
  </section>
}
