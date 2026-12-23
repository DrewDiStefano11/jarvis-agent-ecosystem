"""Authenticate a routine release using the service's own fresh installation measurement."""

from dataclasses import asdict
from datetime import UTC, datetime, timedelta

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from sqlalchemy import select

from app.core.errors import DomainError
from app.db.models import AuditEventRow
from app.installed_artifact_verifier import (
    InstalledResult,
    WindowsReport,
    require_installed_measurement,
)
from app.models.operational_authorization import (
    ArtifactReadback,
    MachineInstallationTrust,
    SignedArtifactReadback,
)
from app.operating_integration import MERGE_CLAIM, MERGED, DraftReference, ProtectedIntegration
from app.operating_standing import require_scope
from app.operational_authorization import POLICY_REVOKED, READBACK_ACCEPTED, readback_message
from app.routine_changes import Risk
from app.routine_deployment import OPENED, ApplicationRelease, _check
from app.routine_integration import Result
from app.self_build.policy import digest

REQUESTED = "routine_release.check_requested"
VERIFIED = "routine_release.installation_verified"


def _challenge(trust, approval, candidate):
    _check(
        isinstance(trust, MachineInstallationTrust)
        and approval.policy.standing_evidence_sha256 is not None
        and trust.approved_artifacts == approval.policy.artifacts
        and digest(trust.model_dump(mode="json")) == approval.policy.verifier_trust_sha256
        and approval.policy_sha256 == digest(approval.policy.model_dump(mode="json"))
        and candidate.policy_id == approval.policy_id
        and candidate.code.base_sha == approval.policy.base_sha
        and approval.policy.draft_publication is not None
        and candidate.repository_id == approval.policy.draft_publication.repository_id
        and candidate.risk != Risk.HIGH,
        "ROUTINE_INSTALLATION_UNTRUSTED",
    )
    return digest(
        {
            "operation": "deployment-check-v1",
            "challenge": approval.challenge,
            "release": candidate.model_dump(mode="json"),
        }
    )


def seal_installation(controller, approval, candidate):
    trust = controller.trust
    challenge = _challenge(trust, approval, candidate)
    controller.guard()
    report = WindowsReport.model_validate(controller.measure())
    require_installed_measurement(trust, report, now=datetime.now(UTC))
    result = InstalledResult.model_validate(report.result)
    check = ArtifactReadback(
        policy_id=approval.policy_id,
        policy_sha256=approval.policy_sha256,
        challenge=challenge,
        verifier_id=trust.mode,
        key_id=trust.key_id,
        observed_at=result.ObservedAtUtc,
        measurement=trust.approved_artifacts,
    )
    controller.guard()
    signature = controller.signing_key().sign(readback_message(check))
    controller.guard()
    signed = SignedArtifactReadback(readback=check, signature=signature.hex())
    verify_installation(trust, approval, candidate, signed, datetime.now(UTC))
    return signed


def verify_installation(trust, approval, candidate, signed, now, *, historical=False):
    expected = _challenge(trust, approval, candidate)
    check = signed.readback
    _check(
        check.policy_id == approval.policy_id
        and check.policy_sha256 == approval.policy_sha256
        and check.challenge == expected
        and check.key_id == trust.key_id
        and check.verifier_id == trust.mode
        and check.measurement == trust.approved_artifacts
        and approval.approved_at <= check.observed_at <= now
        and (historical or now - check.observed_at <= timedelta(minutes=5)),
        "ROUTINE_INSTALLATION_EXPIRED",
    )
    try:
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(trust.public_key)).verify(
            bytes.fromhex(signed.signature), readback_message(check)
        )
    except (ValueError, InvalidSignature):
        _check(False, "ROUTINE_INSTALLATION_UNAUTHENTICATED")


