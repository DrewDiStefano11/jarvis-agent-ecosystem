import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { Evolution } from '../src/pages/Evolution'
import { useAppStore } from '../src/state/AppStore'
import * as selfImprovementModule from '../src/state/useSelfImprovementState'

vi.mock('../src/state/AppStore', () => ({ useAppStore: vi.fn() }))

beforeEach(() => {
  vi.restoreAllMocks()
})

describe('Evolution trajectory workspace', () => {
  it('renders capability trajectory, switches filters, inspects proposed horizon, and opens native task', () => {
    const selectTask = vi.fn()
    vi.mocked(useAppStore).mockReturnValue({
      tasks: [
        {
          id: 't-done',
          title: 'Harden durable outbox lease fences',
          description: 'Lease recovery task',
          status: 'completed',
          progress: 100,
          projectId: 'jarvis-platform',
        },
        {
          id: 't-active',
          title: 'Conversational UX workspace polish',
          description: 'Active refinement task',
          status: 'in_progress',
          progress: 76,
          projectId: 'jarvis-platform',
        },
      ],
      system: { environment: 'showcase' },
      demoPulse: false,
      selectTask,
    } as unknown as ReturnType<typeof useAppStore>)

    render(<MemoryRouter><Evolution /></MemoryRouter>)

    expect(screen.getByRole('heading', { name: 'Evolution' })).toBeInTheDocument()
    expect(screen.getByRole('img', { name: 'Interactive Jarvis system evolution trajectory' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Inspect Native Task' })).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Inspect Native Task' }))
    expect(selectTask).toHaveBeenCalledWith('t-active')

    fireEvent.click(screen.getByRole('button', { name: 'Inspect evolution milestone Natural-language recurring schedules' }))
    expect(screen.getByText('Proposed · Not Yet Built')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('tab', { name: /ROUTING/i }))
    expect(screen.getByText(/35% mature/i)).toBeInTheDocument()
    expect(screen.getByText(/Derived from worker & inference metrics/i)).toBeInTheDocument()
    fireEvent.click(screen.getByText(/Self-Improvement Engine/i))
    expect(screen.getByText(/Admitted backlog/i)).toBeInTheDocument()
  })

  it('does not fabricate PR #198 completion on an empty live runtime and surfaces blocked scheduler state', () => {
    vi.spyOn(selfImprovementModule, 'useSelfImprovementState').mockReturnValue({
      loading: false,
      error: null,
      authorized: true,
      baselines: [],
      backlog: [],
      candidates: [],
      schedule: {
        enabled: true,
        auto_admit: true,
        queue_planning: true,
        interval_seconds: 300,
        result: {
          capture_id: 'cap-1',
          baseline_id: 'base-1',
          outcome: 'blocked',
          task_id: null,
        },
      },
      refresh: vi.fn(),
    })
    vi.mocked(useAppStore).mockReturnValue({
      tasks: [],
      system: { environment: 'production' },
      runtime: { actorId: 'operator-1' },
      demoPulse: false,
      selectTask: vi.fn(),
    } as unknown as ReturnType<typeof useAppStore>)

    render(<MemoryRouter><Evolution /></MemoryRouter>)

    expect(screen.queryByText(/PR #198 Verified Baseline Kernel/i)).not.toBeInTheDocument()
    expect(screen.queryByText(/PR #198 → PR #199 Active/i)).not.toBeInTheDocument()
    expect(screen.getByText(/0 verified · 0 active/i)).toBeInTheDocument()
    expect(screen.getByText('Scheduler blocked')).toBeInTheDocument()

    fireEvent.click(screen.getByText(/Self-Improvement Engine/i))
    expect(screen.getByText('blocked')).toBeInTheDocument()
    expect(screen.getByRole('alert')).toHaveTextContent(
      'Scheduled self-improvement refill or planning is currently blocked.',
    )
  })
})
