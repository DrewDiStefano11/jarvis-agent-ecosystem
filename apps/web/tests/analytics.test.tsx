import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import { Analytics } from '../src/pages/Analytics'
import { useAppStore } from '../src/state/AppStore'

vi.mock('../src/state/AppStore', () => ({ useAppStore: vi.fn() }))

describe('Analytics telemetry workspace', () => {
  it('switches time windows, toggles cumulative view, and selects an agent', () => {
    const selectAgent = vi.fn()
    const selectTask = vi.fn()
    vi.mocked(useAppStore).mockReturnValue({
      tasks: [
        { id: 't1', title: 'Done work', status: 'completed', projectId: 'jarvis-platform' },
        { id: 't2', title: 'Broken step', status: 'failed', projectId: 'jarvis-platform' },
      ],
      agents: [
        { id: 'jarvis', name: 'Jarvis', role: 'Executive Coordinator', status: 'planning', performance: { completionRate: 0.96, reliabilityScore: 0.98 } },
      ],
      auditEvents: [
        { id: 'e1', timestamp: '2026-01-01T10:00:00Z', newState: 'completed' },
        { id: 'e2', timestamp: '2026-01-15T10:00:00Z', newState: 'under_review' },
      ],
      system: {
        autonomousWorker: {
          inferenceMetrics: { executionCount: 2, successfulExecutionRate: 0.95, meanRecordedLatencyMs: 320, recordedInputTokens: 1200, recordedOutputTokens: 800 },
        },
      },
      demoPulse: false,
      selectTask,
      selectAgent,
    } as unknown as ReturnType<typeof useAppStore>)

    render(<MemoryRouter><Analytics /></MemoryRouter>)

    expect(screen.getByRole('heading', { name: 'Analytics' })).toBeInTheDocument()
    expect(screen.getByRole('img', { name: 'Daily recorded event activity chart' })).toBeInTheDocument()
    expect(screen.getByText('1/2 Done')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'All history' }))
    expect(screen.getByText('2 events in window')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Cumulative' }))
    expect(screen.getByRole('heading', { name: 'Cumulative Task Trajectory' })).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: /Jarvis/ }))
    expect(selectAgent).toHaveBeenCalledWith('jarvis')
  })
})
