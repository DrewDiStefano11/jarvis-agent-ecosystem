import { render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, expect, it, vi } from 'vitest'
import { useAppStore } from '../state/AppStore'
import { System } from './System'

vi.mock('../state/AppStore', () => ({ useAppStore: vi.fn() }))

beforeEach(() => {
  vi.clearAllMocks()
  vi.stubGlobal('matchMedia', vi.fn().mockReturnValue({ matches: false }))
})

it('shows measured host capacity from shared state with admission blockers', () => {
  vi.mocked(useAppStore).mockReturnValue({
    system: { status: 'healthy', simulator: { state: 'idle' }, hostResources: {
      status: 'constrained', sampledAt: '2026-12-02T16:00:00Z', cpuPercent: 90,
      availableMemoryBytes: 1610612736, availableStorageBytes: 2147483648,
      blockers: ['cpu_busy'],
    } }, connection: 'connected', refresh: vi.fn(), action: vi.fn(),
  } as unknown as ReturnType<typeof useAppStore>)
  render(<MemoryRouter><System /></MemoryRouter>)
  expect(screen.getByRole('heading', { name: 'Host resources' })).toBeVisible()
  expect(screen.getByText('90.0%')).toBeVisible()
  expect(screen.getByText('1.50 GiB')).toBeVisible()
  expect(screen.getByText('2.00 GiB')).toBeVisible()
  for (const label of ['Available Memory','Available Storage']) {
    const gauge = screen.getByText(label).closest('.sys-gauge-card')
    expect(gauge).toBeTruthy()
    expect(gauge?.querySelector('[stroke-dasharray]')).toBeNull()
  }
  expect(screen.getByText('Outbox Queue Backlog').closest('.sys-meter-row')?.querySelector('.sys-meter-fill')).toBeNull()
  expect(screen.getByText('CPU busy')).toBeVisible()
})

it('keeps unavailable measurements unknown instead of inventing capacity', () => {
  vi.mocked(useAppStore).mockReturnValue({
    system: { status: 'healthy', simulator: { state: 'idle' }, hostResources: {
      status: 'unavailable', sampledAt: null, cpuPercent: null,
      availableMemoryBytes: null, availableStorageBytes: null,
      blockers: ['measurement_unavailable'],
    } }, connection: 'connected', refresh: vi.fn(), action: vi.fn(),
  } as unknown as ReturnType<typeof useAppStore>)
  render(<MemoryRouter><System /></MemoryRouter>)
  expect(screen.getByText('Measurement unavailable')).toBeVisible()
  expect(screen.queryByText('0.0%')).not.toBeInTheDocument()
  expect(screen.queryByText('0.00 GiB')).not.toBeInTheDocument()
})

it('shows recorded native inference usage while retaining unknown measurements', () => {
  vi.mocked(useAppStore).mockReturnValue({
    system: { status: 'healthy', simulator: { state: 'idle' }, autonomousWorker: { inferenceMetrics: {
      status: 'available', scope: 'native_planning_review', executionCount: 3,
      completedExecutionCount: 2, failedExecutionCount: 1, recordedRequestCount: 4,
      recordedInputTokens: 120, recordedOutputTokens: null, unknownUsageExecutionCount: 2,
      meanRecordedLatencyMs: null, latencyExecutionCount: 0, successfulExecutionRate: 2 / 3,
      windowStartedAt: '2026-12-01T16:00:00Z', observedAt: '2026-12-02T16:00:00Z',
    } } }, connection: 'connected', refresh: vi.fn(), action: vi.fn(),
  } as unknown as ReturnType<typeof useAppStore>)
  render(<MemoryRouter><System /></MemoryRouter>)
  expect(screen.getByRole('heading', { name: 'Native inference' })).toBeVisible()
  expect(screen.getByText('120')).toBeVisible()
  expect(screen.getByText('66.7%')).toBeVisible()
  expect(screen.getByText('Records with unmeasured usage')).toBeVisible()
  expect(screen.queryByText('0.00 ms')).not.toBeInTheDocument()
})


it('shows shared inference limits and held requests independently of worker slots', () => {
  vi.mocked(useAppStore).mockReturnValue({
    system: { status: 'healthy', simulator: { state: 'idle' }, inferenceCapacity: {
      status: 'waiting', maximumConcurrentRequests: 2, occupiedSlots: 2,
      observedAt: '2026-12-02T16:00:00Z',
    } }, connection: 'connected', refresh: vi.fn(), action: vi.fn(),
  } as unknown as ReturnType<typeof useAppStore>)
  render(<MemoryRouter><System /></MemoryRouter>)
  expect(screen.getByRole('heading', { name: 'Inference slots' })).toBeVisible()
  expect(screen.getByText('2 / 2')).toBeVisible()
  expect(screen.getByText('Held slots include requests awaiting safe failure recovery.')).toBeVisible()
})

