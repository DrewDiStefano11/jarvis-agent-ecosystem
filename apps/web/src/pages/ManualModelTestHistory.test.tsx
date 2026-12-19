import { fireEvent, render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import type { ManualModelTestSummary } from '../state/screeningBenchmark'
import { downloadBenchmark } from './benchmarkExport'
import { ManualModelTestHistory } from './ManualModelTestHistory'

vi.mock('./benchmarkExport', () => ({ downloadBenchmark: vi.fn() }))

it('exports only the saved manual test measurements without another request', () => {
  const measurement = {
    latency_ms: 24.6,
    input_tokens: 12,
    output_tokens: null,
    usage_quality: 'unavailable',
    error_category: 'temporary_rate_limit',
  }
  const run: ManualModelTestSummary = {
    run_id: 'example-run',
    provider_name: 'example-provider',
    integration: 'gemini',
    model: 'exact-model',
    started_at: '2026-12-19T22:00:00Z',
    finished_at: '2026-12-19T22:00:01Z',
    status: 'failed',
    measurement,
  }
  const refresh = vi.fn()
  const { rerender } = render(<ManualModelTestHistory refresh={refresh} />)
  expect(screen.queryByRole('button', { name: 'Export manual tests JSON' })).not.toBeInTheDocument()

  const responseWithUnexpectedFields = {
    ...run,
    plan_signature: 'not-for-export',
    measurement: { ...measurement, response: 'not-for-export' },
  }
  rerender(<ManualModelTestHistory refresh={refresh} runs={[responseWithUnexpectedFields]} />)
  fireEvent.click(screen.getByRole('button', { name: 'Export manual tests JSON' }))
  expect(refresh).not.toHaveBeenCalled()
  expect(downloadBenchmark).toHaveBeenCalledOnce()
  const [filename, mediaType, json] = vi.mocked(downloadBenchmark).mock.lastCall!
  expect(filename).toBe('jarvis-manual-model-tests.json')
  expect(mediaType).toBe('application/json')
  expect(JSON.parse(json)).toEqual({ schema_version: 1, runs: [run] })
})
