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

export interface HostedChoice {
  actorId: string
  integration: string
  provider: string
  model: string
}

function hostedError(caught: unknown) {
  if (caught instanceof ApiError) {
    switch (caught.code) {
      case 'CHAT_LOCAL_REQUIRED': return 'This message must stay local. No hosted request was sent.'
      case 'CHAT_BUSY': return 'The hosted request is still pending. Check saved conversations before trying again.'
      case 'CHAT_INTERRUPTED': return 'The attempt was interrupted. Check its outcome before making a new request.'
      case 'CHAT_QUALIFIED_UNAVAILABLE': return 'The approved hosted model is unavailable. No fallback was used.'
      case 'MODEL_CONFIGURATION_PERMISSION_DENIED': return 'The selected operator cannot use hosted chat.'
      case 'CHAT_INVALID_REPLY': return 'The hosted reply could not be verified. No fallback was used.'
    }
  }
  return 'Hosted delivery is unconfirmed. Check saved conversations. No automatic retry or fallback was used.'
}

type Submission = { requestId: string; conversationId?: string; expectedTurns: number; text: string }

export function useConversationState() {
  const [items, setItems] = useState<ConversationSummary[]>([])
  const [selected, setSelected] = useState<Conversation | null>(null)
  const [busy, setBusy] = useState(false)
  const [sendingHosted, setSendingHosted] = useState(false)
  const hostedRetry = useRef<(HostedChoice & { text: string; requestId: string }) | null>(null)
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

  async function send(text: string, hosted?: HostedChoice) {
    if (inFlight.current || loading || (hosted && (selected || !hosted.actorId))) return false
    const ticket = generation.current
    inFlight.current = true
    setBusy(true)
    setSendingHosted(Boolean(hosted))
    setError('')
    try {
      let thread: Conversation
      if (hosted) {
        const { actorId, provider, model, integration } = hosted
        const previous = hostedRetry.current
        const requestId = previous && previous.text === text && previous.actorId === actorId
          && previous.integration === integration && previous.provider === provider && previous.model === model
          ? previous.requestId : crypto.randomUUID()
        hostedRetry.current = { requestId, actorId, provider, model, integration, text }
        thread = await request<Conversation>('/api/conversations/qualified-turns', {
          method: 'POST', redirect: 'error', cache: 'no-store',
          headers: { 'X-Jarvis-Actor-Id': actorId },
          body: JSON.stringify({ requestId, provider, model, integration, text, disclosure: 'share-this-message-only' }),
        })
        hostedRetry.current = null
      } else {
        const conversationId = selected?.id
        const expectedTurns = selected?.completedTurns ?? 0
        const previous = retry.current
        const submission = previous?.text === text && previous.conversationId === conversationId
          && previous.expectedTurns === expectedTurns
          ? previous : { requestId: crypto.randomUUID(), conversationId, expectedTurns, text }
        retry.current = submission
        thread = await post<Conversation>('/api/conversations/turns', submission)
      }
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
        if (hosted) {
          if (caught instanceof ApiError && caught.code === 'CHAT_INTERRUPTED') hostedRetry.current = null
          setError(hostedError(caught))
          return false
        }
        if (caught instanceof ApiError && caught.code !== 'CHAT_BUSY') retry.current = null
        setError(caught instanceof ApiError ? caught.message : 'Could not reach Jarvis. Check the local API and send the same message to retry.')
      }
      return false
    } finally {
      inFlight.current = false
      setSendingHosted(false)
      setBusy(false)
    }
  }

  return { items, selected, busy, sendingHosted, loading, error, historyError, refresh, open, clear, send }
}