it('shows reserved development tasks from shared state with a separate admission limit', () => {
  vi.mocked(useAppStore).mockReturnValue({
    system: { status: 'healthy', simulator: { state: 'idle' }, developmentCapacity: {
      status: 'waiting', maximumActiveTasks: 1, admittedTasks: 1,
      observedAt: '2026-12-03T15:00:00Z',
    }, inferenceCapacity: { status: 'available', maximumConcurrentRequests: 4, occupiedSlots: 0, observedAt: null } },
    connection: 'connected', refresh: vi.fn(), action: vi.fn(),
  } as unknown as ReturnType<typeof useAppStore>)
  render(<MemoryRouter><System /></MemoryRouter>)
  const panel = screen.getByRole('heading', { name: 'Development tasks' }).closest('section')!
  expect(within(panel).getByText('1 / 1')).toBeVisible()
  expect(within(panel).getByText('Waiting')).toBeVisible()
  expect(screen.getByText('0 / 4')).toBeVisible()
})

it('shows GitHub observation occupancy independently of inference', () => {
  vi.mocked(useAppStore).mockReturnValue({
    system: { status: 'healthy', simulator: { state: 'idle' },
      githubObservationCapacity: { status: 'waiting', maximumConcurrentRequests: 3, occupiedSlots: 3, observedAt: '2026-12-11T14:00:00Z' },
      githubPublicationCapacity: { status: 'available', maximumConcurrentRequests: 1, occupiedSlots: 0, observedAt: '2026-12-11T14:00:01Z' },
      inferenceCapacity: { status: 'available', maximumConcurrentRequests: 2, occupiedSlots: 0, observedAt: null },
    }, connection: 'connected', refresh: vi.fn(), action: vi.fn(),
  } as unknown as ReturnType<typeof useAppStore>)
  render(<MemoryRouter><System /></MemoryRouter>)
  const panel = screen.getByRole('region', { name: 'GitHub observation' })
  expect(within(panel).getByText('Waiting')).toBeVisible()
  expect(within(panel).getByText('3 / 3')).toBeVisible()
  const publication = screen.getByRole('region', { name: 'GitHub publication' })
  expect(within(publication).getByText('0 / 1')).toBeVisible()
  expect(screen.getByText('0 / 2')).toBeVisible()
})

it('does not invent a development task count when admission measurements are unavailable', () => {
  vi.mocked(useAppStore).mockReturnValue({
    system: { status: 'healthy', simulator: { state: 'idle' }, developmentCapacity: {
      status: 'unavailable', maximumActiveTasks: 1, admittedTasks: null, observedAt: null,
    } }, connection: 'connected', refresh: vi.fn(), action: vi.fn(),
  } as unknown as ReturnType<typeof useAppStore>)
  render(<MemoryRouter><System /></MemoryRouter>)
  const panel = screen.getByRole('heading', { name: 'Development tasks' }).closest('section')!
  expect(within(panel).getAllByText('Unavailable').length).toBeGreaterThan(0)
  expect(within(panel).queryByText('0 / 1')).not.toBeInTheDocument()
})

it.each([
  ['autonomous_worker_unavailable', 'Worker unavailable. No current worker heartbeat.'],
  ['autonomous_worker_status_unavailable', 'Worker status unavailable. Current run counts could not be read.'],
  ['free_capacity_unavailable', 'Local execution is degraded. free capacity unavailable'],
])('explains degraded execution with the native reason %s', (reasonCode, message) => {
  vi.mocked(useAppStore).mockReturnValue({
    system: { status: 'degraded', simulator: { state: 'idle' }, autonomousWorker: { enabled: true, status: 'degraded', activeExecutionCount: 0, providerReady: reasonCode !== 'free_capacity_unavailable', reasonCode } },
    connection: 'connected',
  } as unknown as ReturnType<typeof useAppStore>)
  render(<MemoryRouter><System /></MemoryRouter>)
  expect(screen.getByText(message)).toBeVisible()
  if (reasonCode === 'autonomous_worker_status_unavailable') {
    expect(screen.queryByText(/0 running/i)).not.toBeInTheDocument()
  }
  expect(screen.getByText(/Role qualification and current capacity require separate checks/i)).toBeInTheDocument()
})

