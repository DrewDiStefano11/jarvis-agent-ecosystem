import { render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'

import { useAppStore } from '../state/AppStore'
import { Models } from './Models'

vi.mock('../api/resourcesSession', () => ({ hostedResources: true }))
vi.mock('../state/AppStore', () => ({ useAppStore: vi.fn() }))

it('keeps showcase telemetry and native navigation out of hosted Resources', () => {
  vi.mocked(useAppStore).mockReturnValue({
    providers: { setActive: vi.fn(), data: null, hostedActorId: '' },
    runtime: { actorId: '' },
  } as unknown as ReturnType<typeof useAppStore>)

  const { container } = render(<Models />)

  expect(screen.getByRole('heading', { name: 'Resources sign-in' })).toBeInTheDocument()
  expect(screen.getByText('$0 paid ceiling per smoke request')).toBeInTheDocument()
  expect(screen.queryByRole('link', { name: /system health/i })).not.toBeInTheDocument()
  expect(container.querySelector('.res-metric-chip')).toBeNull()
})
