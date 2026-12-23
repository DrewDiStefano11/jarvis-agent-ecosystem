"""The isolated installation service measures standing tasks without an operator."""

from datetime import UTC, datetime, timedelta
from hashlib import sha256
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from pydantic import ValidationError
from sqlalchemy import select

from app.core.errors import DomainError
from app.db.models import AuditEventRow
from app.models.operational_authorization import (
    MachineInstallationTrust,
    RuntimeGrantIntent,
    RuntimeGrantRequest,
    SourceValidationLimits,
)
from app.operating_installation import attest_pending
from app.operational_authorization import READBACK_ACCEPTED
from tests.test_operational_authorization import (
    policy_request,
    reservation_request,
    signed_readback,
)
from tests.test_standing_authorization import (
    attest_review,
    configure,
    start,
)
from tests.test_standing_authorization import candidate as candidate
from tests.test_standing_authorization import live_deadline as live_deadline
from tests.test_standing_authorization import workspace as workspace

GUID = "aafec733-e0b5-4c78-a148-baf538148c11"
pytestmark = pytest.mark.parametrize("workspace", ["scheduled_development"], indirect=True)


def machine(c, *, attest=True):
    scope = configure(c, attest=False)
    pins = c.trust.approved_artifacts.model_copy(
        update={"host_id": sha256(GUID.encode()).hexdigest()}
    )
    c.trust = MachineInstallationTrust(
        mode="installed-controller-v1",
        public_key=c.key.public_key().public_bytes_raw().hex(),
        key_id="installation-k1",
        reader_script_sha256="1" * 64,
        powershell_sha256="2" * 64,
        approved_artifacts=pins,
        standing=scope,
    )
    c.app.state.settings.operating_verifier_trust_json = c.trust.model_dump_json()
    c.authorization.runtime_installation = (c.trust, lambda: None)
    if attest:
        attest_review(c)
    report = dict(
        sid="S-1-5-18",
        machine_guid=GUID.upper(),
        result={
            "Action": "AutomatedInstalledArtifactReadback",
            "Release": pins.release,
            "EnrollmentSha256": pins.enrollment_sha256,
            "ControllerManifestSha256": pins.controller_manifest_sha256,
            "ControllerFilesVerified": pins.controller_files,
            "InertGuestTemplateSha256": pins.guest_template_sha256,
            "InertGuestTemplateBytes": pins.guest_template_bytes,
        },
    )
    count = []

    def measure():
        count.append(1)
        report["result"].setdefault("ObservedAtUtc", datetime.now(UTC))
        return report

    return SimpleNamespace(
        measure=measure,
        report=report,
        count=count,
        app=c.app,
        trust=c.trust,
        guard=lambda: None,
        signing_key=lambda: c.key,
    )


@pytest.mark.parametrize("fault", [None, "stale_readback", "wrong_key"])
def test_installation_check_validates_empty_queue_without_attesting(
    candidate, fault, tmp_path, monkeypatch, capsys
):
    import sys
    from contextlib import contextmanager

    from app import operating_installation, operating_release

    sensor = machine(candidate, attest=False)
    if fault == "stale_readback":
        sensor.report["result"]["ObservedAtUtc"] = datetime.now(UTC) - timedelta(minutes=6)
    if fault == "wrong_key":
        sensor.signing_key = Ed25519PrivateKey.generate
    protected = operating_installation.InstalledController(
        sensor.app, tmp_path, sensor.trust, sensor.guard
    )
    monkeypatch.setattr(type(protected), "measure", lambda _: sensor.measure())
    monkeypatch.setattr(type(protected), "signing_key", lambda _: sensor.signing_key())

    @contextmanager
    def installed(*, privileged):
        assert not privileged
        yield protected

    def unexpected(*_):
        pytest.fail("installation check must never issue receipts")

    monkeypatch.setattr(operating_installation, "installed_controller", installed)
    monkeypatch.setattr(operating_installation, "attest_pending", unexpected)
    monkeypatch.setattr(operating_release, "attest_releases", unexpected)
    monkeypatch.setattr(sys, "argv", ["operating_installation", "--check-installation"])
    if fault is None:
        operating_installation.main()
        assert "matched enrollment" in capsys.readouterr().out
    else:
        with pytest.raises(SystemExit) as error:
            operating_installation.main()
        assert error.value.code == 1
        assert not capsys.readouterr().out
    assert sensor.count == [1]


