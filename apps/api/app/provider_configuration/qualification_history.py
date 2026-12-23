"""Project successful provider qualification from the append-only audit log."""

from datetime import UTC
from statistics import mean

from pydantic import ValidationError
from sqlalchemy import select

from app.db.models import AuditEventRow
from app.model_evaluation.runner import EvalFailureCode, score_expectations
from app.model_evaluation.screening_cases import SCREENING_CASES, normalize_json_answer
from app.models.provider_configuration import ProviderLiveTestView
from app.models.screening_benchmark import ScreeningTaskResult
from app.self_build.policy import digest

_CASES = {item.case.case_id: item.task.category for item in SCREENING_CASES}
_EXPECTATIONS = {item.case.case_id: item.case.expectations for item in SCREENING_CASES}


def _utc(value):
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


def _legacy_result(session, payload, test_id, started, completed):
    """Reconstruct older reports from their exact requests and validated case evidence."""
    admission = started.payload["payload"]
    plan = admission["plan"]
    plan_hash = admission["planHash"]
    if digest(plan) != plan_hash or plan.get("paid_ceiling_usd") != 0:
        return None
    rows = session.scalars(
        select(AuditEventRow).where(
            AuditEventRow.event_type == "model.provider.qualification_case_completed",
            payload["testId"].as_string() == test_id,
            payload["planHash"].as_string() == plan_hash,
            AuditEventRow.timestamp >= started.timestamp,
            AuditEventRow.timestamp <= completed.timestamp,
        )
    )
    tasks = [ScreeningTaskResult.model_validate(row.payload["payload"]["case"]) for row in rows]
    if (
        len(tasks) != len(_CASES)
        or {task.task_id for task in tasks} != set(_CASES)
        or any(
            len(task.attempts) != 1
            or task.attempts[0].result != "ok"
            or task.quality_percent is None
            for task in tasks
        )
    ):
        return None
    attempts = [task.attempts[0] for task in tasks]
    planning_task = next(task for task in tasks if _CASES[task.task_id] == "planning")
    planning = planning_task.attempts[0]
    # These older screens used the recorded fixed dataset order.
    messages = plan["requests"][list(_CASES.values()).index("planning")]["messages"]
    latencies = [attempt.latency_ms for attempt in attempts if attempt.latency_ms is not None]
    result = {
        "test_id": test_id,
        "status": "passed",
        "requested_at": _utc(started.timestamp),
        "finished_at": _utc(completed.timestamp),
        "last_successful_at": _utc(completed.timestamp),
        "model": plan["model"],
        "screened_role": "bounded_text_planning",
        "planning_passed": True,
        "instruction_response_bare_json": True,
        "qualification_checks": {_CASES[task.task_id]: task.attempts[0].result for task in tasks},
        "quality_percent": round(mean(task.quality_percent for task in tasks), 2),
        "prompt": "\n\n".join(message["content"] for message in messages),
        "response": planning.response,
        "latency_ms": round(planning.latency_ms) if planning.latency_ms is not None else None,
        "input_tokens": planning.input_tokens,
        "output_tokens": planning.output_tokens,
        "mean_latency_ms": round(mean(latencies)) if latencies else None,
        "measured_responses": sum(attempt.response is not None for attempt in attempts),
        "expected_responses": len(tasks),
    }
    for field in ("input_tokens", "output_tokens"):
        values = [getattr(attempt, field) for attempt in attempts]
        if all(value is not None for value in values):
            result[f"reported_{field}"] = sum(values)
    return ProviderLiveTestView.model_validate(result)


def latest_qualification(session, row, profile):
    if not row.encrypted_credential or profile.removed:
        return None
    payload = AuditEventRow.payload["payload"]
    events = session.scalars(
        select(AuditEventRow)
        .where(
            AuditEventRow.event_type == "model.provider.live_test_completed",
            payload["providerName"].as_string() == row.provider_name,
            payload["status"].as_string() == "passed",
        )
        .order_by(AuditEventRow.timestamp.desc(), AuditEventRow.id.desc())
        .limit(20)
    )
    for completed in events:
        completion = completed.payload["payload"]
        result = completion.get("qualificationResult")
        if result is not None:
            if completion.get("profileDigest") == row.private_digest:
                return ProviderLiveTestView.model_validate(result)
            continue
        test_id = completion.get("liveTestId")
        if not test_id:
            continue
        started = session.scalar(
            select(AuditEventRow).where(
                AuditEventRow.event_type == "model.provider.qualification_authorized",
                payload["testId"].as_string() == test_id,
                payload["profileDigest"].as_string() == row.private_digest,
            )
        )
        if started is None:
            continue
        try:
            plan = started.payload["payload"]["plan"]
            if (
                plan["provider_name"] == row.provider_name
                and plan["integration"] == profile.integration
            ):
                restored = _legacy_result(session, payload, test_id, started, completed)
                if restored is not None:
                    return restored
        except (ValidationError, ValueError, KeyError, TypeError):
            continue
    return None


