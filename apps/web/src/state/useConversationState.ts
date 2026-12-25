import { useCallback, useRef, useState } from 'react'
import { ApiError, post, request } from '../api/client'

export interface ConversationSummary {
  id: string
  title: string
  updatedAt: string
}

export interface Conversation extends ConversationSummary {
  completedTurns: number
  historyTruncated: boolean
  turns: { id: string; text: string; reply: string; model: string; observedAt: string }[]
}

type Submission = { requestId: string; conversationId?: string; expectedTurns: number; text: string }

export function useConversationState() {
  const [items, setItems] = useState<ConversationSummary[]>([])
  const [selected, setSelected] = useState<Conversation | null>(null)
  const [busy, setBusy] = useState(false)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [historyError, setHistoryError] = useState('')
  const inFlight = useRef(false)
  const retry = useRef<Submission | null>(null)
  const generation = useRef(0)
  const historyGeneration = useRef(0)

  const refresh = useCallback(async () => {
    const ticket = ++historyGeneration.current
    try {
      const rows = await request<ConversationSummary[]>('/api/conversations')
      if (ticket !== historyGeneration.current) return
      setItems(Array.isArray(rows) ? rows : [])
      setHistoryError('')
    } catch {
      if (ticket === historyGeneration.current) setHistoryError('Could not load saved chat history. Try Refresh.')
    }
  }, [])

  const open = useCallback(async (id: string) => {
    if (inFlight.current) return
    const ticket = ++generation.current
    setLoading(true)
    setError('')
    retry.current = null
    try {
      const thread = await request<Conversation>(`/api/conversations/${encodeURIComponent(id)}`)
      if (ticket === generation.current) setSelected(thread)
    } catch {
      if (ticket === generation.current) setError('Could not open that conversation. Try opening it again.')
    } finally {
      if (ticket === generation.current) setLoading(false)
    }
  }, [])

  const clear = useCallback(() => {
    generation.current++
    retry.current = null
    setSelected(null)
    setLoading(false)
    setError('')
  }, [])

  async function send(text: string) {
    if (inFlight.current || loading) return false
    const ticket = generation.current
    const conversationId = selected?.id
    const expectedTurns = selected?.completedTurns ?? 0
    const previous = retry.current
    const submission = previous?.text === text && previous.conversationId === conversationId
      && previous.expectedTurns === expectedTurns
      ? previous
      : { requestId: crypto.randomUUID(), conversationId, expectedTurns, text }
    retry.current = submission
    inFlight.current = true
    setBusy(true)
    setError('')
    try {
      const thread = await post<Conversation>('/api/conversations/turns', submission)
      historyGeneration.current++
      setItems(rows => [thread, ...rows.filter(row => row.id !== thread.id)].slice(0, 50))
      if (ticket === generation.current) {
        setSelected(thread)
        retry.current = null
        return true
      }
      return false
    } catch (caught) {
      if (ticket === generation.current) {
        if (caught instanceof ApiError && caught.code !== 'CHAT_BUSY') retry.current = null
        setError(caught instanceof ApiError ? caught.message : 'Could not reach Jarvis. Check the local API and send the same message to retry.')
      }
      return false
    } finally {
      inFlight.current = false
      setBusy(false)
    }
  }

  return { items, selected, busy, loading, error, historyError, refresh, open, clear, send }
}