def test_automatic_measurement_issues_lease_bound_workspace_without_manual_verifier(candidate):
    c = candidate
    sensor = machine(c)
    assert "verifier_id" not in c.trust.model_dump()
    assert "staging_principal_id" not in c.trust.model_dump()
    auth = c.authorization
    intent = start(c)
    assert attest_pending(sensor) == 0 and not sensor.count
    approval = auth.issue_standing(c.worker, intent)
    with pytest.raises(DomainError, match=".*") as missing:
        auth.standing_receipt(c.worker, approval.policy_id)
    assert missing.value.code == "INSTALLATION_CHECK_PENDING"
    # Even a valid signature cannot be supplied through operator/worker upload routes.
    for action, actor in (
        (auth.accept_readback, c.operator),
        (auth.accept_standing_readback, c.worker),
    ):
        with pytest.raises(DomainError):
            action(actor, signed_readback(c, approval))
    assert attest_pending(sensor) == 1
    assert attest_pending(sensor) == 0 and sensor.count == [1]
    receipt = auth.standing_receipt(c.worker, approval.policy_id)
    with pytest.raises(DomainError):
        auth.standing_receipt(c.operator, approval.policy_id)
    assert receipt.readback.verifier_id == "installed-controller-v1"
    with c.app.state.repository.session_factory() as session:
        row = session.get(AuditEventRow, receipt.receipt_id)
        assert row.actor == "installed-controller-v1"
        assert row.event_type == READBACK_ACCEPTED
    work = reservation_request(c, approval, receipt.receipt_id)
    from app.operating_development import OperatingDevelopment

    reserved, use = OperatingDevelopment(c.app).reserve(c.worker, intent)
    assert use.policy_id == approval.policy_id
    assert use.receipt_id == receipt.receipt_id
    assert OperatingDevelopment(c.app).reserve(c.worker, intent) == (reserved, use)
    grant_intent = RuntimeGrantIntent.model_validate(work.model_dump(exclude={"runtime_grant_id"}))
    grants = c.app.state.operating_runtime_grants
    plan = grants.preview(c.worker, grant_intent)
    grant = grants.issue(
        c.worker,
        RuntimeGrantRequest(
            **grant_intent.model_dump(),
            expected_grant_plan_sha256=plan.plan_sha256,
        ),
    )
    reservation = c.service.reserve_under_policy(
        c.worker, work.model_copy(update={"runtime_grant_id": grant.grant_id})
    )
    assert reservation == reserved
    assert reservation.plan.plan_hash == intent.expected_plan_hash
    with pytest.raises(DomainError):
        auth.approve(c.operator, policy_request(c.policy))


@pytest.mark.parametrize(
    "fault",
    [
        "controller",
        "guest",
        "host",
        "reader",
        "time",
        "key",
        "profile",
        "stopped",
        "acl",
        "enrollment",
    ],
)
def test_controller_refuses_changed_or_untrusted_measurement(candidate, fault):
    c = candidate
    sensor = machine(c)
    approval = c.authorization.issue_standing(c.worker, start(c))
    result = sensor.report["result"]
    if fault == "controller":
        result["ControllerFilesVerified"] += 1
    elif fault == "guest":
        result["InertGuestTemplateSha256"] = "9" * 64
    elif fault == "host":
        sensor.report["machine_guid"] = "a" * 8 + GUID[8:]
    elif fault == "reader":
        result["Action"] = "IndependentInstalledArtifactReadback"
    elif fault == "time":
        result["ObservedAtUtc"] = datetime.now(UTC) - timedelta(minutes=6)
    elif fault == "key":
        sensor.signing_key = Ed25519PrivateKey.generate
    elif fault == "profile":
        sensor.trust = c.trust.model_copy(update={"key_id": "wrong"})
    elif fault == "stopped":

        def cancel():
            raise DomainError("OPERATING_POLICY_STOPPED", "Stopped", 403)

        sensor.guard = cancel
    elif fault == "acl":
        result["protected_acl"] = False
    else:
        result["EnrollmentSha256"] = "e" * 64
    with pytest.raises((DomainError, ValueError)):
        attest_pending(sensor)
    with c.app.state.repository.session_factory() as session:
        assert not session.scalar(
            select(AuditEventRow).where(AuditEventRow.event_type == READBACK_ACCEPTED)
        )
    with pytest.raises(DomainError):
        c.authorization.standing_receipt(c.worker, approval.policy_id)


