"""Policy grants never replace native task, lease or workspace fences."""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import func, select

from app.core.errors import DomainError
from app.db.models import (
    AgentRuntimeRunRow,
    AuditEventRow,
    DevelopmentWorkspaceRow,
    OutboxEventRow,
    SystemStateRow,
)
from app.installed_artifact_verifier import sign_windows_report
from app.main import create_app
from app.models.operational_authorization import (
    ApproveOperatingPolicy,
    ArtifactMeasurement,
    ArtifactReadback,
    OperatingPolicy,
    PolicyWorkspaceRequest,
    RevokeOperatingPolicy,
    SignedArtifactReadback,
    VerifierTrust,
    WorkspaceTarget,
)
from app.operational_authorization import WORKSPACE_DECISION, readback_message
from app.remote_control.access import RemoteControlAccess
from app.self_build.policy import digest
from tests.test_self_build_workspaces import workspace as workspace


@pytest.fixture
def candidate(workspace):
    app, worker, service, reservation, _, _ = workspace
    plan = service.preview(worker, reservation)
    return policy_fixture(app, worker, service, reservation, plan)


def policy_fixture(app, worker, service, reservation, plan):
    access = app.state.remote_control_service.access
    operator = access.authenticate("Bearer " + "x" * 48, secure_transport=True)
    key = Ed25519PrivateKey.generate()
    artifacts = ArtifactMeasurement(
        release="a" * 40,
        host_id="host-1",
        enrollment_sha256="b" * 64,
        controller_manifest_sha256="c" * 64,
        controller_files=12,
        guest_template_sha256="d" * 64,
        guest_template_bytes=2_048,
        protected_acl=True,
    )
    trust = VerifierTrust(
        verifier_id="verifier-1",
        key_id="key-1",
        public_key=key.public_key().public_bytes_raw().hex(),
        staging_principal_id="stager-1",
        reader_script_sha256="1" * 64,
        powershell_sha256="2" * 64,
        approved_artifacts=artifacts,
    )
    app.state.settings.operating_verifier_trust_json = trust.model_dump_json()
    with app.state.repository.session_factory() as session:
        run = service.repository.runtime(session, plan.runtime_run_id)
        spec = json.loads(run.specification_json)
    now = datetime.now(UTC)
    policy = OperatingPolicy(
        task_id=plan.task_id,
        runtime_actor_id=worker.actor_id,
        repository_id=plan.repository_id,
        repository_policy_digest=plan.policy_digest,
        base_sha=plan.base_sha,
        run_spec_sha256=digest(spec),
        artifacts=artifacts,
        verifier_trust_sha256=digest(trust.model_dump(mode="json")),
        starts_at=now - timedelta(seconds=1),
        expires_at=now + timedelta(hours=1),
        decision_lifetime_seconds=300,
    )
    return SimpleNamespace(
        app=app,
        worker=worker,
        service=service,
        reservation=reservation,
        operator=operator,
        authorization=app.state.operating_authorization,
        policy=policy,
        key=key,
        trust=trust,
    )


def policy_request(policy):
    return ApproveOperatingPolicy(
        policy=policy, expected_policy_sha256=digest(policy.model_dump(mode="json"))
    )


def signed_readback(candidate, approved, **changes):
    readback = ArtifactReadback(
        **(
            dict(
                policy_id=approved.policy_id,
                policy_sha256=approved.policy_sha256,
                challenge=approved.challenge,
                verifier_id=candidate.trust.verifier_id,
                key_id=candidate.trust.key_id,
                observed_at=datetime.now(UTC),
                measurement=candidate.trust.approved_artifacts,
            )
            | changes
        )
    )
    return SignedArtifactReadback(
        readback=readback, signature=candidate.key.sign(readback_message(readback)).hex()
    )


def reservation_request(candidate, approved, receipt_id):
    return PolicyWorkspaceRequest(
        **candidate.reservation.model_dump(exclude={"approval_id"}),
        policy_id=approved.policy_id,
        receipt_id=receipt_id,
    )


def approved_reservation(candidate):
    approved = candidate.authorization.approve(candidate.operator, policy_request(candidate.policy))
    receipt = candidate.authorization.accept_readback(
        candidate.operator, signed_readback(candidate, approved)
    )
    return approved, reservation_request(candidate, approved, receipt.receipt_id)


