import { fireEvent, render, screen, within } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import type { ScreeningComparison } from '../state/screeningBenchmark'
import { downloadBenchmark } from './benchmarkExport'
import { ScreeningBenchmarks } from './ScreeningBenchmarks'

vi.mock('./benchmarkExport', async importOriginal => ({
  ...await importOriginal<typeof import('./benchmarkExport')>(),
  downloadBenchmark: vi.fn(),
}))

it('submits an explicit fixture comparison and shows task scores side by side', async () => {
  const run = vi.fn().mockResolvedValue(undefined)
  const { rerender } = render(<ScreeningBenchmarks result={null} run={run} />)
  fireEvent.change(screen.getByLabelText('Second fixture'), { target: { value: 'format-fixture' } })
  fireEvent.click(screen.getByRole('button', { name: 'Run fixture comparison' }))

  expect(run).toHaveBeenCalledOnce()
  const config = run.mock.calls[0]![0]
  expect(config).toMatchObject({ models: ['reference-fixture', 'format-fixture'], repetitions: 1, maximum_attempts: 10, paid_ceiling_usd: 0 })

  const result: ScreeningComparison = {
    run_id: '8a499f27-d758-4ac4-b166-b371f932de9d',
    dataset_version: 'jarvis-screening/1',
    scoring_version: 'deterministic/1',
    source: 'fixture',
    mode: 'model_only',
    provider_requests: 0,
    created_at: '2026-12-17T15:00:00Z',
    config,
    tasks: [{
      id: 'coding-clamp-001', category: 'coding', difficulty: 'easy', title: 'Clamp expression',
      instructions: 'Return JSON.', prompt: 'Clamp an integer.', scoring: 'Private functional tests.',
      maximum_output_tokens: 256, timeout_seconds: 5,
    }],
    results: [
      { model: 'reference-fixture', quality_percent: 100, successful_responses: 1, failed_responses: 0, tasks: [{ task_id: 'coding-clamp-001', quality_percent: 100, attempts: [
        { repetition: 1, response: '=fixture', result: 'passed', checks: [{ name: 'clamp', passed: true, detail: 'Correct bounds.' }] },
      ] }] },
      { model: 'format-fixture', quality_percent: 0, successful_responses: 1, failed_responses: 0, tasks: [{ task_id: 'coding-clamp-001', quality_percent: 0, attempts: [] }] },
    ],
  }
  rerender(<ScreeningBenchmarks result={result} run={run} />)
  const table = screen.getByRole('table', { name: 'Quality by task and fixture' })
  expect(within(table).getByRole('columnheader', { name: 'Reference fixture' })).toBeInTheDocument()
  expect(within(table).getByRole('columnheader', { name: 'Format fixture' })).toBeInTheDocument()
  const coding = within(table).getByRole('row', { name: /Coding/ })
  expect(within(coding).getByText('100%')).toBeInTheDocument()
  expect(within(coding).getByText('0%')).toBeInTheDocument()

  fireEvent.click(screen.getByRole('button', { name: 'Export fixture CSV' }))
  const [, mime, csv] = vi.mocked(downloadBenchmark).mock.calls[0]!
  expect(mime).toBe('text/csv;charset=utf-8')
  expect(csv.split('\r\n')).toHaveLength(2)
  expect(csv).toContain('checks_passed,checks_total,response')
  expect(csv).toContain(result.run_id)
  expect(csv).toContain(`"'=fixture"`)
})

it('filters saved comparisons and reopens an owned run', () => {
  const openRun = vi.fn().mockResolvedValue(undefined)
  const refreshHistory = vi.fn().mockResolvedValue(undefined)
  render(<ScreeningBenchmarks result={null} run={vi.fn()} openRun={openRun} refreshHistory={refreshHistory} runs={[{
    run_id: 'run-one',
    created_at: '2026-12-17T15:00:00Z',
    dataset_version: 'jarvis-screening/1',
    scoring_version: 'deterministic/1',
    config: { models: ['reference-fixture', 'mixed-fixture'], categories: ['coding'], difficulty: null, repetitions: 1, maximum_attempts: 10, paid_ceiling_usd: 0 },
    quality_percent: { 'reference-fixture': 100, 'mixed-fixture': 75 },
  }]} />)
  fireEvent.change(screen.getByLabelText('Saved category'), { target: { value: 'planning' } })
  expect(screen.getByText('No saved comparisons match these filters.')).toBeInTheDocument()
  fireEvent.change(screen.getByLabelText('Saved category'), { target: { value: 'coding' } })
  fireEvent.click(screen.getByRole('button', { name: /Reference fixture 100%/ }))
  expect(openRun).toHaveBeenCalledWith('run-one')
  fireEvent.click(screen.getByRole('button', { name: 'Refresh saved comparisons' }))
  expect(refreshHistory).toHaveBeenCalledOnce()
})
