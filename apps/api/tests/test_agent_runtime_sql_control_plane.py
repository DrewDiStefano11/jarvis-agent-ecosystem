from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text, update

from app.db.models import AuditEventRow, OutboxEventRow
from app.main import create_app
from app.models.agent_runtime import (
    AgentRunState,
    CreateAgentRunCommand,
    FailureClassification,
    QueueAgentRunCommand,
    RecordCheckpointCommand,
)
from app.models.identity import AssignPermissionRequest, CreateAgentRequest, CreatePermissionRequest
from tests.agent_runtime_testkit import (
    complete_attempt,
    create_run,
    fail_attempt,
    make_spec,
    prepare_running_run,
    ts,
)
from tests.test_agent_runtime_authorization import create_actor, ensure_permissions, grant
from tests.test_persistence import database_url

RUNTIME_PERMISSION_KEYS = (
    "runtime.read",
    "runtime.create",
    "runtime.queue",
    "runtime.execute",
    "runtime.pause",
    "runtime.cancel",
    "runtime.checkpoint",
    "runtime.complete",
    "runtime.recover",
)


def grant_runtime_permissions(app, actor_key: str, task_id: str = "task-1") -> str:
    identity = app.state.identity_service
    actor = identity.create_agent(
        CreateAgentRequest(
            stable_key=actor_key,
            display_name=actor_key,
            agent_type="coordinator",
        )
    )
    identity.transition(actor.id, "active")
    for index, key in enumerate(RUNTIME_PERMISSION_KEYS):
        permission = identity.create_definition(
            "permission",
            CreatePermissionRequest(
                stable_key=key,
                display_name=key,
                resource_type="task",
                action=f"runtime_{index}",
            ),
        )
        identity.assign_permission(
            actor.id,
            AssignPermissionRequest(
                permission_id=permission.id,
                effect="allow",
                resource_type="task",
                resource_id=task_id,
            ),
        )
    return actor.id


