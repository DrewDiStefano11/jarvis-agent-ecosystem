export const screeningCategories = ['coding', 'debugging', 'reasoning', 'planning', 'instruction_following', 'trust_boundary'] as const
export const screeningModels = ['reference-fixture', 'mixed-fixture', 'format-fixture'] as const
export const screeningDifficulties = ['easy', 'intermediate', 'difficult'] as const

export interface ScreeningConfig {
  models: [typeof screeningModels[number], typeof screeningModels[number]]
  categories: Array<typeof screeningCategories[number]>
  difficulty: typeof screeningDifficulties[number] | null
  repetitions: number
  maximum_attempts: number
  paid_ceiling_usd: 0
}

export interface ScreeningRunSummary {
  run_id: string
  dataset_version: string
  scoring_version: string
  created_at: string
  config: ScreeningConfig
  quality_percent: Partial<Record<typeof screeningModels[number], number | null>>
}

export interface ScreeningComparison {
  run_id: string
  dataset_version: string
  scoring_version: string
  source: 'fixture'
  mode: 'model_only'
  provider_requests: 0
  created_at: string
  config: ScreeningConfig
  tasks: Array<{
    id: string
    category: typeof screeningCategories[number]
    difficulty: typeof screeningDifficulties[number]
    title: string
    prompt: string
    instructions: string
    scoring: string
    maximum_output_tokens: number
    timeout_seconds: number
  }>
  results: Array<{
    model: typeof screeningModels[number]
    quality_percent: number | null
    successful_responses: number
    failed_responses: number
    tasks: Array<{
      task_id: string
      quality_percent: number | null
      attempts: Array<{
        repetition: number
        response: string | null
        result: string
        checks: Array<{ name: string; passed: boolean; detail: string }>
      }>
    }>
  }>
}


export interface LiveScreeningSummary {
  run_id: string
  provider_name: string
  integration: 'groq' | 'gemini' | 'openrouter' | 'cloudflare' | 'kilo' | 'typhoon' | 'cohere' | 'aihubmix' | 'sambanova'
  model: string
  dataset_version: string
  scoring_version: string
  started_at: string
  finished_at: string | null
  status: 'running' | 'completed' | 'partial' | 'interrupted'
  quality_percent: number | null
}

type ModelResult = ScreeningComparison['results'][number]
type TaskResult = ModelResult['tasks'][number]
type LiveAttempt = TaskResult['attempts'][number] & {
  latency_ms: number | null
  input_tokens: number | null
  output_tokens: number | null
  usage_quality?: 'exact' | 'estimated' | 'unknown' | null
}

export interface LiveScreeningApprovalProposal {
  plan: {
    run_id: string
    provider_name: string
    model: string
    endpoint: string
    dataset_version: string
    scoring_version: string
    expires_at: string
    maximum_requests: number
    maximum_output_tokens_per_request: number
    timeout_seconds_per_request: number
    concurrency: number
    paid_ceiling_usd: 0
    requests: Record<string, unknown>[]
  }
  plan_hash: string
}

export const liveScreeningDataset = 'jarvis-screening/2'
export const geminiJsonDiagnosticDataset = 'jarvis-gemini-json-diagnostic/1'
export const geminiJsonDiagnosticModel = 'gemini-3.5-flash-lite'
export const groqReasoningDiagnosticDataset = 'jarvis-groq-low-reasoning/1'
export const groqReasoningDiagnosticModel = 'openai/gpt-oss-120b'

export interface LiveScreeningEvidenceInput {
  dataset_version?: typeof geminiJsonDiagnosticDataset | typeof groqReasoningDiagnosticDataset
  provider_name: string
  expected_revision: number
  evidence: Record<string, unknown>
  openrouter_byok_disabled?: true
  paid_ceiling_usd: 0
}

export interface LiveScreeningRecord {
  summary: LiveScreeningSummary
  report: {
    plan: {
      paid_ceiling_usd: 0
      maximum_requests: number
      maximum_output_tokens_per_request: number
      timeout_seconds_per_request: number
    }
    plan_hash: string
    source: 'provider'
    mode: 'model_only'
    started_at: string
    tasks: ScreeningComparison['tasks']
    result: Omit<ModelResult, 'model' | 'tasks'> & {
      model: string
      tasks: Array<Omit<TaskResult, 'attempts'> & { attempts: LiveAttempt[] }>
    }
    failure_categories: Partial<Record<string, string>>
  } | null
}

export type ManualModelTestProposal = {
  plan: Omit<LiveScreeningApprovalProposal['plan'], 'requests' | 'dataset_version' | 'scoring_version'>
  plan_hash: string
}

export const maxLiveScreeningComparisonRuns = 4

export interface ManualModelTestSummary {
  run_id: string
  provider_name: string
  integration: string
  model: string
  started_at: string
  finished_at: string | null
  status: 'running' | 'completed' | 'failed' | 'interrupted'
  measurement: Omit<ManualModelTestResult, 'provider_name' | 'model' | 'response'> | null
}

export interface ManualModelTestResult {
  provider_name: string
  model: string
  response: string | null
  latency_ms: number
  input_tokens: number | null
  output_tokens: number | null
  usage_quality: string
  error_category: string | null
}
