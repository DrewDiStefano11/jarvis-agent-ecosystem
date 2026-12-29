import { act, renderHook } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import { request } from '../api/client'
import { useResultsState } from './useResultsState'
import type { ResultReviewItem } from '../types/results'

vi.mock('../api/client', () => ({ request: vi.fn(), ApiError: class extends Error {} }))
beforeEach(() => { vi.clearAllMocks(); sessionStorage.clear() })
const item = { execution: { executionId: 'exec-1', runtimeRunId: 'run-1', resultHash: 'a'.repeat(64) }, taskTitle: 'QC checklist', taskUpdatedAt: '2026-11-06T12:00:00Z', runVersion: 9, checkpointId: 'checkpoint-1' } as ResultReviewItem

it.each([undefined, 'Implement the reviewed plan within approved scope.'])(
  'retains the exact decision and development request %s after a lost acknowledgement',
  async developmentRequest => {
  vi.mocked(request).mockImplementation(async path => {
    if (path === '/api/results/operator') return { actorId: 'reviewer-1' }
    if (path.endsWith('/review')) throw new TypeError('ack lost')
    return []
  })
  const hook = renderHook(() => useResultsState())
  await act(async () => { await hook.result.current.refresh() })
  await act(async () => { await hook.result.current.decide(item, 'accept', 'Reviewed against the scope.', undefined, developmentRequest).catch(() => undefined) })
  const first = vi.mocked(request).mock.calls.find(call => call[0].endsWith('/review'))?.[1]?.body
  expect(first).toBeTruthy()
  expect(hook.result.current.pending?.decision).toBe('accept')
  hook.unmount()
  vi.mocked(request).mockClear()
  const reloaded = renderHook(() => useResultsState())
  expect(request).not.toHaveBeenCalled()
  expect(reloaded.result.current.pending?.decision).toBe('accept')
  expect(reloaded.result.current.pending?.development_request).toBe(developmentRequest)
  await act(async () => { await reloaded.result.current.retry().catch(() => undefined) })
  expect(vi.mocked(request).mock.calls.find(call => call[0].endsWith('/review'))?.[1]?.body).toBe(first)
})

it('persists before sending and refuses to dispatch when browser recovery storage fails', async () => {
  vi.mocked(request).mockImplementation(async path => path.endsWith('/operator') ? { actorId: 'reviewer-1' } : [])
  const hook = renderHook(() => useResultsState())
  await act(async () => { await hook.result.current.refresh() })
  const storage = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('storage denied') })
  vi.mocked(request).mockClear()
  await act(async () => { await hook.result.current.decide(item, 'reject', 'Reviewed against the scope.').catch(() => undefined) })
  expect(request).not.toHaveBeenCalled()
  expect(hook.result.current.error).toContain('recovery')
  storage.mockRestore()
})

it('only exposes measured counts after the reviewer and both collections load', async () => {
  const hook = renderHook(() => useResultsState())
  expect(hook.result.current.loaded).toBe(false)
  vi.mocked(request).mockResolvedValue({ actorId: 'invalid-list' })
  await act(async () => { await hook.result.current.refresh() })
  expect(hook.result.current.loaded).toBe(false)
  expect(hook.result.current.error).toContain('unavailable')
  vi.mocked(request).mockResolvedValueOnce(null)
  await act(async () => { await hook.result.current.refresh() })
  expect(hook.result.current.loaded).toBe(false)
  vi.mocked(request).mockImplementation(async path => path.endsWith('/operator') ? { actorId: 'local' } : [])
  await act(async () => { await hook.result.current.refresh() })
  expect(hook.result.current.loaded).toBe(true)
  expect(hook.result.current.artifacts).toEqual([])
  vi.mocked(request).mockRejectedValueOnce(new Error('No longer authorized'))
  await act(async () => { await hook.result.current.refresh() })
  expect(hook.result.current.loaded).toBe(false)
  expect(hook.result.current.actorId).toBeNull()
  expect(hook.result.current.artifacts).toEqual([])
})


it.each(['absent','denied','replaced'])('rejects manual reads during discovery when the reviewer is %s', async outcome => {
  const hook = renderHook(() => useResultsState())
  const mock = vi.mocked(request)
  mock.mockImplementation(async path => path.endsWith('/operator') ? { actorId: 'old' } : [])
  await act(async () => { await hook.result.current.refresh() })
  const oldRead = hook.result.current.loadTask
  let resolve!: (value: unknown) => void
  let reject!: (error: Error) => void
  mock.mockClear()
  mock.mockImplementationOnce(() => new Promise((yes, no) => { resolve = yes; reject = no }))
  let refresh!: Promise<void>
  act(() => { refresh = hook.result.current.refresh() })
  expect(hook.result.current.loading).toBe(true)
  await act(async () => { await oldRead('prior'); await hook.result.current.loadTask('prior') })
  await act(async () => {
    if (outcome === 'denied') reject(new Error('denied'))
    else resolve(outcome === 'absent' ? null : { actorId: 'new' })
    await refresh
  })
  await act(async () => { await oldRead('prior') })
  expect(mock.mock.calls.filter(([path]) => path.includes('/tasks/'))).toHaveLength(0)
  expect(hook.result.current.taskExecutions).toEqual({})
  expect(hook.result.current.operatorMissing).toBe(outcome === 'absent')
  if (outcome === 'replaced') {
    await act(async () => { await hook.result.current.loadTask('new-output') })
    expect(mock).toHaveBeenLastCalledWith('/api/results/tasks/new-output/executions',{headers:{'X-Jarvis-Actor-Id':'new'}})
  }
})
