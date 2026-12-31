import type { LiveScreeningSummary } from './screeningBenchmark'

export interface Activity {
  source: 'native_execution' | 'manual_test'
  window_days: 1 | 7
  recorded: number
  succeeded: number
  failed: number
  unsettled: number
  reported_input_tokens: number | null
  reported_output_tokens: number | null
  estimated_input_tokens: number | null
  estimated_output_tokens: number | null
  recorded_input_tokens: number | null
  recorded_output_tokens: number | null
  mean_latency_ms: number | null
  latency_samples: number
  last_success_at: string | null
  last_failure_at: string | null
  last_rate_limit_at: string | null
}

export interface ModelPoolEntry {
  provider: string
  integration: string | null
  model: string
  kind: 'local' | 'hosted' | 'unknown'
  configured: boolean
  discovered: boolean
  authenticated_catalog: boolean | null
  catalog_state: string | null
  catalog_checked_at: string | null
  catalog_available: boolean | null
  profile_state: string | null
  enabled: boolean | null
  configured_capabilities: string[]
  adapter_capabilities: string[]
  screened_roles: string[]
  screening_passed_at: string | null
  screening_quality_percent: number | null
  latest_live_benchmark?: LiveScreeningSummary | null
  route_state: 'registered' | 'configured' | 'excluded' | 'unknown'
  route_reason: string
  activity: Activity[]
}

export interface ModelPoolView {
  observed_at: string
  entries: ModelPoolEntry[]
  native_unattributed: Activity[] | null
}
