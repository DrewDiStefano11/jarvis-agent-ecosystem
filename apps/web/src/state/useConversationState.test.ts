import { act, renderHook } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import { ApiError, post, request } from '../api/client'
import { useConversationState } from './useConversationState'

vi.mock('../api/client', async importOriginal => ({
  ...await importOriginal<typeof import('../api/client')>(),
  request: vi.fn(),
  post: vi.fn(),
}))

const choice = { actorId: 'local-operator', integration: 'groq', provider: 'screened', model: 'model/v1' }
const text = 'How do clouds form?'
const completed = {
  id: 'chat-hosted', title: 'Clouds', updatedAt: '2026-12-29T00:00:00Z',
  completedTurns: 1, historyTruncated: false,
  turns: [{ id: 'one', text, model: 'hosted://groq@screened/model/v1', reply: 'Water condenses.', observedAt: '2026-12-29T00:00:00Z' }],
}

beforeEach(() => vi.resetAllMocks())

it('uses one explicit isolated request and resumes locally on the following turn', async () => {
  const { result } = renderHook(useConversationState)
  vi.mocked(request).mockResolvedValue(completed)
  await act(async () => {
    const sent = result.current.send(text, choice)
    expect(await result.current.send(text, choice)).toBe(false)
    expect(await sent).toBe(true)
  })
  expect(request).toHaveBeenCalledTimes(1)
  const [path, init] = vi.mocked(request).mock.calls[0]!
  expect(path).toBe('/api/conversations/qualified-turns')
  expect(init).toMatchObject({ method: 'POST', redirect: 'error', headers: { 'X-Jarvis-Actor-Id': choice.actorId } })
  expect(JSON.parse(String(init?.body))).toEqual({
    requestId: expect.any(String), provider: choice.provider, integration: choice.integration, model: choice.model, text,
    disclosure: 'share-this-message-only',
  })
  expect(result.current.selected).toEqual(completed)
  expect(post).not.toHaveBeenCalled()
  vi.mocked(post).mockResolvedValue(completed)
  await act(async () => { await result.current.send('Explain that locally.') })
  expect(post).toHaveBeenCalledWith('/api/conversations/turns', {
    requestId: expect.any(String), conversationId: completed.id, expectedTurns: 1, expectedDocumentIds: [],
    text: 'Explain that locally.',
  })
})

it('retains an uncertain request ID only for the same operator, route and message', async () => {
  const { result } = renderHook(useConversationState)
  vi.mocked(request).mockRejectedValue(new Error('untrusted diagnostic'))
  for (const selection of [choice, choice, { ...choice, integration:'openrouter' }, { ...choice, model: 'other' }, { ...choice, actorId: 'changed' }]) {
    await act(async () => { expect(await result.current.send(text, selection)).toBe(false) })
  }
  const ids = vi.mocked(request).mock.calls.map(([, init]) => JSON.parse(String(init?.body)).requestId)
  expect(ids).toHaveLength(5)
  expect(ids[0]).toBe(ids[1])
  expect(new Set(ids).size).toBe(4)
  expect(post).not.toHaveBeenCalled()
  expect(result.current.error).not.toContain('untrusted')
  expect(result.current.error).toMatch(/unconfirmed/i)
})

it('does not retry, disclose diagnostics or fall back after a hosted refusal', async () => {
  const { result } = renderHook(useConversationState)
  vi.mocked(request).mockRejectedValue(new ApiError('CHAT_LOCAL_REQUIRED', 'private diagnostic', 422))
  await act(async () => { expect(await result.current.send(text, choice)).toBe(false) })
  expect(result.current.error).toMatch(/local/i)
  expect(result.current.error).not.toContain('private diagnostic')
  expect(request).toHaveBeenCalledTimes(1)
  expect(post).not.toHaveBeenCalled()
  expect(result.current.selected).toBeNull()
})

it('keeps staged documents through background sync and sends only local references', async () => {
  const { result, rerender } = renderHook(({ revision }) => useConversationState(revision, 'jarvis'),
    { initialProps: { revision: 1 } })
  const document = {
    id: 'fixture-document', name: 'report.txt', projectId: null, format: 'txt' as const,
    mediaType: 'text/plain', size: 128, status: 'ready' as const, issue: null, segments: 1,
    createdAt: completed.updatedAt,
  }
  act(() => result.current.documents.add(document))
  rerender({ revision: 2 })
  expect(result.current.documents.visible).toEqual([document])
  await act(async () => { expect(await result.current.send('Summarize', choice)).toBe(false) })
  expect(request).not.toHaveBeenCalled()

  const thread = { ...completed, documents: [document] }
  vi.mocked(request).mockResolvedValue(thread)
  await act(async () => { expect(await result.current.send('Summarize')).toBe(true) })
  const [path, init] = vi.mocked(request).mock.calls[0]!
  expect(path).toBe('/api/conversations/turns')
  expect(JSON.parse(String(init?.body)).documents).toEqual({ projectId: null, documentIds: [document.id] })

  act(() => result.current.clear())
  expect(result.current.documents.visible).toEqual([])
  await act(async () => { await result.current.open(thread.id) })
  expect(result.current.documents.visible).toEqual([document])

  act(() => result.current.documents.remove(document.id))
  expect(result.current.documents.visible).toEqual([])
  vi.mocked(request).mockResolvedValue({ ...thread, documents: [] })
  await act(async () => { expect(await result.current.saveDocuments()).toBe(true) })
  expect(vi.mocked(request).mock.calls.find(([, options]) => options?.method === 'PUT')?.[0])
    .toBe('/api/conversations/chat-hosted/documents')
  expect(result.current.documents.visible).toEqual([])
})