def counts(app):
    with app.state.repository.session_factory() as session:
        return (
            session.scalar(select(func.count()).select_from(DevelopmentWorkspaceRow)),
            session.scalar(
                select(func.count())
                .select_from(AuditEventRow)
                .where(AuditEventRow.event_type == WORKSPACE_DECISION)
            ),
            session.scalar(
                select(func.count())
                .select_from(OutboxEventRow)
                .where(OutboxEventRow.event_type == WORKSPACE_DECISION)
            ),
        )


def test_evaluation_is_read_only_and_concurrent_reservation_is_single_use(candidate):
    _, request = approved_reservation(candidate)
    result = candidate.service.evaluate_policy_reservation(candidate.worker, request)
    assert result.eligible and result.plan_hash == request.expected_plan_hash
    assert counts(candidate.app) == (0, 0, 0)
    with ThreadPoolExecutor(max_workers=2) as pool:
        calls = [
            pool.submit(candidate.service.reserve_under_policy, candidate.worker, request)
            for _ in range(2)
        ]
        first, second = (call.result(timeout=20) for call in calls)
    assert first == second
    assert counts(candidate.app) == (1, 1, 1)
    with candidate.app.state.repository.session_factory() as session:
        decision = session.get(AuditEventRow, first.approval_id)
        assert decision.event_type == WORKSPACE_DECISION
        assert request.lease_token not in json.dumps(decision.payload)


@pytest.mark.parametrize("failure", ["hash", "key", "challenge", "verifier", "signature"])
def test_receipt_authentication_fails_closed(candidate, failure):
    approved = candidate.authorization.approve(candidate.operator, policy_request(candidate.policy))
    changes = {
        "hash": {
            "measurement": candidate.trust.approved_artifacts.model_copy(
                update={"guest_template_sha256": "e" * 64}
            )
        },
        "key": {"key_id": "foreign-key"},
        "challenge": {"challenge": "e" * 64},
        "verifier": {"verifier_id": candidate.trust.staging_principal_id},
        "signature": {},
    }[failure]
    receipt = signed_readback(candidate, approved, **changes)
    if failure == "signature":
        receipt = receipt.model_copy(update={"signature": "0" * 128})
    with pytest.raises(DomainError) as error:
        candidate.authorization.accept_readback(candidate.operator, receipt)
    expected = (
        "OPERATING_READBACK_UNAUTHENTICATED"
        if failure == "signature"
        else "OPERATING_READBACK_MISMATCH"
    )
    assert error.value.code == expected
    assert counts(candidate.app) == (0, 0, 0)


def test_receipt_retry_is_idempotent_but_remeasurement_cannot_reuse_challenge(candidate):
    approved = candidate.authorization.approve(candidate.operator, policy_request(candidate.policy))
    signed = signed_readback(candidate, approved, observed_at=approved.approved_at)
    receipt = candidate.authorization.accept_readback(candidate.operator, signed)
    assert candidate.authorization.accept_readback(candidate.operator, signed) == receipt
    different = signed_readback(candidate, approved)
    with pytest.raises(DomainError) as error:
        candidate.authorization.accept_readback(candidate.operator, different)
    assert error.value.code == "OPERATING_READBACK_CHALLENGE_USED"


@pytest.mark.parametrize(
    ("failure", "code"),
    [
        ("missing", "OPERATING_READBACK_REQUIRED"),
        ("plan", "SELF_BUILD_PLAN_CHANGED"),
        ("lease", "TASK_LEASE_LOST"),
        ("revoked", "OPERATING_POLICY_REVOKED"),
        ("stop", "EMERGENCY_STOP_ACTIVE"),
        ("rotated", "OPERATING_VERIFIER_TRUST_CHANGED"),
    ],
)
def test_workspace_effect_requires_current_exact_authority(candidate, failure, code):
    approved, request = approved_reservation(candidate)
    if failure == "missing":
        request = request.model_copy(update={"receipt_id": "missing"})
    elif failure == "plan":
        request = request.model_copy(update={"expected_plan_hash": "0" * 64})
    elif failure == "lease":
        request = request.model_copy(update={"lease_token": "different"})
    elif failure == "revoked":
        candidate.authorization.revoke(
            candidate.operator,
            approved.policy_id,
            RevokeOperatingPolicy(expected_policy_sha256=approved.policy_sha256),
        )
    elif failure == "stop":
        with candidate.app.state.task_leases._write() as session:
            session.get(SystemStateRow, 1).emergency_stop = True
    elif failure == "rotated":
        trust = candidate.trust.model_copy(update={"key_id": "key-2"})
        candidate.app.state.settings.operating_verifier_trust_json = trust.model_dump_json()
    with pytest.raises(DomainError) as error:
        candidate.service.reserve_under_policy(candidate.worker, request)
    assert error.value.code == code
    assert counts(candidate.app) == (0, 0, 0)