it('reports disabled autonomous worker execution in system attention instead of hiding the blocker', () => {
  vi.mocked(useAppStore).mockReturnValue({
    system: {
      status: 'healthy',
      simulator: { state: 'idle' },
      autonomousWorker: {
        enabled: false,
        status: 'disabled',
        activeExecutionCount: 0,
        reasonCode: 'autonomous_worker_disabled',
      },
    },
    connection: 'connected',
    refresh: vi.fn(),
    action: vi.fn(),
  } as unknown as ReturnType<typeof useAppStore>)
  render(<MemoryRouter><System /></MemoryRouter>)
  const attention = screen.getByRole('region', { name: 'System attention' })
  expect(
    within(attention).getByText(
      'Autonomous worker execution is disabled (autonomous worker disabled).',
    ),
  ).toBeVisible()
})

it.each([
  { enabled: false, schemaCurrent: false, databaseHealthy: true, reasonCode: null },
  { enabled: true, schemaCurrent: true, databaseHealthy: false, reasonCode: 'schema_unavailable' },
  { enabled: true, schemaCurrent: false, databaseHealthy: true, reasonCode: 'schema_unavailable' },
])('withholds unmeasured worker data when storage is unavailable ($enabled, $schemaCurrent)', ({ enabled, schemaCurrent, databaseHealthy, reasonCode }) => {
  vi.mocked(useAppStore).mockReturnValue({
    system: { status: 'degraded', schemaCurrent, databaseHealthy, simulator: { state: 'idle' }, autonomousWorker: { enabled, status: enabled ? 'degraded' : 'disabled', activeExecutionCount: 0, providerReady: false, reasonCode } },
    connection: 'connected',
  } as unknown as ReturnType<typeof useAppStore>)
  render(<MemoryRouter><System /></MemoryRouter>)
  expect(screen.getByText(/Current run counts could not be read/)).toBeVisible()
  expect(screen.queryByText(/0 running/i)).not.toBeInTheDocument()
  if (!enabled) expect(screen.getByText(/Autonomous worker execution is disabled/)).toBeVisible()
})


it.each([
  [true, true],
  [true, false],
  [false, false],
])('observation_boundary distinguishes real zeroes from unavailable storage (%s/%s)', (databaseHealthy, schemaCurrent) => {
  vi.mocked(useAppStore).mockReturnValue({
    system: {
      databaseHealthy, schemaCurrent, status: 'degraded', simulator: { state: 'idle' },
      storageBackend: 'sqlite', activeWorkerCount: 0, staleWorkerCount: 0,
      activeLeaseCount: 0, expiredLeaseCount: 0, outboxPendingCount: 0, outboxExhaustedCount: 0,
      autonomousWorker: { enabled: false, status: 'disabled', activeExecutionCount: 0 },
    },
    connection: 'connected',
  } as unknown as ReturnType<typeof useAppStore>)
  render(<MemoryRouter><System /></MemoryRouter>)
  expect(Boolean(screen.queryAllByText(/0 active .*0 stale/).length)).toBe(databaseHealthy && schemaCurrent)
  expect(Boolean(screen.queryAllByText(/0 active .*0 expired/).length)).toBe(databaseHealthy && schemaCurrent)
  expect(Boolean(screen.queryAllByText(/0 pending .*0 exhausted/).length)).toBe(databaseHealthy)
  expect(Boolean(screen.queryAllByText(/0 queued/).length)).toBe(databaseHealthy)
  expect(screen.getByText('Active workers').nextElementSibling).toHaveTextContent(databaseHealthy && schemaCurrent ? '0' : 'Unavailable')
  expect(screen.getByText('Pending outbox').nextElementSibling).toHaveTextContent(databaseHealthy ? '0' : 'Unavailable')
})

it('observation_boundary keeps hard failures visible independently of a disabled worker', () => {
  vi.mocked(useAppStore).mockReturnValue({
    system: {
      databaseHealthy: true, schemaCurrent: true, status: 'degraded', simulator: { state: 'idle' },
      autonomousWorker: { enabled: false, status: 'degraded', reasonCode: 'model_result_corrupt', activeExecutionCount: 0 },
    },
    connection: 'connected',
  } as unknown as ReturnType<typeof useAppStore>)
  render(<MemoryRouter><System /></MemoryRouter>)
  expect(screen.getByText('Local execution is degraded. model result corrupt')).toBeVisible()
  expect(screen.getByText('Autonomous worker execution is disabled.')).toBeVisible()
  expect(screen.queryByText(/disabled \(model result corrupt\)/)).not.toBeInTheDocument()
})
