"""Single-pass entry points for the separately installed integration and release jobs."""

from sqlalchemy import select
from sqlalchemy.orm import aliased

from app.core.errors import DomainError
from app.db.models import AuditEventRow
from app.github_publication.journal import EVENT
from app.github_publication.validation_consumer import require_guard
from app.operating_draft_publication import DRAFT_DECISION
from app.operating_integration import (
    ISSUER,
    MERGED,
    DraftReference,
    ProtectedIntegration,
    require_enrollment,
)
from app.operating_rollout import WindowsRollout
from app.operational_authorization import DECISION_ISSUER, POLICY_REVOKED
from app.routine_deployment import ISSUER as DEPLOYER
from app.routine_deployment import OPENED, DeploymentWindow
from app.routine_integration import require
from app.self_build.policy import digest


def _installed(app, scope, guard, merge_adapters=None):
    # A publisher's broker must never accompany a protected integration pass.
    require_guard(guard, "ROUTINE_INSTALLATION_CHANGED")
    service = getattr(app.state, "github_publication_service", None)
    require(
        service is not None
        and service.native.app is app
        and service.broker is None
        and service.publisher_ids == scope.publisher_ids,
        "ROUTINE_CALLER_UNAVAILABLE",
    )
    require_guard(service.configuration_guard, "GITHUB_PUBLICATION_PROFILE_CHANGED")
    require_guard(service.validation.boundary_guard, "ROUTINE_ISOLATION_UNCONFIRMED")
    auth = app.state.operating_authorization
    standing = auth.trust().standing
    require_enrollment(standing, scope, service.target)
    require(standing.draft_publication.publisher_policy_sha256 == service.policy_digest)

    def current():
        require_guard(guard, "ROUTINE_INSTALLATION_CHANGED")
        require_guard(service.configuration_guard, "GITHUB_PUBLICATION_PROFILE_CHANGED")
        require(service.broker is None and app.state.github_publication_service is service)

    return ProtectedIntegration(
        service, scope, installation_guard=current, merge_adapters=merge_adapters
    )


def _related(kind, policy, *, actor=None):
    row = aliased(AuditEventRow)
    query = select(row.id).where(
        row.event_session_id == AuditEventRow.event_session_id,
        row.task_id == AuditEventRow.task_id,
        row.event_type == kind,
        row.payload["payload"]["policy_id"].as_string() == policy,
    )
    if actor is not None:
        query = query.where(row.actor == actor)
    return query, row


def _drafts(session, event_session):
    # Discovery is only a hint. ProtectedIntegration replays the checkpoint,
    # validation receipts, current authority and immutable command binding.
    item = AuditEventRow
    body = item.payload["payload"]
    policy = body["policy_id"].as_string()
    receipt = aliased(AuditEventRow)
    data = receipt.payload["payload"]
    merged, _ = _related(MERGED, policy, actor=ISSUER)
    revoked, _ = _related(POLICY_REVOKED, policy)
    return session.execute(
        select(policy, body["plan"]["workspace_id"].as_string(), data["operationId"].as_string())
        .join_from(
            item,
            receipt,
            (receipt.event_session_id == item.event_session_id)
            & (receipt.task_id == item.task_id)
            & (receipt.event_type == EVENT)
            & (receipt.sequence_number > item.sequence_number)
            & (data["approvalId"].as_string() == item.id)
            & (data["commandId"].as_string() == body["decision"]["command_id"].as_string())
            & (data["entry"]["kind"].as_string() == "pr_created"),
        )
        .where(
            item.event_session_id == event_session,
            item.event_type == DRAFT_DECISION,
            item.actor == DECISION_ISSUER,
            ~merged.exists(),
            ~revoked.exists(),
        )
        .order_by(receipt.sequence_number.desc())
        .limit(32)
    ).all()


def integrate_once(app, scope, *, installation_guard, merge_adapters=None):
    """Run under the integrator identity. Advance at most one due draft."""
    host = _installed(app, scope, installation_guard, merge_adapters)
    with host.leases.session_factory() as session:
        current = host.auth.system(session)
        require(DeploymentWindow.active(session) is None, "ROUTINE_MAINTENANCE_ACTIVE")
        rows = _drafts(session, current.event_session_id)
        for row in rows:
            ref = DraftReference(*row)
            approval = host.authorized(session, ref)
            try:
                host._due(session, ref, approval)
            except DomainError as error:
                if error.code != "ROUTINE_DEFERRED":
                    raise
                continue
            break
        else:
            return None
    return host.advance(ref)


def _release(session, event_session, active):
    item = AuditEventRow
    body = item.payload["payload"]
    policy = body["policy_id"].as_string()
    terminal, opened = _related(OPENED, policy, actor=DEPLOYER)
    terminal = terminal.where(
        opened.sequence_number > item.sequence_number,
        opened.payload["payload"]["status"].as_string().in_(("deployed", "rolled_back")),
    )
    query = select(item).where(
        item.event_session_id == event_session,
        item.event_type == MERGED,
        item.actor == ISSUER,
        ~terminal.exists(),
    )
    if active is not None:
        query = query.where(policy == active.policy_id)
    else:
        revoked, _ = _related(POLICY_REVOKED, policy)
        query = query.where(~revoked.exists())
    rows = session.scalars(query.limit(2)).all()
    require(len(rows) <= 1 and (rows or active is None), "ROUTINE_RELEASE_CONFLICT")
    if not rows:
        return None
    data = rows[0].payload["payload"]
    return DraftReference(data["policy_id"], data["workspace_id"], data["operation_id"])


def rollout_once(
    app, scope, config, pins, *, installation_guard, settlement_guard, status_client=None
):
    """Run under the limited registered service owner with a read-only GitHub identity."""
    host = _installed(app, scope, installation_guard)
    require(
        host.auth.trust().standing.deployment_scope_sha256 == digest(pins.model_dump(mode="json")),
        "ROUTINE_INSTALLER_CHANGED",
    )
    with host.leases.session_factory() as session:
        current = host.auth.system(session)
        active = DeploymentWindow.active(session)
        ref = _release(session, current.event_session_id, None) if active is None else None
    if ref is None and active is None:
        return None
    require_guard(settlement_guard, "ROUTINE_SETTLEMENT_REQUIRED")
    return WindowsRollout(
        host, config, pins, ref, settlement_guard=settlement_guard, status_client=status_client
    ).advance()