@pytest.mark.parametrize("field", ["runtime_actor_id", "base_sha", "run_spec_sha256"])
def test_policy_miss_does_not_issue_authority(candidate, field):
    value = {
        "runtime_actor_id": "other-actor",
        "base_sha": "0" * 40,
        "run_spec_sha256": digest({"autonomous_execution": {"model_name": "another-model"}}),
    }[field]
    candidate.policy = candidate.policy.model_copy(update={field: value})
    _, request = approved_reservation(candidate)
    assert not candidate.service.evaluate_policy_reservation(candidate.worker, request).eligible
    with pytest.raises(DomainError) as error:
        candidate.service.reserve_under_policy(candidate.worker, request)
    assert error.value.code == "OPERATING_POLICY_SCOPE_DENIED"
    assert counts(candidate.app) == (0, 0, 0)


def test_worker_cannot_approve_revoke_or_publish_verifier_evidence(candidate):
    from app.operating_policy_router import router

    approved = candidate.authorization.approve(candidate.operator, policy_request(candidate.policy))
    with pytest.raises(DomainError):
        candidate.authorization.approve(candidate.worker, policy_request(candidate.policy))
    with pytest.raises(DomainError):
        candidate.authorization.revoke(
            candidate.worker,
            approved.policy_id,
            RevokeOperatingPolicy(expected_policy_sha256=approved.policy_sha256),
        )
    with pytest.raises(DomainError):
        candidate.authorization.accept_readback(
            candidate.worker, signed_readback(candidate, approved)
        )
    candidate.app.include_router(router)
    with TestClient(candidate.app, base_url="https://testserver") as client:
        response = client.post(
            "/api/remote/operating-policies/approve",
            headers={"x-jarvis-actor-id": candidate.worker.actor_id},
            json=policy_request(candidate.policy).model_dump(mode="json"),
        )
    assert response.status_code == 401


def test_restart_preserves_decision_and_revocation(candidate):
    approved, request = approved_reservation(candidate)
    reservation = candidate.service.reserve_under_policy(candidate.worker, request)
    app = create_app(database_url=str(candidate.app.state.engine.url))
    app.state.settings.self_build_enabled = True
    app.state.settings.self_build_repositories_json = (
        candidate.app.state.settings.self_build_repositories_json
    )
    app.state.settings.operating_verifier_trust_json = candidate.trust.model_dump_json()
    app.state.remote_control_service = SimpleNamespace(
        access=RemoteControlAccess(
            app.state.identity_service, candidate.operator.actor_id, SecretStr("x" * 48)
        )
    )
    try:
        service = app.state.self_build_workspace_service
        assert service.reserve_under_policy(candidate.worker, request) == reservation
        app.state.operating_authorization.revoke(
            candidate.operator,
            approved.policy_id,
            RevokeOperatingPolicy(expected_policy_sha256=approved.policy_sha256),
        )
        with pytest.raises(DomainError) as error:
            service.reserve_under_policy(candidate.worker, request)
        assert error.value.code == "OPERATING_POLICY_REVOKED"
        assert counts(app) == (1, 1, 1)
    finally:
        app.state.engine.dispose()


def test_expired_decision_cannot_be_replayed(candidate, monkeypatch):
    from app.self_build import service as workspace_service

    _, request = approved_reservation(candidate)
    reservation = candidate.service.reserve_under_policy(candidate.worker, request)
    with candidate.app.state.repository.session_factory() as session:
        record = session.get(AuditEventRow, reservation.approval_id)
        later = datetime.fromisoformat(record.payload["payload"]["expires_at"])

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return later.astimezone(tz)

    monkeypatch.setattr(workspace_service, "datetime", Clock)
    with pytest.raises(DomainError) as error:
        candidate.service.reserve_under_policy(candidate.worker, request)
    assert error.value.code == "OPERATING_POLICY_DECISION_SPENT"
    assert counts(candidate.app) == (1, 1, 1)


