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

function sameReferences(left: Reference[], right: Reference[]) {
  return left.length === right.length && left.every((reference, index) => {
    const other = right[index]
    return other !== undefined && reference.artifactId === other.artifactId && reference.sourceTaskId === other.sourceTaskId
      && reference.reviewId === other.reviewId && reference.executionId === other.executionId
      && reference.resultHash === other.resultHash
  })
}

export function useAcceptedWork(conversationId: string, actorId: string, revision: number, refreshing: boolean) {
  const path = '/api/personal-memory/conversations/' + encodeURIComponent(conversationId) + '/accepted-work'
  const [selection, setSelection] = useState<Selection | null>(null)
  const [answer, setAnswer] = useState<Answer | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [verification, setVerification] = useState<{ revision: number; error: string } | null>(null)
  const active = useRef<AbortController | null>(null)
  const checking = refreshing || verification?.revision !== revision

  useEffect(() => () => active.current?.abort(), [])

  useEffect(() => {
    // Wait for any save or answer already under way. A refresh must neither
    // abort that operation nor restore a selection read before its save.
    if (!checking || refreshing || busy) return
    const controller = new AbortController()
    void request<Selection>(path, {
      signal: controller.signal, cache: 'no-store', headers: { 'X-Jarvis-Actor-Id': actorId },
    }).then(
      value => {
        if (controller.signal.aborted) return
        setSelection(previous => previous && previous.projectId === value.projectId
          && sameReferences(previous.references, value.references) ? previous : value)
        setAnswer(previous => previous && sameReferences(previous.references, value.references) ? previous : null)
        setVerification({ revision, error: '' })
      },
      cause => {
        if (controller.signal.aborted) return
        setSelection(null)
        setAnswer(null)
        setVerification({ revision, error: cause instanceof Error ? cause.message : 'Accepted work is unavailable.' })
      },
    )
    return () => controller.abort()
  }, [actorId, busy, checking, path, refreshing, revision])

  async function update<T>(suffix: string, method: 'PUT' | 'POST', body: object, apply: (value: T) => void) {
    if (busy || checking) return
    const controller = new AbortController()
    active.current = controller
    setBusy(true)
    setError('')
    setVerification({ revision, error: '' })
    setAnswer(null)
    try {
      const value = await request<T>(path + suffix, {
        method, body: JSON.stringify(body), signal: controller.signal, cache: 'no-store',
        headers: { 'X-Jarvis-Actor-Id': actorId },
      })
      if (!controller.signal.aborted) apply(value)
    } catch (cause) {
      if (!controller.signal.aborted) {
        if (cause instanceof ApiError && [401, 403, 404, 409].includes(cause.status)) setSelection(null)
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
  return { selection, answer, busy, checking, error: error || verification?.error, save, ask }
}
