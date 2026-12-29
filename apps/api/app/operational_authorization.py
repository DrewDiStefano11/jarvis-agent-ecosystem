"""Opt-in policy evaluation and append-only authority for native workspace reservations."""

import json
from datetime import UTC, datetime, timedelta
from secrets import token_hex

from pydantic import TypeAdapter, ValidationError
from sqlalchemy import select

from app.core.errors import DomainError
from app.db.models import AuditEventRow, SystemStateRow, TaskRow
from app.models.agent_runtime import AgentRunSnapshot
from app.models.operational_authorization import (
    AcceptedArtifactReadback,
    ApprovedOperatingPolicy,
    InstallationTrust,
    MachineInstallationTrust,
    PolicyRevocation,
    SignedArtifactReadback,
    VerifierTrust,
    WorkspacePolicyEvaluation,
)
from app.operating_cancellation import guard_commit
from app.self_build.policy import digest

POLICY_APPROVED = "operating_policy.approved"
POLICY_REVOKED = "operating_policy.revoked"
READBACK_ACCEPTED = "operating_policy.artifact_readback"
WORKSPACE_DECISION = "operating_policy.workspace_decision"
DECISION_ISSUER = "operating-policy-service"


def deny(code):
    raise DomainError(code, "Current independent operating authority is required.", 403)


def policy_issuer(approval):
    if approval.policy.standing_evidence_sha256 is not None:
        return DECISION_ISSUER
    return approval.approved_by


