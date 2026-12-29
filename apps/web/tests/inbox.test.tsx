import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import { PlanningOutput } from '../src/components/PlanningOutput'
import { Inbox } from '../src/pages/Inbox'
import { useAppStore } from '../src/state/AppStore'

vi.mock('../src/state/AppStore', () => ({ useAppStore: vi.fn() }))

it('keeps missing inputs visible in a compact review of a partial planning result', () => {
  render(<PlanningOutput compact result={{
    summary: 'April totals are ready for review.',
    analysis: 'The May dataset was unavailable.', recommendations: [], risks: [],
    assumptions: ['April and May use the same identifiers.'],
    missingInformation: ['Provide the approved May ledger to finish the comparison.'],
    requiresHumanReview: true,
  }}/>)
  expect(screen.getByText('Provide the approved May ledger to finish the comparison.')).toBeVisible()
  expect(screen.getByText('No recommendations were reported.')).toBeVisible()
})

describe('Inbox decision triage workspace', () => {
  it('switches review queue items, toggles revision textarea, and submits accept decision', async () => {
    const decide = vi.fn().mockResolvedValue(undefined)
    const refresh = vi.fn().mockResolvedValue(undefined)
    const refreshResults = vi.fn().mockResolvedValue(undefined)
    const selectTask = vi.fn()

    const items = [
      {
        taskTitle: 'Market synthesis draft',
        runVersion: 1,
        checkpointId: 'cp-1',
        execution: {
          executionId: 'exec-1',
          taskId: 'task-1',
          targetAgentId: 'scout',
          provider: 'gemini',
          model: 'gemini-2.5-flash',
          resultHash: 'a'.repeat(64),
          completedAt: '2026-01-15T10:00:00Z',
          result: { summary: 'Summary one', analysis: 'Detailed analysis one.', recommendations: [], risks: [], assumptions: [], missingInformation: [], requiresHumanReview: true },
        },
      },
      {
        taskTitle: 'FitCore streak follow-up',
        runVersion: 2,
        checkpointId: 'cp-2',
        execution: {
          executionId: 'exec-2',
          taskId: 'task-2',
          targetAgentId: 'atlas',
          provider: 'groq',
          model: 'llama-3.3-70b',
          resultHash: 'b'.repeat(64),
          completedAt: '2026-01-15T11:00:00Z',
          result: { summary: 'Summary two', analysis: 'Detailed analysis two.', recommendations: [], risks: [], assumptions: [], missingInformation: [], requiresHumanReview: false },
        },
      },
    ]

    vi.mocked(useAppStore).mockReturnValue({
      results: { items, artifacts: [], actorId: 'reviewer-1', loaded: true, busy: false, loading: false, error: null, pending: null, receipt: null, decide, refresh: refreshResults, setup: vi.fn(), retry: vi.fn() },
      system: { emergencyStop: false },
      tasks: [{ id: 'task-1', status: 'under_review', blockedBy: [], request: 'Compare April and May with approved ledgers.' }],
      approvals: [{ id: 'ap-1', status: 'pending' }],
      notifications: [],
      agents: [{ id: 'scout', name: 'Scout' }, { id: 'atlas', name: 'Atlas' }],
      selectTask,
      refresh,
    } as unknown as ReturnType<typeof useAppStore>)

    const view = render(<MemoryRouter><Inbox /></MemoryRouter>)

    expect(screen.getByRole('heading', { name: 'Inbox' })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Market synthesis draft' })).toBeInTheDocument()
    expect(screen.getByText('Compare April and May with approved ledgers.')).toBeVisible()

    fireEvent.click(screen.getByRole('button', { name: /FitCore streak follow-up/ }))
    expect(screen.getByRole('heading', { name: 'FitCore streak follow-up' })).toBeInTheDocument()
    expect(screen.queryByText('Compare April and May with approved ledgers.')).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Request changes' }))
    expect(screen.getByLabelText('Full revised request')).toBeInTheDocument()

    fireEvent.change(screen.getByLabelText('Review note'), { target: { value: 'Verified scope and assumptions.' } })
    fireEvent.click(screen.getByRole('button', { name: 'Accept result' }))
    await waitFor(() => expect(decide).toHaveBeenCalledTimes(1))
    view.unmount()

    function CurrentSearch() {
      return <output aria-label="Inbox query">{useLocation().search}</output>
    }
    const linked = render(
      <MemoryRouter initialEntries={['/inbox?exec=unavailable&project=cedar']}>
        <Inbox /><CurrentSearch />
      </MemoryRouter>,
    )
    expect(screen.getByText('The linked result is no longer in the loaded review queue.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Accept result' })).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /FitCore streak follow-up/ }))
    expect(screen.getByRole('heading', { name: 'FitCore streak follow-up' })).toBeInTheDocument()
    expect(screen.getByLabelText('Inbox query')).toHaveTextContent('?project=cedar')
    linked.unmount()

    for (const [panel, linkedExec] of [
      ['Reminders', 'exec-2'], ['Briefing', 'exec-1'], ['Activity', null],
    ] as const) {
      const query = new URLSearchParams({ view: panel.toLowerCase(), project: 'cedar' })
      if (linkedExec) query.set('exec', linkedExec)
      const productivity = render(
        <MemoryRouter initialEntries={[`/inbox?${query}`]}>
          <Inbox /><CurrentSearch />
        </MemoryRouter>,
      )
      expect(screen.getByRole('link', { name: panel })).toHaveAttribute('aria-current', 'page')
      expect(screen.queryByRole('heading', { name: 'FitCore streak follow-up' })).not.toBeInTheDocument()
      fireEvent.click(screen.getByRole('button', { name: /FitCore streak follow-up/ }))
      expect(screen.getByRole('heading', { name: 'FitCore streak follow-up' })).toBeInTheDocument()
      expect(screen.getByRole('link', { name: 'Reviews' })).toHaveAttribute('aria-current', 'page')
      expect(screen.getByLabelText('Inbox query').textContent).toBe(
        linkedExec === 'exec-2' ? '?project=cedar&exec=exec-2' : '?project=cedar',
      )
      productivity.unmount()
    }
  })
})


it.each([true, false])('offers reviewer setup only after confirmed absence (%s)', operatorMissing => {
  vi.mocked(useAppStore).mockReturnValue({
    results: { items: [], actorId: null, operatorMissing, busy: false, loading: false,
      error: operatorMissing ? '' : 'Access denied', refresh: vi.fn(), setup: vi.fn() },
    system: { emergencyStop: false }, tasks: [], approvals: [], agents: [], refresh: vi.fn(),
  } as unknown as ReturnType<typeof useAppStore>)
  render(<MemoryRouter><Inbox /></MemoryRouter>)
  expect(Boolean(screen.queryByRole('button', { name: 'Enable local result review' }))).toBe(operatorMissing)
  if (!operatorMissing) expect(screen.getByText('Access denied')).toBeVisible()
})

it.each([true, false])('result_discovery withholds unmeasured review counts (loading %s)', loading => {
  vi.mocked(useAppStore).mockReturnValue({
    results: { loading, loaded: false, actorId: null, items: [], refresh: vi.fn(), error: '' },
    tasks: [], approvals: [], agents: [], system: { emergencyStop: false },
  } as unknown as ReturnType<typeof useAppStore>)
  render(<MemoryRouter><Inbox /></MemoryRouter>)
  expect(screen.queryByText(/No saved planning results|0 Pending Reviews|0 awaiting decision/)).not.toBeInTheDocument()
  expect(screen.getByText(loading ? 'Loading review queue…' : 'Review queue unavailable.')).toBeVisible()
})
