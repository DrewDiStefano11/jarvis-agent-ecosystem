"""Transaction-local sponsor evidence for the native standing fences only."""

from dataclasses import dataclass, replace
from datetime import UTC, datetime

from sqlalchemy.orm import SessionTransaction

from app.agent_runtime.authorization import RuntimeActorContext
from app.db.models import AuditEventRow, DevelopmentWorkspaceRow, TaskLeaseRow
from app.operational_authorization import DECISION_ISSUER, WORKSPACE_DECISION, deny
from app.self_build.policy import digest


@dataclass(frozen=True)
class _WorkspaceSponsor(RuntimeActorContext):
    transaction: SessionTransaction
    workspace_id: str
    policy_id: str
    expires_at: datetime


def limit_sponsor(actor, expires_at):
    """A native decision can shorten the live grant. It cannot extend it."""
    if type(actor) is _WorkspaceSponsor:
        return replace(actor, expires_at=min(actor.expires_at, expires_at))
    return actor


def workspace_sponsor(app, session, workspace_id, policy_id, sponsor_id, *, expires_at):
    actor = app.state.agent_runtime_service.authorizer.authenticate(sponsor_id)
    if getattr(app.state, "remote_control_service", None) is not None:
        return actor
    transaction = session.get_transaction()
    if transaction is None:
        deny("OPERATING_POLICY_OPERATOR_REQUIRED")
    return _WorkspaceSponsor(
        actor.actor_id, actor.stable_key, transaction, workspace_id, policy_id, expires_at
    )


def recheck_control(app, session, workspace_id, actor):
    """Recheck time-scoped control after native_control in the same transaction.

    This is a final veto only. The original native operator check must authenticate
    the decision and verify the installation before any such recheck.
    """
    remote = getattr(app.state, "remote_control_service", None)
    if remote is not None:
        remote.access.authorize_in_session(actor, "control", session)
        return
    from app.remote_control.access import check_in_session

    installed = app.state.operating_authorization.runtime_installation
    if (
        type(actor) is not _WorkspaceSponsor
        or actor.workspace_id != workspace_id
        or actor.transaction is not session.get_transaction()
        or not actor.transaction.is_active
        or installed is None
        or installed[0].standing is None
        or actor.actor_id != installed[0].standing.sponsor_id
        or datetime.now(UTC) >= actor.expires_at
    ):
        deny("OPERATING_POLICY_OPERATOR_REQUIRED")
    check_in_session(app.state.identity_service, actor.actor_id, actor, "control", session)


def native_control(app, session, workspace_id, actor):
    """Return the independently configured identity after checking live control RBAC.

    A plain actor (including a persisted operator ID) can never select worker authority.
    Reconstruct the signed standing scope in the calling fence's own transaction.
    """
    remote = getattr(app.state, "remote_control_service", None)
    if remote is not None:
        remote.access.authorize_in_session(actor, "control", session)
        return remote.access.actor_id
    if type(actor) is not _WorkspaceSponsor:
        return None
    if (
        actor.workspace_id != workspace_id
        or actor.transaction is not session.get_transaction()
        or not actor.transaction.is_active
    ):
        deny("OPERATING_POLICY_OPERATOR_REQUIRED")
    auth = app.state.operating_authorization
    approval, trust = auth.current(session, actor.policy_id, datetime.now(UTC))
    row = session.get(DevelopmentWorkspaceRow, workspace_id)
    origin = session.get(AuditEventRow, row.approval_id) if row else None
    if (
        approval.policy.standing_evidence_sha256 is None
        or approval.approved_by != actor.actor_id
        or origin is None
        or origin.actor != DECISION_ISSUER
        or origin.event_type != WORKSPACE_DECISION
        or origin.event_session_id != auth.system(session).event_session_id
        or origin.task_id != row.task_id
        or origin.payload["payload"].get("policy_id") != approval.policy_id
        or row.task_id != approval.policy.task_id
        or row.actor_id != trust.standing.runtime_actor_id
        or row.repository_id != approval.policy.repository_id
    ):
        deny("OPERATING_POLICY_OPERATOR_REQUIRED")
    # The last installation challenge may have spanned any of these deadlines.
    lease = session.get(TaskLeaseRow, row.task_id)
    now = datetime.now(UTC)
    if (
        not approval.approved_at <= now < min(actor.expires_at, approval.policy.expires_at)
        or lease is None
        or lease.worker_id != row.worker_id
        or digest(lease.lease_token) != row.lease_fingerprint
        or now
        >= (lease.expires_at if lease.expires_at.tzinfo else lease.expires_at.replace(tzinfo=UTC))
    ):
        deny("OPERATING_POLICY_OPERATOR_REQUIRED")
    return trust.standing.sponsor_id
