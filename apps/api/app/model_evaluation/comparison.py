"""Offline comparison of complete, compatible local benchmark artifacts."""

from __future__ import annotations

import math
import re
from collections import Counter
from pathlib import Path
from statistics import median
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from app.model_evaluation.cases import all_cases
from app.model_evaluation.conversation_evidence import (
    ConversationEvidence,
    Outcome,
    classify_outcome,
)
from app.model_evaluation.report import EVALUATION_SCHEMA_VERSION, EvaluationEvidence
from app.model_evaluation.runner import EvalFailureCode

MAX_ARTIFACTS = 8
MAX_ARTIFACT_BYTES = 1024 * 1024


class ComparisonError(ValueError):
    """An operator-selected artifact cannot participate in the comparison."""


class _BenchmarkBounds(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    max_calls: Annotated[int, Field(gt=0)]
    per_call_timeout_seconds: Annotated[float, Field(gt=0, allow_inf_nan=False)]
    max_output_chars: Annotated[int, Field(gt=0)]


def _read_artifact(path: Path) -> EvaluationEvidence:
    if not path.is_file():
        raise ComparisonError("an existing benchmark JSON file is required")
    with path.open("rb") as stream:
        content = stream.read(MAX_ARTIFACT_BYTES + 1)
    if len(content) > MAX_ARTIFACT_BYTES:
        raise ComparisonError("file exceeds the benchmark artifact size limit")
    evidence = EvaluationEvidence.model_validate_json(content, strict=True)
    if (
        "schema_version" not in evidence.model_fields_set
        or evidence.schema_version != EVALUATION_SCHEMA_VERSION
    ):
        raise ComparisonError("unsupported evaluation schema version")
    return evidence


def _summarize(evidence: EvaluationEvidence) -> dict:
    expected_cases = {case.case_id: case.role.value for case in all_cases()}
    if (
        len(evidence.cases) != len(expected_cases)
        or {case.case_id: case.role for case in evidence.cases} != expected_cases
    ):
        raise ComparisonError("benchmark case set or category is incomplete or incompatible")
    if evidence.repetitions < 1:
        raise ComparisonError("invalid benchmark repetition count")

    categories = {}
    valid_codes = {code.value for code in EvalFailureCode}
    for role in sorted(set(expected_cases.values())):
        cases = [case for case in evidence.cases if case.role == role]
        latencies = []
        for case in cases:
            if (
                len(case.failure_codes) != evidence.repetitions
                or any(code not in valid_codes for code in case.failure_codes)
                or case.passed != all(code == EvalFailureCode.OK for code in case.failure_codes)
            ):
                raise ComparisonError("benchmark attempt evidence is incomplete or inconsistent")
            latency = case.latency_ms_max
            if latency is None or not math.isfinite(latency) or latency < 0:
                raise ComparisonError("missing or invalid benchmark latency")
            latencies.append(latency)
        median_latency = median(latencies)
        if not math.isfinite(median_latency):
            raise ComparisonError("invalid benchmark latency")
        categories[role] = {
            "case_count": len(cases),
            "passed_cases": sum(case.passed for case in cases),
            "median_case_max_primary_latency_ms": median_latency,
            "max_primary_latency_ms": max(latencies),
        }
    return categories


def _conversation_summary(evidence: EvaluationEvidence, detail: ConversationEvidence) -> dict:
    if not detail.cases or len({case.case_id for case in detail.cases}) != len(detail.cases):
        raise ComparisonError("conversation evidence has no selections or duplicate cases")
    if detail.stopped_early or evidence.allow_repair:
        raise ComparisonError(
            "conversation evaluation is incomplete or uses unsupported repair settings"
        )
    for case in detail.cases:
        repetitions = [attempt.repetition for attempt in case.attempts]
        if any(attempt.repair for attempt in case.attempts) or repetitions != list(
            range(1, evidence.repetitions + 1)
        ):
            raise ComparisonError("conversation evaluation is incomplete")
        if case.outcome != classify_outcome(
            [attempt.code for attempt in case.attempts],
            evidence.repetitions,
            needs_review=bool(case.review_rubric),
        ):
            raise ComparisonError("conversation outcome is inconsistent with attempt evidence")
    if re.fullmatch(r"[0-9a-f]{64}", detail.dataset_digest) is None:
        raise ComparisonError("invalid conversation dataset digest")
    summaries = {}
    for category, counts in detail.categories().items():
        attempts = [
            attempt
            for case in detail.cases
            if case.category == category
            for attempt in case.attempts
        ]
        latencies = [attempt.latency_ms for attempt in attempts]
        if any(not math.isfinite(latency) or latency < 0 for latency in latencies):
            raise ComparisonError("invalid conversation request latency")
        input_tokens = [
            attempt.input_tokens for attempt in attempts if attempt.input_tokens is not None
        ]
        output_tokens = [
            attempt.output_tokens for attempt in attempts if attempt.output_tokens is not None
        ]
        if any(tokens < 0 for tokens in input_tokens + output_tokens):
            raise ComparisonError("invalid conversation token usage")
        elapsed = sum(
            attempt.latency_ms for attempt in attempts if attempt.output_tokens is not None
        )
        summaries[category] = {
            "outcomes": {outcome.value: counts.get(outcome, 0) for outcome in Outcome},
            "median_request_latency_ms": median(latencies),
            "prompt_chars": sum(
                case.prompt_chars for case in detail.cases if case.category == category
            ),
            "reported_input_tokens": sum(input_tokens) if input_tokens else None,
            "requests_with_input_usage": len(input_tokens),
            "reported_output_tokens": sum(output_tokens) if output_tokens else None,
            "requests_with_output_usage": len(output_tokens),
            "usage_quality": dict(
                Counter(attempt.usage_quality or "unavailable" for attempt in attempts)
            ),
            "output_tokens_per_request_second": 1000 * sum(output_tokens) / elapsed
            if elapsed
            else None,
        }
    return summaries


def _conversation_conditions(detail: ConversationEvidence) -> tuple:
    return (
        detail.dataset_version,
        detail.dataset_digest,
        detail.temperature,
        detail.prefer_no_reasoning,
        tuple(
            (
                case.case_id,
                case.category,
                case.max_output_tokens,
                case.prompt_chars,
                case.message_count,
            )
            for case in detail.cases
        ),
    )


def compare_evaluation_artifacts(paths: list[Path]) -> dict:
    """Compare like-for-like runs without using provider or application state."""
    if not 2 <= len(paths) <= MAX_ARTIFACTS:
        raise ComparisonError(f"select 2 to {MAX_ARTIFACTS} benchmark artifacts")

    baseline = None
    runs = []
    run_identities = set()
    conversation_baseline = None
    baseline_revision = None
    for index, path in enumerate(paths, start=1):
        try:
            evidence = _read_artifact(path)
            bounds = _BenchmarkBounds.model_validate(evidence.bounds)
            case_count = (
                len(evidence.conversation.cases) if evidence.conversation else len(evidence.cases)
            )
            if evidence.repetitions * case_count > bounds.max_calls:
                raise ComparisonError("benchmark repetitions exceed the artifact's call limit")
            inference = evidence.inference
            if inference.mode not in {"fixture", "installed_local"} or any(
                not (0 < len(label) <= 120 and label.isprintable() and label == label.strip())
                for label in (inference.provider, inference.model)
            ):
                raise ComparisonError("unsupported or invalid inference identity")
            if not re.fullmatch(r"[0-9a-f]{40}", evidence.repo_sha):
                raise ComparisonError("a full benchmark source revision is required")
            if (
                evidence.started_at.tzinfo is None
                or evidence.ended_at.tzinfo is None
                or evidence.ended_at < evidence.started_at
            ):
                raise ComparisonError("invalid benchmark execution window")

            detail = evidence.conversation
            conversation_conditions = _conversation_conditions(detail) if detail else None
            conditions = (
                inference.mode,
                evidence.repo_sha if detail is None else None,
                evidence.repetitions,
                evidence.allow_repair,
                bounds,
            )
            if baseline is None:
                baseline = conditions
                baseline_revision = evidence.repo_sha
                conversation_baseline = conversation_conditions
            elif conditions != baseline:
                raise ComparisonError("incompatible inference mode, revision or execution bounds")
            elif conversation_conditions != conversation_baseline:
                raise ComparisonError(
                    "incompatible conversation dataset, case selection or prompt configuration"
                )

            identity = (inference.provider, inference.model, evidence.started_at, evidence.ended_at)
            if identity in run_identities:
                raise ComparisonError("duplicated benchmark run")
            run_identities.add(identity)
            categories = _conversation_summary(evidence, detail) if detail else _summarize(evidence)
            run = {
                "artifact_index": index,
                "provider": inference.provider,
                "model": inference.model,
                "started_at": evidence.started_at.isoformat(),
                "ended_at": evidence.ended_at.isoformat(),
                "categories": categories,
            }
            if detail:
                run["application_revision"] = evidence.repo_sha
                run["installed_model_digest"] = detail.installed_model_digest
                if runs:
                    initial = runs[0]["categories"]
                    run["outcome_count_changes_from_first"] = {
                        category: {
                            outcome: count - initial[category]["outcomes"][outcome]
                            for outcome, count in summary["outcomes"].items()
                        }
                        for category, summary in categories.items()
                    }
            runs.append(run)
        except ComparisonError as exc:
            raise ComparisonError(f"artifact {index}: {exc}") from None
        except (OSError, ValueError):
            raise ComparisonError(
                f"artifact {index}: unreadable or invalid benchmark evidence"
            ) from None

    assert baseline is not None
    mode, revision, repetitions, allow_repair, bounds = baseline
    result = {
        "comparison_schema_version": "1.0",
        "evaluation_schema_version": EVALUATION_SCHEMA_VERSION,
        "benchmark_source_revision": revision or baseline_revision,
        "inference_mode": mode,
        "repetitions": repetitions,
        "allow_repair": allow_repair,
        "bounds": bounds.model_dump(),
        "runs": runs,
    }
    if conversation_baseline:
        result["dataset_version"], result["dataset_digest"] = conversation_baseline[:2]
    return result
