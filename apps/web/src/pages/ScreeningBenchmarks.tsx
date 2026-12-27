import { useRef, useState, type FormEvent } from 'react'
import { ApiError } from '../api/client'
import { screeningCategories, screeningDifficulties, screeningModels, type ScreeningComparison, type ScreeningConfig, type ScreeningRunSummary } from '../state/screeningBenchmark'
import { downloadBenchmark, quoteCsv } from './benchmarkExport'
import { fixtureCandidates } from '../state/screeningRankings'
import { ScreeningRoleRankings } from './ScreeningRoleRankings'

const labels = {
  coding: 'Coding',
  debugging: 'Debugging',
  reasoning: 'Reasoning',
  planning: 'Planning',
  instruction_following: 'Instruction following',
  trust_boundary: 'Trust boundary',
  'reference-fixture': 'Reference fixture',
  'mixed-fixture': 'Mixed fixture',
  'format-fixture': 'Format fixture',
}

function quality(value: number | null | undefined) {
  return value == null ? 'Unscored' : value.toLocaleString(undefined, { maximumFractionDigits: 2 }) + '%'
}

function screeningCsv(result: ScreeningComparison) {
  const columns = [
    'run_id', 'created_at', 'source', 'mode', 'dataset_version', 'scoring_version', 'provider_requests',
    'model', 'model_quality_percent', 'task_id', 'category', 'difficulty', 'task_quality_percent',
    'repetition', 'result', 'checks_passed', 'checks_total', 'response',
  ]
  const tasks = new Map(result.tasks.map(task => [task.id, task]))
  const rows = result.results.flatMap(model => model.tasks.flatMap(task => task.attempts.map(attempt => [
    result.run_id, result.created_at, result.source, result.mode, result.dataset_version,
    result.scoring_version, result.provider_requests, model.model, model.quality_percent, task.task_id,
    tasks.get(task.task_id)?.category ?? null, tasks.get(task.task_id)?.difficulty ?? null,
    task.quality_percent, attempt.repetition, attempt.result, attempt.checks.filter(check => check.passed).length,
    attempt.checks.length, attempt.response,
  ])))
  return [columns.join(','), ...rows.map(row => row.map(quoteCsv).join(','))].join('\r\n')
}

