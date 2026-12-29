import { act, fireEvent, render, renderHook, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { Evolution } from '../src/pages/Evolution'
import * as selfImprovementModule from '../src/state/useSelfImprovementState'
import { useAppStore } from '../src/state/AppStore'

vi.mock('../src/state/AppStore', () => ({ useAppStore: vi.fn() }))

describe('Evolution trajectory workspace', () => {
  beforeEach(() => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, json: async () => ({ data: [] }) }))
  })
  afterEach(() => {
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  })

  it.each([
    { linked: false, status: 'in_progress', pct: null, report: '0 completed records · 1 active' },
    { linked: true, status: 'completed', pct: null, report: '1 completed records · 0 active' },
    { linked: true, status: 'queued', pct: 0, report: '0 completed records · 0 active' },
  ])('backlog_scope distinguishes missing and mismatched progress from measured zero ($status)', ({ linked, status, pct, report }) => {
    vi.spyOn(selfImprovementModule, 'useSelfImprovementState').mockReturnValue({
      loading: false, error: null, authorized: true,
      available: { backlog: true, candidates: false },
      baselines: [], candidates: [], schedule: null, refresh: vi.fn(),
      backlog: [{
        entry: {
          id: 'admission-1', task_id: 'fresh-task-1', baseline_id: 'base-1', proposal_id: 'p', weakness_id: 'w',
          work_kind: 'gather_evidence', priority: 'medium', selected_by: 'operator', selected_at: '2026-12-28T00:00:00Z',
        },
        task_status: status,
      }],
    })
    vi.mocked(useAppStore).mockReturnValue({
      system: { environment: 'local' }, connection: 'connected',
      tasks: linked ? [{ id: 'fresh-task-1', title: 'Queued work', status: 'queued', progress: 0 }] : [],
    } as unknown as ReturnType<typeof useAppStore>)
    render(<MemoryRouter><Evolution /></MemoryRouter>)
    expect(screen.getByText('Completion').nextElementSibling).toHaveTextContent(pct == null ? 'Unavailable' : '0%')
    const node = screen.getByRole('button', { name: /Inspect evolution milestone (Queued work|Improvement backlog)/ })
    expect(node.querySelector('circle[pathLength]') != null).toBe(pct != null)
    expect(screen.getByText(report).parentElement).toHaveTextContent('Loaded platform and backlog')
  })

  it.each([false, true])('backlog_scope labels the partial platform count while backlog is unavailable (loading %s)', loading => {
    vi.spyOn(selfImprovementModule, 'useSelfImprovementState').mockReturnValue({
      loading, error: null, authorized: true, available: { backlog: false, candidates: true },
      baselines: [], backlog: [], candidates: [], schedule: null, refresh: vi.fn(),
    })
    vi.mocked(useAppStore).mockReturnValue({
      system: { environment: 'local' }, connection: 'connected', tasks: [],
    } as unknown as ReturnType<typeof useAppStore>)
    render(<MemoryRouter><Evolution /></MemoryRouter>)
    expect(screen.getByText('0 completed records · 0 active').parentElement)
      .toHaveTextContent(loading ? 'Platform only · loading backlog' : 'Platform only · backlog unavailable')
  })


  it.each([
    { platform: true, loaded: true },
    { platform: false, loaded: true },
    { platform: true, loaded: false },
  ])('unique_evidence counts each loaded artifact once ($platform, $loaded)', ({ platform, loaded }) => {
    const taskId = 'draft-6'
    const artifact = { id: 'artifact-demo-2', taskId }
    vi.spyOn(selfImprovementModule, 'useSelfImprovementState').mockReturnValue({
      loading: false, error: null, authorized: true, available: { backlog: true, candidates: false },
      baselines: [], candidates: [], schedule: null, refresh: vi.fn(),
      backlog: [{
        entry: {
          id: 'admission-2', task_id: taskId, baseline_id: 'base-1', proposal_id: 'p', weakness_id: 'w',
          work_kind: 'gather_evidence', priority: 'medium', selected_by: 'operator', selected_at: '2026-12-28T00:00:00Z',
        },
        task_status: 'completed',
      }],
    })
    vi.mocked(useAppStore).mockReturnValue({
      tasks: [{ id: taskId, projectId: platform ? 'jarvis-platform' : null, title: 'Review work',
        status: 'completed', progress: 100, artifactIds: [artifact.id] }],
      artifacts: loaded ? [artifact, { ...artifact }] : [],
      system: { environment: 'local' }, connection: 'connected',
    } as unknown as ReturnType<typeof useAppStore>)
    render(<MemoryRouter><Evolution /></MemoryRouter>)
    expect(screen.getByText('Loaded evidence').nextElementSibling)
      .toHaveTextContent(loaded ? /^1 artifact · 0 audit events$/ : /^0 artifacts · 0 audit events$/)
  })

  it.each([
    { system: null, connection: 'error', error: 'First refresh failed' },
    { system: null, connection: 'connected', error: null },
    { system: { environment: 'local' }, connection: 'offline', error: null },
  ])('snapshot_boundary excludes missing and stale measurements from estimates ($connection)', state => {
    vi.mocked(useAppStore).mockReturnValue({
      tasks: [], goals: { items: [] }, runtime: { identities: [] }, ...state,
    } as unknown as ReturnType<typeof useAppStore>)
    render(<MemoryRouter><Evolution /></MemoryRouter>)
    expect(screen.getByText('Record counts unavailable')).toBeVisible()
    expect(screen.getByText('Illustrative estimate across 0 of 6 subsystems')).toBeVisible()
    expect(screen.queryByText(/0 completed records|0 goals|0\/0 platform tasks/)).not.toBeInTheDocument()
    expect(screen.getByRole('tab', { name: 'HOME AI · Unavailable' })).toBeVisible()
    fireEvent.click(screen.getByRole('tab', { name: 'AGENTS · Unavailable' }))
    expect(screen.queryByText(/0 active runtime identities/)).not.toBeInTheDocument()
  })

  it.each([false, true])('snapshot_boundary distinguishes direct entry from a measured empty collection (%s)', loaded => {
    vi.mocked(useAppStore).mockReturnValue({
      tasks: [], system: { environment: 'local', schemaCurrent: true, databaseHealthy: true }, connection: 'connected',
      runtime: { identities: [], identityLoaded: loaded }, goals: { items: [], historyLoaded: loaded },
    } as unknown as ReturnType<typeof useAppStore>)
    render(<MemoryRouter><Evolution /></MemoryRouter>)
    expect(screen.getByText('0 completed records · 0 active')).toBeVisible()
    expect(screen.getByText(loaded ? /0 loaded goals/ : /Goal history unavailable/)).toBeVisible()
    fireEvent.click(screen.getByRole('tab', { name: /^AGENTS ·/ }))
    expect(screen.getByText(loaded ? /0 active runtime identities/ : /Runtime identities unavailable/)).toBeVisible()
    if (!loaded) expect(screen.getByRole('tab', { name: 'AGENTS · Unavailable' })).toBeVisible()
  })

  it.each([
    ['offline', 'offline', true, true, 8, false],
    ['unreachable', 'connected', false, false, 0, false],
    ['unknown database', 'connected', undefined, true, 0, false],
    ['unknown count', 'connected', true, true, undefined, false],
    ['real zero', 'connected', true, true, 0, true],
    ['old schema', 'connected', true, false, 3, true],
  ] as const)('outbox_measurement distinguishes %s in the system track', (_, connection, databaseHealthy, schemaCurrent, pending, measured) => {
    vi.mocked(useAppStore).mockReturnValue({
      connection, system: {
        status: 'healthy', databaseHealthy, schemaCurrent, outboxPendingCount: pending,
        outboxExhaustedCount: 0, emergencyStop: false,
        autonomousWorker: { inferenceMetrics: { successfulExecutionRate: 0.5 } },
      },
    } as unknown as ReturnType<typeof useAppStore>)
    render(<MemoryRouter><Evolution /></MemoryRouter>)
    const system = screen.getByRole('tab', { name: /^SYSTEM ·/ })
    fireEvent.click(system)
    expect(system.textContent?.includes('Unavailable')).toBe(!measured)
    if (measured) expect(screen.getByText(new RegExp('Outbox ' + pending + ' pending'))).toBeVisible()
    else {
      expect(screen.queryByText(/Outbox [0-9]+ pending/)).not.toBeInTheDocument()
      expect(screen.getByText(/Outbox measurement unavailable/)).toBeVisible()
    }
    expect(screen.getByRole('tab', { name: /^ROUTING ·/ }).textContent?.includes('50%')).toBe(
      connection === 'connected' && databaseHealthy === true && schemaCurrent,
    )
  })

  it('observation_boundary keeps demonstration records separate without a live socket', async () => {
    vi.stubEnv('VITE_SHOWCASE', 'true')
    try {
      vi.mocked(useAppStore).mockReturnValue({
        runtime: { actorId: 'demo' }, system: { environment: 'showcase' }, connection: 'connecting',
      } as unknown as ReturnType<typeof useAppStore>)
      render(<MemoryRouter><Evolution /></MemoryRouter>)
      await waitFor(() => expect(screen.getByText('Refill scheduler').nextElementSibling).toHaveTextContent('Disabled'))
      expect(fetch).not.toHaveBeenCalled()
      expect(screen.getByText('Demonstration records')).toBeVisible()
      expect(screen.queryByText(/until workspace sync recovers/)).not.toBeInTheDocument()
    } finally { vi.unstubAllEnvs() }
  })
  it('clears evidence on identity switches and ignores late scheduler responses', async () => {
    let release!: () => void
    const pending = new Promise<void>(resolve => { release = resolve })
    const started = vi.fn()
    vi.stubGlobal('fetch', vi.fn(async (path: string, init: RequestInit) => {
      const actor = new Headers(init.headers).get('X-Jarvis-Actor-Id')
      if (path.endsWith('/schedule') && actor === 'old') {
        started()
        await pending
      }
      if (actor === 'new' && path.includes('/backlog')) throw new Error('Access denied')
      const data = path.endsWith('/schedule') ? { capture_id: actor } : []
      return { ok: true, json: async () => ({ data }) }
    }))
    const { result, rerender } = renderHook(
      (actor: string) => selfImprovementModule.useSelfImprovementState(actor),
      { initialProps: 'old' },
    )
    await waitFor(() => expect(started).toHaveBeenCalled())
    rerender('new')
    await waitFor(() => expect(result.current.schedule?.capture_id).toBe('new'))
    await act(async () => { release(); await pending })
    expect(result.current.schedule?.capture_id).toBe('new')
    expect(result.current.available).toEqual({ backlog: false, candidates: true })
    rerender('')
    expect(result.current.schedule).toBeNull()
    expect(result.current.authorized).toBe(false)
    await waitFor(() => expect(result.current.loading).toBe(false))
  })
  it.each([{ error: 'Refresh failed' }, { resyncRequired: true }, { connection: 'offline' }])('withholds blockers after a failed sync and reloads on recovery %o', async failure => {
    let busy = true
    vi.stubGlobal('fetch', vi.fn(async (path: string) => {
      const data = path.endsWith('/schedule') ? {
        enabled: true, auto_admit: true, maximum_active_tasks: 1, interval_seconds: 120,
        admission_capacity: { work_slots_used: busy ? 1 : 0, blocker: busy ? 'work_limit' : null },
      } : []
      return { ok: true, json: async () => ({ data }) }
    }))
    const store = (changes = {}) => vi.mocked(useAppStore).mockReturnValue({
      runtime: { actorId: 'same' }, lastSync: 'unchanged', connection: 'connected', ...changes,
    } as unknown as ReturnType<typeof useAppStore>)
    store()
    const { rerender } = render(<MemoryRouter><Evolution /></MemoryRouter>)
    fireEvent.click(screen.getByText(/Self-Improvement Engine/i))
    expect(await screen.findByText(/Work limit reached/)).toBeVisible()
    store(failure)
    rerender(<MemoryRouter><Evolution /></MemoryRouter>)
    expect(screen.queryByText(/Work limit reached/)).not.toBeInTheDocument()
    expect(screen.getByText(/Scheduler readings are unavailable/)).toBeVisible()
    busy = false
    store()
    rerender(<MemoryRouter><Evolution /></MemoryRouter>)
    expect(await screen.findByText('0 of 1 work slots occupied')).toBeVisible()
    busy = true
    fireEvent.click(screen.getByRole('button', { name: 'Refresh schedule' }))
    expect(await screen.findByText(/Work limit reached/)).toBeVisible()
  })
  it('records the scheduler response time before slower independent requests finish', async () => {
    let release!: () => void
    const pending = new Promise<void>(resolve => { release = resolve })
    const time = vi.spyOn(Date.prototype, 'toISOString').mockReturnValue('2026-12-29T00:00:00.000Z')
    vi.stubGlobal('fetch', vi.fn(async (path: string) => {
      if (path.includes('/candidates')) await pending
      return { ok: true, json: async () => ({ data: path.endsWith('/schedule') ? { enabled: true } : [] }) }
    }))
    const { result } = renderHook(() => selfImprovementModule.useSelfImprovementState('operator'))
    await waitFor(() => expect(time).toHaveBeenCalled())
    time.mockReturnValue('2026-12-29T00:05:00.000Z')
    await act(async () => { release(); await pending })
    await waitFor(() => expect(result.current.loading).toBe(false))
    expect(result.current.observedAt).toBe('2026-12-29T00:00:00.000Z')
  })
  it('refreshes same-actor capacity on sync and clears inaccessible measurements', async () => {
    let mode = 'occupied'
    let release!: () => void
    const slow = new Promise<void>(resolve => { release = resolve })
    const stalled = vi.fn()
    vi.stubGlobal('fetch', vi.fn(async (path: string) => {
      const captured = mode
      if (captured === 'denied') throw new Error('Denied')
      if (path.endsWith('/schedule') && captured === 'slow') {
        stalled()
        await slow
      }
      const data = path.endsWith('/schedule') ? {
        enabled: true, auto_admit: true, maximum_active_tasks: 1, interval_seconds: 120,
        admission_capacity: { work_slots_used: captured === 'free' ? 0 : 1, blocker: captured === 'free' ? null : 'work_limit' },
      } : []
      return { ok: true, json: async () => ({ data }) }
    }))
    const store = (lastSync: string) => vi.mocked(useAppStore).mockReturnValue({
      runtime: { actorId: 'same' }, lastSync, connection: 'connected', system: { environment: 'production', databaseHealthy: true, schemaCurrent: true, autonomousWorker: {
        inferenceMetrics: { successfulExecutionRate: 0 },
      } },
    } as unknown as ReturnType<typeof useAppStore>)
    store('one')
    const { rerender } = render(<MemoryRouter><Evolution /></MemoryRouter>)
    fireEvent.click(screen.getByText(/Self-Improvement Engine/i))
    expect(await screen.findByText(/Work limit reached/)).toBeVisible()
    expect(screen.getByRole('tab', { name: 'ROUTING · 0%' })).toBeInTheDocument()
    expect(screen.getByText(/0 candidates/i)).toBeInTheDocument()
    mode = 'slow'
    store('two')
    rerender(<MemoryRouter><Evolution /></MemoryRouter>)
    await waitFor(() => expect(stalled).toHaveBeenCalled())
    expect(screen.queryByText(/Work limit reached/)).not.toBeInTheDocument()
    mode = 'free'
    store('three')
    rerender(<MemoryRouter><Evolution /></MemoryRouter>)
    expect(await screen.findByText('0 of 1 work slots occupied')).toBeVisible()
    await act(async () => { release(); await slow })
    expect(screen.queryByText(/Work limit reached/)).not.toBeInTheDocument()
    mode = 'denied'
    store('four')
    rerender(<MemoryRouter><Evolution /></MemoryRouter>)
    expect(await screen.findByText(/Backend baselines unavailable/)).toBeVisible()
    expect(screen.queryByText(/work slots occupied/)).not.toBeInTheDocument()
    expect(screen.getByText(/baselines unavailable · candidates unavailable/i)).toBeVisible()
  })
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
      runtime: { identities: [], identityLoaded: true },
      system: {
        environment: 'showcase', databaseHealthy: true, schemaCurrent: true, status: 'healthy',
        outboxPendingCount: 0, outboxExhaustedCount: 0, emergencyStop: false,
      },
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
    expect(screen.getByText(/No rate reported · Showcase snapshot/i)).toBeInTheDocument()
    expect(screen.getByRole('tab', { name: 'ROUTING · Unavailable' })).toBeInTheDocument()
    expect(screen.getByText(/Showcase snapshot across 5 of 6 subsystems/)).toBeInTheDocument()
    expect(screen.getByText(/candidates unavailable/i)).toBeInTheDocument()
    expect(screen.getByText('Demonstration records')).toBeInTheDocument()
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
      connection: 'connected',
      system: {
        environment: 'local', databaseHealthy: true, schemaCurrent: true,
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
    expect(screen.getByText('0 completed records · 0 active')).toBeInTheDocument()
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
        baselines: [
          {
            baseline: {
              id: 'unrelated', created_at: '2026-12-24T00:00:00Z', repo_sha: 'new',
              observations: [], missing_metrics: [], sources: [{ repo_sha: 'new', complete: true }],
            },
            weaknesses: [], proposals: [],
          },
          {
            baseline: {
              id: 'base-1', created_at: '2026-12-23T00:00:00Z', repo_sha: 'observed',
              observations: [], missing_metrics: [], sources: [{ repo_sha: 'unknown', complete: false }],
            },
            weaknesses: [],
            proposals: [{
              id: 'p', baseline_id: 'base-1', weakness_id: 'w', category: 'test_coverage',
              target_subsystem: 'runtime', change_description: 'Gather coverage data',
              expected_effect: 'Improve measurement', risk: 'medium', priority: 'high',
              status: 'needs_evidence', experiment: null,
            }],
          },
        ],
        backlog: [],
        candidates: [],
        schedule: {
          enabled: true,
          auto_admit: true,
          queue_planning: true,
          interval_seconds: 300,
          maximum_active_tasks: 2,
          maximum_review_pending_drafts: 1,
          admission_capacity: { work_slots_used: 0, drafts_pending_review: 1, blocker: 'draft_limit' },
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
      expect(screen.getByText('0 completed records · 0 active')).toBeInTheDocument()
      expect(screen.queryByText('Scheduler blocked')).not.toBeInTheDocument()
      expect(screen.getByText('0 of 2 work slots occupied')).toBeInTheDocument()
      expect(screen.getByText('1 of 1 draft review slots occupied')).toBeInTheDocument()
      expect(screen.getByText(/Draft review limit reached/)).toBeInTheDocument()

      fireEvent.click(screen.getByText(/Self-Improvement Engine/i))
      expect(screen.getByText('blocked')).toBeInTheDocument()
      expect(screen.getByText('Initial schedule outcome')).toBeInTheDocument()
      expect(screen.getByText('1 awaiting evidence · 0 proposed experiments')).toBeInTheDocument()
      expect(screen.getByText(/source revision is unknown/i)).toBeInTheDocument()
      expect(screen.getByText(/1 outside standing priority or risk limits/i)).toBeInTheDocument()
      expect(screen.getByText(/Exact paths and independent review/i)).toBeInTheDocument()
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