def merged_release(auth, session, ref):
    """A deployment always originates in the protected integrator's completed journal."""
    approval = auth.approval_record(session, ref.policy_id)
    trust = auth.trust()
    _check(
        isinstance(trust, MachineInstallationTrust)
        and trust.standing.deployment_scope_sha256
        and auth.linked_event(session, approval, POLICY_REVOKED) is None,
        "ROUTINE_DEPLOYMENT_DISABLED",
    )
    require_scope(session, approval, trust, auth.app)
    proof = auth.linked_event(session, approval, READBACK_ACCEPTED)
    claim = auth.linked_event(session, approval, MERGE_CLAIM)
    merged = auth.linked_event(session, approval, MERGED)
    _check(
        proof
        and claim
        and merged
        and proof.actor == trust.mode
        and proof.event_session_id
        == claim.event_session_id
        == merged.event_session_id
        == auth.system(session).event_session_id
        and proof.sequence_number < claim.sequence_number < merged.sequence_number
    )
    signed = SignedArtifactReadback.model_validate(proof.payload["payload"]["receipt"])
    auth.verify_readback(approval, trust, signed, signed.readback.observed_at)
    data = ProtectedIntegration.evidence(merged, ref)
    evidence = ProtectedIntegration.evidence(claim, ref)
    result = Result(**data["result"])
    release = ApplicationRelease(
        policy_id=ref.policy_id,
        repository_id=data["repository_id"],
        revision=result.commit,
        tree=result.tree,
        risk=result.risk,
        code=data["code"],
    )
    _check(
        result.state == "merged"
        and data["pr"] == evidence["pr"]
        and release.code.base_sha == evidence["base"]
        and release.code.head_sha == evidence["head"]
        and release.tree == evidence["tree"]
        and release.risk == evidence["risk"]
        and all(
            entry.path in trust.standing.source_validation.allowed_paths
            for entry in release.code.changes
        )
    )
    _challenge(trust, approval, release)
    return approval, release, evidence, result


def _latest(auth, session, approval, kind):
    return session.scalar(
        select(AuditEventRow)
        .where(
            AuditEventRow.event_session_id == auth.system(session).event_session_id,
            AuditEventRow.task_id == approval.policy.task_id,
            AuditEventRow.event_type == kind,
            AuditEventRow.payload["payload"]["policy_id"].as_string() == approval.policy_id,
        )
        .order_by(AuditEventRow.sequence_number.desc())
        .limit(1)
    )


def release_proof(auth, session, approval, release, *, historical=False):
    row = _latest(auth, session, approval, VERIFIED)
    if row is None:
        return None
    trust = auth.trust()
    _check(row.actor == trust.mode)
    proof = SignedArtifactReadback.model_validate(row.payload["payload"]["receipt"])
    verify_installation(trust, approval, release, proof, datetime.now(UTC), historical=True)
    if not historical and datetime.now(UTC) - proof.readback.observed_at > timedelta(minutes=5):
        return None
    return proof


def request_measurement(integration, ref):
    """Coalesce duplicate demand. The installed controller owns measurement and signing."""
    auth = integration.auth
    with auth.leases._write() as session:
        integration.authorized(session, ref)
        approval, candidate, _, _ = merged_release(auth, session, ref)
        if release_proof(auth, session, approval, candidate):
            return True
        last = _latest(auth, session, approval, REQUESTED)
        now = datetime.now(UTC)
        if not last or now - datetime.fromisoformat(last.payload["payload"]["at"]) >= timedelta(
            minutes=5
        ):
            auth.emit(
                session,
                REQUESTED,
                approval.policy.task_id,
                "protected-routine-deployer",
                {**asdict(ref), "at": now.isoformat()},
            )
    auth.leases.repository.refresh_event_cursor()
    return False


def attest_releases(controller):
    auth = controller.app.state.operating_authorization
    with auth.leases.session_factory() as session:
        state = auth.system(session)
        now = datetime.now(UTC)
        rows = session.scalars(
            select(AuditEventRow)
            .where(
                AuditEventRow.event_session_id == state.event_session_id,
                AuditEventRow.event_type == REQUESTED,
                AuditEventRow.actor == "protected-routine-deployer",
            )
            .order_by(AuditEventRow.sequence_number.desc())
            .limit(16)
        )
        pending = {}
        for row in rows:
            try:
                payload = row.payload["payload"]
                if not now - timedelta(minutes=5) <= datetime.fromisoformat(payload["at"]) <= now:
                    continue
                ref = DraftReference(
                    payload["policy_id"], payload["workspace_id"], payload["operation_id"]
                )
                approval, release, _, _ = merged_release(auth, session, ref)
                if row.task_id != approval.policy.task_id or release_proof(
                    auth, session, approval, release
                ):
                    continue
                last = _latest(auth, session, approval, OPENED)
                if last and last.payload["payload"]["status"] != "deferred":
                    continue
                pending[ref] = (approval, release)
            except (DomainError, KeyError, TypeError, ValueError):
                continue
    issued = 0
    for ref, (approval, release) in pending.items():
        proof = seal_installation(controller, approval, release)
        with auth.leases._write() as session:
            checked, current, _, _ = merged_release(auth, session, ref)
            _check(approval == checked and current == release)
            if release_proof(auth, session, approval, release):
                continue
            verify_installation(auth.trust(), approval, release, proof, datetime.now(UTC))
            auth.emit(
                session,
                VERIFIED,
                approval.policy.task_id,
                controller.trust.mode,
                {"policy_id": approval.policy_id, "receipt": proof.model_dump(mode="json")},
            )
            issued += 1
        auth.leases.repository.refresh_event_cursor()
    return issued