export function ScreeningBenchmarks({ result, run, runs, historyUnavailable, openRun, refreshHistory }: {
  result: ScreeningComparison | null
  run: (config: ScreeningConfig) => Promise<void>
  runs?: ScreeningRunSummary[] | null
  historyUnavailable?: boolean
  openRun?: (runId: string) => Promise<void>
  refreshHistory?: () => Promise<void>
}) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const inFlight = useRef(false)
  const [historyCategory, setHistoryCategory] = useState('')
  const [historyModel, setHistoryModel] = useState('')
  const matchingRuns = runs?.filter(item =>
    (!historyCategory || item.config.categories.some(category => category === historyCategory)) &&
    (!historyModel || item.config.models.some(model => model === historyModel)),
  )

  async function reopen(runId: string) {
    if (!openRun || inFlight.current) return
    setError('')
    inFlight.current = true
    setBusy(true)
    try {
      await openRun(runId)
    } catch {
      setError('The saved fixture comparison could not be loaded.')
    } finally {
      inFlight.current = false
      setBusy(false)
    }
  }

  async function start(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (inFlight.current) return
    const fields = new FormData(event.currentTarget)
    const first = screeningModels.find(model => model === fields.get('first_model'))
    const second = screeningModels.find(model => model === fields.get('second_model'))
    const categories = screeningCategories.filter(category => fields.getAll('category').includes(category))
    const difficulty = screeningDifficulties.find(value => value === fields.get('difficulty')) ?? null
    if (!first || !second || first === second || categories.length === 0) {
      setError('Select two different fixtures and at least one category.')
      return
    }
    const repetitions = Number(fields.get('repetitions'))
    const maximumAttempts = Number(fields.get('maximum_attempts'))
    inFlight.current = true
    setBusy(true)
    setError('')
    try {
      await run({ models: [first, second], categories, difficulty, repetitions, maximum_attempts: maximumAttempts, paid_ceiling_usd: 0 })
    } catch (failure) {
      const code = failure instanceof ApiError ? failure.code : ''
      setError(code === 'BENCHMARK_ATTEMPT_BUDGET'
        ? 'The selected tasks and repetitions exceed the fixture attempt limit.'
        : code === 'BENCHMARK_EMPTY_SELECTION'
          ? 'No tasks match the selected categories and difficulty.'
          : 'The fixture comparison could not be completed.')
    } finally {
      inFlight.current = false
      setBusy(false)
    }
  }

  return (
    <section className="panel" aria-label="Standardized benchmark screening">
      <h2>Standardized benchmark screening</h2>
      <p>Fixture data · Model only · $0 paid ceiling · Zero provider requests</p>
      <form onSubmit={event => void start(event)}>
        <div className="res-btn-row">
          <label>First fixture<select name="first_model" defaultValue="reference-fixture">
            {screeningModels.map(model => <option key={model} value={model}>{labels[model]}</option>)}
          </select></label>
          <label>Second fixture<select name="second_model" defaultValue="mixed-fixture">
            {screeningModels.map(model => <option key={model} value={model}>{labels[model]}</option>)}
          </select></label>
          <label>Difficulty<select name="difficulty" defaultValue="">
            <option value="">All difficulties</option>
            {screeningDifficulties.map(level => <option key={level} value={level}>{level}</option>)}
          </select></label>
        </div>
        <fieldset>
          <legend>Categories</legend>
          {screeningCategories.map(category => (
            <label key={category}><input type="checkbox" name="category" value={category} defaultChecked />{labels[category]}</label>
          ))}
        </fieldset>
        <div className="res-btn-row">
          <label>Repetitions<input name="repetitions" type="number" min={1} max={3} defaultValue={1} required /></label>
          <label>Maximum fixture attempts<input name="maximum_attempts" type="number" min={2} max={30} defaultValue={10} required /></label>
        </div>
        <button type="submit" disabled={busy}>{busy ? 'Scoring fixtures…' : 'Run fixture comparison'}</button>
      </form>
      {error && <p role="alert">{error}</p>}
      {refreshHistory && (
        <section aria-label="Saved fixture comparisons">
          <h3>Saved fixture comparisons</h3>
          <div className="res-btn-row">
            <label>Saved category<select value={historyCategory} onChange={event => setHistoryCategory(event.target.value)}>
              <option value="">All categories</option>
              {screeningCategories.map(category => <option key={category} value={category}>{labels[category]}</option>)}
            </select></label>
            <label>Saved fixture<select value={historyModel} onChange={event => setHistoryModel(event.target.value)}>
              <option value="">All fixtures</option>
              {screeningModels.map(model => <option key={model} value={model}>{labels[model]}</option>)}
            </select></label>
            <button type="button" onClick={() => void refreshHistory()}>Refresh saved comparisons</button>
          </div>
          {historyUnavailable && <p role="alert">Saved fixture comparisons could not be loaded.</p>}
          {matchingRuns?.length === 0 && <p>{runs?.length ? 'No saved comparisons match these filters.' : 'No saved fixture comparisons.'}</p>}
          {!!matchingRuns?.length && (
            <ul>
              {matchingRuns.map(item => (
                <li key={item.run_id}>
                  <button type="button" disabled={busy || result?.run_id === item.run_id} onClick={() => void reopen(item.run_id)}>
                    <time dateTime={item.created_at}>{new Date(item.created_at).toLocaleString()}</time>
                    {' · '}{item.config.models.map(model => labels[model] + ' ' + quality(item.quality_percent[model])).join(' / ')}
                  </button>
                </li>
              ))}
            </ul>
          )}
        </section>
      )}
      {result && (
        <>
          <h3>Side-by-side fixture comparison</h3>
          <p>{result.dataset_version} · {result.scoring_version} · {result.config.repetitions} repetition(s) · {result.provider_requests} provider requests</p>
          <div className="res-btn-row">
            <button type="button" className="secondary" onClick={() => downloadBenchmark('jarvis-screening-fixture.json', 'application/json', JSON.stringify(result, null, 2))}>Export fixture JSON</button>
            <button type="button" className="secondary" onClick={() => downloadBenchmark('jarvis-screening-fixture.csv', 'text/csv;charset=utf-8', screeningCsv(result))}>Export fixture CSV</button>
          </div>
          <div className="res-screening-scroll"><table className="res-screening-table">
            <caption>Quality by task and fixture</caption>
            <thead>
              <tr><th scope="col">Measure</th>{result.results.map(run => <th scope="col" key={run.model}>{labels[run.model]}</th>)}</tr>
            </thead>
            <tbody>
              <tr><th scope="row">Overall quality</th>{result.results.map(run => <td key={run.model}>{quality(run.quality_percent)}</td>)}</tr>
              <tr><th scope="row">Responses received</th>{result.results.map(run => <td key={run.model}>{run.successful_responses} / {run.successful_responses + run.failed_responses}</td>)}</tr>
              {result.tasks.map(task => (
                <tr key={task.id}><th scope="row">{labels[task.category]}</th>
                  {result.results.map(run => <td key={run.model}>{quality(run.tasks.find(item => item.task_id === task.id)?.quality_percent)}</td>)}
                </tr>
              ))}
            </tbody>
          </table></div>
          <p>Overall quality weights each task equally. Each task score is the average share of deterministic checks passed per repetition.</p>
          <ScreeningRoleRankings source="fixture" datasetVersion={result.dataset_version} scoringVersion={result.scoring_version} candidates={fixtureCandidates(result, labels)} />
          {result.tasks.map(task => (
            <details key={task.id}>
              <summary>{task.title} · {task.difficulty}</summary>
              <p>{task.instructions} {task.prompt}</p>
              <p>{task.scoring} Output cap: {task.maximum_output_tokens} tokens. Timeout: {task.timeout_seconds} seconds.</p>
              {result.results.map(run => (
                <div key={run.model}>
                  <h4>{labels[run.model]}</h4>
                  {run.tasks.find(item => item.task_id === task.id)?.attempts.map(attempt => (
                    <div key={attempt.repetition}>
                      <p>Attempt {attempt.repetition} · {attempt.result.replaceAll('_', ' ')}</p>
                      {attempt.response !== null && <pre>{attempt.response}</pre>}
                      <ul>
                        {attempt.checks.map(check => <li key={check.name}>{check.name} · {check.passed ? 'Pass' : 'Fail'} · {check.detail}</li>)}
                      </ul>
                    </div>
                  ))}
                </div>
              ))}
            </details>
          ))}
        </>
      )}
    </section>
  )
}
