import { fireEvent, render, screen, within } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import type { ScreeningComparison } from '../state/screeningBenchmark'
import { ScreeningBenchmarks } from './ScreeningBenchmarks'

it('submits an explicit fixture comparison and shows task scores side by side', async () => {
  const run = vi.fn().mockResolvedValue(undefined)
  const { rerender } = render(<ScreeningBenchmarks result={null} run={run} />)
  fireEvent.change(screen.getByLabelText('Second fixture'), { target: { value: 'format-fixture' } })
  fireEvent.click(screen.getByRole('button', { name: 'Run fixture comparison' }))

  expect(run).toHaveBeenCalledOnce()
  const config = run.mock.calls[0]![0]
  expect(config).toMatchObject({ models: ['reference-fixture', 'format-fixture'], repetitions: 1, maximum_attempts: 10, paid_ceiling_usd: 0 })

  const result: ScreeningComparison = {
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
      { model: 'reference-fixture', quality_percent: 100, successful_responses: 1, failed_responses: 0, tasks: [{ task_id: 'coding-clamp-001', quality_percent: 100, attempts: [] }] },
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
})