def latest_inference(session, row, profile):
    if not row.encrypted_credential or profile.removed:
        return None
    payload = AuditEventRow.payload["payload"]
    evidence = session.scalar(
        select(AuditEventRow)
        .where(
            AuditEventRow.event_type.in_(
                ("model.provider.live_test_completed", "model.provider.inference_preserved")
            ),
            payload["providerName"].as_string() == row.provider_name,
            payload["profileDigest"].as_string() == row.private_digest,
            payload["inferenceResult"]["measured_responses"].as_integer() > 0,
        )
        .order_by(AuditEventRow.timestamp.desc(), AuditEventRow.id.desc())
        .limit(1)
    )
    return evidence.payload["payload"]["inferenceResult"] if evidence else None


def rescore_archived_screening(session, row, profile, latest):
    """Score retained live answers under the current JSON policy without provider calls."""
    if (
        profile.integration not in {"gemini", "cohere"}
        or not latest
        or latest.get("status") != "failed"
        or latest.get("structured_responses") is not None
        or latest.get("reason") != "qualification_checks_failed"
    ):
        return None
    payload = AuditEventRow.payload["payload"]
    test_id = latest["test_id"]
    admission = session.scalar(
        select(AuditEventRow).where(
            AuditEventRow.event_type == "model.provider.qualification_authorized",
            payload["testId"].as_string() == test_id,
            payload["profileDigest"].as_string() == row.private_digest,
        )
    )
    if admission is None:
        return None
    evidence = admission.payload["payload"]
    plan = evidence["plan"]
    plan_hash = evidence["planHash"]
    if (
        digest(plan) != plan_hash
        or plan.get("provider_name") != row.provider_name
        or plan.get("model") != latest.get("model")
    ):
        return None
    events = session.scalars(
        select(AuditEventRow).where(
            AuditEventRow.event_type == "model.provider.qualification_case_completed",
            payload["testId"].as_string() == test_id,
            payload["planHash"].as_string() == plan_hash,
        )
    )
    tasks = [
        ScreeningTaskResult.model_validate(event.payload["payload"]["case"]) for event in events
    ]
    if len(tasks) != len(_CASES) or {case.task_id for case in tasks} != set(_CASES):
        return None
    outcomes = {}
    scores = []
    structured = 0
    instruction_bare_json = None
    for task in tasks:
        if len(task.attempts) != 1 or task.attempts[0].response is None:
            return None
        response = task.attempts[0].response
        expectations = _EXPECTATIONS[task.task_id]
        bare_json = expectations[0].check(response, None).passed
        structured += bare_json
        if _CASES[task.task_id] == "instruction_following":
            instruction_bare_json = bare_json
        results, code = score_expectations(expectations, normalize_json_answer(response))
        outcomes[_CASES[task.task_id]] = (
            "response_format_invalid" if not results[0].passed else code.value
        )
        scores.append(sum(check.passed for check in results) / len(results))
    passed = all(outcome == EvalFailureCode.OK for outcome in outcomes.values())
    return ProviderLiveTestView.model_validate(
        {
            **latest,
            "status": "passed" if passed else "failed",
            "reason": None if passed else latest["reason"],
            "screened_role": "bounded_text_planning" if passed else None,
            "last_successful_at": latest.get("finished_at")
            if passed
            else latest.get("last_successful_at"),
            "planning_passed": outcomes["planning"] == "ok",
            "quality_percent": round(mean(scores) * 100, 2),
            "qualification_checks": outcomes,
            "structured_responses": structured,
            "instruction_response_bare_json": instruction_bare_json,
            "rescored_from_archive": True,
            "original_quality_percent": latest.get("quality_percent"),
        }
    )