def test_runtime_api_persists_events_audit_outbox_and_restarts(tmp_path) -> None:
    url = database_url(tmp_path / "runtime-api.db")
    app = create_app(delay_ms=1, database_url=url)
    with TestClient(app) as client:
        actor_id = grant_runtime_permissions(app, "runtime-actor")
        headers = {"X-Jarvis-Actor-Id": actor_id}
        create_body = {
            "command_type": "create",
            "specification": make_spec(run_id="run-sql-1").model_dump(mode="json"),
            "command_id": "cmd-create-sql",
            "expected_run_version": 0,
            "timestamp": ts(0).isoformat(),
            "actor_reference": actor_id,
            "source_metadata": {"source": "api-test"},
        }
        created = client.post("/api/agent-runtime/commands", json=create_body, headers=headers)
        assert created.status_code == 200
        assert created.json()["data"]["snapshot"]["state"] == AgentRunState.CREATED.value
        replayed = client.post("/api/agent-runtime/commands", json=create_body, headers=headers)
        assert replayed.status_code == 200
        assert replayed.json()["data"]["idempotent_replay"] is True
        changed = create_body | {"actor_reference": "operator-2"}
        conflict = client.post("/api/agent-runtime/commands", json=changed, headers=headers)
        assert conflict.status_code == 400
        assert conflict.json()["error"]["code"] == "runtime_actor_mismatch"

        queue_body = {
            "command_type": "queue",
            "run_id": "run-sql-1",
            "command_id": "cmd-queue-sql",
            "expected_run_version": 1,
            "timestamp": ts(1).isoformat(),
            "actor_reference": actor_id,
            "detail": "Queued by API test",
        }
        queued = client.post("/api/agent-runtime/commands", json=queue_body, headers=headers)
        assert queued.status_code == 200
        assert queued.json()["data"]["snapshot"]["state"] == AgentRunState.QUEUED.value
        replayed_queue = client.post(
            "/api/agent-runtime/commands", json=queue_body, headers=headers
        )
        assert replayed_queue.status_code == 200
        assert replayed_queue.json()["data"]["idempotent_replay"] is True
        changed_queue = queue_body | {"detail": "Changed"}
        command_conflict = client.post(
            "/api/agent-runtime/commands", json=changed_queue, headers=headers
        )
        assert command_conflict.status_code == 409
        assert command_conflict.json()["error"]["code"] == "command_conflict"

        listed = client.get("/api/agent-runtime/runs", params={"limit": 10}, headers=headers)
        assert listed.status_code == 200
        assert listed.json()["data"]["total_count"] == 1
        events = client.get("/api/agent-runtime/runs/run-sql-1/events", headers=headers)
        assert events.status_code == 200
        assert events.json()["data"][0]["event_type"] == "run_created"
        health = client.get("/api/health").json()["data"]
        assert health["runtimePersistence"]["status"] == "healthy"
        with app.state.repository.session_factory() as session, session.begin():
            session.execute(
                update(OutboxEventRow)
                .where(OutboxEventRow.event_type.like("agent_runtime.%"))
                .values(
                    status="failed", publish_attempt_count=app.state.repository.outbox_max_attempts
                )
            )
        degraded = client.get("/api/health").json()["data"]
        system_degraded = client.get("/api/system/status").json()["data"]
        assert degraded["status"] == "degraded"
        assert system_degraded["status"] == "degraded"
        assert degraded["runtimePersistence"]["reasonCode"] == "runtime_outbox_exhausted"
        audit_rows = [
            row
            for row in client.get("/api/audit-events").json()["data"]
            if row["eventType"] == "agent_runtime.command"
        ]
        assert len(audit_rows) == 2
        create_audit = next(row for row in audit_rows if row["payload"]["commandType"] == "create")
        queue_audit = next(row for row in audit_rows if row["payload"]["commandType"] == "queue")
        assert create_audit["actorAgentId"] == actor_id
        assert create_audit["payload"]["verifiedActorId"] == actor_id
        assert create_audit["payload"]["targetAgentId"] == "agent-1"
        assert queue_audit["previousState"] == "created"
        assert queue_audit["newState"] == "queued"

    with TestClient(create_app(delay_ms=1, database_url=url)) as restarted:
        snapshot = restarted.get("/api/agent-runtime/runs/run-sql-1", headers=headers)
        assert snapshot.status_code == 200
        assert snapshot.json()["data"]["version"] == 2
        assert (
            restarted.get("/api/agent-runtime/runs/run-sql-1/events", headers=headers).json()[
                "data"
            ][0]["command_id"]
            == "cmd-create-sql"
        )


