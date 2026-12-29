"""Native PR result review must never become generic complete-paused-run authority."""

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from tests.agent_runtime_testkit import prepare_running_run, ts


def review_command(**updates):
    from app.models.native_publication_review import ReviewNativePublicationCommand

    return ReviewNativePublicationCommand.model_validate(
        dict(
            command_type="review_native_publication",
            run_id="run-1",
            command_id="native-review-once",
            expected_run_version=6,
            timestamp=ts(12),
            actor_reference="operator-1",
            workspace_id="workspace-review",
            publication_id="publication-review",
            expected_queue_id="a" * 64,
            expected_publication_digest="b" * 64,
            expected_review_proof_digest="c" * 64,
            expected_checkpoint_id="checkpoint-native-review",
            expected_attempt_id="attempt-1",
            expected_task_updated_at=ts(10),
            decision="accept",
            reason="Reviewed the exact frozen native PR delivery.",
        )
        | updates
    )


def test_native_observation_request_cannot_carry_remote_evidence_or_execution_authority():
    from pydantic import ValidationError

    from app.models.native_publication_observation import ObserveNativePublication

    request = ObserveNativePublication(expected_delivery_digest="a" * 64)
    assert request.model_dump() == {"expected_delivery_digest": "a" * 64}
    with pytest.raises(ValidationError):
        ObserveNativePublication(expected_delivery_digest="a" * 64, observation={"passed": True})


