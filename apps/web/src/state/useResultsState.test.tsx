import { act, renderHook } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import { ApiError, request } from '../api/client'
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
  expect(reloaded.result.current.pending).toBeNull()
  await act(async () => { await expect(reloaded.result.current.retry()).rejects.toThrow(/reviewer/i) })
  expect(request).not.toHaveBeenCalled()
  await act(async () => { await reloaded.result.current.refresh() })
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


it.each(['first', 'late', 'revoked'])('revalidates a task denial without blocking another authorized result (%s)', async order => {
  let revoked = false
  let fail!: (error: unknown) => void
  const denied = Object.assign(new ApiError('RESULT_REVIEW_PERMISSION_DENIED', 'Denied', 403), { status: 403 })
  vi.mocked(request).mockImplementation(async path => {
    if (path.endsWith('/operator')) {
      if (revoked) throw denied
      return { actorId: 'reviewer' }
    }
    if (path.endsWith('/a/executions')) return new Promise((_resolve, reject) => { fail = reject })
    if (path.endsWith('/b/executions')) return [{ executionId: 'authorized' }]
    if (path.endsWith('/artifacts')) return [{ id: 'library' }]
    return []
  })
  const hook = renderHook(() => useResultsState())
  await act(async () => { await hook.result.current.refresh() })
  let pending!: Promise<void>
  act(() => { pending = hook.result.current.loadTask('a') })
  if (order !== 'first') {
    await act(async () => { await hook.result.current.loadTask('b') })
    expect(hook.result.current.taskExecutions.b).toHaveLength(1)
  }
  revoked = order === 'revoked'
  await act(async () => { fail(denied); await pending })
  if (revoked) {
    expect(hook.result.current.loaded).toBe(false)
    expect(hook.result.current.actorId).toBeNull()
    expect(hook.result.current.taskExecutions).toEqual({})
    expect(hook.result.current.artifacts).toEqual([])
    expect(hook.result.current.operatorMissing).toBe(false)
    return
  }
  expect(hook.result.current.loaded).toBe(true)
  expect(hook.result.current.error).toBe('')
  expect(hook.result.current.taskErrors.a).toMatch(/unavailable/i)
  expect(hook.result.current.artifacts).toHaveLength(1)
  await act(async () => { await hook.result.current.loadTask('b') })
  expect(hook.result.current.taskExecutions.b?.[0]?.executionId).toBe('authorized')
  expect(hook.result.current.taskErrors.b).toBeFalsy()
  await act(async () => { await hook.result.current.refresh() })
  expect(hook.result.current.taskErrors).toEqual({})
})

it('keeps a late network failure scoped to one task and ignores superseded responses', async () => {
  const hook = renderHook(() => useResultsState())
  const mock = vi.mocked(request)
  mock.mockImplementation(async path => path.endsWith('/operator') ? { actorId: 'reviewer' } : [])
  await act(async () => { await hook.result.current.refresh() })
  let fail!: (error: unknown) => void
  mock.mockImplementationOnce(() => new Promise((_resolve, reject) => { fail = reject }))
  let pending!: Promise<void>
  act(() => { pending = hook.result.current.loadTask('a') })
  mock.mockResolvedValueOnce([{ executionId: 'fresh' }])
  await act(async () => { await hook.result.current.loadTask('a') })
  await act(async () => { fail(new Error('obsolete')); await pending })
  expect(hook.result.current.taskExecutions.a?.[0]?.executionId).toBe('fresh')
  mock.mockRejectedValueOnce(new Error('transient'))
  await act(async () => { await hook.result.current.loadTask('b') })
  expect(hook.result.current.taskErrors.b).toMatch(/unavailable/i)
  expect(hook.result.current.taskExecutions.a?.[0]?.executionId).toBe('fresh')
  expect(hook.result.current.error).toBe('')
})

it.each([401, 403])('review_scope drops the queue and saved outputs after a denied decision (%s)', async status => {
  const denied = Object.assign(new ApiError('RESULT_REVIEW_PERMISSION_DENIED', 'Denied', status), { status })
  vi.mocked(request).mockImplementation(async path => {
    if (path.endsWith('/operator')) return { actorId: 'owner' }
    if (path.endsWith('/reviews')) return [item]
    if (path.endsWith('/artifacts')) return [{ id: 'private' }]
    if (path.endsWith('/review')) throw denied
    return [item.execution]
  })
  const hook = renderHook(() => useResultsState())
  await act(async () => { await hook.result.current.refresh() })
  await act(async () => { await hook.result.current.loadTask('task-a') })
  expect(hook.result.current.loaded).toBe(true)
  expect(hook.result.current.taskExecutions['task-a']).toHaveLength(1)
  const original = hook.result.current.decide
  await act(async () => { await expect(original(item, 'reject', 'Unsupported')).rejects.toBe(denied) })
  expect(hook.result.current.loaded).toBe(false)
  expect(hook.result.current.items).toEqual([])
  expect(hook.result.current.taskExecutions).toEqual({})
  expect(hook.result.current.artifacts).toEqual([])
  expect(hook.result.current.pending).toBeNull()
  expect(hook.result.current.actorId).toBeNull()
  expect(hook.result.current.loading).toBe(false)
  await act(async () => { await expect(original(item, 'reject', 'Again')).rejects.toThrow(/Refresh/) })
  expect(vi.mocked(request).mock.calls.filter(([path]) => path.endsWith('/review'))).toHaveLength(1)
  await act(async () => { await hook.result.current.refresh() })
  expect(hook.result.current.loaded).toBe(true)
})

it('review_scope preserves an uncertain command but requires the same rediscovered reviewer', async () => {
  let actorId = 'owner'
  const sent: unknown[] = []
  vi.mocked(request).mockImplementation(async (path, options) => {
    if (path.endsWith('/operator')) return { actorId }
    if (path.endsWith('/reviews')) return [item]
    if (path.endsWith('/review')) {
      sent.push(options?.body)
      if (sent.length === 1) throw new TypeError('ack lost')
      if (sent.length === 2) throw Object.assign(new ApiError('DENIED', 'Denied', 403), { status: 403 })
      return { actorId }
    }
    return []
  })
  const hook = renderHook(() => useResultsState())
  await act(async () => { await hook.result.current.refresh() })
  await act(async () => { await expect(hook.result.current.decide(item, 'accept', 'OK')).rejects.toThrow('ack lost') })
  await act(async () => { await expect(hook.result.current.retry()).rejects.toThrow() })
  expect(hook.result.current.actorId).toBeNull()
  expect(hook.result.current.loaded).toBe(false)
  expect(hook.result.current.pending).toBeNull()
  expect(hook.result.current.awaitingReviewer).toBe(true)
  expect(hook.result.current.items).toEqual([])
  actorId = 'different'
  await act(async () => { await hook.result.current.refresh() })
  expect(hook.result.current.pending).toBeNull()
  await act(async () => { await expect(hook.result.current.retry()).rejects.toThrow(/reviewer/i) })
  expect(sent).toHaveLength(2)
  actorId = 'owner'
  await act(async () => { await hook.result.current.refresh() })
  expect(hook.result.current.pending?.decision).toBe('accept')
  await act(async () => { await hook.result.current.retry() })
  expect(sent).toEqual([sent[0], sent[0], sent[0]])
  expect(hook.result.current.pending).toBeNull()
  expect(hook.result.current.awaitingReviewer).toBe(false)
})