def readback_message(readback):
    payload = json.dumps(readback.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    return b"jarvis-installed-artifact-readback-v1\0" + payload.encode()


def evaluate_workspace(policy, plan, run_specification, actor_id, now):
    """Pure decision over authoritative inputs supplied by a native service."""
    if not policy.starts_at <= now < policy.expires_at:
        return "OPERATING_POLICY_EXPIRED"
    if (
        actor_id != policy.runtime_actor_id
        or plan.repository_id != policy.repository_id
        or plan.policy_digest != policy.repository_policy_digest
        or plan.base_sha != policy.base_sha
    ):
        return "OPERATING_POLICY_SCOPE_DENIED"
    specification_sha256 = digest(run_specification)
    if not any(
        target.task_id == plan.task_id and target.run_spec_sha256 == specification_sha256
        for target in policy.targets()
    ):
        return "OPERATING_POLICY_SCOPE_DENIED"
    return "OPERATING_POLICY_ELIGIBLE"


class OperatingAuthorization:
    def __init__(self, app):
        self.app = app
        self.leases = app.state.task_leases
        self.runtime_installation = None

    def trust(self):
        raw = self.app.state.settings.operating_verifier_trust_json
        if not raw:
            deny("OPERATING_POLICY_DISABLED")
        try:
            trust = TypeAdapter(InstallationTrust).validate_json(raw)
        except ValidationError:
            deny("OPERATING_VERIFIER_TRUST_INVALID")
        # Each enrolled process binds its own live guard. All native effect
        # fences and renewal paths resolve trust again, including mid-poll.
        if self.runtime_installation is not None:
            from app.github_publication.validation_consumer import require_guard

            expected, guard = self.runtime_installation
            require_guard(guard, "STANDING_WORKER_INSTALLATION_REQUIRED")
            if trust != expected:
                deny("STANDING_AUTHORITY_CHANGED")
        return trust

    def require_installation(self):
        # Public verifier settings and a shared database are not runtime authority.
        if self.runtime_installation is None:
            deny("STANDING_INSTALLATION_REQUIRED")
        return self.trust()

    @staticmethod
    def system(session, *, allow_stop=False):
        if session.bind is None or session.bind.dialect.name != "sqlite":
            deny("OPERATING_POLICY_STORAGE_UNSUPPORTED")
        state = session.get(SystemStateRow, 1)
        if state is None or (state.emergency_stop and not allow_stop):
            deny("OPERATING_POLICY_STOPPED")
        return state

    def operator(self, actor, session):
        remote = getattr(self.app.state, "remote_control_service", None)
        if remote is None:
            deny("OPERATING_POLICY_OPERATOR_REQUIRED")
        remote.access.authorize_in_session(actor, "control", session)

    def standing_sponsor(self, actor, session):
        """Recheck the enrolled sponsor. Never authenticate an operator in the worker."""
        state = self.app.state
        if getattr(state, "remote_control_service", None) is not None:
            return self.operator(actor, session)
        from app.remote_control.access import check_in_session

        trust = self.require_installation()
        token = state.settings.remote_operator_token
        if (
            type(trust) is not MachineInstallationTrust
            or not callable(getattr(state, "standing_worker_guard", None))
            or trust.standing.draft_publication is not None
            or trust.standing.runtime_actor_id != state.settings.autonomous_worker_actor_id
            or actor.actor_id != trust.standing.sponsor_id
            or actor.actor_id == trust.standing.runtime_actor_id
            or state.settings.remote_control_enabled
            or (token is not None and token.get_secret_value())
        ):
            deny("OPERATING_POLICY_OPERATOR_REQUIRED")
        self.system(session)
        check_in_session(
            state.identity_service, trust.standing.sponsor_id, actor, "control", session
        )

    def emit(self, session, kind, task_id, actor_id, payload, *, allow_stop=False):
        state = self.system(session, allow_stop=allow_stop)
        if actor_id == DECISION_ISSUER and not allow_stop:
            guard_commit(session)
        self.leases._add_event(
            session,
            kind,
            "Protected operating authorization",
            task_id=task_id,
            actor_identity_id=actor_id,
            payload=payload,
            source="operating-authorization",
        )
        session.flush()
        return (
            session.scalars(
                select(AuditEventRow).where(
                    AuditEventRow.event_session_id == state.event_session_id,
                    AuditEventRow.sequence_number == state.current_sequence_number,
                )
            )
            .one()
            .id
        )

    def approval_record(self, session, policy_id, *, allow_stop=False):
        state = self.system(session, allow_stop=allow_stop)
        row = session.get(AuditEventRow, policy_id)
        if (
            row is None
            or row.event_type != POLICY_APPROVED
            or (row.event_session_id != state.event_session_id)
        ):
            deny("OPERATING_POLICY_UNKNOWN")
        try:
            approval = ApprovedOperatingPolicy.model_validate(
                {"policy_id": row.id, **row.payload["payload"]}
            )
        except (KeyError, TypeError, ValidationError):
            deny("OPERATING_POLICY_INVALID")
        if (
            approval.policy_id != row.id
            or policy_issuer(approval) != row.actor
            or approval.policy.task_id != row.task_id
            or approval.policy_sha256 != digest(approval.policy.model_dump(mode="json"))
        ):
            deny("OPERATING_POLICY_INVALID")
        return approval

    def linked_event(self, session, approval, kind, *, decision_task_id=None):
        matches = session.scalars(
            select(AuditEventRow)
            .where(
                AuditEventRow.event_type == kind,
                AuditEventRow.task_id == (decision_task_id or approval.policy.task_id),
                AuditEventRow.payload["payload"]["policy_id"].as_string() == approval.policy_id,
            )
            .limit(2)
        ).all()
        if len(matches) > 1:
            deny("OPERATING_EVIDENCE_INVALID")
        return matches[0] if matches else None

    def current(self, session, policy_id, now):
        trust = self.trust()
        approval = self.approval_record(session, policy_id)
        policy = approval.policy
        if policy.standing_evidence_sha256 is not None and self.runtime_installation is None:
            deny("STANDING_INSTALLATION_REQUIRED")
        if not max(policy.starts_at, approval.approved_at) <= now < policy.expires_at:
            deny("OPERATING_POLICY_EXPIRED")
        if self.linked_event(session, approval, POLICY_REVOKED) is not None:
            deny("OPERATING_POLICY_REVOKED")
        if (
            policy.artifacts != trust.approved_artifacts
            or policy.verifier_trust_sha256 != digest(trust.model_dump(mode="json"))
            or trust.verifier_id in {policy.runtime_actor_id, approval.approved_by}
            or (
                isinstance(trust, VerifierTrust)
                and trust.staging_principal_id == policy.runtime_actor_id
            )
            or (
                isinstance(trust, MachineInstallationTrust)
                and policy.standing_evidence_sha256 is None
            )
        ):
            deny("OPERATING_VERIFIER_TRUST_CHANGED")
        operator = self.app.state.agent_runtime_service.authorizer.authenticate(
            approval.approved_by
        )
        if policy.standing_evidence_sha256 is None:
            self.operator(operator, session)
        else:
            from app.operating_standing import recheck_reviewer, require_scope

            require_scope(session, approval, trust, self.app)
            # Recheck time-bound sponsor rights after all scope challenges.
            self.standing_sponsor(operator, session)
            recheck_reviewer(session, policy.task_id, self.app)
        self.app.state.self_build_workspace_service.authorize(
            operator, policy.task_id, session, write=True
        )
        if not max(policy.starts_at, approval.approved_at) <= datetime.now(UTC) < policy.expires_at:
            deny("OPERATING_POLICY_EXPIRED")
        return approval, trust

    def issue_standing(self, actor, request):
        from app.operating_standing import issue

        return issue(self, actor, request)

    def approve(self, actor, request):
        policy = request.policy
        with self.leases._write() as session:
            self.system(session)
            self.operator(actor, session)
            trust = self.trust()
            policy_sha = digest(policy.model_dump(mode="json"))
            now = datetime.now(UTC)
            if (
                isinstance(trust, MachineInstallationTrust)
                or policy.standing_evidence_sha256 is not None
                or policy_sha != request.expected_policy_sha256
                or policy.expires_at <= now
                or policy.artifacts != trust.approved_artifacts
                or policy.verifier_trust_sha256 != digest(trust.model_dump(mode="json"))
                or policy.runtime_actor_id
                in {actor.actor_id, trust.verifier_id, trust.staging_principal_id}
                or actor.actor_id == trust.verifier_id
            ):
                deny("OPERATING_POLICY_APPROVAL_INVALID")
            for target in policy.targets():
                if session.get(TaskRow, target.task_id) is None:
                    deny("OPERATING_POLICY_APPROVAL_INVALID")
                self.app.state.self_build_workspace_service.authorize(
                    actor, target.task_id, session, write=True
                )
            payload = {
                "policy": policy.model_dump(mode="json"),
                "policy_sha256": policy_sha,
                "approved_by": actor.actor_id,
                "approved_at": now.isoformat(),
                "challenge": token_hex(32),
            }
            policy_id = self.emit(session, POLICY_APPROVED, policy.task_id, actor.actor_id, payload)
            result = ApprovedOperatingPolicy(policy_id=policy_id, **payload)
        self.leases.repository.refresh_event_cursor()
        return result

    def revoke(self, actor, policy_id, request):
        with self.leases._write() as session:
            self.operator(actor, session)
            approval = self.approval_record(session, policy_id, allow_stop=True)
            if request.expected_policy_sha256 != approval.policy_sha256:
                deny("OPERATING_POLICY_APPROVAL_INVALID")
            existing = self.linked_event(session, approval, POLICY_REVOKED)
            payload = {"policy_id": policy_id, "policy_sha256": approval.policy_sha256}
            revocation_id = (
                existing.id
                if existing is not None
                else self.emit(
                    session,
                    POLICY_REVOKED,
                    approval.policy.task_id,
                    actor.actor_id,
                    payload,
                    allow_stop=True,
                )
            )
            result = PolicyRevocation(revocation_id=revocation_id, **payload)
        self.leases.repository.refresh_event_cursor()
        return result

    @staticmethod
    def verify_readback(approval, trust, signed, now):
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

        readback = signed.readback
        if (
            readback.policy_id != approval.policy_id
            or readback.policy_sha256 != approval.policy_sha256
            or readback.challenge != approval.challenge
            or readback.verifier_id != trust.verifier_id
            or readback.key_id != trust.key_id
            or readback.measurement != approval.policy.artifacts
            or not max(approval.policy.starts_at, approval.approved_at)
            <= readback.observed_at
            <= now
            or now - readback.observed_at > timedelta(hours=24)
        ):
            deny("OPERATING_READBACK_MISMATCH")
        try:
            Ed25519PublicKey.from_public_bytes(bytes.fromhex(trust.public_key)).verify(
                bytes.fromhex(signed.signature), readback_message(readback)
            )
        except (InvalidSignature, ValueError):
            deny("OPERATING_READBACK_UNAUTHENTICATED")

    def accept_readback(self, actor, signed):
        return self._accept_readback(actor, signed, standing=False)

    def accept_standing_readback(self, actor, signed):
        return self._accept_readback(actor, signed, standing=True)

    def standing_receipt(self, actor, policy_id):
        with self.leases.session_factory() as session:
            now = datetime.now(UTC)
            approval, trust = self.current(session, policy_id, now)
            if (
                approval.policy.standing_evidence_sha256 is None
                or approval.policy.runtime_actor_id != actor.actor_id
            ):
                deny("STANDING_OWNER_REQUIRED")
            event = self.linked_event(session, approval, READBACK_ACCEPTED)
            if event is None:
                raise DomainError("INSTALLATION_CHECK_PENDING", "Installation check pending.", 409)
            if (
                event.actor != trust.verifier_id
                or event.event_session_id != self.system(session).event_session_id
            ):
                deny("OPERATING_EVIDENCE_INVALID")
            try:
                signed = SignedArtifactReadback.model_validate(event.payload["payload"]["receipt"])
            except (KeyError, TypeError, ValueError):
                deny("OPERATING_EVIDENCE_INVALID")
            self.verify_readback(approval, trust, signed, datetime.now(UTC))
            return AcceptedArtifactReadback(receipt_id=event.id, readback=signed.readback)

    def _accept_readback(self, actor, signed, *, standing, installed=False):
        with self.leases._write() as session:
            if not standing and not installed:
                self.operator(actor, session)
            now = datetime.now(UTC)
            approval, trust = self.current(session, signed.readback.policy_id, now)
            if installed != isinstance(trust, MachineInstallationTrust) or (
                installed
                and (
                    actor is not None
                    or standing
                    or approval.policy.standing_evidence_sha256 is None
                )
            ):
                deny("OPERATING_READBACK_SOURCE_DENIED")
            if standing and (
                approval.policy.standing_evidence_sha256 is None
                or actor.actor_id != approval.policy.runtime_actor_id
            ):
                deny("STANDING_OWNER_REQUIRED")
            now = datetime.now(UTC)
            self.verify_readback(approval, trust, signed, now)
            if installed and now - signed.readback.observed_at > timedelta(minutes=5):
                deny("OPERATING_READBACK_MISMATCH")
            prior = self.linked_event(session, approval, READBACK_ACCEPTED)
            payload = {"policy_id": approval.policy_id, "receipt": signed.model_dump(mode="json")}
            if prior is not None:
                if prior.payload.get("payload") != payload or prior.actor != trust.verifier_id:
                    deny("OPERATING_READBACK_CHALLENGE_USED")
                receipt_id = prior.id
            else:
                receipt_id = self.emit(
                    session, READBACK_ACCEPTED, approval.policy.task_id, trust.verifier_id, payload
                )
        self.leases.repository.refresh_event_cursor()
        return AcceptedArtifactReadback(receipt_id=receipt_id, readback=signed.readback)

    def evaluate_reservation(self, session, actor, request, plan, run, now):
        approval, trust = self.current(session, request.policy_id, now)
        row = session.get(AuditEventRow, request.receipt_id)
        if row is None or (
            row.event_type != READBACK_ACCEPTED
            or row.task_id != approval.policy.task_id
            or row.actor != trust.verifier_id
            or row.event_session_id != self.system(session).event_session_id
            or row.payload.get("payload", {}).get("policy_id") != approval.policy_id
        ):
            deny("OPERATING_READBACK_REQUIRED")
        try:
            signed = SignedArtifactReadback.model_validate(row.payload["payload"]["receipt"])
            specification = json.loads(run.specification_json)
            snapshot = AgentRunSnapshot.model_validate_json(run.snapshot_json)
        except (KeyError, TypeError, ValueError):
            deny("OPERATING_EVIDENCE_INVALID")
        if snapshot.specification.model_dump(mode="json") != specification:
            deny("OPERATING_EVIDENCE_INVALID")
        if approval.policy.standing_evidence_sha256 is not None:
            from app.operating_standing import original_owner

            original_owner(session, plan.task_id, live=run)
        now = max(now, datetime.now(UTC))
        self.verify_readback(approval, trust, signed, now)
        reason = evaluate_workspace(approval.policy, plan, specification, actor.actor_id, now)
        if reason == "OPERATING_POLICY_ELIGIBLE" and plan.task_id != approval.policy.task_id:
            operator = self.app.state.agent_runtime_service.authorizer.authenticate(
                approval.approved_by
            )
            self.app.state.self_build_workspace_service.authorize(
                operator, plan.task_id, session, write=True
            )
        return approval, WorkspacePolicyEvaluation(
            eligible=reason == "OPERATING_POLICY_ELIGIBLE",
            reason_code=reason,
            policy_sha256=approval.policy_sha256,
            plan_hash=plan.plan_hash,
        )

    def reservation_decision(self, session, actor, request, plan, run, lease, now, existing):
        approval, evaluation = self.evaluate_reservation(session, actor, request, plan, run, now)
        if not evaluation.eligible:
            deny(evaluation.reason_code)
        # Preserve a later caller fence even if the clock moved back during verification.
        now = max(now, datetime.now(UTC))
        expiry = lease.expires_at
        if expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=UTC)
        expires = min(
            now + timedelta(seconds=approval.policy.decision_lifetime_seconds),
            approval.policy.expires_at,
            expiry,
        )
        if expires <= now:
            deny("OPERATING_POLICY_LEASE_EXPIRED")
        binding = {
            "policy_id": approval.policy_id,
            "policy_sha256": approval.policy_sha256,
            "receipt_id": request.receipt_id,
            "operation": "workspace.reserve",
            "approved_by": approval.approved_by,
            "plan_hash": plan.plan_hash,
            "run_id": run.run_id,
            "attempt_id": run.active_attempt_id,
            "lease_attempt_number": lease.attempt_number,
            "runtime_actor_id": actor.actor_id,
            "worker_id": request.worker_id,
            "lease_sha256": digest(request.lease_token),
        }
        prior = self.linked_event(
            session, approval, WORKSPACE_DECISION, decision_task_id=plan.task_id
        )
        if prior is not None:
            payload = prior.payload.get("payload", {})
            try:
                issued = datetime.fromisoformat(payload["issued_at"])
                expires_at = datetime.fromisoformat(payload["expires_at"])
                valid = (
                    existing is not None
                    and existing.approval_id == prior.id
                    and prior.actor == DECISION_ISSUER
                    and all(payload.get(key) == value for key, value in binding.items())
                    and payload["decision_sha256"]
                    == digest(
                        {key: value for key, value in payload.items() if key != "decision_sha256"}
                    )
                    and approval.approved_at <= issued <= now < expires_at <= expires
                    and expires_at - issued
                    <= timedelta(seconds=approval.policy.decision_lifetime_seconds)
                )
            except (KeyError, TypeError, ValueError):
                valid = False
            if not valid:
                deny("OPERATING_POLICY_DECISION_SPENT")
            return prior.id
        if existing is not None:
            deny("OPERATING_POLICY_WORKSPACE_ALREADY_OWNED")
        decision = {**binding, "issued_at": now.isoformat(), "expires_at": expires.isoformat()}
        return self.emit(
            session,
            WORKSPACE_DECISION,
            plan.task_id,
            DECISION_ISSUER,
            {**decision, "decision_sha256": digest(decision)},
        )
