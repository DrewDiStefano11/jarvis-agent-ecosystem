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
    requestId: expect.any(String), conversationId: completed.id, expectedTurns: 1, text: 'Explain that locally.',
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
