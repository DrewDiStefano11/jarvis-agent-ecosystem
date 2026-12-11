"""Offline comparison of complete, compatible local benchmark artifacts."""

from __future__ import annotations

import math
import re
from pathlib import Path
from statistics import median
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from app.model_evaluation.cases import all_cases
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


def compare_evaluation_artifacts(paths: list[Path]) -> dict:
    """Compare like-for-like runs without using provider or application state."""
    if not 2 <= len(paths) <= MAX_ARTIFACTS:
        raise ComparisonError(f"select 2 to {MAX_ARTIFACTS} benchmark artifacts")

    baseline = None
    runs = []
    run_identities = set()
    for index, path in enumerate(paths, start=1):
        try:
            evidence = _read_artifact(path)
            bounds = _BenchmarkBounds.model_validate(evidence.bounds)
            if evidence.repetitions * len(evidence.cases) > bounds.max_calls:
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

            conditions = (
                inference.mode,
                evidence.repo_sha,
                evidence.repetitions,
                evidence.allow_repair,
                bounds,
            )
            if baseline is None:
                baseline = conditions
            elif conditions != baseline:
                raise ComparisonError("incompatible inference mode, revision or execution bounds")

            identity = (inference.provider, inference.model, evidence.started_at, evidence.ended_at)
            if identity in run_identities:
                raise ComparisonError("duplicated benchmark run")
            run_identities.add(identity)
            runs.append(
                {
                    "artifact_index": index,
                    "provider": inference.provider,
                    "model": inference.model,
                    "started_at": evidence.started_at.isoformat(),
                    "ended_at": evidence.ended_at.isoformat(),
                    "categories": _summarize(evidence),
                }
            )
        except ComparisonError as exc:
            raise ComparisonError(f"artifact {index}: {exc}") from None
        except (OSError, ValueError):
            raise ComparisonError(
                f"artifact {index}: unreadable or invalid benchmark evidence"
            ) from None

    assert baseline is not None
    mode, revision, repetitions, allow_repair, bounds = baseline
    return {
        "comparison_schema_version": "1.0",
        "evaluation_schema_version": EVALUATION_SCHEMA_VERSION,
        "benchmark_source_revision": revision,
        "inference_mode": mode,
        "repetitions": repetitions,
        "allow_repair": allow_repair,
        "bounds": bounds.model_dump(),
        "runs": runs,
    }
