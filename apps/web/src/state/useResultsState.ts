import { useCallback, useRef, useState } from 'react'
import { ApiError, request, requestText } from '../api/client'
import type { ResultReviewItem, ReviewCommand, ReviewDecision, ReviewedArtifact, ReviewReceipt } from '../types/results'
import type { ModelExecution, PlanningResult } from '../types/runtime'

function denied(cause: unknown) {
  return cause instanceof ApiError && (cause.status === 401 || cause.status === 403)
}

const storageKey = 'jarvis.result-review.pending.v1'
function restored(): ReviewCommand | null {
  try {
    const value: unknown = JSON.parse(sessionStorage.getItem(storageKey) ?? 'null')
    if (!value || typeof value !== 'object') return null
    const item = value as Record<string, unknown>
    const fields = ['run_id', 'command_id', 'timestamp', 'actor_reference', 'execution_id', 'expected_result_hash', 'expected_checkpoint_id', 'expected_task_updated_at', 'decision', 'reason']
    if (item.command_type !== 'review_result' || fields.some(key => typeof item[key] !== 'string' || (item[key] as string).length > 2000) || !Number.isSafeInteger(item.expected_run_version) || !['accept', 'reject', 'request_changes'].includes(String(item.decision))) return null
    if ((item.decision === 'request_changes') !== (typeof item.revised_request === 'string')) return null
    if (item.development_request !== undefined && (
      item.decision !== 'accept' || typeof item.development_request !== 'string'
      || item.development_request.trim().length < 3 || item.development_request.length > 2000
    )) return null
    return item as unknown as ReviewCommand
  } catch { return null }
}

