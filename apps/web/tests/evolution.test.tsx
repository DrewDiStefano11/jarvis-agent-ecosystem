import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import { Evolution } from '../src/pages/Evolution'
import { useAppStore } from '../src/state/AppStore'

vi.mock('../src/state/AppStore', () => ({ useAppStore: vi.fn() }))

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
})
