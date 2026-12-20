"""Actual native admission through authenticated HTTP; no provider or validation execution."""

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db.models import AuditEventRow
from app.development_agent.native_queue import QUEUED
from app.development_agent.repository import DevelopmentAdmissionRow, DevelopmentDispatchRow
from app.development_agent.review import DevelopmentReviewService
from app.development_agent.router import operator_router
from tests.test_development_dispatch import limits

pytest_plugins = ["tests.test_development_agent"]


def test_http_native_preview_independent_approval_read_and_disabled_execution(development):
    app, actor, operator, authority, _, target, _, context = development
    assert isinstance(app.state.development_review_service, DevelopmentReviewService)
    schema = app.openapi()
    assert "/api/development/workspaces/{workspace_id}/admission/preview" in schema["paths"]
    assert not any(path.startswith("/api/remote/development/") for path in schema["paths"])
    assert (
        schema["components"]["schemas"]["PreviewDevelopmentAdmission"]["additionalProperties"]
        is False
    )
    app.include_router(operator_router)
    app.openapi_schema = None
    body = dict(
        authority=authority.model_dump(mode="json"),
        selection=context.selection.model_dump(mode="json"),
        limits=limits().model_dump(mode="json"),
    )
    path = "/api/development/workspaces/" + context.workspace_id
    op_path = "/api/remote/development/workspaces/" + context.workspace_id
    headers = {"X-Jarvis-Actor-Id": actor.actor_id}
    op_headers = {"Authorization": "Bearer " + "x" * 48}
    with TestClient(app, base_url="https://testserver") as client:
        assert client.post(path + "/admission/preview", json=body).status_code == 401
        preview = client.post(path + "/admission/preview", json=body, headers=headers)
        assert preview.status_code == 200, preview.text
        plan = preview.json()["data"]
        assert authority.lease_token not in preview.text
        approval = body | dict(
            execution_actor_id=actor.actor_id, expected_plan_hash=plan["plan_hash"]
        )
        assert client.post(op_path + "/admission/approve", json=approval).status_code == 401
        stale = client.post(
            op_path + "/admission/approve",
            json=approval | {"expected_plan_hash": "0" * 64},
            headers=op_headers,
        )
        assert stale.status_code == 409
        approved = client.post(op_path + "/admission/approve", json=approval, headers=op_headers)
        assert approved.status_code == 200, approved.text
        assert approved.json()["data"]["approved_by"] == operator.actor_id
        assert authority.lease_token not in approved.text
        read = client.post(
            path + "/admission/read", json={"authority": body["authority"]}, headers=headers
        )
        assert read.status_code == 200 and read.json()["data"] == approved.json()["data"]
        disabled = client.post(
            path + "/iterations",
            json=dict(
                authority=body["authority"], selection=body["selection"], command_id="feature"
            ),
            headers=headers,
        )
        assert (
            disabled.status_code == 409
            and disabled.json()["error"]["code"] == "DEVELOPMENT_EXECUTION_DISABLED"
        )
        invalid = client.post(
            path + "/admission/preview", json=body | {"model_response": "forged"}, headers=headers
        )
        assert invalid.status_code == 422 and authority.lease_token not in invalid.text
        assert (target / "source.py").read_bytes() == b"value = 1\n" and not (
            target / "new.py"
        ).exists()
    with app.state.repository.session_factory() as session:
        assert len(session.scalars(select(DevelopmentAdmissionRow)).all()) == 1
        assert not session.scalars(select(DevelopmentDispatchRow)).all()


def test_native_development_queue_requires_operator_or_exact_policy_and_defaults_to_disabled(
    tmp_path, development
):
    from app.main import create_app

    default_app = create_app(database_url="sqlite:///" + (tmp_path / "native-queue.db").as_posix())
    try:
        schema = default_app.openapi()
        iteration = "/api/development/workspaces/{workspace_id}/iterations/{dispatch_id}"
        assert iteration + "/native-commit/preview" in schema["paths"]
        queue_paths = {path for path in schema["paths"] if "/queue" in path and iteration in path}
        assert queue_paths == {
            iteration + "/native-commit/queue/operating-policy",
            iteration + "/publication/queue/operating-policy",
        }
        assert not any(path.startswith("/api/remote/development/") for path in schema["paths"])
        assert getattr(default_app.state, "native_commit_validation_consumer", None) is None
        assert getattr(default_app.state, "github_publication_service", None) is None
    finally:
        default_app.state.engine.dispose()

    app, actor, _, authority, _, _, _, context = development
    app.include_router(operator_router)
    queue = f"/workspaces/{context.workspace_id}/iterations/{'1' * 64}/native-commit/queue"
    body = dict(
        authority=authority.model_dump(mode="json"),
        execution_actor_id=actor.actor_id,
        validation_journal_id="validation-fixture",
        validation_execution_plan_hash="2" * 64,
        execution=dict(
            preparation_command_id="prepare-fixture",
            inspection_approval_id="inspection-fixture",
            expected_inspection_plan_hash="3" * 64,
            command_id="commit-fixture",
            expected_plan_hash="4" * 64,
            approval_id="approval-fixture",
            worker_id=authority.worker_id,
            lease_token=authority.lease_token,
        ),
    )
    actor_headers = {"X-Jarvis-Actor-Id": actor.actor_id}
    policy_queue = "/api/development" + queue + "/operating-policy"
    with TestClient(app, base_url="https://testserver") as client:
        assert client.post(policy_queue, json=body).status_code == 401
        assert (
            client.post(
                "/api/remote/development" + queue, json=body, headers=actor_headers
            ).status_code
            == 401
        )
        disabled = client.post(policy_queue, json=body, headers=actor_headers)
        assert disabled.status_code == 409
        assert disabled.json()["error"]["code"] == "DEVELOPMENT_EXECUTION_DISABLED"
    with app.state.repository.session_factory() as session:
        assert (
            session.scalar(
                select(AuditEventRow.id).where(AuditEventRow.event_type == QUEUED).limit(1)
            )
            is None
        )