export function useResultsState() {
  const [actorId, setActorId] = useState<string | null>(null)
  const [reviewerScope, setReviewerScope] = useState<{ actorId: string; revision: number } | null>(null)
  const [items, setItems] = useState<ResultReviewItem[]>([])
  const [artifacts, setArtifacts] = useState<ReviewedArtifact[]>([])
  const [previews, setPreviews] = useState<Record<string, PlanningResult>>({})
  const [taskExecutions, setTaskExecutions] = useState<Record<string, ModelExecution[]>>({})
  const [taskErrors, setTaskErrors] = useState<Record<string, string>>({})
  const artifactReads = useRef(new Map<string, symbol>())
  const taskReads = useRef(new Map<string, symbol>())
  const [pending, setPending] = useState(restored)
  const captured = useRef(pending)
  const [receipt, setReceipt] = useState<ReviewReceipt | null>(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  const [scope, setScope] = useState<number | null>(null)
  const [operatorMissing, setOperatorMissing] = useState(false)
  const loaded = scope !== null
  const [busy, setBusy] = useState(false)
  const inflight = useRef(false)
  const generation = useRef(0)

  const resetDiscovery = useCallback(() => {
    generation.current += 1
    setScope(null)
    setLoading(false)
    artifactReads.current.clear()
    setActorId(null)
    setOperatorMissing(false)
    setItems([])
    setArtifacts([])
    setPreviews({})
    setTaskExecutions({})
    taskReads.current.clear()
    setTaskErrors({})
  }, [])

  const clearReviewer = useCallback(() => {
    resetDiscovery()
    setReviewerScope(null)
  }, [resetDiscovery])

  const discover = useCallback(async (denied?: { taskId: string; actorId: string }) => {
    if (denied) clearReviewer()
    else resetDiscovery()
    const current = generation.current
    setLoading(true)
    try {
      const operator = await request<{ actorId: string } | null>('/api/results/operator')
      if (current !== generation.current) return
      if (operator === null) { setReviewerScope(null); setOperatorMissing(true); setError(''); return }
      if (!operator || typeof operator.actorId !== 'string' || !operator.actorId.trim()) throw new Error('Reviewer discovery is unavailable')
      // This scope is only a render key. Existing result reads and writes still
      // require the freshly discovered actor and matching generation.
      setReviewerScope(previous => previous?.actorId === operator.actorId ? previous : null)
      const headers = { 'X-Jarvis-Actor-Id': operator.actorId }
      const [reviews, library] = await Promise.all([request<ResultReviewItem[]>('/api/results/reviews', { headers }), request<ReviewedArtifact[]>('/api/results/artifacts', { headers })])
      if (current === generation.current) {
        if (!Array.isArray(reviews) || !Array.isArray(library)) throw new Error('Saved results are unavailable')
        if (denied?.actorId === operator.actorId) {
          setTaskErrors({ [denied.taskId]: 'Saved output is unavailable for this task.' })
        }
        setReviewerScope({ actorId: operator.actorId, revision: current })
        setActorId(operator.actorId); setItems(reviews); setArtifacts(library); setScope(current); setError('')
      }
    } catch (caught) {
      if (current === generation.current) { setReviewerScope(null); setActorId(null); setItems([]); setArtifacts([]); setError(caught instanceof Error ? caught.message : 'Saved results are unavailable') }
    } finally { if (current === generation.current) setLoading(false) }
  }, [clearReviewer, resetDiscovery])

  const refresh = useCallback(() => discover(), [discover])

  const setup = useCallback(async () => {
    if (inflight.current) return
    inflight.current = true; setBusy(true); setError('')
    try {
      await request('/api/results/operator/setup', { method: 'POST', body: JSON.stringify({ confirmation: 'enable_local_result_review' }) })
      await refresh()
    } catch (caught) { setError(caught instanceof Error ? caught.message : 'Could not enable local result review') }
    finally { inflight.current = false; setBusy(false) }
  }, [refresh])

  const send = useCallback(async (command: ReviewCommand, retrying = false) => {
    if (inflight.current) throw new Error('A review decision is already pending')
    inflight.current = true; setBusy(true); setError('')
    try {
      const result = await request<ReviewReceipt>(`/api/results/executions/${encodeURIComponent(command.execution_id)}/review`, { method: 'POST', headers: { 'X-Jarvis-Actor-Id': command.actor_reference }, body: JSON.stringify(command) })
      setReceipt(result)
      sessionStorage.removeItem(storageKey)
      captured.current = null; setPending(null)
      await refresh()
      return result
    } catch (caught) {
      // A denial invalidates cached output even if discovery overlapped this
      // decision. When retrying it cannot settle the original uncertain POST.
      if (denied(caught)) {
        clearReviewer()
        setReceipt(null)
      }
      if (caught instanceof ApiError && caught.status >= 400 && caught.status < 500
        && caught.status !== 423 && !(retrying && denied(caught))) {
        sessionStorage.removeItem(storageKey); captured.current = null; setPending(null)
      }
      setError(caught instanceof Error ? caught.message : 'Decision acknowledgement was not confirmed')
      throw caught
    } finally { inflight.current = false; setBusy(false) }
  }, [refresh, clearReviewer])

  const decide = useCallback(async (item: ResultReviewItem, decision: ReviewDecision, reason: string, revisedRequest?: string, developmentRequest?: string) => {
    if (captured.current || inflight.current) throw new Error('Resolve the captured decision before starting another review')
    if (!actorId || scope !== generation.current || !item.execution.resultHash) throw new Error('Refresh reviewer and saved result before deciding')
    const command: ReviewCommand = { command_type: 'review_result', run_id: item.execution.runtimeRunId, command_id: `review-${crypto.randomUUID()}`, timestamp: new Date().toISOString(), actor_reference: actorId, expected_run_version: item.runVersion, execution_id: item.execution.executionId, expected_result_hash: item.execution.resultHash, expected_checkpoint_id: item.checkpointId, expected_task_updated_at: item.taskUpdatedAt, decision, reason, ...(decision === 'request_changes' ? { revised_request: revisedRequest } : {}), ...(developmentRequest !== undefined ? { development_request: developmentRequest } : {}) }
    try { sessionStorage.setItem(storageKey, JSON.stringify(command)) }
    catch { setError('Browser recovery storage is unavailable. The review decision was not sent.'); throw new Error('Review recovery storage is unavailable') }
    captured.current = command; setPending(command)
    return send(command)
  }, [actorId, scope, send])

  const retry = useCallback(async () => {
    if (!captured.current) throw new Error('No captured decision to retry')
    if (!actorId || actorId !== captured.current.actor_reference || scope !== generation.current) {
      throw new Error('Refresh results with the original reviewer before retrying')
    }
    return send(captured.current, true)
  }, [actorId, scope, send])

  const artifactText = useCallback(async (artifact: ReviewedArtifact) => {
    if (!actorId || scope !== generation.current) throw new Error('Refresh local result review first')
    const text = await requestText(`/api/results/artifacts/${encodeURIComponent(artifact.id)}/content`, { headers: { 'X-Jarvis-Actor-Id': actorId } })
    const hash = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text))
    const digest = [...new Uint8Array(hash)].map(value => value.toString(16).padStart(2, '0')).join('')
    if (scope !== generation.current) throw new Error('Reviewer changed')
    if (digest !== artifact.resultHash) throw new Error('Result artifact hash did not match its saved evidence')
    return text
  }, [actorId, scope])
  const readArtifact = useCallback(async (artifact: ReviewedArtifact, mode: 'preview' | 'download') => {
    if (!actorId || scope !== generation.current) return
    const read = Symbol()
    artifactReads.current.set(artifact.id, read)
    const current = () => scope === generation.current && artifactReads.current.get(artifact.id) === read
    try {
      const text = await artifactText(artifact)
      if (!current()) return
      if (mode === 'preview') {
        const value = JSON.parse(text) as PlanningResult
        setPreviews(previous => ({ ...previous, [artifact.id]: value }))
        setError('')
        return
      }
      const url = URL.createObjectURL(new Blob([text], { type: 'application/json' }))
      const link = document.createElement('a'); link.href = url; link.download = `${artifact.id}.json`; link.click()
      window.setTimeout(() => URL.revokeObjectURL(url), 1000)
    } catch (caught) {
      if (scope !== generation.current) return
      if (denied(caught)) {
        // Even an older read can report that this reviewer's access was
        // withdrawn. Avoid automatic retries until explicit rediscovery.
        clearReviewer()
      } else if (current()) {
        setPreviews(previous => {
          const next = { ...previous }
          delete next[artifact.id]
          return next
        })
      } else return
      setError(caught instanceof Error ? caught.message : 'Result artifact unavailable')
    } finally {
      if (current()) artifactReads.current.delete(artifact.id)
    }
  }, [actorId, artifactText, clearReviewer, scope])
  const preview = useCallback((artifact: ReviewedArtifact) => readArtifact(artifact, 'preview'), [readArtifact])
  const download = useCallback((artifact: ReviewedArtifact) => readArtifact(artifact, 'download'), [readArtifact])
  const loadTask = useCallback(async (taskId: string) => {
    if (!actorId || scope !== generation.current) return
    const read = Symbol()
    taskReads.current.set(taskId, read)
    const current = () => scope === generation.current && taskReads.current.get(taskId) === read
    setTaskExecutions(previous => ({ ...previous, [taskId]: [] }))
    try {
      const executions = await request<ModelExecution[]>('/api/results/tasks/' + encodeURIComponent(taskId) + '/executions', { headers: { 'X-Jarvis-Actor-Id': actorId } })
      if (!current()) return
      if (!Array.isArray(executions)) throw new Error('Invalid saved output')
      setTaskExecutions(previous => ({ ...previous, [taskId]: executions }))
      setTaskErrors(previous => ({ ...previous, [taskId]: '' }))
    } catch (caught) {
      if (scope !== generation.current) return
      if (denied(caught)) {
        // A denied task can also signal reviewer suspension. Drop the old
        // generation and check both collections before displaying anything.
        await discover({ taskId, actorId })
      } else if (current()) {
        setTaskErrors(previous => ({ ...previous, [taskId]: 'Saved output is unavailable for this task.' }))
      }
    } finally {
      if (current()) taskReads.current.delete(taskId)
    }
  }, [actorId, scope, discover])
  const visiblePending = actorId && pending?.actor_reference === actorId ? pending : null
  const awaitingReviewer = Boolean(pending && !visiblePending)
  return { actorId, reviewerScope, operatorMissing, items, artifacts, loaded, previews, taskExecutions, taskErrors,
    invalidate: clearReviewer, pending: visiblePending, awaitingReviewer, receipt: actorId && receipt?.actorId === actorId ? receipt : null, busy, loading, error, refresh, setup, decide, retry, preview, download, loadTask }
}
