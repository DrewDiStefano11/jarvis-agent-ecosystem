import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { Evolution } from '../src/pages/Evolution'
import * as selfImprovementModule from '../src/state/useSelfImprovementState'
import { useAppStore } from '../src/state/AppStore'

vi.mock('../src/state/AppStore', () => ({ useAppStore: vi.fn() }))

describe('Evolution trajectory workspace', () => {
  afterEach(() => vi.restoreAllMocks())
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

  it('does not treat completed, queued, failed, or simulated records as verified execution', () => {
    vi.mocked(useAppStore).mockReturnValue({
      tasks: [
        {
          id: 'task-completed',
          title: 'Showcase steering integration',
          description: 'Sample showcase record: Natural-language task steering.',
          status: 'completed',
          progress: 100,
          projectId: 'jarvis-platform',
          result: 'Completed conversational task steering.',
        },
        {
          id: 'draft-3',
          title: 'Queued outbox verification',
          description: 'Sample showcase record: Outbox delivery.',
          status: 'queued',
          progress: 0,
          projectId: 'jarvis-platform',
        },
        {
          id: 'task-failed-platform',
          title: 'Failed platform experiment',
          description: 'A failed native record.',
          status: 'failed',
          progress: 35,
          projectId: 'jarvis-platform',
        },
      ],
      artifacts: [],
      auditEvents: [],
      system: {
        environment: 'local',
        autonomousWorker: { providerReady: true },
      },
      demoPulse: false,
      selectTask: vi.fn(),
    } as unknown as ReturnType<typeof useAppStore>)

    render(<MemoryRouter><Evolution /></MemoryRouter>)

    expect(screen.queryByText('Confirmed Verified')).not.toBeInTheDocument()
    expect(screen.queryByText(/verified ·/i)).not.toBeInTheDocument()
    expect(screen.queryByText(/PR #19[89]/)).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Inspect evolution milestone Showcase steering integration' }))
    expect(screen.getByText('Completed record')).toBeInTheDocument()
    expect(screen.queryByText('Confirmed Verified')).not.toBeInTheDocument()
    expect(screen.getByText('Demonstration record')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Inspect evolution milestone Queued outbox verification' }))
    expect(screen.getByText('Queued record')).toBeInTheDocument()
    expect(screen.queryByText('Active Implementation')).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Inspect evolution milestone Failed platform experiment' }))
    expect(screen.getByText('Failed record')).toBeInTheDocument()
    expect(screen.queryByText('Active Implementation')).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('tab', { name: /ROUTING/i }))
    expect(screen.getByText(/Provider configured/i)).toBeInTheDocument()
    expect(screen.queryByText(/Provider ready/i)).not.toBeInTheDocument()
  })

  it('does not invent a completed baseline when no platform task has finished', () => {
    vi.mocked(useAppStore).mockReturnValue({
      tasks: [
        {
          id: 't-queued',
          title: 'Queued platform request',
          description: 'Waiting for planning',
          status: 'queued',
          progress: 0,
          projectId: 'jarvis-platform',
        },
      ],
      artifacts: [],
      auditEvents: [],
      system: { environment: 'local' },
      demoPulse: false,
      selectTask: vi.fn(),
    } as unknown as ReturnType<typeof useAppStore>)

    render(<MemoryRouter><Evolution /></MemoryRouter>)

    expect(screen.queryByText(/PR #19[89]/)).not.toBeInTheDocument()
    expect(screen.queryByText('Confirmed Verified')).not.toBeInTheDocument()
    expect(screen.getByText('0 completed records · 0 active · $0.00')).toBeInTheDocument()
  })

  it.each([
    { refills: [] },
    { refills: [{ selection: { entry: null } }] },
    { refills: [{ selection: { entry: { task_id: 'task-refill' } } }, { selection: { entry: null } }] },
  ])(
    'reports the initial scheduler outcome as historical with refill evidence %j',
    ({ refills }) => {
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
          refills,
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
      expect(screen.getByText('0 completed records · 0 active · $0.00')).toBeInTheDocument()
      expect(screen.queryByText('Scheduler blocked')).not.toBeInTheDocument()

      fireEvent.click(screen.getByText(/Self-Improvement Engine/i))
      expect(screen.getByText('blocked')).toBeInTheDocument()
      expect(screen.getByText('Initial schedule outcome')).toBeInTheDocument()
      expect(screen.getByText(/initial cycle reported a planning or admission blocker/i)).toBeInTheDocument()
      expect(screen.queryByRole('alert')).not.toBeInTheDocument()
      if (refills.some(refill => refill.selection.entry)) {
        expect(screen.getByText('Recorded refill admissions')).toBeInTheDocument()
        expect(screen.getByText('1')).toBeInTheDocument()
      } else {
        expect(screen.queryByText('Recorded refill admissions')).not.toBeInTheDocument()
      }
    },
  )
})