def test_policy_expiry_blocks_new_effect_and_stop_still_allows_revocation(candidate, monkeypatch):
    from app.self_build import service as workspace_service

    candidate.policy = candidate.policy.model_copy(
        update={"expires_at": datetime.now(UTC) + timedelta(seconds=30)}
    )
    approved, request = approved_reservation(candidate)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return approved.policy.expires_at.astimezone(tz)

    monkeypatch.setattr(workspace_service, "datetime", Clock)
    with pytest.raises(DomainError) as error:
        candidate.service.reserve_under_policy(candidate.worker, request)
    assert error.value.code == "OPERATING_POLICY_EXPIRED"
    with candidate.app.state.task_leases._write() as session:
        session.get(SystemStateRow, 1).emergency_stop = True
    body = RevokeOperatingPolicy(expected_policy_sha256=approved.policy_sha256)
    revocation = candidate.authorization.revoke(candidate.operator, approved.policy_id, body)
    assert (
        candidate.authorization.revoke(candidate.operator, approved.policy_id, body) == revocation
    )
    assert counts(candidate.app) == (0, 0, 0)


def test_modified_native_model_spec_cannot_reuse_old_policy(candidate):
    _, request = approved_reservation(candidate)
    with candidate.app.state.task_leases._write() as session:
        run = session.get(AgentRuntimeRunRow, request.runtime_run_id)
        specification = json.loads(run.specification_json)
        specification["autonomous_execution"] = {"model_name": "different-model"}
        run.specification_json = json.dumps(specification)
    with pytest.raises(DomainError) as error:
        candidate.service.reserve_under_policy(candidate.worker, request)
    assert error.value.code == "OPERATING_EVIDENCE_INVALID"
    assert counts(candidate.app) == (0, 0, 0)


def test_changed_decision_audit_does_not_authorize_replay(candidate):
    _, request = approved_reservation(candidate)
    reservation = candidate.service.reserve_under_policy(candidate.worker, request)
    with candidate.app.state.task_leases._write() as session:
        record = session.get(AuditEventRow, reservation.approval_id)
        payload = record.payload["payload"] | {"worker_id": "unrelated-worker"}
        record.payload = record.payload | {"payload": payload}
    with pytest.raises(DomainError) as error:
        candidate.service.reserve_under_policy(candidate.worker, request)
    assert error.value.code == "OPERATING_POLICY_DECISION_SPENT"
    assert counts(candidate.app) == (1, 1, 1)


def test_windows_verifier_binds_account_and_measured_host(candidate):
    guid = "d403ccbb-d11d-401e-adb8-3db7b1e3bbbf"
    artifacts = candidate.trust.approved_artifacts.model_copy(
        update={"host_id": sha256(guid.encode("ascii")).hexdigest()}
    )
    trust = candidate.trust.model_copy(
        update={"approved_artifacts": artifacts, "verifier_id": "S-1-5-21-1-2-3-1004"}
    )
    candidate.app.state.settings.operating_verifier_trust_json = trust.model_dump_json()
    policy = candidate.policy.model_copy(
        update={
            "artifacts": artifacts,
            "verifier_trust_sha256": digest(trust.model_dump(mode="json")),
        }
    )
    approved = candidate.authorization.approve(candidate.operator, policy_request(policy))
    report = {
        "sid": trust.verifier_id,
        "machine_guid": guid,
        "result": {
            "Action": "IndependentInstalledArtifactReadback",
            "ObservedAtUtc": datetime.now(UTC).isoformat(),
            "Release": artifacts.release,
            "EnrollmentSha256": artifacts.enrollment_sha256,
            "ControllerManifestSha256": artifacts.controller_manifest_sha256,
            "ControllerFilesVerified": artifacts.controller_files,
            "InertGuestTemplateSha256": artifacts.guest_template_sha256,
            "InertGuestTemplateBytes": artifacts.guest_template_bytes,
        },
    }
    for altered in (
        report | {"sid": trust.staging_principal_id},
        report | {"machine_guid": "b2962db5-42be-4c75-ba3b-37ac11579b31"},
    ):
        with pytest.raises(ValueError, match="readback does not match"):
            sign_windows_report(approved, trust, altered, candidate.key, now=datetime.now(UTC))
    signed = sign_windows_report(approved, trust, report, candidate.key, now=datetime.now(UTC))
    receipt = candidate.authorization.accept_readback(candidate.operator, signed)
    assert receipt.readback.measurement == artifacts


