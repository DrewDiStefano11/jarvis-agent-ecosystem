import { fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import { Settings } from '../src/pages/Settings'
import { useAppStore } from '../src/state/AppStore'

vi.mock('../src/state/AppStore', () => ({ useAppStore: vi.fn() }))

describe('Settings Governance & Preferences Studio', () => {
  it('switches sections, persists local density preference, and resets defaults', () => {
    localStorage.clear()
    delete document.documentElement.dataset.density

    vi.mocked(useAppStore).mockReturnValue({
      system: {
        emergencyStop: false,
        autonomousWorker: { status: 'idle', modelExecutionMode: 'personal_free' },
      },
      approvals: [
        { id: 'ap-1', status: 'pending' },
        { id: 'ap-2', status: 'approved' },
      ],
    } as unknown as ReturnType<typeof useAppStore>)

    render(<MemoryRouter><Settings /></MemoryRouter>)

    expect(screen.getByRole('heading', { name: 'Settings' })).toBeInTheDocument()
    expect(screen.getByText('$0.00 Ceiling Active')).toBeInTheDocument()

    // Toggle density to Compact and verify shared persistence
    const densityGroup = screen.getByRole('group', { name: 'Interface density' })
    fireEvent.click(within(densityGroup).getByRole('button', { name: 'Compact' }))
    expect(document.documentElement.dataset.density).toBe('compact')
    expect(JSON.parse(localStorage.getItem('jarvis.preferences.v1') ?? '{}')).toMatchObject({ density: 'compact' })
    expect(screen.getByRole('status')).toHaveTextContent('Saved Locally')

    // Switch section to Permissions & Guardrails
    fireEvent.click(screen.getByRole('button', { name: /Permissions & Guardrails/i }))
    expect(screen.getByRole('heading', { name: 'Permissions & Guardrails' })).toBeInTheDocument()
    expect(screen.getByText(/1 pending operator decision/)).toBeInTheDocument()

    // Reset defaults restores Comfortable density
    fireEvent.click(screen.getByRole('button', { name: 'Reset Defaults' }))
    expect(document.documentElement.dataset.density).toBe('comfortable')
  })
})
