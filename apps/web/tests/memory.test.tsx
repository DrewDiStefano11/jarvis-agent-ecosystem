import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, test, vi } from 'vitest'
import { Memory } from '../src/pages/Memory'
import { useAppStore } from '../src/state/AppStore'
import { agents, approvals, artifacts, auditEvents, tasks } from '../src/api/sampleRecords'

vi.mock('../src/state/AppStore', () => ({ useAppStore: vi.fn() }))

describe('Memory workspace', () => {
  test.each(['empty', 'failed'])('loads %s history once per visit', outcome => {
    const refreshGoals = vi.fn().mockResolvedValue(undefined)
    const refreshResults = vi.fn().mockResolvedValue(undefined)
    const setHistory = (loading: boolean, error = '') => {
      vi.mocked(useAppStore).mockReturnValue({
        goals: { items: [], refresh: refreshGoals, loading, historyError: error },
        results: { artifacts: [], refresh: refreshResults, loading, error },
      } as unknown as ReturnType<typeof useAppStore>)
    }
    const page = () => (
      <MemoryRouter>
        <Memory />
      </MemoryRouter>
    )

    setHistory(false)
    const { rerender, unmount } = render(page())
    setHistory(true)
    rerender(page())
    setHistory(false, outcome === 'failed' ? 'History unavailable' : '')
    rerender(page())

    expect(refreshGoals).toHaveBeenCalledTimes(1)
    expect(refreshResults).toHaveBeenCalledTimes(1)
    if (outcome === 'failed') {
      expect(screen.getByRole('alert')).toHaveTextContent('Some Memory records could not be loaded')
    } else {
      expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    }

    unmount()
    render(page())
    expect(refreshGoals).toHaveBeenCalledTimes(2)
    expect(refreshResults).toHaveBeenCalledTimes(2)
  })

  test('renders knowledge graph, filters nodes, switches views, and inspects provenance', async () => {
    vi.mocked(useAppStore).mockReturnValue({
      tasks: tasks.map(t => ({ ...t, projectId: 'research' })),
      agents,
      approvals,
      artifacts,
      auditEvents,
      goals: { items: [] },
      selectTask: vi.fn(),
      selectAgent: vi.fn(),
    } as unknown as ReturnType<typeof useAppStore>)

    render(
      <MemoryRouter>
        <Memory />
      </MemoryRouter>,
    )

    expect(screen.getByRole('heading', { name: 'Memory' })).toBeInTheDocument()
    expect(screen.getByRole('img', { name: 'Interactive memory knowledge graph' })).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'Select memory node Scout' }))
    expect(screen.getByRole('complementary', { name: 'Memory node inspector' })).toHaveTextContent('Scout')

    await userEvent.click(screen.getByRole('button', { name: 'Hierarchy' }))
    expect(screen.getAllByRole('button', { name: /Caribbean recommendation/ }).length).toBeGreaterThan(0)

    await userEvent.click(screen.getByRole('button', { name: 'Timeline' }))
    expect(screen.getByLabelText('Memory category distribution')).toBeInTheDocument()
  })
})
