import { createHash } from 'node:crypto'
import { act, fireEvent, render, renderHook, screen, waitFor, within } from '@testing-library/react'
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

    const view = render(<MemoryRouter><Library /></MemoryRouter>)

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
    expect(screen.getByText('Recorded SHA-256 Digest')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('heading', { name: 'fitcore-roadmap.md' }))
    expect(screen.getByText('Verified SHA-256 Digest')).toBeInTheDocument()
    view.unmount()
    preview.mockClear()

    render(<MemoryRouter initialEntries={['/library?artifact=unavailable']}><Library /></MemoryRouter>)
    expect(screen.getByText('The linked deliverable is unavailable in the loaded Library.')).toBeInTheDocument()
    const inspector = screen.getByRole('region', { name: 'Deliverable preview inspector' })
    expect(within(inspector).queryByRole('tab', { name: 'Provenance' })).not.toBeInTheDocument()
    expect(preview).not.toHaveBeenCalled()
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


it.each(['preview', 'download'] as const)('manual_snapshot invalidates A when the same reviewer loses B during %s', async operation => {
  const text = JSON.stringify({ summary: 'Scoped result' })
  const artifacts = ['first', 'second'].map(id => ({
    id, resultHash: createHash('sha256').update(text).digest('hex'),
  }))
  const read = vi.spyOn(client, 'request').mockImplementation(async path => {
    if (path === '/api/results/operator') return { actorId: 'reviewer' }
    return path === '/api/results/artifacts' ? artifacts : []
  })
  const network = vi.fn().mockResolvedValueOnce(new Response(text))
    .mockResolvedValueOnce(new Response('private error', { status: 403 }))
  vi.stubGlobal('fetch', network)
  try {
    const shared = renderHook(() => useResultsState())
    await act(async () => { await shared.result.current.refresh() })
    const first = shared.result.current.artifacts[0]!
    const second = shared.result.current.artifacts[1]!
    const old = shared.result.current.preview
    await act(async () => { await old(first) })
    expect(shared.result.current.previews.first?.summary).toBe('Scoped result')
    await act(async () => { await shared.result.current[operation](second) })
    expect(shared.result.current.loaded).toBe(false)
    expect(shared.result.current.actorId).toBeNull()
    expect(shared.result.current.previews).toEqual({})
    expect(shared.result.current.artifacts).toEqual([])
    expect(shared.result.current.error).not.toContain('private error')
    await act(async () => { await old(first) })
    expect(network).toHaveBeenCalledTimes(2)
  } finally { read.mockRestore(); vi.unstubAllGlobals() }
})

it('manual_snapshot marks a mismatched artifact digest as unverified and drops cached content', async () => {
  const text = JSON.stringify({ summary: 'Trusted result', recommendations: [], risks: [], assumptions: [], missingInformation: [] })
  const artifact = { id: 'one', name: 'result.json', taskId: 't', resultHash: createHash('sha256').update(text).digest('hex'),
    summary: 'Example', review: { id: 'r', actorId: 'reader', reviewedAt: '2026-11-10T00:00:00Z' } }
  const read = vi.spyOn(client, 'request').mockImplementation(async path =>
    path.endsWith('/operator') ? { actorId: 'reviewer' } : path.endsWith('/artifacts') ? [artifact] : [],
  )
  const content = vi.spyOn(client, 'requestText').mockResolvedValueOnce(text).mockResolvedValue('changed')
  function Page() {
    const results = useResultsState()
    vi.mocked(useAppStore).mockReturnValue({ results, tasks: [], agents: [] } as unknown as ReturnType<typeof useAppStore>)
    return <Library />
  }
  try {
    render(<MemoryRouter><Page /></MemoryRouter>)
    await screen.findByText('SHA-256 Verified')
    fireEvent.click(screen.getByRole('button', { name: 'Preview output' }))
    await screen.findByText(/hash did not match/)
    expect(screen.queryByText('SHA-256 Verified')).not.toBeInTheDocument()
    expect(screen.queryByText('Trusted result')).not.toBeInTheDocument()
    expect(content).toHaveBeenCalledTimes(2)
  } finally { content.mockRestore(); read.mockRestore() }
})

it.each(['old success', 'old mismatch', 'old denial', 'old download'])(
  'review_scope commits only the latest artifact read and always honors access withdrawal (%s)',
  async order => {
    const text = JSON.stringify({ summary: 'Fresh result' })
    const artifact = { id: 'same-id', name: 'result.json', taskId: 't', resultHash: createHash('sha256').update(text).digest('hex'),
      summary: 'Example', review: { id: 'r', actorId: 'reviewer', reviewedAt: '2026-11-10T00:00:00Z' } }
    const read = vi.spyOn(client, 'request').mockImplementation(async path =>
      path.endsWith('/operator') ? { actorId: 'reviewer' } : path.endsWith('/artifacts') ? [artifact] : [],
    )
    let finish!: () => void
    const content = vi.spyOn(client, 'requestText')
      .mockImplementationOnce(() => new Promise<string>((resolve, reject) => {
        finish = () => {
          if (order === 'old denial') reject(new client.ApiError('DENIED', 'Denied', 403))
          else resolve(order === 'old mismatch' ? 'changed' : text)
        }
      })).mockResolvedValue(order === 'old success' || order === 'old download' ? 'changed' : text)
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => undefined)
    try {
      const results = renderHook(() => useResultsState()).result
      await act(async () => { await results.current.refresh() })
      const selected = results.current.artifacts[0]!
      let first!: Promise<void>
      act(() => {
        first = order === 'old download' ? results.current.download(selected) : results.current.preview(selected)
      })
      await act(async () => { await results.current.preview(selected) })
      await act(async () => { finish(); await first })
      expect(content).toHaveBeenCalledTimes(2)
      expect(click).not.toHaveBeenCalled()
      if (order === 'old mismatch') {
        expect(results.current.error).toBe('')
        expect(results.current.previews['same-id']).toMatchObject({ summary: 'Fresh result' })
      } else if (order === 'old denial') {
        expect(results.current.loaded).toBe(false)
        expect(results.current.artifacts).toEqual([])
        expect(results.current.previews).toEqual({})
      } else {
        expect(results.current.previews).toEqual({})
        expect(results.current.error).toMatch(/hash did not match/)
      }
    } finally { click.mockRestore(); content.mockRestore(); read.mockRestore() }
  },
)
