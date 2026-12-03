import type { ToolStep } from './toolExecution'
export interface RuntimeIdentity {
  id: string
  display_name: string
  stable_key: string
  lifecycle_state: string
  operational_status: string
  is_enabled: boolean
  agent_type: string
  description: string
  version: number
}
export interface IdentityCapability { id: string; stable_key: string; display_name: string; description: string; is_enabled: boolean }
export interface IdentityRegistration { stable_key: string; display_name: string; description: string; agent_type: string }
export interface RuntimeRun {
  specification: { run_id: string; task_id: string; agent_id: string; requested_operation: string; autonomous_execution: { execution_type: string; context_assembly_id: string } | null }
  state: string
  version: number
  event_sequence_number: number
  created_at: string
  completed_at: string | null
  started_at: string | null
  last_heartbeat_at: string | null
  latest_checkpoint_id: string | null
  terminal_outcome: string | null
  recovery_status: string
  failure: { category: string; detail: string; timestamp: string; attempt_id: string | null } | null
  blocking_reason: { code: string; detail: string; timestamp: string; related_reference: string | null; resume_state: string } | null
  pause_reason: { code: string; detail: string; timestamp: string; requested_by: string | null; resume_state: string } | null
  attempt_count: number
  status_detail: string | null
  active_attempt_id: string | null
}
export interface RuntimePage { items: RuntimeRun[]; next_offset: number | null; total_count: number }
export interface PlanningResult {
  summary: string
  analysis: string
  recommendations: { title: string; description: string; priority: string }[]
  risks: { title: string; description: string; severity: string; mitigation: string }[]
  assumptions: string[]
  missingInformation: string[]
  requiresHumanReview: boolean
  steps?: ToolStep[]
}
export interface ModelExecution {
  executionId: string; runtimeRunId: string; runtimeAttemptId: string; taskId: string; targetAgentId: string
  workerId: string; stage: string; provider: string | null; model: string | null
  result: PlanningResult | null; failureCode: string | null; requestCount: number
  resultHash?: string | null
  createdAt: string; completedAt: string | null
}
export interface AutonomousStatus {
  inferenceMetrics?: {status:'available'|'unavailable';scope:'native_planning_review';windowStartedAt:string|null;observedAt:string|null;executionCount:number|null;completedExecutionCount:number|null;failedExecutionCount:number|null;recordedRequestCount:number|null;recordedInputTokens:number|null;recordedOutputTokens:number|null;unknownUsageExecutionCount:number|null;meanRecordedLatencyMs:number|null;latencyExecutionCount:number|null;successfulExecutionRate:number|null}
  enabled: boolean; modelExecutionMode: string; status: string; reasonCode: string | null
  workerActorId: string | null
  activeExecutionCount: number; queuedEligibleRuntimeCount: number; completedExecutionCount: number
  failedExecutionCount: number; reviewRequiredCount: number; providerReady: boolean
  lastWorkerHeartbeat: string | null; lastSuccessfulExecutionAt: string | null
}