def test_execution_evidence_keeps_exact_task_scope_and_survives_restart(tmp_path, monkeypatch):
    url = database_url(tmp_path / "runtime-evidence.db")
    path = "/api/agent-runtime/agents/agent-1/execution-evidence"
    app = create_app(delay_ms=1, database_url=url)
    with TestClient(app) as client:
        permissions = ensure_permissions(app)
        actor = create_actor(app, "runtime-evidence-reader")
        grant(app, actor, permissions, "runtime.read", task_id="task-1")
        grant(app, actor, permissions, "runtime.read", task_id="task-empty")
        headers = {"X-Jarvis-Actor-Id": actor}
        service = app.state.agent_runtime_service
        completed = prepare_running_run(service, run_id="run-evidence-completed")
        complete_attempt(
            service, "run-evidence-completed", expected_run_version=completed.snapshot.version
        )
        failed = prepare_running_run(service, run_id="run-evidence-failed")
        fail_attempt(
            service,
            "run-evidence-failed",
            expected_run_version=failed.snapshot.version,
            second=8,
            detail="Suppressed provider detail",
            category=FailureClassification.PROVIDER,
        )
        prepare_running_run(service, run_id="run-evidence-inflight")
        create_run(
            service,
            specification=make_spec(run_id="run-evidence-other-task", task_id="task-hidden"),
        )
        create_run(
            service,
            specification=make_spec(run_id="run-evidence-other-agent", agent_id="agent-other"),
        )

        def unexpected_query(*args, **kwargs):
            raise AssertionError("Evidence enumeration preceded authorization of every task.")

        with monkeypatch.context() as patch:
            patch.setattr(service.repository, "query_runs", unexpected_query)
            denied = client.post(
                path, json={"task_ids": ["task-1", "task-hidden"]}, headers=headers
            )
            assert denied.status_code == 403
            assert denied.json()["error"]["code"] == "runtime_permission_denied"
            assert "data" not in denied.json()
            invalid = client.post(path, json={"task_ids": ["task-1", "task-1"]}, headers=headers)
            assert invalid.status_code == 422

        scope = {"task_ids": ["task-1", "task-empty"]}
        response = client.post(path, json=scope, headers=headers)
        assert response.status_code == 200, response.text
        evidence = response.json()["data"]
        assert evidence == {
            "agent_id": "agent-1",
            **scope,
            "run_count": 3,
            "attempt_count": 3,
            "attempts_by_state": {"succeeded": 1, "failed": 1, "running": 1},
            "attempts_by_failure_category": {"provider": 1},
            "finished_attempt_duration": {
                "sample_count": 2,
                "minimum_ms": 2000,
                "maximum_ms": 5000,
            },
        }

        empty = client.post(path, json={"task_ids": ["task-empty"]}, headers=headers)
        assert empty.status_code == 200
        assert empty.json()["data"] == {
            "agent_id": "agent-1",
            "task_ids": ["task-empty"],
            "run_count": 0,
            "attempt_count": 0,
            "attempts_by_state": {},
            "attempts_by_failure_category": {},
            "finished_attempt_duration": {
                "sample_count": 0,
                "minimum_ms": None,
                "maximum_ms": None,
            },
        }
        with monkeypatch.context() as patch:
            patch.setattr("app.agent_runtime.service.MAX_EVIDENCE_RUNS", 2)
            overflow = client.post(path, json=scope, headers=headers)
            assert overflow.status_code == 409
            assert overflow.json()["error"]["code"] == "runtime_evidence_limit"
            assert "data" not in overflow.json()

    restarted_app = create_app(delay_ms=1, database_url=url)
    with TestClient(restarted_app) as restarted:
        response = restarted.post(path, json=scope, headers=headers)
        assert response.status_code == 200
        assert response.json()["data"] == evidence
        repository = restarted_app.state.agent_runtime_repository
        query_runs = repository.query_runs

        def suspended_reader(query):
            page = query_runs(query)
            restarted_app.state.identity_service.transition(actor, "suspended")
            return page

        monkeypatch.setattr(repository, "query_runs", suspended_reader)
        suspended = restarted.post(path, json={"task_ids": ["task-1"]}, headers=headers)
        assert suspended.status_code == 403
        assert suspended.json()["error"]["code"] == "runtime_permission_denied"
        assert "data" not in suspended.json()


def test_runtime_sql_concurrent_identical_command_replays_once(tmp_path) -> None:
    url = database_url(tmp_path / "runtime-concurrent.db")
    app = create_app(delay_ms=1, database_url=url)
    with TestClient(app):
        service = app.state.agent_runtime_service
        spec = make_spec(run_id="run-sql-2")
        service.create_run(
            CreateAgentRunCommand(
                specification=spec,
                command_id="cmd-create-sql-2",
                expected_run_version=0,
                timestamp=ts(0),
                actor_reference="operator-1",
            )
        )
        command = QueueAgentRunCommand(
            run_id="run-sql-2",
            command_id="cmd-queue-once",
            expected_run_version=1,
            timestamp=ts(1),
            actor_reference="scheduler-1",
        )

        def submit() -> bool:
            return service.queue_run(command).idempotent_replay

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = sorted(executor.map(lambda _: submit(), range(2)))

        assert results == [False, True]
        assert app.state.agent_runtime_repository.load_run("run-sql-2").version == 2
        assert app.state.agent_runtime_repository.integrity_check("run-sql-2") is True


