export const screeningCategories = ['coding', 'debugging', 'reasoning', 'planning', 'instruction_following'] as const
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
