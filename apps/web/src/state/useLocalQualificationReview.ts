import { useState } from 'react'
import { request } from '../api/client'

interface QualificationRole {
  role: 'planner' | 'coding'
  qualification: string
  score: number | null
  meets_current_policy: boolean
  p95_latency_ms: number | null
  input_tokens: number | null
  output_tokens: number | null
  approval: 'scheduler_pin' | 'planner_policy_required' | 'development_admission_required'
}

interface QualificationReview {
  profile_sha256: string
  provider: string
  model: string
  model_digest: string
  evaluated_at: string
  suite_version: string
  policy_version: string
  roles: QualificationRole[]
}

export function useLocalQualificationReview(actorId: string) {
  const [result, setResult] = useState<QualificationReview[]>([])
  async function review(digest: string) {
    const data = await request<QualificationReview>('/api/local-model-qualification/' + encodeURIComponent(digest), {
      headers: { 'X-Jarvis-Actor-Id': actorId },
    })
    setResult(previous => [data, ...previous.filter(profile => profile.profile_sha256 !== data.profile_sha256)].slice(0, 4))
  }
  return { result, review }
}
