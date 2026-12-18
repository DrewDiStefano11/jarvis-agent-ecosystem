"""Public, allowlisted projection of the audited Groq smoke test."""

from datetime import datetime
from typing import Literal

from app.models.groq_acceptance import GroqSmokeMeasurement
from app.models.groq_capacity import GroqHeaderSnapshot, StrictRateModel


class GroqSmokeResult(StrictRateModel):
    id: str
    provider: Literal["groq"] = "groq"
    model: str
    dataset_version: Literal["groq-smoke/1"] = "groq-smoke/1"
    task_id: Literal["instruction-json-001"] = "instruction-json-001"
    category: Literal["instruction_following"] = "instruction_following"
    difficulty: Literal["easy"] = "easy"
    prompt_version: Literal["1"] = "1"
    scoring_version: Literal["1"] = "1"
    prompt: Literal['Return exactly the JSON object {"ok":true}.'] = (
        'Return exactly the JSON object {"ok":true}.'
    )
    mode: Literal["model_only"] = "model_only"
    temperature: Literal[0] = 0
    reasoning_effort: Literal["low"] = "low"
    maximum_output_tokens: Literal[512] = 512
    maximum_requests: Literal[1] = 1
    timeout_seconds: Literal[30] = 30
    paid_ceiling_usd: Literal[0] = 0
    created_at: datetime
    plan_hash: str
    policy_digest: str
    status: Literal["prepared", "approved", "dispatch_started", "succeeded", "failed", "uncertain"]
    result_code: str | None
    score: Literal[1] | None
    measurement: GroqSmokeMeasurement | None
    quota_observation: GroqHeaderSnapshot | None
