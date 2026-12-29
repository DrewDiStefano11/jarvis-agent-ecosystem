"""Model pool evidence boundaries using isolated local databases."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db.models import AuditEventRow, ModelExecutionRow
from app.model_evaluation.screening_history import ManualModelTestRunRow
from app.models.provider_configuration import ProviderOnboardingView, ProviderProfileView
from app.provider_configuration.model_pool import _hosted_entries, _native_observations, activity
from tests.test_provider_configuration import profile_app  # noqa: F401


def test_expired_evidence_and_discovered_model_do_not_borrow_qualification():
    now = datetime.now(UTC)
    profile = ProviderProfileView(
        provider_name="example",
        integration="groq",
        selected_model="qualified/model",
        priority=50,
        model_assignments={"chat": "configured/model"},
        enabled=True,
        revision=3,
        credential_configured=True,
        credential_evidence_matches=True,
        state="evidence_expired",
    )
    data = ProviderOnboardingView(
        profile_revision=3,
        status="checked",
        last_checked_at=now,
        catalog={
            "provider_name": "example",
            "profile_revision": 3,
            "state": "catalog_confirmed",
            "models": ["catalog/model"],
            "credential_authenticated": True,
            "exact_model_available": False,
        },
        last_qualification={
            "test_id": "a" * 32,
            "status": "passed",
            "requested_at": now,
            "finished_at": now,
            "model": "qualified/model",
            "qualification_checks": {"planning": "ok"},
        },
    )
    rows = {row.model: row for row in _hosted_entries(profile, data)}
    assert rows["qualified/model"].screening_passed_at == now
    assert rows["qualified/model"].catalog_available is False
    assert rows["qualified/model"].route_state == "excluded"
    assert rows["qualified/model"].route_reason == "Evidence expired"
    assert rows["catalog/model"].discovered and not rows["catalog/model"].configured
    assert rows["catalog/model"].screening_passed_at is None
    assert rows["configured/model"].configured_capabilities == ["chat"]
    assert rows["configured/model"].catalog_available is None
    disabled = profile.model_copy(update={"enabled": False})
    assert all(row.route_reason == "Profile disabled" for row in _hosted_entries(disabled, data))
    mismatched = data.model_copy(update={"profile_revision": 2})
    assert all(row.screening_passed_at is None for row in _hosted_entries(profile, mismatched))


@pytest.mark.usefixtures("profile_app")
def test_manual_activity_keeps_source_exact_identity_privacy_and_nulls(profile_app, monkeypatch):  # noqa: F811
    app, actor = profile_app
    now = datetime.now(UTC)
    manual = app.state.provider_configuration_service.manual_test_history

    def never_probe(*args, **kwargs):
        pytest.fail("model pool attempted provider health probing")

    monkeypatch.setattr(app.state.model_router.registry, "health", never_probe)
    # Four approved records for the operator, a foreign record, and an older one.
    with manual.sessions.begin() as session:
        for actor_id, model, age, measurement in [
            (
                actor.actor_id,
                "model/a",
                0,
                {"usage_quality": "exact", "input_tokens": 0, "output_tokens": 3},
            ),
            (actor.actor_id, "model/a", 2, {"usage_quality": "estimated", "input_tokens": 9}),
            (actor.actor_id, "model/a", 0, {"error_category": "temporary_rate_limit"}),
            (actor.actor_id, "model/a", 0, None),
            (actor.actor_id, "model/b", 0, {"usage_quality": "unknown", "input_tokens": 99}),
            ("other-operator", "model/a", 0, {"usage_quality": "exact", "input_tokens": 100}),
            (actor.actor_id, "model/a", 8, {"usage_quality": "exact", "input_tokens": 200}),
        ]:
            started = now - timedelta(days=age, minutes=1)
            session.add(
                ManualModelTestRunRow(
                    actor_id=actor_id,
                    run_id=str(uuid4()),
                    provider_name="test",
                    integration="groq",
                    model=model,
                    started_at=started,
                    deadline=started + timedelta(seconds=20),
                    finished_at=started + timedelta(seconds=1) if measurement is not None else None,
                    measurement={"latency_ms": 10, **measurement}
                    if measurement is not None
                    else None,
                )
            )

    headers = {"Origin": app.state.settings.web_origin, "X-Jarvis-Actor-Id": actor.actor_id}
    with TestClient(app) as client:
        path = "/api/model-configuration/profiles"
        assert client.get(path, headers={"Origin": headers["Origin"]}).status_code == 403
        payload = client.get(path, headers=headers).json()["data"]
    assert payload["cloud_execution_enabled"] is False
    rows = {row["model"]: row for row in payload["model_pool"]["entries"]}
    daily, weekly = rows["model/a"]["activity"]
    assert (daily["recorded"], daily["succeeded"], daily["failed"], daily["unsettled"]) == (
        3,
        1,
        1,
        1,
    )
    assert daily["last_rate_limit_at"]
    assert weekly["recorded"] == 4 and weekly["latency_samples"] == 2
    assert weekly["reported_input_tokens"] == 0 and weekly["reported_output_tokens"] == 3
    assert weekly["estimated_input_tokens"] == 9 and weekly["estimated_output_tokens"] is None
    assert rows["model/b"]["activity"][1]["reported_input_tokens"] is None
    assert "cost" not in weekly


def test_native_settlement_counts_slots_once_and_leaves_unknown_attempts_unattributed(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'model-pool.db'}")
    ModelExecutionRow.__table__.create(engine)
    AuditEventRow.__table__.create(engine)
    now = datetime.now(UTC)
    updated = now - timedelta(minutes=1)
    with Session(engine) as session, session.begin():
        for key, result in [("repair", True), ("interrupted", False), ("ambiguous", False)]:
            session.add(
                ModelExecutionRow(
                    execution_id=key,
                    runtime_run_id="run",
                    runtime_attempt_id=key,
                    task_id="task",
                    target_agent_id="target",
                    context_assembly_id="context",
                    worker_id="worker",
                    task_attempt_number=1,
                    lease_token_fingerprint="lease",
                    stage="completed" if result else "failed",
                    schema_version="1.0",
                    request_hash="request",
                    execution_request_hash="execution",
                    provider="ollama" if result else None,
                    model="local/model" if result else None,
                    result_hash="result" if result else None,
                    request_count=2 if result else 1,
                    created_at=updated,
                    updated_at=updated,
                    input_tokens=100 if result else None,
                )
            )
        for index, (execution, category) in enumerate(
            [
                ("repair", "temporary_rate_limit"),
                ("repair", "temporary_rate_limit"),
                ("ambiguous", "timeout"),
            ]
        ):
            session.add(
                AuditEventRow(
                    id=str(index),
                    event_type="model.call.failed",
                    correlation_id="run",
                    sequence_number=index,
                    event_session_id="session",
                    timestamp=updated,
                    payload={
                        "payload": {
                            "executionId": execution,
                            "requestCount": 1,
                            "provider": "hosted",
                            "model": "remote/model",
                            "failureCategory": category,
                        }
                    },
                )
            )
        session.flush()
        rows, unknown = _native_observations(session, now - timedelta(days=7), now)
    engine.dispose()
    local = activity("native_execution", rows[("ollama", "local/model")], now)[0]
    assert (local.recorded, local.succeeded, local.recorded_input_tokens) == (1, 1, None)
    hosted = activity("native_execution", rows[("hosted", "remote/model")], now)[0]
    assert hosted.recorded == hosted.failed == 1
    assert hosted.last_rate_limit_at == updated
    assert activity("native_execution", unknown, now)[0].unsettled == 2
