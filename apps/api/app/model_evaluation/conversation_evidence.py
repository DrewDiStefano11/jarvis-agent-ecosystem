"""Conversation-specific projections of the existing runner's evaluation evidence."""

from __future__ import annotations

from collections import Counter
from enum import StrEnum

from pydantic import BaseModel, ConfigDict

from app.model_evaluation.cases import EvaluationCase
from app.model_evaluation.conversation_cases import DATASET_VERSION, dataset_digest
from app.model_evaluation.runner import (
    EvalFailureCode,
    EvaluationReport,
    build_request,
)
from app.model_providers.contracts import UsageQuality


class Outcome(StrEnum):
    PASS = "passed"
    FAIL = "failed_answer"
    ERROR = "error"
    INCOMPLETE = "incomplete"
    SKIPPED = "skipped"
    REVIEW = "needs_review"


class CriterionEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    dimension: str
    passed: bool


class ConversationAttempt(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    repetition: int
    repair: bool
    code: EvalFailureCode
    original_code: EvalFailureCode | None
    latency_ms: float
    input_tokens: int | None
    output_tokens: int | None
    usage_quality: UsageQuality | None
    output_chars: int
    criteria: tuple[CriterionEvidence, ...]


class ConversationCaseEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    case_id: str
    category: str
    outcome: Outcome
    message_count: int
    prompt_chars: int
    max_output_tokens: int | None
    review_rubric: tuple[str, ...]
    attempts: tuple[ConversationAttempt, ...]


class ConversationEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    dataset_version: str
    dataset_digest: str
    stopped_early: str | None
    temperature: float
    prefer_no_reasoning: bool
    installed_model_digest: str | None
    cases: tuple[ConversationCaseEvidence, ...]

    def categories(self) -> dict[str, dict[str, int]]:
        return {
            category: dict(
                Counter(case.outcome.value for case in self.cases if case.category == category)
            )
            for category in sorted({case.category for case in self.cases})
        }


def classify_outcome(
    codes: list[EvalFailureCode], repetitions: int, *, needs_review: bool
) -> Outcome:
    if not codes:
        return Outcome.SKIPPED
    if set(codes) & {EvalFailureCode.PROVIDER_ERROR, EvalFailureCode.TIMEOUT}:
        return Outcome.ERROR
    if len(codes) < repetitions or set(codes) & {
        EvalFailureCode.OUTPUT_TRUNCATED,
        EvalFailureCode.OUTPUT_TOO_LARGE,
    }:
        return Outcome.INCOMPLETE
    if any(code != EvalFailureCode.OK for code in codes):
        return Outcome.FAIL
    return Outcome.REVIEW if needs_review else Outcome.PASS


def project_conversation(
    report: EvaluationReport,
    dataset: tuple[EvaluationCase, ...],
    selected: tuple[EvaluationCase, ...],
    *,
    model_digest: str | None = None,
    interrupted_case: str | None = None,
) -> ConversationEvidence:
    if not selected:
        raise ValueError("conversation evaluation requires a selected case")
    evaluated = {case.case_id: case for case in report.cases}
    rows = []
    for scenario in selected:
        result = evaluated.get(scenario.case_id)
        attempts = result.attempts if result else []
        codes = [attempt.failure_code for attempt in attempts if not attempt.is_repair]
        outcome = classify_outcome(
            codes, report.repetitions, needs_review=bool(scenario.review_rubric)
        )
        if (
            scenario.case_id == interrupted_case
            or report.stopped_early == "local_model_manifest_changed_or_unavailable"
        ):
            outcome = Outcome.INCOMPLETE
        request = build_request(scenario, repetition=1, repair=False)
        rows.append(
            ConversationCaseEvidence(
                case_id=scenario.case_id,
                category=scenario.role.value,
                outcome=outcome,
                message_count=len(request.messages),
                prompt_chars=sum(len(message.content) for message in request.messages),
                max_output_tokens=request.max_output_tokens,
                review_rubric=scenario.review_rubric,
                attempts=tuple(
                    ConversationAttempt(
                        repetition=attempt.repetition,
                        repair=attempt.is_repair,
                        code=attempt.failure_code,
                        original_code=attempt.initial_failure_code,
                        latency_ms=attempt.latency_ms,
                        input_tokens=attempt.input_tokens,
                        output_tokens=attempt.output_tokens,
                        usage_quality=attempt.usage_quality,
                        output_chars=attempt.output_chars,
                        criteria=tuple(
                            CriterionEvidence(
                                name=item.name, dimension=item.category, passed=item.passed
                            )
                            for item in attempt.expectations
                        ),
                    )
                    for attempt in attempts
                ),
            )
        )
    configuration = build_request(selected[0], repetition=1, repair=False)
    return ConversationEvidence(
        dataset_version=DATASET_VERSION,
        dataset_digest=dataset_digest(dataset),
        stopped_early=report.stopped_early,
        temperature=configuration.temperature,
        prefer_no_reasoning=configuration.prefer_no_reasoning,
        installed_model_digest=model_digest,
        cases=tuple(rows),
    )
