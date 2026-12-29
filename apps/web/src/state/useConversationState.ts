import { useCallback, useEffect, useRef, useState } from 'react'
import { ApiError, post, request } from '../api/client'
import type { DocumentAnswer, LibraryDocument } from '../api/documents'
import { useHomeDocuments } from './useHomeDocuments'

type DocumentSelection = { projectId: string | null; documentIds: string[] }

export interface ConversationSummary {
  id: string
  title: string
  updatedAt: string
}

export interface Conversation extends ConversationSummary {
  completedTurns: number
  historyTruncated: boolean
  turns: {
    id: string; text: string; reply: string; model: string; observedAt: string
    documentGrounded?: boolean; documentAnswer?: DocumentAnswer | null
  }[]
  documents?: LibraryDocument[]
  documentsUnavailable?: boolean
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

type Submission = { requestId: string; conversationId?: string; expectedTurns: number; text: string; documents?: DocumentSelection; expectedDocumentIds?: string[] }

export function useConversationState(syncRevision?: number, reader?: string | null) {
  const [items, setItems] = useState<ConversationSummary[]>([])
  const [selected, setSelected] = useState<Conversation | null>(null)
  const documents = useHomeDocuments(selected?.documents ?? [])
  const resetDocuments = documents.reset
  const [busy, setBusy] = useState(false)
  const [sendingHosted, setSendingHosted] = useState(false)
  const hostedRetry = useRef<(HostedChoice & { text: string; requestId: string }) | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [historyError, setHistoryError] = useState('')
  const inFlight = useRef(false)
  const activeDocumentRequest = useRef<AbortController | null>(null)
  const [canCancelDocument, setCanCancelDocument] = useState(false)
  const readVersion = useRef(0)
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
    resetDocuments()
    setSelected(null)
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
  }, [resetDocuments])

  const clear = useCallback(() => {
    generation.current++
    activeDocumentRequest.current?.abort()
    retry.current = null
    resetDocuments()
    setSelected(null)
    setLoading(false)
    setError('')
  }, [resetDocuments])

  const previousReader = useRef(reader)
  useEffect(() => {
    if (previousReader.current !== reader) {
      previousReader.current = reader
      hostedRetry.current = null
      clear()
    }
  }, [clear, reader])

  const selectedId = selected?.id
  const watchDocuments = Boolean(selected?.documents?.length || selected?.documentsUnavailable
    || selected?.turns.some(turn => turn.documentGrounded))
  const processingLinked = Boolean(selected?.documents?.some(item => item.status === 'processing'))
  useEffect(() => {
    if (!selectedId || !watchDocuments || busy || loading) return
    const controller = new AbortController()
    const ticket = generation.current
    const refresh = () => {
      const version = ++readVersion.current
      void request<Conversation>(`/api/conversations/${encodeURIComponent(selectedId)}`, {
        signal: controller.signal, cache: 'no-store',
      }).then(thread => {
        if (!controller.signal.aborted && version === readVersion.current
          && ticket === generation.current && !inFlight.current) setSelected(thread)
      }).catch(() => { /* Keep the open thread available during a transient sync failure. */ })
    }
    refresh()
    const timer = processingLinked ? window.setInterval(refresh, 2500) : undefined
    return () => { controller.abort(); window.clearInterval(timer) }
  }, [selectedId, watchDocuments, syncRevision, busy, loading, processingLinked])

  function documentSelection(): DocumentSelection {
    return { projectId: documents.scope || null, documentIds: documents.visible.map(item => item.id) }
  }

  async function saveDocuments() {
    if (!selected || inFlight.current || loading || documents.busy || documents.uploads.length) return false
    const ticket = generation.current
    inFlight.current = true
    readVersion.current++
    setBusy(true)
    setError('')
    try {
      const thread = await request<Conversation>(`/api/conversations/${encodeURIComponent(selected.id)}/documents`, {
        method: 'PUT', redirect: 'error', cache: 'no-store',
        body: JSON.stringify({
          ...documentSelection(),
          expectedDocumentIds: selected.documentsUnavailable ? undefined : selected.documents?.map(item => item.id) ?? [],
        }),
      })
      if (ticket !== generation.current) return false
      setSelected(thread)
      resetDocuments()
      return true
    } catch (caught) {
      if (ticket === generation.current) setError(caught instanceof ApiError ? caught.message : 'Could not save the attachments. Try again.')
      return false
    } finally {
      inFlight.current = false
      setBusy(false)
    }
  }

  async function send(text: string, hosted?: HostedChoice) {
    if (inFlight.current || loading || documents.busy || documents.uploads.length
      || selected?.documentsUnavailable || (hosted && (selected || documents.visible.length || !hosted.actorId))) return false
    if (documents.visible.some(item => item.status !== 'ready' && item.status !== 'partial')) return false
    if (documents.changed && !documents.visible.length) return false
    const ticket = generation.current
    inFlight.current = true
    readVersion.current++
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
        const selection = documents.visible.length ? documentSelection() : undefined
        const expectedDocumentIds = selection ? selected?.documents?.map(item => item.id) ?? [] : undefined
        const previous = retry.current
        const submission = previous?.text === text && previous.conversationId === conversationId
          && previous.expectedTurns === expectedTurns
          && JSON.stringify(previous.documents) === JSON.stringify(selection)
          && JSON.stringify(previous.expectedDocumentIds) === JSON.stringify(expectedDocumentIds)
          ? previous : { requestId: crypto.randomUUID(), conversationId, expectedTurns, text, ...(selection ? { documents: selection, expectedDocumentIds } : {}) }
        retry.current = submission
        if (selection) {
          const controller = new AbortController()
          activeDocumentRequest.current = controller
          setCanCancelDocument(true)
          thread = await request<Conversation>('/api/conversations/turns', {
            method: 'POST', body: JSON.stringify(submission), signal: controller.signal,
            redirect: 'error', cache: 'no-store',
          })
        } else {
          thread = await post<Conversation>('/api/conversations/turns', submission)
        }
      }
      historyGeneration.current++
      setItems(rows => [thread, ...rows.filter(row => row.id !== thread.id)].slice(0, 50))
      if (ticket === generation.current) {
        setSelected(thread)
        resetDocuments()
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
        if (activeDocumentRequest.current?.signal.aborted) {
          retry.current = null
          setError('The document request was cancelled. Local inference capacity may need time to clear.')
          void refresh()
          return false
        }
        if (caught instanceof ApiError && caught.code !== 'CHAT_BUSY') retry.current = null
        setError(caught instanceof ApiError ? caught.message : 'Could not reach Jarvis. Check the local API and send the same message to retry.')
      }
      return false
    } finally {
      inFlight.current = false
      setSendingHosted(false)
      activeDocumentRequest.current = null
      setCanCancelDocument(false)
      setBusy(false)
    }
  }

  const cancelDocument = () => activeDocumentRequest.current?.abort()
  return { canCancelDocument, cancelDocument, items, selected, busy, sendingHosted, loading, error, historyError, refresh, open, clear, send, documents, saveDocuments }
}
