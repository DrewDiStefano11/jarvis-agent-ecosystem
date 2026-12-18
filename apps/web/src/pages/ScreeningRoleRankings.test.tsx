import { fireEvent, render, screen, within } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { downloadBenchmark } from './benchmarkExport'
import { ScreeningRoleRankings } from './ScreeningRoleRankings'

vi.mock('./benchmarkExport', () => ({ downloadBenchmark: vi.fn() }))

it('shows matching role evidence, recalculates weights, and exports the derivation', () => {
  render(<ScreeningRoleRankings source="fixture" datasetVersion="jarvis-screening/1" scoringVersion="deterministic/1" candidates={[
    { runId: 'fixture-run', provider: 'fixture', model: 'first', label: 'First', completed: true,
      metrics: { planning: 100, reasoning: 50 }, taskIds: { planning: ['plan-1'], reasoning: ['reason-1'] } },
    { runId: 'fixture-run', provider: 'fixture', model: 'second', label: 'Second', completed: true,
      metrics: { planning: 90, reasoning: 100 }, taskIds: { planning: ['plan-1'], reasoning: ['reason-1'] } },
  ]} />)
  fireEvent.click(screen.getByText('Fixture role screening'))
  const table = within(screen.getByRole('table', { name: 'Role screening scores' }))
  const initial = within(table.getByRole('row', { name: /^Planning agent/ }))
  expect(initial.getByText('#1 · 93.5%')).toBeInTheDocument()
  expect(initial.getByText('#2 · 82.5%')).toBeInTheDocument()
  fireEvent.change(screen.getByLabelText('Reasoning weight'), { target: { value: '0' } })
  expect(initial.getByText('#1 · 100%')).toBeInTheDocument()
  expect(initial.getByText('#2 · 90%')).toBeInTheDocument()
  expect(within(table.getByRole('row', { name: /^Research agent/ })).getAllByText(/Evidence missing/)).toHaveLength(2)
  fireEvent.click(screen.getByRole('button', { name: 'Export role screening JSON' }))
  const [filename, , raw] = vi.mocked(downloadBenchmark).mock.lastCall!
  expect(filename).toBe('jarvis-fixture-role-screening.json')
  expect(JSON.parse(raw)).toMatchObject({
    rubric_version: 'jarvis-role-screening/1', source: 'fixture',
    evidence: [{ taskIds: { planning: ['plan-1'] } }, { taskIds: { planning: ['plan-1'] } }],
    rankings: expect.arrayContaining([expect.objectContaining({
      id: 'planner',
      criteria: expect.arrayContaining([{ metric: 'reasoning', weight: 0 }]),
    })]),
  })
})
