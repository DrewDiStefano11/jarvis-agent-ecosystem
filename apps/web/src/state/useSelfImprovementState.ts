import { useCallback, useEffect, useState } from 'react'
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
  baselines: SelfImprovementAnalysis[]
  backlog: ImprovementBacklogItem[]
  candidates: ImprovementCandidate[]
  schedule: ImprovementScheduleStatus | null
  refresh: () => Promise<void>
}

export function useSelfImprovementState(actorId?: string): SelfImprovementState {
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [authorized, setAuthorized] = useState(false)
  const [baselines, setBaselines] = useState<SelfImprovementAnalysis[]>([])
  const [backlog, setBacklog] = useState<ImprovementBacklogItem[]>([])
  const [candidates, setCandidates] = useState<ImprovementCandidate[]>([])
  const [schedule, setSchedule] = useState<ImprovementScheduleStatus | null>(null)

  const refresh = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const nextBaselines = await request<SelfImprovementAnalysis[]>('/api/self-improvement/baselines?limit=10')
      setBaselines(Array.isArray(nextBaselines) ? nextBaselines : [])

      if (!actorId) {
        setAuthorized(false)
        setBacklog([])
        setCandidates([])
        setSchedule(null)
        return
      }

      const headers = { 'X-Jarvis-Actor-Id': actorId }
      const [backlogRes, candidatesRes, scheduleRes] = await Promise.allSettled([
        request<ImprovementBacklogItem[]>('/api/self-improvement/backlog?limit=20', { headers }),
        request<ImprovementCandidate[]>('/api/self-improvement/candidates?limit=20', { headers }),
        request<ImprovementScheduleStatus>('/api/self-improvement/schedule', { headers }),
      ])

      const anySuccess =
        backlogRes.status === 'fulfilled' ||
        candidatesRes.status === 'fulfilled' ||
        scheduleRes.status === 'fulfilled'
      setAuthorized(anySuccess)
      setBacklog(backlogRes.status === 'fulfilled' && Array.isArray(backlogRes.value) ? backlogRes.value : [])
      setCandidates(candidatesRes.status === 'fulfilled' && Array.isArray(candidatesRes.value) ? candidatesRes.value : [])
      setSchedule(scheduleRes.status === 'fulfilled' ? scheduleRes.value : null)
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : 'Self-improvement records unavailable')
    } finally {
      setLoading(false)
    }
  }, [actorId])

  useEffect(() => {
    let active = true
    Promise.resolve().then(() => {
      if (active) void refresh()
    })
    return () => { active = false }
  }, [refresh])

  return { loading, error, authorized, baselines, backlog, candidates, schedule, refresh }
}