def test_installation_authority_cannot_be_used_to_activate_a_vm(candidate):
    c = candidate
    sensor = machine(c)
    trust = sensor.trust.model_dump(mode="json")
    with pytest.raises(ValidationError):
        MachineInstallationTrust.model_validate(
            trust | {"public_key": trust["standing"]["reviewer_public_key"]}
        )
    trust["standing"]["hyper_v"] = {
        "vm_id": GUID,
        "provisioning_sha256": "f" * 64,
        "source_image_max_bytes": 1024,
    }
    with pytest.raises(ValidationError):
        MachineInstallationTrust.model_validate(trust)
    trust["activation_digest"] = "4" * 64
    assert MachineInstallationTrust.model_validate(trust).activation_digest == "4" * 64


def test_non_standing_policies_also_exclude_controller_and_governance(candidate):
    c = candidate
    scope = configure(c)
    for path in (
        "apps/api/app/routine_integration.py",
        "apps/api/app/routine_deployment.py",
        "apps/api/app/routine_changes.py",
        "apps/api/app/operating_installation.py",
        "apps/api/app/source_mutation/service.py",
        "docs/operating-release-acceptance.md",
        "docs/code-review-checklist.md",
        "docs/routine-operation.md",
    ):
        with pytest.raises(ValidationError):
            SourceValidationLimits.model_validate(
                scope.source_validation.model_dump() | {"allowed_paths": (path,)}
            )


@pytest.mark.parametrize("fault", ["", "tampered", "time", "replayed", "key"])
def test_release_proof_is_bound_to_machine_installation_and_exact_merged_candidate(
    candidate, fault
):
    from app.operating_release import seal_installation, verify_installation
    from tests.test_routine_changes import change
    from tests.test_routine_deployment import release

    c = candidate
    sensor = machine(c)
    approval = c.authorization.issue_standing(c.worker, start(c))
    original = release(change())
    rev = original.model_copy(
        update={
            "policy_id": approval.policy_id,
            "repository_id": 1234,
            "code": original.code.model_copy(update={"base_sha": approval.policy.base_sha}),
        }
    )
    observed = seal_installation(sensor, approval, rev)
    now = datetime.now(UTC)
    if fault == "time":
        now += timedelta(minutes=6)
    if fault == "replayed":
        rev = rev.model_copy(update={"tree": "e" * 40})
    if fault == "key":
        sensor.trust = sensor.trust.model_copy(update={"public_key": "d" * 64})
    if fault == "tampered":
        observed = observed.model_copy(update={"signature": "2" * 128})
    if fault:
        with pytest.raises(DomainError):
            verify_installation(sensor.trust, approval, rev, observed, now)
    else:
        verify_installation(sensor.trust, approval, rev, observed, now)
        with pytest.raises(DomainError):
            c.authorization.verify_readback(approval, c.trust, observed, now)


