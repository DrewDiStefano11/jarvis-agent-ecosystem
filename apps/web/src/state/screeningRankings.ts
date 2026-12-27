import type { LiveScreeningRecord, ScreeningComparison } from './screeningBenchmark'

type Task = ScreeningComparison['tasks'][number]
type TaskScore = ScreeningComparison['results'][number]['tasks'][number]
type Category = Task['category'] | 'code_review' | 'long_context' | 'agentic_development'
type Metric = Category | 'overall' | 'response_rate' | 'speed'

export const screeningRubricVersion = 'jarvis-role-screening/1'
export const screeningMetricLabels: Record<Metric, string> = {
  planning: 'Planning', reasoning: 'Reasoning', coding: 'Coding', debugging: 'Debugging',
  instruction_following: 'Instruction following', trust_boundary: 'Trust boundary', code_review: 'Code review',
  long_context: 'Long-context comprehension', agentic_development: 'Agentic development',
  overall: 'Overall quality', response_rate: 'Response rate', speed: 'Response speed',
}

interface Criterion { metric: Metric; weight: number }

export const screeningRoles: Array<{ id: string; label: string; criteria: Criterion[] }> = [
  { id: 'planner', label: 'Planning agent', criteria: [{ metric: 'planning', weight: 65 }, { metric: 'reasoning', weight: 35 }] },
  { id: 'coder', label: 'Coding agent', criteria: [{ metric: 'coding', weight: 100 }] },
  { id: 'debugger', label: 'Debugging agent', criteria: [{ metric: 'debugging', weight: 100 }] },
  { id: 'reviewer', label: 'Review agent', criteria: [{ metric: 'code_review', weight: 100 }] },
  { id: 'researcher', label: 'Research agent', criteria: [{ metric: 'long_context', weight: 100 }] },
  { id: 'orchestrator', label: 'Orchestrator', criteria: [{ metric: 'instruction_following', weight: 65 }, { metric: 'planning', weight: 35 }] },
  { id: 'worker', label: 'Lightweight worker', criteria: [{ metric: 'overall', weight: 50 }, { metric: 'response_rate', weight: 30 }, { metric: 'speed', weight: 20 }] },
  { id: 'self_improver', label: 'Self-improvement agent', criteria: [{ metric: 'agentic_development', weight: 100 }] },
]

export interface ScreeningCandidate {
  runId: string
  provider: string
  model: string
  label: string
  completed: boolean
  speedTimeoutSeconds?: number
  metrics: Partial<Record<Metric, number>>
  taskIds: Partial<Record<Metric, string[]>>
}

export function percentile(samples: number[], quantile: number) {
  if (!samples.length) return null
  const sorted = [...samples].sort((a, b) => a - b)
  const position = (sorted.length - 1) * quantile
  const lower = Math.floor(position)
  return sorted[lower]! + (sorted[Math.ceil(position)]! - sorted[lower]!) * (position - lower)
}

function taskEvidence(tasks: Task[], results: TaskScore[]) {
  const scores = new Map(results.map(result => [result.task_id, result.quality_percent]))
  const groups = new Map<Category, Task[]>()
  for (const task of tasks) groups.set(task.category, [...(groups.get(task.category) ?? []), task])

  const metrics: ScreeningCandidate['metrics'] = {}
  const taskIds: ScreeningCandidate['taskIds'] = {}
  for (const [category, group] of groups) {
    const values = group.flatMap(task => {
      const value = scores.get(task.id)
      return value == null ? [] : [value]
    })
    if (values.length === group.length) {
      metrics[category] = values.reduce((total, value) => total + value, 0) / values.length
      taskIds[category] = group.map(task => task.id).sort()
    }
  }
  return { metrics, taskIds }
}

export function fixtureCandidates(comparison: ScreeningComparison, labels: Record<string, string>): ScreeningCandidate[] {
  return comparison.results.map(result => ({
    runId: comparison.run_id,
    provider: 'fixture',
    model: result.model,
    label: labels[result.model] ?? result.model,
    completed: result.quality_percent != null,
    ...taskEvidence(comparison.tasks, result.tasks),
  }))
}

export function liveCandidates(records: LiveScreeningRecord[]): ScreeningCandidate[] {
  return records.map(({ summary, report }) => {
    const evidence = taskEvidence(report?.tasks ?? [], report?.result.tasks ?? [])
    if (report) {
      const taskIds = report.tasks.map(task => task.id).sort()
      const timeout = report.plan.timeout_seconds_per_request * 1000
      const attempts = report.result.tasks.flatMap(task => task.attempts)
      const withinBudget = attempts.flatMap(attempt =>
        attempt.response !== null && attempt.latency_ms != null && timeout > 0
          ? [Math.max(0, 100 * (1 - attempt.latency_ms / timeout))]
          : [],
      )
      const { successful_responses: received, quality_percent: quality } = report.result
      evidence.metrics.response_rate = (100 * received) / report.plan.maximum_requests
      evidence.taskIds.response_rate = taskIds
      if (quality != null) {
        evidence.metrics.overall = quality
        evidence.taskIds.overall = taskIds
      }
      if (withinBudget.length === report.plan.maximum_requests) {
        evidence.metrics.speed = percentile(withinBudget, 0.5) ?? undefined
        evidence.taskIds.speed = taskIds
      }
    }
    return {
      runId: summary.run_id, provider: summary.integration, model: summary.model,
      label: summary.provider_name + ' / ' + summary.model, completed: summary.status === 'completed',
      speedTimeoutSeconds: report?.plan.timeout_seconds_per_request,
      ...evidence,
    }
  })
}

export type ScreeningWeightEdits = Partial<Record<string, Partial<Record<Metric, number>>>>

export function rankScreening(candidates: ScreeningCandidate[], edits: ScreeningWeightEdits) {
  return screeningRoles.map(role => {
    const criteria = role.criteria.map(({ metric, weight }) => ({
      metric, weight: edits[role.id]?.[metric] ?? weight,
    }))
    const weightTotal = criteria.reduce((total, item) => total + item.weight, 0)
    const incompatible = criteria.some(({ metric }) => {
      const measured = candidates.filter(candidate => candidate.completed && candidate.metrics[metric] != null)
      const signatures = new Set(measured.map(candidate =>
        JSON.stringify([candidate.taskIds[metric], metric === 'speed' ? candidate.speedTimeoutSeconds : null]),
      ))
      return signatures.size > 1
    })
    const rows = candidates.map(candidate => {
      const missing = criteria.filter(({ metric }) => candidate.metrics[metric] == null || !candidate.taskIds[metric]?.length).map(({ metric }) => metric)
      const measured = candidate.completed && missing.length === 0 && weightTotal > 0
      const score = measured ? Math.round(100 * criteria.reduce(
        (total, { metric, weight }) => total + candidate.metrics[metric]! * weight,
        0,
      ) / weightTotal) / 100 : null
      return { runId: candidate.runId, provider: candidate.provider, model: candidate.model, label: candidate.label,
        completed: candidate.completed, score, missing }
    })
    const comparable = !incompatible && rows.filter(row => row.score != null).length >= 2
    const ranked = rows.map(row => ({
      ...row,
      rank: row.score == null || !comparable ? null : 1 + rows.filter(other => other.score != null && other.score > row.score!).length,
    }))
    return { id: role.id, label: role.label, criteria, weightTotal, incompatible, candidates: ranked }
  })
}