@pytest.mark.parametrize("drift", [None, "missing_row", "corrupt_contract", "wrong_attempt"])
def test_runtime_sql_checkpoint_projection_appends_or_repairs(tmp_path, drift) -> None:
    app = create_app(delay_ms=1, database_url=database_url(tmp_path / "runtime-projection.db"))
    with TestClient(app):
        runtime = app.state.agent_runtime_service
        prepare_running_run(runtime)
        original = RecordCheckpointCommand(
            run_id="run-1",
            command_id="cmd-checkpoint-a",
            expected_run_version=6,
            timestamp=ts(5),
            actor_reference="worker-1",
            checkpoint_id="checkpoint-a",
            state_reference="checkpoint://state/a",
            integrity_digest="sha256:aaaaaaaaaaaaaaaa",
        )
        runtime.record_checkpoint(original)
        before = runtime.repository.list_checkpoints("run-1")
        with runtime.repository.sessions.begin() as session:
            if drift is None:
                for operation in ("UPDATE", "DELETE"):
                    session.execute(
                        text(
                            f"CREATE TRIGGER reject_checkpoint_{operation.lower()} "
                            f"BEFORE {operation} ON agent_runtime_checkpoints "
                            "BEGIN SELECT RAISE(ABORT, 'old checkpoint was rewritten'); END"
                        )
                    )
            elif drift == "missing_row":
                session.execute(text("DELETE FROM agent_runtime_checkpoints"))
            elif drift == "corrupt_contract":
                session.execute(text("UPDATE agent_runtime_checkpoints SET contract_json = '{'"))
            else:
                session.execute(text("UPDATE agent_runtime_checkpoints SET attempt_id = 'other'"))
        runtime.record_checkpoint(
            original.model_copy(
                update={
                    "command_id": "cmd-checkpoint-b",
                    "expected_run_version": 7,
                    "timestamp": ts(6),
                    "checkpoint_id": "checkpoint-b",
                    "state_reference": "checkpoint://state/b",
                }
            )
        )
        checkpoints = runtime.repository.list_checkpoints("run-1")
        assert checkpoints[:1] == before
        assert [checkpoint.checkpoint_id for checkpoint in checkpoints] == [
            "checkpoint-a",
            "checkpoint-b",
        ]
        with runtime.repository.sessions() as session:
            assert (
                session.execute(
                    text(
                        "SELECT attempt_id FROM agent_runtime_checkpoints WHERE checkpoint_id = 'checkpoint-a'"
                    )
                ).scalar_one()
                == before[0].attempt_id
            )
        assert runtime.repository.integrity_check("run-1")