def test_merged_deployment_request_receives_automatic_fresh_proof_once(candidate):
    from dataclasses import asdict

    from app.github_publication.transport import RepositoryTarget
    from app.operating_integration import (
        MERGE_CLAIM,
        MERGED,
        READY_CLAIM,
        READY_CONFIRMED,
        DraftReference,
        ProtectedIntegration,
        integration_fingerprint,
    )
    from app.operating_release import (
        attest_releases,
        merged_release,
        release_proof,
        request_measurement,
    )
    from app.operating_rollout import enrolled_release
    from app.routine_integration import IntegrationScope, Result
    from app.self_build.policy import digest
    from tests.test_routine_changes import change
    from tests.test_routine_deployment import release

    c = candidate
    sensor = machine(c, attest=False)
    target = RepositoryTarget(1234, "owner", "repo", "main", "codex/")
    integration_scope = IntegrationScope(
        sensor.trust.standing.source_validation.allowed_paths, (1,), 2, 3
    )
    scope = sensor.trust.standing.model_copy(
        update={
            "integration_scope_sha256": integration_fingerprint(integration_scope, target),
            "deployment_scope_sha256": "f" * 64,
        }
    )
    sensor.trust = c.trust = sensor.trust.model_copy(update={"standing": scope})
    c.app.state.settings.operating_verifier_trust_json = c.trust.model_dump_json()
    c.authorization.runtime_installation = (c.trust, lambda: None)
    attest_review(c)
    approval = c.authorization.issue_standing(c.worker, start(c))
    ref = DraftReference(approval.policy_id, "jarvis-" + "1" * 32, "op-001")
    assert attest_pending(sensor) == 1
    # This fixture exercises installation proof from a simulated settled handoff.
    service = SimpleNamespace(
        native=SimpleNamespace(
            app=c.app,
            preparation=SimpleNamespace(runtime=c.app.state.agent_runtime_service),
            repository=SimpleNamespace(
                lookup=lambda session, workspace: SimpleNamespace(task_id=approval.policy.task_id)
            ),
        ),
        target=target,
    )
    integration = ProtectedIntegration(
        service,
        integration_scope,
        installation_guard=lambda: None,
    )
    integration.authorized = lambda session, reference: c.authorization.approval_record(
        session, reference.policy_id
    )
    example = release(change())
    code = example.code.model_copy(update={"base_sha": approval.policy.base_sha})
    claim = {
        "pr": 12,
        "base": code.base_sha,
        "head": code.head_sha,
        "risk": "low",
        "tree": example.tree,
    }
    result = Result("merged", example.tree, example.risk, example.revision)
    snapshot = SimpleNamespace(
        operation_id=ref.operation_id,
        pr_number=12,
        plan=SimpleNamespace(commit_sha=code.head_sha, approved_base_sha=code.base_sha),
    )
    integration._handoff = lambda session, actor, row, current: None
    integration._fresh = lambda kind, evidence, current, validation, reviews: None
    claim.update(node_id="test-pr", repository_id=1234, integrator_id=3)
    with pytest.raises(DomainError):
        integration._event(ref, MERGE_CLAIM, claim, snapshot=snapshot)
    ready = integration._event(ref, READY_CLAIM, claim, snapshot=snapshot)
    integration._event(ref, READY_CONFIRMED, {**claim, "ready_claim_id": ready}, snapshot=snapshot)
    integration._event(ref, MERGE_CLAIM, claim, snapshot=snapshot)
    with pytest.raises(DomainError):
        request_measurement(integration, ref)
    integration._event(
        ref,
        MERGED,
        {
            "pr": 12,
            "repository_id": 1234,
            "code": code.model_dump(mode="json"),
            "validation": digest("test"),
            "result": asdict(result),
        },
    )
    assert not request_measurement(integration, ref)
    assert not request_measurement(integration, ref)
    assert attest_releases(sensor) == 1
    assert attest_releases(sensor) == 0 and len(sensor.count) == 2
    assert request_measurement(integration, ref)
    with c.authorization.leases.session_factory() as session:
        current, rev, evidence, observed = merged_release(c.authorization, session, ref)
        assert (
            current == approval
            and rev.code == code
            and claim.items() <= evidence.items()
            and observed == result
        )
        assert release_proof(c.authorization, session, approval, rev)
        with pytest.raises(DomainError):
            enrolled_release(integration, session, ref, "9" * 64)
        assert enrolled_release(integration, session, ref, "f" * 64)[1] == rev
        with pytest.raises(DomainError):
            merged_release(
                c.authorization, session, DraftReference(ref.policy_id, "bad", ref.operation_id)
            )