def test_watch_window_durably_owns_metadata_even_after_lost_result(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from datetime import UTC, datetime, timedelta
    from threading import Event
    from types import SimpleNamespace

    from pydantic import SecretStr

    from app.core.errors import DomainError
    from app.github_publication.observation_profile import ReadOnlyObservationProfile
    from app.github_publication.transport import GitHubRetry, RepositoryTarget
    from app.models.identity import AssignPermissionRequest, CreatePermissionRequest
    from app.models.native_publication_correction import ApproveNativePublicationCorrection
    from app.models.native_publication_watch import (
        NativePublicationWatchPolicy,
        NativePublicationWatchTarget,
    )
    from app.remote_control.access import RemoteControlAccess
    from app.result_review import post_publication
    from app.result_review.native_publication_correction import NativePublicationCorrectionService
    from app.result_review.native_publication_watch import NativePublicationWatcher
    from tests.test_agent_runtime_authorization import create_actor
    from tests.test_github_publication_readiness import HEAD, OLD, observation

    app = create_app(database_url="sqlite:///" + (tmp_path / "watch.db").as_posix())
    operator = create_actor(app, "watch-operator")
    identity = app.state.identity_service
    access = RemoteControlAccess(identity, operator, SecretStr("r" * 48))
    reviewer = access.authorizer.authenticate(operator)
    app.state.remote_control_service = SimpleNamespace(access=access)
    profile = RepositoryTarget(1, "owner", "repo", "main", "codex/")
    app.state.github_observation_profile = ReadOnlyObservationProfile(
        target=profile,
        publisher_ids=(123,),
        broker=object(),
        configuration_guard=lambda: None,
    )
    target = NativePublicationWatchTarget(
        workspace_id="workspace-watch", publication_id="publication-watch", delivery_digest="a" * 64
    )
    plan = SimpleNamespace(
        repository_id=1,
        repository_identity="github.com/owner/repo",
        base_branch="main",
        branch="codex/candidate",
        publisher_ids=(123,),
        approved_base_sha=OLD,
        commit_sha=HEAD,
    )
    item = SimpleNamespace(
        task_id="task-demo",
        publication=SimpleNamespace(digest=target.delivery_digest, plan=plan, pr_number=12),
    )

    def frozen_position(session, actor, workspace_id, publication_id):
        assert actor == reviewer
        assert (workspace_id, publication_id) == (target.workspace_id, target.publication_id)
        return (item,)

    monkeypatch.setattr(app.state.native_publication_review_service, "position", frozen_position)
    grants = {}
    for action in ("observe", "watch"):
        permission = identity.create_definition(
            "permission",
            CreatePermissionRequest(
                stable_key=f"self_build.github.{action}",
                display_name=f"{action} native PR metadata",
                resource_type="task",
                action=action,
            ),
        )
        grants[action] = dict(
            permission_id=permission.id, resource_type="task", resource_id=item.task_id
        )
    identity.assign_permission(
        operator, AssignPermissionRequest(effect="allow", **grants["observe"])
    )
    clock = [datetime.now(UTC)]
    policy = NativePublicationWatchPolicy(
        enabled=True,
        operator_id=operator,
        targets=(target,),
        interval_seconds=60,
        expires_at=clock[0] + timedelta(minutes=10),
    )

    def new_watcher():
        return NativePublicationWatcher(app, policy, clock=lambda: clock[0])

    calls = []
    entered, release = Event(), Event()

    def collect(
        profile, number, base, guard, *, expected_branch, expected_head=None, review_proofs=None
    ):
        guard()
        assert expected_head in (None, HEAD)
        calls.append((number, expected_branch))
        entered.set()
        assert release.wait(10)
        return observation(
            observed_at=clock[0],
            checks=[
                dict(
                    evidence_id="check-1",
                    context="backend",
                    app_id=42,
                    head_sha=HEAD,
                    state="timed_out",
                )
            ],
        )

    monkeypatch.setattr(post_publication, "collect_guarded", collect)
    watcher = new_watcher()
    assert watcher.tick() == () and not calls
    identity.assign_permission(operator, AssignPermissionRequest(effect="allow", **grants["watch"]))
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(watcher.tick)
        try:
            assert entered.wait(10)
            assert new_watcher().tick() == ()
            assert watcher.current(reviewer, target) is None
        finally:
            release.set()
        (receipt,) = future.result(timeout=10)
    assert new_watcher().current(reviewer, target) == receipt
    assert receipt.execution_authorized is False
    assert receipt.check_counts[0].state == "timed_out"
    assert receipt.failure.timed_out == 1
    assert len(calls) == 1

    from sqlalchemy import select

    from app.db.models import IdempotencyRecordRow

    with app.state.repository.session_factory.begin() as session:
        finished = session.scalar(
            select(IdempotencyRecordRow).where(
                IdempotencyRecordRow.command_type == "github.observation.watch",
                IdempotencyRecordRow.response_status == 200,
            )
        )
        receipt_id = finished.id
        original = finished.response_body
        receipt_digest = finished.canonical_request_hash
        finished.response_body = original | {"observation_digest": "0" * 64}
    assert watcher.current(reviewer, target) is None
    corrections = NativePublicationCorrectionService(watcher)
    with app.state.repository.session_factory.begin() as session:
        finished = session.get(IdempotencyRecordRow, receipt_id)
        finished.response_body = {key: value for key, value in original.items() if key != "failure"}
        finished.canonical_request_hash = "1" * 64
    assert watcher.current(reviewer, target).failure is None
    with pytest.raises(DomainError):
        corrections.propose(reviewer, target, receipt.observation_digest)
    with app.state.repository.session_factory.begin() as session:
        finished = session.get(IdempotencyRecordRow, receipt_id)
        finished.response_body = original
        finished.canonical_request_hash = receipt_digest

    with pytest.raises(DomainError) as wrong_observation:
        corrections.propose(reviewer, target, "0" * 64)
    assert wrong_observation.value.code == "NATIVE_PUBLICATION_CORRECTION_CONFLICT"
    assert corrections.current(reviewer, target) is None
    proposed = corrections.propose(reviewer, target, receipt.observation_digest)
    assert proposed.approval is None
    assert proposed.proposal.execution_authorized is False
    assert "check-1" not in proposed.model_dump_json()
    command = ApproveNativePublicationCorrection(
        delivery_digest=target.delivery_digest,
        expected_observation_digest=receipt.observation_digest,
        expected_proposal_digest=proposed.proposal.proposal_digest,
    )
    with pytest.raises(DomainError):
        corrections.approve(
            reviewer, target, command.model_copy(update={"expected_proposal_digest": "0" * 64})
        )
    from app.db.models import AuditEventRow, OutboxEventRow, SystemStateRow

    with app.state.repository.session_factory.begin() as session:
        session.get(SystemStateRow, 1).emergency_stop = True
    with pytest.raises(DomainError) as stopped:
        corrections.approve(reviewer, target, command)
    assert stopped.value.code == "NATIVE_PUBLICATION_OBSERVATION_STOPPED"
    with app.state.repository.session_factory.begin() as session:
        session.get(SystemStateRow, 1).emergency_stop = False

    app.state.engine.dispose()
    recovered = NativePublicationCorrectionService(new_watcher())
    assert recovered.current(reviewer, target) == proposed
    clock[0] += timedelta(minutes=1)
    with pytest.raises(DomainError):
        recovered.approve(reviewer, target, command)
    clock[0] -= timedelta(minutes=1)
    with ThreadPoolExecutor(max_workers=2) as pool:
        attempts = [pool.submit(recovered.approve, reviewer, target, command) for _ in range(2)]
        first_approval, replay = [attempt.result(timeout=10) for attempt in attempts]
    assert first_approval == replay
    assert first_approval.approval.execution_authorized is False
    assert recovered.propose(reviewer, target, receipt.observation_digest) == first_approval
    with pytest.raises(DomainError):
        recovered.approve(
            reviewer,
            target,
            command.model_copy(update={"expected_observation_digest": "b" * 64}),
        )
    from sqlalchemy import func

    from app.result_review.native_publication_correction import APPROVED

    with app.state.repository.session_factory() as session:
        for row in (AuditEventRow, OutboxEventRow):
            assert (
                session.scalar(
                    select(func.count()).select_from(row).where(row.event_type == APPROVED)
                )
                == 1
            )

    def lose_result(*args, **kwargs):
        collect(*args, **kwargs)
        raise DomainError("GITHUB_TRANSPORT_UNAVAILABLE", "Lost response", 503)

    clock[0] += timedelta(minutes=1)
    monkeypatch.setattr(post_publication, "collect_guarded", lose_result)
    assert watcher.tick() == () and len(calls) == 2
    monkeypatch.setattr(post_publication, "collect_guarded", collect)
    assert new_watcher().tick() == () and len(calls) == 2
    assert new_watcher().current(reviewer, target) is None
    assert recovered.current(reviewer, target) == first_approval
    assert recovered.approve(reviewer, target, command) == first_approval

    clock[0] += timedelta(minutes=1)

    def rate_limited(*args, **kwargs):
        collect(*args, **kwargs)
        raise GitHubRetry(180)

    monkeypatch.setattr(post_publication, "collect_guarded", rate_limited)
    assert watcher.tick() == () and len(calls) == 3
    clock[0] += timedelta(minutes=1)
    monkeypatch.setattr(post_publication, "collect_guarded", collect)
    assert new_watcher().tick() == () and len(calls) == 3

    clock[0] += timedelta(minutes=2)

    def stop_after_response(*args, **kwargs):
        measured = collect(*args, **kwargs)
        clock[0] = policy.expires_at
        return measured

    monkeypatch.setattr(post_publication, "collect_guarded", stop_after_response)
    assert watcher.tick() == () and len(calls) == 4
    assert watcher.current(reviewer, target) is None
    with pytest.raises(DomainError):
        recovered.approve(reviewer, target, command)
    assert watcher.tick() == () and len(calls) == 4


@pytest.mark.parametrize(
    "defect",
    ("ambiguous", "base", "foreign_app", "unbound_app", "incomplete", "stale_head", "passing"),
)
def test_correction_evidence_requires_one_current_app_bound_failure(defect):
    from app.models.github_publication import PullRequestObservation
    from app.result_review.native_publication_watch import _failure
    from tests.test_github_publication_readiness import HEAD, OLD, observation

    payload = observation().model_dump(mode="json")
    check = payload["checks"][0]
    check["state"] = "failed"
    assert _failure(PullRequestObservation.model_validate(payload)).failed == 1
    if defect == "ambiguous":
        payload["checks"].append(dict(check, evidence_id="second-identity"))
    elif defect == "base":
        payload["base_sha"] = HEAD
    elif defect == "foreign_app":
        check["app_id"] += 1
    elif defect == "unbound_app":
        payload["required_checks"][0]["app_id"] = None
    elif defect == "incomplete":
        payload["complete"] = False
    elif defect == "stale_head":
        check["head_sha"] = OLD
    elif defect == "passing":
        check["state"] = "passed"
    assert _failure(PullRequestObservation.model_validate(payload)) is None


def test_native_publication_review_is_not_a_generic_runtime_command(tmp_path):
    app = create_app(database_url="sqlite:///" + (tmp_path / "review-runtime.db").as_posix())
    command = review_command()
    with pytest.raises(TypeError, match="Unsupported command"):
        app.state.agent_runtime_service.handle(command)
    from tests.test_agent_runtime_authorization import create_actor

    actor_id = create_actor(app, "native-review-runtime-actor")
    with TestClient(app) as client:
        response = client.post(
            "/api/agent-runtime/commands",
            json=command.model_copy(update={"actor_reference": actor_id}).model_dump(mode="json"),
            headers={"X-Jarvis-Actor-Id": actor_id},
        )
        assert response.status_code == 422, response.text


def test_native_publication_review_requires_effects_before_any_runtime_change(tmp_path):
    app = create_app(database_url="sqlite:///" + (tmp_path / "review-effects.db").as_posix())
    runtime = app.state.agent_runtime_service
    prepare_running_run(runtime)
    before = runtime.repository.load_run("run-1")
    with pytest.raises((TypeError, ValueError)):
        runtime.finalize_native_publication_review(
            review_command(),
            authorize_review=lambda: None,
            authorize_commit=lambda session, snapshot: None,
            domain_effects=None,
        )
    assert runtime.repository.load_run("run-1") == before


def test_native_publication_review_runs_proof_guard_before_runtime_replay_lookup(
    tmp_path, monkeypatch
):
    from app.core.errors import DomainError

    app = create_app(database_url="sqlite:///" + (tmp_path / "review-proof.db").as_posix())
    runtime = app.state.agent_runtime_service

    def forbidden_lookup(*args):
        raise AssertionError("No runtime replay lookup before native proof authorization")

    monkeypatch.setattr(runtime, "_assert_idempotency", forbidden_lookup)

    def denied():
        raise DomainError("NATIVE_PUBLICATION_REVIEW_PERMISSION_DENIED", "Denied", 403)

    with pytest.raises(DomainError):
        runtime.finalize_native_publication_review(
            review_command(),
            authorize_review=denied,
            authorize_commit=lambda session, snapshot: None,
            domain_effects=lambda session: None,
        )


pytest_plugins = ["tests.test_development_agent", "tests.test_development_provider"]


def command_from_item(item, actor, **changes):
    from datetime import UTC, datetime

    from app.models.native_publication_review import ReviewNativePublicationCommand

    return ReviewNativePublicationCommand(
        run_id=item.publication.plan.runtime_run_id,
        command_id="native-pr-review-accept",
        expected_run_version=item.run_version,
        timestamp=datetime.now(UTC),
        actor_reference=actor.actor_id,
        workspace_id=item.publication.plan.workspace_id,
        publication_id=item.publication.operation_id,
        expected_queue_id=item.queue_id,
        expected_publication_digest=item.publication.digest,
        expected_review_proof_digest=item.review_proof_digest,
        expected_checkpoint_id=item.review_checkpoint_id,
        expected_attempt_id=item.attempt_id,
        expected_task_updated_at=item.task_updated_at,
        decision="accept",
        reason="Reviewed the exact native PR delivery without merge or current CI claims.",
    ).model_copy(update=changes)


@pytest.mark.asyncio
@pytest.mark.usefixtures("mock_transport_execution")
async def test_native_pr_review_accept_reject_restart_lost_ack_and_proof_refusals(
    development, monkeypatch, tmp_path
):
    import sqlite3
    from copy import deepcopy
    from datetime import UTC, datetime, timedelta
    from types import SimpleNamespace

    from pydantic import SecretStr
    from sqlalchemy import func, select

    from app.autonomous_worker.provisioning import _find_permission
    from app.core.errors import DomainError
    from app.db.models import (
        AgentRuntimeCheckpointRow,
        ArtifactRow,
        AuditEventRow,
        ModelExecutionRow,
        OutboxEventRow,
        TaskRow,
    )
    from app.development_agent.coordination import development_capacity_status
    from app.development_agent.native_queue import QUEUED
    from app.github_publication.lifecycle import fold
    from app.models.identity import AssignPermissionRequest, CreatePermissionRequest
    from app.remote_control.access import RemoteControlAccess
    from app.self_improvement.draft_capacity import settled_review_draft
    from tests.test_development_execution import prepare_native_pr_handoff_boundary

    await prepare_native_pr_handoff_boundary(development, monkeypatch)
    app, owner, operator, authority, _, _, _, context = development
    native = app.state.self_build_native_commit_service
    with native.repository.leases._write() as session:
        row = native.repository.lookup(session, context.workspace_id)
        task = session.get(TaskRow, row.task_id)
        assert settled_review_draft(session, task)
        publication_id = task.result.removeprefix("publication:")
        publication = fold(
            app.state.native_publication_review_service.journal.entries(
                session, row, publication_id
            )
        )
        # Exact expired approval is immutable provenance only, never reactivated.
        event = native.preparation.git.event(
            session,
            row,
            operator,
            "github.publication.approved",
            {
                "plan": publication.plan.model_dump(mode="json"),
                "expiresAt": (datetime.now(UTC) - timedelta(seconds=1)).isoformat(),
            },
        )
        event.id = "publication-boundary-fixture"
    available = development_capacity_status(
        app.state.repository.session_factory, 1, review_pending_limit=2
    )
    assert available.status == "available" and available.admittedTasks == 0
    full = development_capacity_status(
        app.state.repository.session_factory, 1, review_pending_limit=1
    )
    assert full.status == "waiting" and full.admittedTasks == 0
    for key in ("results.read", "results.review", "runtime.read"):
        permission = _find_permission(app.state.identity_service, key)
        if permission is None:
            permission = app.state.identity_service.create_definition(
                "permission",
                CreatePermissionRequest(
                    stable_key=key, display_name=key, resource_type="task", action=key
                ),
            )
        if not app.state.identity_service.check_permission_resource_access(
            operator.actor_id, key, "task", publication.plan.task_id
        ).allowed:
            app.state.identity_service.assign_permission(
                operator.actor_id,
                AssignPermissionRequest(
                    permission_id=permission.id,
                    effect="allow",
                    resource_type="task",
                    resource_id=publication.plan.task_id,
                ),
            )

    token = "r" * 48

    def configured(target):
        target.state.remote_control_service = SimpleNamespace(
            access=RemoteControlAccess(
                target.state.identity_service, operator.actor_id, SecretStr(token)
            )
        )
        return target.state.agent_runtime_service.authenticate_actor(operator.actor_id)

    configured(app)
    item = app.state.native_publication_review_service.preview(
        operator, context.workspace_id, publication_id
    )
    seed = tmp_path / "native-paused-seed.db"
    with (
        sqlite3.connect(app.state.settings.database_url.removeprefix("sqlite:///")) as source,
        sqlite3.connect(seed) as target,
    ):
        source.backup(target)

    def clone(name):
        destination = tmp_path / (name + ".db")
        with sqlite3.connect(seed) as source, sqlite3.connect(destination) as target:
            source.backup(target)
        reopened = create_app(database_url="sqlite:///" + destination.as_posix())
        return reopened, configured(reopened)

    def counts(target):
        with target.state.repository.session_factory() as session:
            return tuple(
                session.scalar(select(func.count()).select_from(model))
                for model in (ModelExecutionRow, ArtifactRow)
            )

    target, reviewer = clone("accepted")
    service = target.state.native_publication_review_service
    command = command_from_item(item, reviewer)
    before = counts(target)
    original_commit = target.state.agent_runtime_service.repository.commit_command

    def lose_ack(**kwargs):
        result = original_commit(**kwargs)
        if kwargs["processed_command"].command_type == "review_native_publication":
            raise RuntimeError("lost review commit acknowledgement")
        return result

    monkeypatch.setattr(target.state.agent_runtime_service.repository, "commit_command", lose_ack)
    with pytest.raises(RuntimeError, match="lost review commit acknowledgement"):
        service.decide(reviewer, command)
    target.state.engine.dispose()
    restarted = create_app(database_url=target.state.settings.database_url)
    reviewer = configured(restarted)
    path = f"/api/results/native-publications/{context.workspace_id}/{publication_id}/review"
    with TestClient(restarted, base_url="https://testserver") as client:
        response = client.post(
            path, headers={"Authorization": "Bearer " + token}, json=command.model_dump(mode="json")
        )
        assert response.status_code == 200, response.text
        receipt = response.json()["data"]
        assert (
            receipt["automatic_merge_allowed"] is False
            and receipt["current_validation_claimed"] is False
        )
        assert receipt["physical_capacity_released"] is False
        assert (
            client.post(
                path,
                headers={"Authorization": "Bearer " + token},
                json=command.model_dump(mode="json"),
            ).json()["data"]
            == receipt
        )
    assert counts(restarted) == before
    assert restarted.state.repository.get_task_durable(item.task_id).status == "completed"
    assert (
        restarted.state.agent_runtime_service.repository.load_run(command.run_id).state
        == "succeeded"
    )
    assert (
        development_capacity_status(restarted.state.repository.session_factory, 1).admittedTasks
        == 0
    )
    with restarted.state.repository.session_factory() as session:
        assert (
            len(
                session.scalars(
                    select(AuditEventRow).where(
                        AuditEventRow.event_type == "publication.result_reviewed"
                    )
                ).all()
            )
            == 1
        )
        assert (
            len(
                session.scalars(
                    select(OutboxEventRow).where(
                        OutboxEventRow.event_type == "publication.result_reviewed"
                    )
                ).all()
            )
            == 1
        )
    with pytest.raises(DomainError):
        restarted.state.native_publication_review_service.decide(
            reviewer, command.model_copy(update={"reason": "Different command must not replay"})
        )
    permission = _find_permission(restarted.state.identity_service, "results.review")
    restarted.state.identity_service.assign_permission(
        reviewer.actor_id,
        AssignPermissionRequest(
            permission_id=permission.id,
            effect="deny",
            resource_type="task",
            resource_id=item.task_id,
        ),
    )
    with pytest.raises(DomainError):
        restarted.state.native_publication_review_service.decide(reviewer, command)
    restarted.state.engine.dispose()

    target, reviewer = clone("rejected")
    rejected = target.state.native_publication_review_service.decide(
        reviewer, command_from_item(item, reviewer, decision="reject")
    )
    assert rejected.decision == "reject"
    assert target.state.repository.get_task_durable(item.task_id).status == "cancelled"
    assert (
        target.state.agent_runtime_service.repository.load_run(command.run_id).state == "cancelled"
    )
    target.state.engine.dispose()

    for defect in ("stale", "queue", "publication", "checkpoint", "scope", "stop", "noop"):
        target, reviewer = clone("refuse-" + defect)
        service = target.state.native_publication_review_service
        current_command = command_from_item(item, reviewer)
        if defect == "stale":
            current_command = current_command.model_copy(
                update={"expected_publication_digest": "0" * 64}
            )
        elif defect == "noop":
            with pytest.raises(TypeError):
                target.state.agent_runtime_service.finalize_native_publication_review(
                    current_command,
                    authorize_review=lambda service=service, reviewer=reviewer, current_command=current_command: (
                        service.preflight(reviewer, current_command)
                    ),
                    authorize_commit=lambda session, snapshot, service=service, reviewer=reviewer, current_command=current_command: (
                        service.position(
                            session, reviewer, context.workspace_id, publication_id, current_command
                        )[0]
                    ),
                    domain_effects=lambda session: None,
                )
            assert (
                target.state.agent_runtime_service.repository.load_run(command.run_id).state
                == "paused"
            )
            target.state.engine.dispose()
            continue
        else:
            with target.state.repository.session_factory.begin() as session:
                if defect == "queue":
                    event = session.scalar(
                        select(AuditEventRow).where(AuditEventRow.event_type == QUEUED)
                    )
                    payload = deepcopy(event.payload)
                    payload["payload"]["selection"]["editing_plan_hash"] = "0" * 64
                    event.payload = payload
                elif defect == "publication":
                    event = session.scalar(
                        select(AuditEventRow)
                        .where(AuditEventRow.event_type == "github.publication.entry")
                        .order_by(AuditEventRow.sequence_number.desc())
                    )
                    payload = deepcopy(event.payload)
                    payload["payload"]["entry"]["pr_number"] = 999
                    event.payload = payload
                elif defect == "checkpoint":
                    stored = session.scalar(
                        select(AgentRuntimeCheckpointRow).where(
                            AgentRuntimeCheckpointRow.checkpoint_id == item.review_checkpoint_id
                        )
                    )
                    session.delete(stored)
                elif defect == "scope":
                    row = session.get(TaskRow, item.task_id)
                    row.original_request = "Changed source task after publication"
                else:
                    from app.db.models import SystemStateRow

                    session.get(SystemStateRow, 1).emergency_stop = True
        with pytest.raises(DomainError):
            service.decide(reviewer, current_command)
        assert target.state.repository.get_task_durable(item.task_id).status == "under_review"
        assert (
            target.state.agent_runtime_service.repository.load_run(command.run_id).state == "paused"
        )
        target.state.engine.dispose()

    # Fresh CI metadata is separately authorized after the original lease has
    # gone, both before and after native result acceptance. No execution resumes.
    from app.db.models import TaskLeaseRow
    from app.github_publication.service import PublicationService
    from app.github_publication.transport import RepositoryTarget
    from app.model_providers.inference_capacity import InferenceCapacity
    from app.models.native_publication_observation import ObserveNativePublication
    from app.result_review import post_publication
    from tests.test_github_publication_readiness import observation

    target, reviewer = clone("post-handoff-observation")
    plan = item.publication.plan
    owner_name, repo_name = plan.repository_identity.removeprefix("github.com/").split("/")
    publisher = PublicationService(
        target.state.self_build_native_commit_service,
        target=RepositoryTarget(
            plan.repository_id, owner_name, repo_name, plan.base_branch, "codex/"
        ),
        publisher_ids=plan.publisher_ids,
        validation=None,
        broker=object(),
        configuration_guard=lambda: None,
    )
    target.state.github_publication_service = publisher
    request = ObserveNativePublication(expected_delivery_digest=item.publication.digest)
    calls = []

    def collect(profile, number, base, guard, *, expected_branch, expected_head, review_proofs):
        guard()
        assert expected_head == plan.commit_sha
        calls.append((profile, number, expected_branch))
        return observation(
            repository_id=plan.repository_id,
            pr_number=number,
            head_sha=plan.commit_sha,
            head_sha_after_collection=plan.commit_sha,
            base_sha=base,
            approved_base_sha=base,
            observed_at=datetime.now(UTC),
        )

    monkeypatch.setattr(post_publication, "collect_guarded", collect)
    with pytest.raises(DomainError) as caught:
        post_publication.observe(target, reviewer, context.workspace_id, publication_id, request)
    assert caught.value.code == "NATIVE_PUBLICATION_OBSERVATION_PERMISSION_DENIED" and not calls
    permission = target.state.identity_service.create_definition(
        "permission",
        CreatePermissionRequest(
            stable_key="self_build.github.observe",
            display_name="Observe native PR metadata",
            resource_type="task",
            action="observe",
        ),
    )
    grant = dict(permission_id=permission.id, resource_type="task", resource_id=item.task_id)
    target.state.identity_service.assign_permission(
        reviewer.actor_id, AssignPermissionRequest(effect="allow", **grant)
    )
    slots = target.state.github_observation_slots
    inference = InferenceCapacity(target.state.repository.session_factory, resources=lambda: True)
    inference_claim = inference.try_acquire(30)
    observation_claim = slots.try_acquire(30)
    assert inference_claim is not None and observation_claim is not None
    slots.start(observation_claim, 30)
    before_observe = target.state.agent_runtime_service.repository.load_run(plan.runtime_run_id)
    path = f"/api/results/native-publications/{context.workspace_id}/{publication_id}/observe"
    with TestClient(target, base_url="https://testserver") as client:
        capacity = client.get("/api/system/status").json()["data"]["githubObservationCapacity"]
        assert capacity["status"] == "waiting" and capacity["occupiedSlots"] == 1
        busy = client.post(
            path, headers={"Authorization": "Bearer " + token}, json=request.model_dump()
        )
        assert busy.status_code == 429 and not calls
        assert busy.json()["error"]["code"] == "NATIVE_PUBLICATION_OBSERVATION_CAPACITY_BUSY"
        slots.release(observation_claim)
        observed = client.post(
            path, headers={"Authorization": "Bearer " + token}, json=request.model_dump()
        )
    assert observed.status_code == 200, observed.text
    assert observed.json()["data"]["execution_authorized"] is False
    assert observed.json()["data"]["current_validation_claimed"] is False
    assert observed.json()["data"]["capacity_released"] is False
    assert slots.occupied(slots.clock()) == 0
    assert inference.snapshot().occupiedSlots == 1
    inference.release(inference_claim)
    assert (
        target.state.agent_runtime_service.repository.load_run(plan.runtime_run_id)
        == before_observe
    )
    with target.state.repository.session_factory() as session:
        assert not session.scalar(select(func.count()).select_from(TaskLeaseRow))
    with pytest.raises(DomainError):
        post_publication.observe(
            target,
            reviewer,
            context.workspace_id,
            publication_id,
            request.model_copy(update={"expected_delivery_digest": "0" * 64}),
        )
    assert len(calls) == 1
    target.state.native_publication_review_service.decide(
        reviewer, command_from_item(item, reviewer)
    )
    assert (
        post_publication.observe(
            target, reviewer, context.workspace_id, publication_id, request
        ).observation.pr_number
        == item.publication.pr_number
    )
    assert len(calls) == 2

    from datetime import timedelta

    from app.db.models import SystemStateRow

    drift = "f" * 40 if plan.commit_sha != "f" * 40 else "e" * 40
    for defect in ("stale", "wrong_pr", "head_sha", "head_sha_after_collection", "profile", "stop"):

        def invalid(
            profile,
            number,
            base,
            guard,
            *,
            expected_branch,
            expected_head,
            review_proofs,
            defect=defect,
        ):
            measured = collect(
                profile,
                number,
                base,
                guard,
                expected_branch=expected_branch,
                expected_head=expected_head,
                review_proofs=review_proofs,
            )
            return measured.model_copy(
                update={
                    "stale": {"observed_at": datetime.now(UTC) - timedelta(minutes=2)},
                    "wrong_pr": {"pr_number": number + 1},
                    "head_sha": {"head_sha": drift},
                    "head_sha_after_collection": {"head_sha_after_collection": drift},
                }[defect]
            )

        monkeypatch.setattr(post_publication, "collect_guarded", invalid)
        original_profile = publisher.target
        if defect == "profile":
            from dataclasses import replace

            publisher.target = replace(original_profile, repository_id=plan.repository_id + 1)
        elif defect == "stop":
            with target.state.repository.session_factory.begin() as session:
                session.get(SystemStateRow, 1).emergency_stop = True
        count = len(calls)
        with pytest.raises(DomainError) as caught:
            post_publication.observe(
                target, reviewer, context.workspace_id, publication_id, request
            )
        if defect in {"head_sha", "head_sha_after_collection"}:
            assert caught.value.code == "NATIVE_PUBLICATION_OBSERVATION_HEAD_CHANGED"
        assert len(calls) == count + (1 if defect not in {"profile", "stop"} else 0)
        publisher.target = original_profile
    assert target.state.repository.get_task_durable(item.task_id).status == "completed"
    with target.state.repository.session_factory.begin() as session:
        session.get(SystemStateRow, 1).emergency_stop = False

    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from app.models.native_publication_watch import (
        NativePublicationWatchPolicy,
        NativePublicationWatchTarget,
    )
    from app.result_review.native_publication_watch import NativePublicationWatcher

    watch_target = NativePublicationWatchTarget(
        workspace_id=context.workspace_id,
        publication_id=publication_id,
        delivery_digest=item.publication.digest,
    )
    clock = [datetime.now(UTC)]
    policy = NativePublicationWatchPolicy(
        enabled=True,
        operator_id=reviewer.actor_id,
        targets=(watch_target,),
        interval_seconds=60,
        expires_at=clock[0] + timedelta(hours=1),
    )

    def new_watcher():
        return NativePublicationWatcher(target, policy, clock=lambda: clock[0])

    watcher = new_watcher()
    calls_before_watch = len(calls)
    monkeypatch.setattr(post_publication, "collect_guarded", collect)
    assert NativePublicationWatcher(target, NativePublicationWatchPolicy()).tick() == ()
    assert watcher.tick(stopping=lambda: True) == ()
    assert watcher.tick() == ()
    watch_permission = target.state.identity_service.create_definition(
        "permission",
        CreatePermissionRequest(
            stable_key="self_build.github.watch",
            display_name="Watch native PR metadata",
            resource_type="task",
            action="watch",
        ),
    )
    watch_grant = dict(
        permission_id=watch_permission.id, resource_type="task", resource_id=item.task_id
    )
    target.state.identity_service.assign_permission(
        reviewer.actor_id,
        AssignPermissionRequest(effect="allow", permission_id=watch_permission.id),
    )
    assert watcher.tick() == ()  # A general allow does not authorize this watch.
    assert len(calls) == calls_before_watch
    target.state.identity_service.assign_permission(
        reviewer.actor_id, AssignPermissionRequest(effect="allow", **watch_grant)
    )
    entered, release = Event(), Event()

    def slow_collection(*args, **kwargs):
        measured = collect(*args, **kwargs)
        entered.set()
        assert release.wait(10)
        return measured

    monkeypatch.setattr(post_publication, "collect_guarded", slow_collection)
    with ThreadPoolExecutor(max_workers=1) as pool:
        in_flight = pool.submit(watcher.tick)
        try:
            assert entered.wait(10)
            assert new_watcher().tick() == ()
            assert watcher.current(reviewer, watch_target) is None
        finally:
            release.set()
        (receipt,) = in_flight.result(timeout=10)
    assert receipt.execution_authorized is False
    assert receipt.delivered_commit_sha == plan.commit_sha
    assert receipt.target == watch_target
    assert new_watcher().current(reviewer, watch_target) == receipt
    assert new_watcher().tick() == ()
    assert len(calls) == calls_before_watch + 1

    def lost_ack(*args, **kwargs):
        collect(*args, **kwargs)
        raise DomainError("GITHUB_TRANSPORT_UNAVAILABLE", "Fixture lost result", 503)

    clock[0] += timedelta(minutes=1)
    monkeypatch.setattr(post_publication, "collect_guarded", lost_ack)
    assert watcher.tick() == ()
    assert len(calls) == calls_before_watch + 2
    monkeypatch.setattr(post_publication, "collect_guarded", collect)
    assert new_watcher().tick() == ()
    assert new_watcher().current(reviewer, watch_target) is None
    assert len(calls) == calls_before_watch + 2

    observe = post_publication.observe

    def revoke_after_collection(*args, **kwargs):
        measured = observe(*args, **kwargs)
        target.state.identity_service.assign_permission(
            reviewer.actor_id, AssignPermissionRequest(effect="deny", **watch_grant)
        )
        return measured

    clock[0] += timedelta(minutes=1)
    monkeypatch.setattr(post_publication, "observe", revoke_after_collection)
    assert watcher.tick() == ()
    assert watcher.current(reviewer, watch_target) is None
    assert len(calls) == calls_before_watch + 3
    monkeypatch.setattr(post_publication, "observe", observe)
    clock[0] = policy.expires_at
    assert watcher.tick() == ()
    assert len(calls) == calls_before_watch + 3

    def revoked(profile, number, base, guard, *, expected_branch, expected_head, review_proofs):
        target.state.identity_service.assign_permission(
            reviewer.actor_id, AssignPermissionRequest(effect="deny", **grant)
        )
        guard()
        pytest.fail("Revoked metadata authority reached a response")

    monkeypatch.setattr(post_publication, "collect_guarded", revoked)
    with pytest.raises(DomainError) as caught:
        post_publication.observe(target, reviewer, context.workspace_id, publication_id, request)
    assert caught.value.code == "NATIVE_PUBLICATION_OBSERVATION_PERMISSION_DENIED"
    assert slots.occupied(slots.clock()) == 0
    target.state.engine.dispose()
