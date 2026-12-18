import { useState } from 'react'
import { rankScreening, screeningMetricLabels, screeningRubricVersion, type ScreeningCandidate, type ScreeningWeightEdits } from '../state/screeningRankings'
import { downloadBenchmark } from './benchmarkExport'

export function ScreeningRoleRankings({ source, datasetVersion, scoringVersion, candidates }: {
  source: 'fixture' | 'provider'
  datasetVersion: string
  scoringVersion: string
  candidates: ScreeningCandidate[]
}) {
  const [edits, setEdits] = useState<ScreeningWeightEdits>({})
  const [selection, setSelection] = useState('planner')
  const rankings = rankScreening(candidates, edits)
  const selected = rankings.find(role => role.id === selection) ?? rankings[0]!

  return <details>
    <summary>{source === 'fixture' ? 'Fixture role screening' : 'Jarvis role screening'}</summary>
    <p>Scores reflect the selected model-only screening tasks. Each score uses the weighted mean of its required measurements. Ranks require two measured runs with matching tasks. Equal scores share a rank.</p>
    <div className="res-btn-row">
      <label>Adjust role weights
        <select value={selection} onChange={event => setSelection(event.target.value)}>
          {rankings.map(role => <option key={role.id} value={role.id}>{role.label}</option>)}
        </select>
      </label>
      {selected.criteria.map(({ metric, weight }) => <label key={metric}>{screeningMetricLabels[metric]} weight
        <input type="number" min={0} max={100} value={weight} onChange={event => {
          const value = event.target.valueAsNumber
          if (Number.isInteger(value) && value >= 0 && value <= 100) {
            setEdits(current => ({ ...current, [selected.id]: { ...current[selected.id], [metric]: value } }))
          }
        }} />
      </label>)}
      <button type="button" className="secondary" onClick={() => setEdits({})}>Reset weights</button>
    </div>
    {selected.weightTotal === 0 && <p role="status">Set at least one positive weight to calculate this role.</p>}
    <div className="res-screening-scroll">
      <table className="res-screening-table">
        <caption>Role screening scores</caption>
        <thead><tr><th scope="col">Jarvis role</th><th scope="col">Measurements</th>
          {candidates.map(candidate => <th key={candidate.runId + candidate.model} scope="col">{candidate.label}</th>)}
        </tr></thead>
        <tbody>{rankings.map(role => <tr key={role.id}>
          <th scope="row">{role.label}</th>
          <td>{role.criteria.map(({ metric, weight }) => screeningMetricLabels[metric] + ' ' + weight).join(' · ')}{role.incompatible && <div>Benchmark conditions differ</div>}</td>
          {role.candidates.map(candidate => <td key={candidate.runId + candidate.model}>
            {candidate.score != null ? (candidate.rank == null ? `${candidate.score}%` : `#${candidate.rank} · ${candidate.score}%`)
              : !candidate.completed ? 'Incomplete run'
                : candidate.missing.length ? 'Evidence missing · ' + candidate.missing.map(metric => screeningMetricLabels[metric]).join(', ')
                  : 'Unscored'}
          </td>)}
        </tr>)}</tbody>
      </table>
    </div>
    <p>Role screening uses matching task IDs. The lightweight-worker score requires reported latency for every request. Its speed component is the median percentage of each task’s timeout left when its response arrived.</p>
    <button type="button" className="secondary" onClick={() => downloadBenchmark('jarvis-' + source + '-role-screening.json', 'application/json', JSON.stringify({
      rubric_version: screeningRubricVersion, source, mode: 'model_only', dataset_version: datasetVersion,
      scoring_version: scoringVersion, evidence: candidates, rankings,
    }, null, 2))}>Export role screening JSON</button>
  </details>
}
