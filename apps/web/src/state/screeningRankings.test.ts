import { expect, it } from 'vitest'
import { percentile, rankScreening, type ScreeningCandidate } from './screeningRankings'

const reference: ScreeningCandidate = {
  runId: 'run-1', provider: 'fixture', model: 'first', label: 'First', completed: true,
  metrics: { planning: 100, reasoning: 50, coding: 95 },
  taskIds: { planning: ['plan-1'], reasoning: ['reason-1'], coding: ['code-1'] },
}
const other: ScreeningCandidate = {
  ...reference, runId: 'run-2', model: 'second', label: 'Second',
  metrics: { planning: 90, reasoning: 100, coding: 95 },
}

it('uses adjustable evidence weights and keeps a tie visible', () => {
  const rankings = rankScreening([reference, other], {})
  expect(rankings.find(role => role.id === 'planner')?.candidates.map(({ rank, score }) => [rank, score])).toEqual([[2, 82.5], [1, 93.5]])
  expect(rankings.find(role => role.id === 'coder')?.candidates.map(({ rank }) => rank)).toEqual([1, 1])
  expect(rankings.find(role => role.id === 'researcher')?.candidates[0]).toMatchObject({ rank: null, score: null, missing: ['long_context'] })
  expect(rankings.find(role => role.id === 'worker')?.candidates[0]).toMatchObject({ rank: null, score: null, missing: ['overall', 'response_rate', 'speed'] })

  const edited = rankScreening([reference, other], { planner: { planning: 100, reasoning: 0 } })
  expect(edited.find(role => role.id === 'planner')?.candidates.map(({ rank, score }) => [rank, score])).toEqual([[1, 100], [2, 90]])
})

it('withholds rank for incomplete runs, unmatched task coverage and zero total weights', () => {
  const partial = { ...other, completed: false }
  const matched = rankScreening([reference, partial], {})
  expect(matched.find(role => role.id === 'planner')?.candidates.map(({ rank, score }) => [rank, score])).toEqual([[null, 82.5], [null, null]])

  const changed = { ...other, taskIds: { ...other.taskIds, coding: ['code-2'] } }
  const different = rankScreening([reference, changed], {})
  expect(different.find(role => role.id === 'coder')).toMatchObject({
    incompatible: true, candidates: [{ rank: null, score: 95 }, { rank: null, score: 95 }],
  })

  const disabled = rankScreening([reference, other], { planner: { planning: 0, reasoning: 0 } })
  expect(disabled.find(role => role.id === 'planner')?.candidates.every(item => item.score === null)).toBe(true)
})

it('withholds speed-based ranks when the signed request timeouts differ', () => {
  const testCandidates = [reference, other].map((candidate, index) => ({
    ...candidate,
    speedTimeoutSeconds: index === 0 ? 5 : 30,
    metrics: { ...candidate.metrics, overall: 100, response_rate: 100, speed: 90 },
    taskIds: { ...candidate.taskIds, overall: ['code-1'], response_rate: ['code-1'], speed: ['code-1'] },
  }))
  const ranked = rankScreening(testCandidates, {})
  expect(ranked.find(role => role.id === 'worker')).toMatchObject({
    incompatible: true, candidates: [{ rank: null }, { rank: null }],
  })
  expect(ranked.find(role => role.id === 'coder')?.candidates.map(({ rank }) => rank)).toEqual([1, 1])
})

it('interpolates latency percentiles and distinguishes missing samples', () => {
  expect(percentile([300, 100, 700], 0.5)).toBe(300)
  expect(percentile([100, 200], 0.95)).toBe(195)
  expect(percentile([], 0.5)).toBeNull()
})
