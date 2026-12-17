import { useRef, useState, type FormEvent } from 'react'
import { ApiError } from '../api/client'
import { screeningCategories, screeningDifficulties, screeningModels, type ScreeningComparison, type ScreeningConfig } from '../state/screeningBenchmark'
import { downloadBenchmark } from './benchmarkExport'

const labels = {
  coding: 'Coding',
  debugging: 'Debugging',
  reasoning: 'Reasoning',
  planning: 'Planning',
  instruction_following: 'Instruction following',
  'reference-fixture': 'Reference fixture',
  'mixed-fixture': 'Mixed fixture',
  'format-fixture': 'Format fixture',
}

function quality(value: number | null | undefined) {
  return value == null ? 'Unscored' : value.toLocaleString(undefined, { maximumFractionDigits: 2 }) + '%'
}

export function ScreeningBenchmarks({ result, run }: {
  result: ScreeningComparison | null
  run: (config: ScreeningConfig) => Promise<void>
}) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const inFlight = useRef(false)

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
      {result && (
        <>
          <h3>Side-by-side fixture comparison</h3>
          <p>{result.dataset_version} · {result.scoring_version} · {result.config.repetitions} repetition(s) · {result.provider_requests} provider requests</p>
          <div className="res-btn-row">
            <button type="button" className="secondary" onClick={() => downloadBenchmark('jarvis-screening-fixture.json', 'application/json', JSON.stringify(result, null, 2))}>Export fixture JSON</button>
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
