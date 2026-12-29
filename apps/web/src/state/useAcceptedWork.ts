import { useEffect, useRef, useState } from 'react'
import { ApiError, request } from '../api/client'

interface Reference {
  artifactId: string
  sourceTaskId: string
  reviewId: string
  executionId: string
  resultHash: string
}

interface Selection {
  projectId: string | null
  references: Reference[]
}

interface Answer {
  reply: string
  model: string
  references: Reference[]
}

export function useAcceptedWork(conversationId: string, actorId: string) {
  const path = '/api/personal-memory/conversations/' + encodeURIComponent(conversationId) + '/accepted-work'
  const [selection, setSelection] = useState<Selection | null>(null)
  const [answer, setAnswer] = useState<Answer | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(true)
  const active = useRef<AbortController | null>(null)

  useEffect(() => {
    const controller = new AbortController()
    active.current = controller
    void request<Selection>(path, {
      signal: controller.signal, cache: 'no-store', headers: { 'X-Jarvis-Actor-Id': actorId },
    }).then(
      value => { if (!controller.signal.aborted) setSelection(value) },
      cause => { if (!controller.signal.aborted) setError(cause.message) },
    ).finally(() => {
      if (!controller.signal.aborted) setBusy(false)
    })
    return () => { active.current?.abort() }
  }, [path, actorId])

  async function update<T>(suffix: string, method: 'PUT' | 'POST', body: object, apply: (value: T) => void) {
    if (busy) return
    const controller = new AbortController()
    active.current = controller
    setBusy(true)
    setError('')
    setAnswer(null)
    try {
      const value = await request<T>(path + suffix, {
        method, body: JSON.stringify(body), signal: controller.signal, cache: 'no-store',
        headers: { 'X-Jarvis-Actor-Id': actorId },
      })
      if (!controller.signal.aborted) apply(value)
    } catch (cause) {
      if (!controller.signal.aborted) {
        if (cause instanceof ApiError && [403, 404, 409].includes(cause.status)) setSelection(null)
        setError(cause instanceof Error ? cause.message : 'Accepted work is unavailable.')
      }
    } finally {
      if (!controller.signal.aborted) setBusy(false)
    }
  }

  const save = (artifactIds: string[]) => update<Selection>('', 'PUT', { artifactIds }, setSelection)
  const ask = (text: string) => update<Answer>('/answer', 'POST', {
    text, artifactIds: selection?.references.map(reference => reference.artifactId) ?? [],
  }, setAnswer)
  return { selection, answer, busy, error, save, ask }
}
