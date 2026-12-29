import { createHash } from 'node:crypto'
import { act, fireEvent, render, renderHook, screen, waitFor } from '@testing-library/react'
import * as client from '../src/api/client'
import { useResultsState } from '../src/state/useResultsState'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import { Library } from '../src/pages/Library'
import { useAppStore } from '../src/state/AppStore'

vi.mock('../src/state/AppStore', () => ({ useAppStore: vi.fn() }))

describe('Library verified archive workspace', () => {
  it('filters by format, searches, previews output, and inspects provenance', () => {
    const refresh = vi.fn().mockResolvedValue(undefined)
    const preview = vi.fn().mockResolvedValue(undefined)
    const download = vi.fn().mockResolvedValue(undefined)
    const selectTask = vi.fn()

    const artifacts = [
      {
        id: 'art-md',
        taskId: 'task-1',
        name: 'fitcore-roadmap.md',
        summary: 'Verified FitCore quarterly roadmap summary.',
        createdAt: '2026-01-15T10:00:00Z',
        resultHash: 'a'.repeat(64),
        review: {
          id: 'rev-1',
          executionId: 'exec-1',
          taskId: 'task-1',
          actorId: 'scout',
          commandId: 'cmd-1',
          decision: 'accept',
          resultHash: 'a'.repeat(64),
          artifactId: 'art-md',
          correctionTaskId: null,
          reviewedAt: '2026-01-15T10:05:00Z',
        },
      },
      {
        id: 'art-json',
        taskId: 'task-2',
        name: 'architecture-audit.json',
        summary: 'Machine-readable runtime boundary audit.',
        createdAt: '2026-01-15T11:00:00Z',
        resultHash: 'b'.repeat(64),
        review: {
          id: 'rev-2',
          executionId: 'exec-2',
          taskId: 'task-2',
          actorId: 'atlas',
          commandId: 'cmd-2',
          decision: 'accept',
          resultHash: 'b'.repeat(64),
          artifactId: 'art-json',
          correctionTaskId: null,
          reviewedAt: '2026-01-15T11:05:00Z',
        },
      },
    ]

    vi.mocked(useAppStore).mockReturnValue({
      results: {
        actorId: 'reviewer-1', loaded: true,
        artifacts,
        previews: {
          'art-md': {
            summary: 'FitCore roadmap verified deliverable.',
            analysis: 'Detailed FitCore analysis.',
            recommendations: [{ title: 'Ship streak reminders', priority: 'high', description: 'Improve retention.' }],
            risks: [],
            assumptions: [],
            missingInformation: [],
          },
        },
        loading: false,
        error: '',
        refresh,
        preview,
        download,
      },
      tasks: [
        { id: 'task-1', title: 'FitCore Roadmap', projectId: 'fitcore', assignedAgentIds: ['scout'] },
        { id: 'task-2', title: 'Runtime Boundary Audit', projectId: 'jarvis-core', assignedAgentIds: ['atlas'] },
      ],
      agents: [{ id: 'scout', name: 'Scout' }, { id: 'atlas', name: 'Atlas' }],
      selectTask,
    } as unknown as ReturnType<typeof useAppStore>)

    render(<MemoryRouter><Library /></MemoryRouter>)

    expect(screen.getByRole('heading', { name: 'Library' })).toBeInTheDocument()
    expect(screen.getByText('2 of 2 outputs')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'fitcore-roadmap.md' })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'architecture-audit.json' })).toBeInTheDocument()

    // Filter to JSON only
    fireEvent.click(screen.getByRole('button', { name: 'JSON (1)' }))
    expect(screen.queryByRole('heading', { name: 'fitcore-roadmap.md' })).not.toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'architecture-audit.json' })).toBeInTheDocument()

    // Trigger Preview, Download, and Open source task on filtered JSON item
    fireEvent.click(screen.getByRole('button', { name: 'Preview output' }))
    expect(preview).toHaveBeenCalledWith(artifacts[1])
    fireEvent.click(screen.getByRole('button', { name: 'Download JSON' }))
    expect(download).toHaveBeenCalledWith(artifacts[1])
    fireEvent.click(screen.getByRole('button', { name: 'Open source task' }))
    expect(selectTask).toHaveBeenCalledWith('task-2')

    // Switch back to All and check Provenance tab
    fireEvent.click(screen.getByRole('button', { name: 'All (2)' }))
    fireEvent.click(screen.getByRole('tab', { name: 'Provenance' }))
    expect(screen.getByText('Verified SHA-256 Digest')).toBeInTheDocument()
  })
})


it.each(['same', 'new', 'absent'])('rechecks the Home artifact after Library reviewer discovery (%s)', async outcome => {
  const text = JSON.stringify({
    summary: 'Approved sample', analysis: 'Measured outcome', recommendations: [],
    risks: [], assumptions: [], missingInformation: [],
  })
  const artifact = {
    id: 'shared', name: 'sample.json', taskId: 'accepted', resultHash: createHash('sha256').update(text).digest('hex'),
    summary: 'Sample', review: { actorId: 'owner', id: 'decision', reviewedAt: '2026-01-15T10:05:00Z' },
  }
  const read = vi.spyOn(client, 'request').mockImplementation(async path => {
    if (path === '/api/results/operator') return { actorId: 'first' }
    return path === '/api/results/artifacts' ? [artifact] : []
  })
  const content = vi.spyOn(client, 'requestText').mockResolvedValue(text)
  try {
    const shared = renderHook(() => useResultsState())
    await act(async () => { await shared.result.current.refresh() })
    expect(shared.result.current.artifacts).toHaveLength(1)
    let finish!: (value: unknown) => void
    read.mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
    vi.mocked(useAppStore).mockImplementation(() => ({
      results: shared.result.current, tasks: [], agents: [],
    } as unknown as ReturnType<typeof useAppStore>))
    const page = () => <MemoryRouter initialEntries={['/library?artifact=shared']}><Library /></MemoryRouter>
    const view = render(page())
    expect(shared.result.current.loading).toBe(true)
    view.rerender(page())
    expect(content).not.toHaveBeenCalled()
    const actorId = outcome === 'same' ? 'first' : 'second'
    await act(async () => { finish(outcome === 'absent' ? null : { actorId }) })
    view.rerender(page())
    if (outcome === 'absent') {
      expect(content).not.toHaveBeenCalled()
      expect(shared.result.current.artifacts).toEqual([])
      return
    }
    await waitFor(() => expect(shared.result.current.previews.shared?.summary).toBe('Approved sample'))
    view.rerender(page())
    expect(content).toHaveBeenCalledTimes(1)
    expect(content).toHaveBeenCalledWith('/api/results/artifacts/shared/content', { headers: { 'X-Jarvis-Actor-Id': actorId } })
  } finally {
    content.mockRestore()
    read.mockRestore()
  }
})

it.each([true, false])('result_discovery withholds unmeasured archive counts (loading %s)', loading => {
  vi.mocked(useAppStore).mockReturnValue({
    results: { loading, loaded: false, actorId: null, previews: {}, artifacts: [], refresh: vi.fn(), error: '' },
    tasks: [], agents: [],
  } as unknown as ReturnType<typeof useAppStore>)
  render(<MemoryRouter><Library /></MemoryRouter>)
  expect(screen.queryByText(/No accepted deliverables|0 Accepted|0 Verified|0 of 0 outputs|All \(0\)/)).not.toBeInTheDocument()
  expect(screen.getByText(loading ? 'Loading accepted outputs…' : 'Accepted outputs unavailable.')).toBeVisible()
})