def test_runtime_sql_historical_checkpoint_no_op_does_not_rewrite_projection(tmp_path) -> None:
    app = create_app(
        delay_ms=1,
        database_url=database_url(tmp_path / "runtime-checkpoint-no-op.db"),
    )
    with TestClient(app):
        service = app.state.agent_runtime_service
        prepare_running_run(service)
        attempt_id = service.repository.load_attempt_history("run-1")[-1].attempt_id
        original = RecordCheckpointCommand(
            run_id="run-1",
            command_id="cmd-checkpoint-a",
            expected_run_version=6,
            timestamp=ts(5),
            actor_reference="worker-1",
            checkpoint_id="checkpoint-a",
            attempt_id=attempt_id,
            state_reference="checkpoint://state/a",
            integrity_digest="sha256:aaaaaaaaaaaaaaaa",
            resume_cursor="cursor-a",
            checkpoint_metadata={"step": 1},
            source_metadata={"source": "test"},
        )
        service.record_checkpoint(original)
        service.record_checkpoint(
            original.model_copy(
                update={
                    "command_id": "cmd-checkpoint-b",
                    "expected_run_version": 7,
                    "timestamp": ts(6),
                    "checkpoint_id": "checkpoint-b",
                    "state_reference": "checkpoint://state/b",
                    "integrity_digest": "sha256:bbbbbbbbbbbbbbbb",
                }
            )
        )
        with app.state.agent_runtime_repository.sessions() as session:
            before_rowid = session.execute(
                text(
                    "SELECT rowid FROM agent_runtime_checkpoints "
                    "WHERE run_id = :run_id AND checkpoint_id = :checkpoint_id"
                ),
                {"run_id": "run-1", "checkpoint_id": "checkpoint-a"},
            ).scalar_one()
            audit_session_id = service.repository._runtime_session_id("run-1")
            before_audit_sequence = session.execute(
                text(
                    "SELECT MAX(sequence_number) FROM audit_events "
                    "WHERE event_session_id = :event_session_id"
                ),
                {"event_session_id": audit_session_id},
            ).scalar_one()

        before_snapshot = service.repository.load_run("run-1")
        before_events = service.repository.list_events("run-1")
        before_checkpoints = service.repository.list_checkpoints("run-1")
        service.utc_clock = lambda: ts(100)
        result = service.record_checkpoint(
            original.model_copy(
                update={
                    "command_id": "cmd-checkpoint-a-resubmit",
                    "expected_run_version": 8,
                }
            )
        )

        with app.state.agent_runtime_repository.sessions() as session:
            after_rowid = session.execute(
                text(
                    "SELECT rowid FROM agent_runtime_checkpoints "
                    "WHERE run_id = :run_id AND checkpoint_id = :checkpoint_id"
                ),
                {"run_id": "run-1", "checkpoint_id": "checkpoint-a"},
            ).scalar_one()
        assert result.events == ()
        assert service.repository.load_run("run-1") == before_snapshot
        assert service.repository.list_events("run-1") == before_events
        assert service.repository.list_checkpoints("run-1") == before_checkpoints
        assert after_rowid == before_rowid
        assert (
            service.repository.get_processed_command("run-1", "cmd-checkpoint-a-resubmit")
            is not None
        )
        processed_no_op = service.repository.get_processed_command(
            "run-1", "cmd-checkpoint-a-resubmit"
        )
        assert processed_no_op is not None
        assert processed_no_op.recorded_at == ts(100)
        service.record_checkpoint(
            original.model_copy(
                update={
                    "command_id": "cmd-checkpoint-c",
                    "expected_run_version": 8,
                    "timestamp": ts(101),
                    "checkpoint_id": "checkpoint-c",
                    "state_reference": "checkpoint://state/c",
                    "integrity_digest": "sha256:cccccccccccccccc",
                }
            )
        )
        with app.state.agent_runtime_repository.sessions() as session:
            audit_rows = list(
                session.scalars(
                    select(AuditEventRow)
                    .where(AuditEventRow.event_session_id == audit_session_id)
                    .order_by(AuditEventRow.sequence_number)
                )
            )
        audit_sequences = [row.sequence_number for row in audit_rows]
        audit_by_command = {row.payload["payload"]["commandId"]: row for row in audit_rows}
        assert len(audit_sequences) == len(set(audit_sequences))
        assert audit_by_command["cmd-checkpoint-a-resubmit"].sequence_number == (
            before_audit_sequence + 1
        )
        assert audit_by_command["cmd-checkpoint-c"].sequence_number == before_audit_sequence + 2
        no_op_audit_timestamp = audit_by_command["cmd-checkpoint-a-resubmit"].timestamp
        checkpoint_c_audit_timestamp = audit_by_command["cmd-checkpoint-c"].timestamp
        assert no_op_audit_timestamp.replace(tzinfo=UTC) == ts(100)
        assert checkpoint_c_audit_timestamp.replace(tzinfo=UTC) == ts(101)


