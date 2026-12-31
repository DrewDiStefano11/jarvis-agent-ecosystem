import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import type { LiveScreeningRecord, LiveScreeningSummary } from '../state/screeningBenchmark'
import { downloadBenchmark } from './benchmarkExport'
import { LiveScreeningHistory } from './LiveScreeningHistory'

vi.mock('./benchmarkExport', async importOriginal => ({
  ...await importOriginal<typeof import('./benchmarkExport')>(),
  downloadBenchmark: vi.fn(),
}))

const complete: LiveScreeningSummary = {
  run_id: 'run-test-complete', provider_name: 'groq', integration: 'groq', model: 'sample',
  dataset_version: 'jarvis-screening/1', scoring_version: 'deterministic/1',
  started_at: '2026-12-17T12:00:00Z', finished_at: '2026-12-17T12:00:02Z',
  status: 'completed', quality_percent: 100,
}
const partial: LiveScreeningSummary = {
  ...complete, run_id: 'run-test-partial', provider_name: 'gemini', integration: 'gemini', status: 'partial', quality_percent: null,
}
const report: NonNullable<LiveScreeningRecord['report']> = {
  plan: { paid_ceiling_usd: 0, maximum_requests: 5, maximum_output_tokens_per_request: 256, timeout_seconds_per_request: 30 },
  plan_hash: 'test-hash', source: 'provider', mode: 'model_only', started_at: complete.started_at,
  tasks: [{
    id: 'coding-one', category: 'coding', difficulty: 'easy', title: 'Clamp expression', instructions: 'Return JSON.',
    prompt: 'Clamp an integer.', scoring: 'Private checks.', maximum_output_tokens: 256, timeout_seconds: 5,
  }],
  result: { model: 'sample', quality_percent: 100, successful_responses: 1, failed_responses: 0,
    tasks: [{ task_id: 'coding-one', quality_percent: 100,
      attempts: [{ repetition: 1, result: 'ok', response: '=unsafe_formula', latency_ms: 23, input_tokens: 20,
        output_tokens: null, usage_quality: 'estimated', checks: [{ name: 'Bounded', passed: true, detail: 'Passed' }] }],
    }] },
  failure_categories: {},
}

it('loads two owned runs, shows partial status and exports sanitized attempt rows', async () => {
  const refresh = vi.fn().mockResolvedValue(undefined)
  const open = vi.fn().mockResolvedValue(undefined)
  const props = { runs: [complete, partial], refresh, open }
  const { rerender } = render(<LiveScreeningHistory {...props} records={[]} />)
  fireEvent.click(screen.getByRole('button', { name: 'Load live runs' }))
  await waitFor(() => expect(screen.getByRole('button', { name: 'Load live runs' })).toBeEnabled())
  expect(refresh).toHaveBeenCalledOnce()
  fireEvent.click(screen.getByRole('checkbox', { name: /groq \/ sample/ }))
  fireEvent.click(screen.getByRole('checkbox', { name: /gemini \/ sample/ }))
  fireEvent.click(screen.getByRole('button', { name: 'View selected runs' }))
  expect(open).toHaveBeenCalledWith(['run-test-complete', 'run-test-partial'])
  await waitFor(() => expect(screen.getByRole('button', { name: 'View selected runs' })).toBeEnabled())
  rerender(<LiveScreeningHistory {...props} records={[
    { summary: complete, report },
    { summary: partial, report: { ...report, result: { ...report.result, quality_percent: null, tasks: [] } } },
  ]} />)
  const table = within(screen.getByRole('table', { name: 'Live benchmark measurements' }))
  expect(table.getByRole('columnheader', { name: 'groq / sample' })).toBeInTheDocument()
  expect(table.getByRole('row', { name: /Status Completed Partial/ })).toBeInTheDocument()
  expect(table.getByRole('row', { name: /Timeout per request 30 s 30 s/ })).toBeInTheDocument()
  expect(table.getByRole('row', { name: /Input tokens by source 20 \(1\/1 estimated\) Unavailable/ })).toBeInTheDocument()
  expect(table.getByRole('row', { name: /Output tokens by source Unavailable Unavailable/ })).toBeInTheDocument()
  expect(table.getByRole('row', { name: /Clamp expression 100% Unscored/ })).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Export live CSV' }))
  expect(vi.mocked(downloadBenchmark).mock.lastCall?.[2]).toContain(`"'=unsafe_formula"`)
  fireEvent.click(screen.getByRole('button', { name: 'Export live JSON' }))
  expect(JSON.parse(vi.mocked(downloadBenchmark).mock.lastCall![2])).toHaveLength(2)
})

it('compares four matching saved runs across providers and rejects mismatched scoring', async () => {
  const runs = Array.from({ length: 5 }, (_, index) => ({
    ...(index % 2 ? complete : partial),
    run_id: 'comparison-' + index,
    model: 'model-' + index,
  }))
  const props = { runs, refresh: vi.fn(), open: vi.fn().mockResolvedValue(undefined) }
  const { rerender } = render(<LiveScreeningHistory {...props} records={[]} />)
  const boxes = screen.getAllByRole('checkbox')
  boxes.slice(0, 4).forEach(box => fireEvent.click(box))
  expect(boxes[4]).toBeDisabled()
  fireEvent.click(screen.getByRole('button', { name: 'View selected runs' }))
  expect(props.open).toHaveBeenCalledWith(runs.slice(0, 4).map(run => run.run_id))
  await waitFor(() => expect(screen.getByRole('button', { name: 'View selected runs' })).toBeEnabled())
  const records = runs.slice(0, 4).map(summary => ({ summary, report }))
  rerender(<LiveScreeningHistory {...props} records={records} />)
  expect(within(screen.getByRole('table', { name: 'Live benchmark measurements' })).getAllByRole('columnheader')).toHaveLength(5)
  records[0] = { ...records[0]!, summary: { ...records[0]!.summary, scoring_version: 'deterministic/2' } }
  rerender(<LiveScreeningHistory {...props} records={records} />)
  expect(screen.queryByRole('table', { name: 'Live benchmark measurements' })).not.toBeInTheDocument()
  expect(screen.getByText(/Matching dataset and scoring versions/)).toBeInTheDocument()
})

it('shows the saved JSON format diagnostic once for an unsuccessful case', () => {
  const detail = 'Return bare JSON without Markdown code fences.'
  const invalid: NonNullable<LiveScreeningRecord['report']> = {
    ...report,
    result: {
      ...report.result, quality_percent: 0,
      tasks: [{
        task_id: 'coding-one', quality_percent: 0,
        attempts: [{
          repetition: 1, result: 'response_format_invalid', response: 'fenced output',
          latency_ms: 23, input_tokens: 20, output_tokens: 5, checks: [
            { name: 'Exact JSON fields', passed: false, detail },
            { name: 'Bounded', passed: false, detail },
          ],
        }],
      }],
    },
  }
  render(<LiveScreeningHistory runs={[complete]} records={[{ summary: { ...complete, quality_percent: 0 }, report: invalid }]}
    refresh={vi.fn()} open={vi.fn()} />)
  fireEvent.click(screen.getByText('groq / sample · jarvis-screening/1 · deterministic/1'))
  fireEvent.click(screen.getByText('Clamp expression', { selector: 'summary' }))
  expect(screen.getByText(detail)).toBeVisible()
  expect(screen.getByText('response format invalid')).toBeVisible()
})