def test_one_policy_and_readback_cover_only_the_enumerated_native_tasks(candidate):
    from app.db.models import IdentityPermissionRow
    from app.models.agent_runtime import (
        ClaimAgentRunCommand,
        CreateAgentRunCommand,
        QueueAgentRunCommand,
    )
    from app.models.identity import AssignPermissionRequest
    from tests.agent_runtime_testkit import make_spec, ts
    from tests.test_task_leases import create_task

    app = candidate.app
    client = TestClient(app)
    second_task = create_task(client, "Second native workspace in approved cohort")
    client.close()
    with app.state.repository.session_factory() as session:
        permissions = session.scalars(
            select(IdentityPermissionRow).where(
                IdentityPermissionRow.stable_key.in_(
                    [
                        "runtime.read",
                        "runtime.create",
                        "runtime.queue",
                        "runtime.execute",
                        "self_build.workspace",
                    ]
                )
            )
        ).all()
    for principal in (candidate.worker, candidate.operator):
        for permission in permissions:
            app.state.identity_service.assign_permission(
                principal.actor_id,
                AssignPermissionRequest(
                    permission_id=permission.id,
                    effect="allow",
                    resource_type="task",
                    resource_id=second_task,
                ),
            )

    spec = make_spec(run_id="run-cohort", task_id=second_task, agent_id=candidate.worker.actor_id)
    runtime = app.state.agent_runtime_service
    runtime.handle_authorized(
        CreateAgentRunCommand(
            specification=spec, command_id="cohort-create", expected_run_version=0, timestamp=ts(0)
        ),
        candidate.worker,
    )
    runtime.handle_authorized(
        QueueAgentRunCommand(
            run_id=spec.run_id, command_id="cohort-queue", expected_run_version=1, timestamp=ts(1)
        ),
        candidate.worker,
    )
    leases = app.state.task_leases
    worker = leases.register_worker("cohort-worker", "cohort-worker", lease_seconds=3600)
    acquired = leases.acquire_task(worker.id, task_id=second_task, lease_seconds=3600)
    assert acquired is not None
    _, lease = acquired
    runtime.handle_authorized(
        ClaimAgentRunCommand(
            run_id=spec.run_id,
            command_id="cohort-claim",
            expected_run_version=2,
            timestamp=ts(2),
            executor_reference=worker.id,
        ),
        candidate.worker,
    )
    second_intent = candidate.reservation.model_copy(update={"runtime_run_id": spec.run_id})
    second_plan = candidate.service.preview(candidate.worker, second_intent)
    with app.state.repository.session_factory() as session:
        row = session.get(AgentRuntimeRunRow, spec.run_id)
        target = WorkspaceTarget(
            task_id=second_task,
            run_spec_sha256=digest(json.loads(row.specification_json)),
        )
    candidate.policy = OperatingPolicy.model_validate(
        candidate.policy.model_dump(mode="json") | {"additional_targets": [target]}
    )
    approved, first_request = approved_reservation(candidate)
    second_request = first_request.model_copy(
        update={
            "runtime_run_id": spec.run_id,
            "expected_plan_hash": second_plan.plan_hash,
            "worker_id": worker.id,
            "lease_token": lease.leaseToken,
        }
    )
    first = candidate.service.reserve_under_policy(candidate.worker, first_request)
    second = candidate.service.reserve_under_policy(candidate.worker, second_request)
    assert first.workspace_id != second.workspace_id
    assert first.approval_id != second.approval_id
    assert candidate.service.reserve_under_policy(candidate.worker, second_request) == second
    assert counts(app) == (2, 2, 2)

    candidate.authorization.revoke(
        candidate.operator,
        approved.policy_id,
        RevokeOperatingPolicy(expected_policy_sha256=approved.policy_sha256),
    )
    for request in (first_request, second_request):
        with pytest.raises(DomainError) as error:
            candidate.service.reserve_under_policy(candidate.worker, request)
        assert error.value.code == "OPERATING_POLICY_REVOKED"


def test_cohort_rejects_repeated_task_targets(candidate):
    payload = candidate.policy.model_dump(mode="json")
    payload["additional_targets"] = [
        {"task_id": candidate.policy.task_id, "run_spec_sha256": "0" * 64}
    ]
    with pytest.raises(ValueError, match="each task may appear only once"):
        OperatingPolicy.model_validate(payload)