def test_concurrent_different_create_commands_return_run_already_exists(tmp_path) -> None:
    from concurrent.futures import ThreadPoolExecutor

    from app.agent_runtime.errors import RunAlreadyExistsError
    from app.models.agent_runtime import CreateAgentRunCommand

    app = create_app(delay_ms=1, database_url=database_url(tmp_path / "runtime-create-race.db"))
    with TestClient(app):
        spec = make_spec(run_id="run-create-race")
        service = app.state.agent_runtime_service

        def submit(command_id: str) -> str:
            try:
                service.create_run(
                    CreateAgentRunCommand(
                        specification=spec,
                        command_id=command_id,
                        expected_run_version=0,
                        timestamp=ts(0),
                        actor_reference="race-actor",
                    )
                )
                return "created"
            except RunAlreadyExistsError:
                return "run_already_exists"

        with ThreadPoolExecutor(max_workers=2) as executor:
            outcomes = sorted(executor.map(submit, ["cmd-race-a", "cmd-race-b"]))
        assert outcomes == ["created", "run_already_exists"]
        assert app.state.agent_runtime_repository.load_run("run-create-race").version == 1


def test_sql_checkpoint_reads_are_current_and_independent(tmp_path, monkeypatch):
    import json

    from pydantic import ValidationError

    from app.agent_runtime import sqlalchemy_repository as storage
    from app.models.agent_runtime import AgentRunCheckpoint

    app = create_app(delay_ms=1, database_url=database_url(tmp_path / "runtime-reads.db"))
    with TestClient(app) as client:
        actor = grant_runtime_permissions(app, "checkpoint-observer")
        headers = {"X-Jarvis-Actor-Id": actor}
        path = "/api/agent-runtime/runs/run-1/checkpoints"
        runtime = app.state.agent_runtime_service
        prepare_running_run(runtime)
        runtime.record_checkpoint(
            RecordCheckpointCommand(
                run_id="run-1",
                command_id="cmd-read",
                expected_run_version=6,
                timestamp=ts(5),
                actor_reference="worker-1",
                checkpoint_id="checkpoint-read",
                state_reference="checkpoint://state/a",
                integrity_digest="sha256:aaaaaaaaaaaaaaaa",
                checkpoint_metadata={"nested": [{"index": 1}]},
            )
        )
        original = storage.load
        reads = []

        def counted(raw, cls):
            if cls is AgentRunCheckpoint:
                reads.append(raw)
            return original(raw, cls)

        monkeypatch.setattr(storage, "load", counted)
        # Use a fresh repository to exclude any earlier materializations.
        repo = storage.SqlAlchemyAgentRuntimeRepository(runtime.repository.sessions)
        first = repo.list_checkpoints("run-1")
        first[0].metadata["nested"][0]["index"] = 99
        again = repo.list_checkpoints("run-1")
        assert again[0].metadata == {"nested": [{"index": 1}]}
        assert first[0] is not again[0]
        assert len(reads) == 1
        assert (
            storage.SqlAlchemyAgentRuntimeRepository(repo.sessions).list_checkpoints("run-1")
            == again
        )
        assert len(reads) == 2

        assert client.get(path, headers=headers).status_code == 200
        app.state.identity_service.transition(actor, "suspended")
        denied = client.get(path, headers=headers)
        assert denied.status_code == 403 and "data" not in denied.json()

        def store(value):
            with repo.sessions.begin() as session:
                session.execute(
                    text("UPDATE agent_runtime_checkpoints SET contract_json=:value"),
                    {"value": value},
                )

        # Large contracts take the original path even on a repeated read.
        long_contract = reads[0].ljust(4097)
        store(long_contract)
        assert repo.list_checkpoints("run-1") == repo.list_checkpoints("run-1") == again
        assert reads.count(long_contract) == 2
        data = json.loads(reads[0])
        data["metadata"]["nested"][0]["index"] = 2
        store(json.dumps(data))
        assert repo.list_checkpoints("run-1")[0].metadata == {"nested": [{"index": 2}]}
        data["metadata"]["password"] = "invalid"
        store(json.dumps(data))
        with pytest.raises(ValidationError):
            repo.list_checkpoints("run-1")
        store("{")
        with pytest.raises(json.JSONDecodeError):
            repo.list_checkpoints("run-1")
        store(reads[0])
        assert repo.list_checkpoints("run-1") == again
        with repo.sessions.begin() as session:
            session.execute(text("DELETE FROM agent_runtime_checkpoints"))
        assert repo.list_checkpoints("run-1") == []
