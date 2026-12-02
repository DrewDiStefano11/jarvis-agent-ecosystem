import { render, screen } from '@testing-library/react'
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
