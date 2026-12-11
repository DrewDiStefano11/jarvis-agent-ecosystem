"""Persist bounded post-delivery investigation decisions under current watch authority."""

from datetime import timedelta

from sqlalchemy import select

from app.core.errors import DomainError
from app.db.models import AuditEventRow
from app.models.native_publication_correction import (
    NativePublicationCorrection,
    NativePublicationCorrectionApproval,
    NativePublicationCorrectionProposal,
)
from app.self_build.policy import digest

PROPOSED = "publication.ci_correction_proposed"
APPROVED = "publication.ci_correction_approved"
FRESHNESS = timedelta(minutes=5)


def _fail():
    raise DomainError(
        "NATIVE_PUBLICATION_CORRECTION_CONFLICT",
        "CI investigation requires the exact protected delivery, proposal and current evidence.",
        409,
    )


def _hash(record, field):
    return digest(record.model_dump(mode="json", exclude={field}))


def _record(contract, field, **data):
    candidate = contract(**data, **{field: "0" * 64})
    return candidate.model_copy(update={field: _hash(candidate, field)})


class NativePublicationCorrectionService:
    def __init__(self, watcher):
        self.watcher = watcher
        self.leases = watcher.app.state.task_leases

    def history_for_delivery(self, session, target, item):
        plan = item.publication.plan
        events = session.scalars(
            select(AuditEventRow)
            .where(
                AuditEventRow.task_id == item.task_id,
                AuditEventRow.event_type.in_((PROPOSED, APPROVED)),
                AuditEventRow.payload["payload"]["deliveryDigest"].as_string()
                == target.delivery_digest,
            )
            .order_by(AuditEventRow.sequence_number)
            .limit(3)
        ).all()
        if not events:
            return None
        try:
            if [event.event_type for event in events] not in ([PROPOSED], [PROPOSED, APPROVED]):
                _fail()
            first = events[0]
            proposal = NativePublicationCorrectionProposal.model_validate(
                first.payload["payload"]["record"]
            )
            if (
                proposal.target != target
                or proposal.task_id != item.task_id
                or proposal.operator_id != first.actor
                or proposal.repository_id != plan.repository_id
                or proposal.pr_number != item.publication.pr_number
                or proposal.delivered_commit_sha != plan.commit_sha
                or proposal.approved_base_sha != plan.approved_base_sha
                or proposal.proposal_digest != _hash(proposal, "proposal_digest")
            ):
                _fail()
            approval = None
            if len(events) == 2:
                second = events[1]
                approval = NativePublicationCorrectionApproval.model_validate(
                    second.payload["payload"]["record"]
                )
                if (
                    approval.operator_id != second.actor
                    or approval.proposal_digest != proposal.proposal_digest
                    or approval.approved_at < proposal.proposed_at
                    or approval.approval_digest != _hash(approval, "approval_digest")
                ):
                    _fail()
        except (KeyError, TypeError, ValueError):
            _fail()
        return NativePublicationCorrection(proposal=proposal, approval=approval)

    def current(self, actor, target):
        with self.leases._write() as session:
            item = self.watcher.authorized_source(session, actor, target)
            return self.history_for_delivery(session, target, item)

    def _evidence(self, session, target, item, expected_observation_digest):
        try:
            receipt = self.watcher.current_receipt(session, target, item)
        except (TypeError, ValueError):
            _fail()
        now = self.watcher.clock()
        if (
            receipt is None
            or receipt.observation_digest != expected_observation_digest
            or receipt.failure is None
            or not receipt.complete
            or not receipt.protection_known
            or receipt.pr_state != "open"
            or receipt.observed_base_sha != receipt.approved_base_sha
            or receipt.observed_at.utcoffset() is None
            or receipt.observed_at < receipt.window_started_at
            or not timedelta(0) <= now - receipt.observed_at <= FRESHNESS
            or now >= receipt.window_ends_at
        ):
            _fail()
        return receipt, now

    def _append(self, session, kind, target, task_id, actor, record):
        self.leases._add_event(
            session,
            kind,
            "Operator recorded a bounded CI investigation decision",
            task_id=task_id,
            actor_identity_id=actor.actor_id,
            source="native-publication-correction",
            payload={
                "deliveryDigest": target.delivery_digest,
                "record": record.model_dump(mode="json"),
            },
        )

    def propose(self, actor, target, expected_observation_digest):
        with self.leases._write() as session:
            item = self.watcher.authorized_source(session, actor, target)
            current = self.history_for_delivery(session, target, item)
            if current is not None:
                if current.proposal.observation_digest != expected_observation_digest:
                    _fail()
                return current
            receipt, now = self._evidence(session, target, item, expected_observation_digest)
            proposal = _record(
                NativePublicationCorrectionProposal,
                "proposal_digest",
                task_id=item.task_id,
                target=target,
                repository_id=receipt.repository_id,
                pr_number=receipt.pr_number,
                delivered_commit_sha=receipt.delivered_commit_sha,
                approved_base_sha=receipt.approved_base_sha,
                observation_digest=receipt.observation_digest,
                failure=receipt.failure,
                operator_id=actor.actor_id,
                proposed_at=now,
            )
            self._append(session, PROPOSED, target, item.task_id, actor, proposal)
            return NativePublicationCorrection(proposal=proposal)

    def approve(self, actor, target, command):
        if command.delivery_digest != target.delivery_digest:
            _fail()
        with self.leases._write() as session:
            item = self.watcher.authorized_source(session, actor, target)
            current = self.history_for_delivery(session, target, item)
            if (
                current is None
                or current.proposal.proposal_digest != command.expected_proposal_digest
            ):
                _fail()
            if current.approval is not None:
                if (
                    current.approval.operator_id != actor.actor_id
                    or current.approval.observation_digest != command.expected_observation_digest
                ):
                    _fail()
                return current
            receipt, now = self._evidence(
                session, target, item, command.expected_observation_digest
            )
            if receipt.failure != current.proposal.failure or now < current.proposal.proposed_at:
                _fail()
            approval = _record(
                NativePublicationCorrectionApproval,
                "approval_digest",
                proposal_digest=current.proposal.proposal_digest,
                observation_digest=receipt.observation_digest,
                operator_id=actor.actor_id,
                approved_at=now,
            )
            self._append(session, APPROVED, target, item.task_id, actor, approval)
            return NativePublicationCorrection(proposal=current.proposal, approval=approval)
