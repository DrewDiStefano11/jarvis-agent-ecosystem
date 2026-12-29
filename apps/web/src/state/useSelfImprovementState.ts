import { useCallback, useEffect, useRef, useState } from 'react'
import { request } from '../api/client'

export interface SelfImprovementProposal {
  id: string
  baseline_id: string
  weakness_id: string
  category: string
  target_subsystem: string
  change_description: string
  expected_effect: string
  risk: 'low' | 'medium' | 'high'
  priority: 'critical' | 'high' | 'medium' | 'low'
  status: string
  experiment?: object | null
}

export interface SelfImprovementWeakness {
  id: string
  category: string
  stage: string
  role: string
  severity: 'critical' | 'high' | 'medium' | 'low'
  confidence: 'low' | 'medium' | 'high'
  actionable: boolean
  reason: string
}

export interface SelfImprovementAnalysis {
  baseline: {
    id: string
    created_at: string
    repo_sha: string
    sources?: ReadonlyArray<{ repo_sha: string; complete: boolean }>
    observations: Array<{ id: string; metric: string; actual: number | null; expected: number | null; measured: boolean; category: string }>
    missing_metrics: string[]
  }
  weaknesses: SelfImprovementWeakness[]
  proposals: SelfImprovementProposal[]
}

export interface ImprovementBacklogItem {
  entry: {
    id: string
    baseline_id: string
    proposal_id: string
    weakness_id: string
    task_id: string
    priority: 'critical' | 'high' | 'medium' | 'low'
    work_kind: 'gather_evidence' | 'prepare_experiment'
    selected_by: string
    selected_at: string
  }
  task_status: string
}

export interface ImprovementCandidate {
  baseline_id: string
  proposal_id: string
  weakness_id: string
  priority: 'critical' | 'high' | 'medium' | 'low'
  work_kind: 'gather_evidence' | 'prepare_experiment'
}

export interface ImprovementScheduleStatus {
  enabled: boolean
  auto_admit: boolean
  queue_planning?: boolean
  interval_seconds: number
  capture_id?: string | null
  window_end?: string | null
  refills?: ReadonlyArray<{ selection: { entry: { task_id: string } | null } }>
  maximum_active_tasks?: number
  maximum_review_pending_drafts?: number
  pending_refill?: { ordinal: number } | null
  admission_capacity?: {
    work_slots_used: number
    drafts_pending_review: number | null
    blocker: 'work_limit' | 'draft_limit' | null
  } | null
  result?: {
    capture_id: string
    baseline_id: string
    outcome: 'analyzed' | 'selected' | 'empty' | 'blocked'
    task_id?: string | null
  } | null
}

export interface SelfImprovementState {
  loading: boolean
  error: string | null
  authorized: boolean
  available?: { backlog: boolean; candidates: boolean }
  baselinesAvailable?: boolean
  observedAt?: string
  baselines: SelfImprovementAnalysis[]
  backlog: ImprovementBacklogItem[]
  candidates: ImprovementCandidate[]
  schedule: ImprovementScheduleStatus | null
  refresh: () => Promise<void>
}

export function useSelfImprovementState(actorId?: string, lastSync?: string | null, stale = false): SelfImprovementState {
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const sequence = useRef(0)
  const [snapshot, setSnapshot] = useState<{
    actor?: string
    sync?: string | null
    observedAt: string
  }>()
  const [available, setAvailable] = useState({ backlog: false, candidates: false })
  const [baselines, setBaselines] = useState<SelfImprovementAnalysis[]>([])
  const [backlog, setBacklog] = useState<ImprovementBacklogItem[]>([])
  const [candidates, setCandidates] = useState<ImprovementCandidate[]>([])
  const [schedule, setSchedule] = useState<ImprovementScheduleStatus | null>(null)

  const refresh = useCallback(async () => {
    const generation = ++sequence.current
    setSnapshot(undefined)
    if (stale) { setError(null); setLoading(false); return }
    setLoading(true)
    setError(null)
    try {
      const nextBaselines = await request<SelfImprovementAnalysis[]>('/api/self-improvement/baselines?limit=10')
      if (generation !== sequence.current) return
      if (!Array.isArray(nextBaselines)) throw new Error('Invalid baseline response')
      setBaselines(nextBaselines)

      if (!actorId) {
        setSnapshot({ actor: actorId, sync: lastSync, observedAt: new Date().toISOString() })
        setBacklog([])
        setCandidates([])
        setSchedule(null)
        return
      }

      const headers = { 'X-Jarvis-Actor-Id': actorId }
      const [backlogRes, candidatesRes, scheduleRes] = await Promise.allSettled([
        request<ImprovementBacklogItem[]>('/api/self-improvement/backlog?limit=20', { headers }),
        request<ImprovementCandidate[]>('/api/self-improvement/candidates?limit=20', { headers }),
        request<ImprovementScheduleStatus>('/api/self-improvement/schedule', { headers })
          .then(value => ({ value, receivedAt: new Date().toISOString() })),
      ])

      if (generation !== sequence.current) return
      setSnapshot({
        actor: actorId, sync: lastSync,
        observedAt: scheduleRes.status === 'fulfilled' ? scheduleRes.value.receivedAt : new Date().toISOString(),
      })
      setAvailable({
        backlog: backlogRes.status === 'fulfilled' && Array.isArray(backlogRes.value),
        candidates: candidatesRes.status === 'fulfilled' && Array.isArray(candidatesRes.value),
      })
      setBacklog(backlogRes.status === 'fulfilled' && Array.isArray(backlogRes.value) ? backlogRes.value : [])
      setCandidates(candidatesRes.status === 'fulfilled' && Array.isArray(candidatesRes.value) ? candidatesRes.value : [])
      setSchedule(scheduleRes.status === 'fulfilled' ? scheduleRes.value.value : null)
    } catch {
      if (generation !== sequence.current) return
      setSnapshot(undefined)
      setBaselines([])
      setBacklog([])
      setCandidates([])
      setSchedule(null)
      setAvailable({ backlog: false, candidates: false })
      setError('Self-improvement records unavailable')
    } finally {
      if (generation === sequence.current) setLoading(false)
    }
  }, [actorId, lastSync, stale])

  const invalidate = useCallback(() => { sequence.current++ }, [])
  useEffect(() => {
    let active = true
    Promise.resolve().then(() => {
      if (active) void refresh()
    })
    return () => { active = false; invalidate() }
  }, [refresh, invalidate])

  // A new actor or AppStore sync invalidates the old observation even
  // before the effect starts its requests. A failed refresh cannot revive it.
  const observed = !stale && snapshot !== undefined && snapshot.actor === actorId && snapshot.sync === lastSync
  const current = observed && Boolean(actorId)
  return {
    loading, error, refresh,
    baselines: observed ? baselines : [],
    baselinesAvailable: observed,
    observedAt: observed ? snapshot.observedAt : undefined,
    authorized: current && (available.backlog || available.candidates || schedule !== null),
    available: current ? available : { backlog: false, candidates: false },
    backlog: current ? backlog : [],
    candidates: current ? candidates : [],
    schedule: current ? schedule : null,
  }
}
