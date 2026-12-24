"""Independent decisions over native PR delivery proof; no execution/publication effects."""

from datetime import UTC, datetime
from types import SimpleNamespace

from sqlalchemy import select

from app.agent_runtime.ledger import replay_execution_ledger
from app.core.errors import DomainError
from app.db.models import AuditEventRow, SystemStateRow, TaskLeaseRow, TaskRow
from app.development_agent.repository import DevelopmentAdmissionRow
from app.github_publication.journal import PublicationJournal
from app.github_publication.lifecycle import fold
from app.models.agent_runtime import AgentRunState, stable_hash
from app.models.development_dispatch import DevelopmentAdmission
from app.models.domain import Task
from app.models.native_publication_review import (
    NativePublicationReviewItem,
    NativePublicationReviewReceipt,
    ReviewNativePublicationCommand,
)
from app.self_build.policy import digest

REVIEWED = "publication.result_reviewed"


def fail(code="NATIVE_PUBLICATION_REVIEW_CONFLICT", status=409):
    raise DomainError(
        code,
        "Native PR delivery review requires intact source proof and current independent authority.",
        status,
    ) from None


def utc(value):
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


class NativePublicationReviewService:
    def __init__(self, app):
        self.app = app
        self.runtime = app.state.agent_runtime_service
        self.native = app.state.self_build_native_commit_service
        self.dispatches = app.state.development_dispatch_service
        self.leases = app.state.task_leases
        self.sessions = self.leases.session_factory
        # Reading immutable native C does not require a configured publisher.
        self.journal = PublicationJournal(SimpleNamespace(native=self.native))

    def authorize(self, actor, row, session):
        configured = getattr(self.app.state, "remote_control_service", None)
        if (
            configured is None
            or actor.actor_id == row.actor_id
            or configured.access.actor_id != actor.actor_id
        ):
            fail("NATIVE_PUBLICATION_REVIEW_PERMISSION_DENIED", 403)
        configured.access.authorize_in_session(actor, "control", session)
        self.app.state.result_review_service.authorize(
            actor.actor_id, row.task_id, review=True, session=session
        )
        self.native.preparation.workspace.authorize(actor, row.task_id, session)

    def receipt(self, session, row, publication_id):
        events = session.scalars(
            select(AuditEventRow)
            .where(
                AuditEventRow.task_id == row.task_id,
                AuditEventRow.event_type == REVIEWED,
                AuditEventRow.payload["payload"]["workspaceId"].as_string() == row.id,
                AuditEventRow.payload["payload"]["publicationId"].as_string() == publication_id,
            )
            .limit(2)
        ).all()
        if not events:
            return None, None
        if len(events) != 1:
            fail()
        event = events[0]
        receipt = NativePublicationReviewReceipt.model_validate(event.payload["payload"]["receipt"])
        command = ReviewNativePublicationCommand.model_validate(event.payload["payload"]["command"])
        if (
            receipt.command_hash != stable_hash(command.model_dump(mode="json", exclude_none=False))
            or receipt.id
            != "native-pr-review-" + digest([receipt.command_hash, publication_id])[:40]
            or event.actor != receipt.actor_id
            or command.actor_reference != receipt.actor_id
            or receipt.task_id != row.task_id
            or receipt.workspace_id != row.id
            or receipt.publication_id != publication_id
            or command.workspace_id != row.id
            or command.publication_id != publication_id
            or command.run_id != receipt.run_id
            or command.command_id != receipt.command_id
            or command.decision != receipt.decision
            or command.expected_queue_id != receipt.queue_id
            or command.expected_publication_digest != receipt.publication_digest
            or command.expected_review_proof_digest != receipt.review_proof_digest
            or command.expected_checkpoint_id != receipt.checkpoint_id
            or command.expected_attempt_id != receipt.attempt_id
            or command.expected_task_updated_at != receipt.original_task_updated_at
            or command.expected_run_version != receipt.original_run_version
        ):
            fail()
        return receipt, command

    def position(self, session, actor, workspace_id, publication_id, command=None):
        try:
            return self._position(session, actor, workspace_id, publication_id, command)
        except (ValueError, KeyError, TypeError, AttributeError):
            fail("NATIVE_PUBLICATION_REVIEW_PROOF_INVALID")

    def _position(self, session, actor, workspace_id, publication_id, command):
        from app.development_agent.native_queue import checkpoint, history_for_owner, review_proof

        row = self.native.repository.lookup(session, workspace_id)
        self.authorize(actor, row, session)
        receipt, original_command = self.receipt(session, row, publication_id)
        if command is not None and receipt is not None and command != original_command:
            fail()
        task_row = session.scalar(
            select(TaskRow).where(TaskRow.id == row.task_id).with_for_update()
        )
        if task_row is None:
            fail()
        task = Task.model_validate(task_row.payload)
        stored = session.get(DevelopmentAdmissionRow, row.task_id)
        root = DevelopmentAdmission.model_validate(stored.payload)
        plan = root.plan
        original_task, fingerprint = self.dispatches.task(session, row.task_id)
        if (
            digest(stored.payload) != stored.integrity_digest
            or plan.plan_hash != digest(plan.model_dump(mode="json", exclude={"plan_hash"}))
            or plan.task_fingerprint != fingerprint
            or root.approved_by == row.actor_id
            or (plan.task_id, plan.workspace_id, plan.runtime_run_id, plan.actor_id, plan.worker_id)
            != (row.task_id, row.id, row.runtime_run_id, row.actor_id, row.worker_id)
            or plan.lease_fingerprint != row.lease_fingerprint
            or plan.workspace_approval_id != row.approval_id
            or plan.workspace_plan_hash != self.native.repository.contract(row).plan.plan_hash
            or any(
                getattr(task, key) != getattr(original_task, key)
                for key in ("id", "title", "description", "request", "projectId", "parentTaskId")
            )
            or task.status != task_row.status
            or task.result != task_row.result
            or utc(task.updatedAt) != utc(task_row.updated_at)
        ):
            fail()
        self.dispatches.audit(
            session,
            root.approval_id,
            row,
            "development.admitted",
            root.approved_by,
            self.dispatches.approval_payload(plan),
        )
        if (
            self.dispatches.checkpoint(
                actor,
                plan.runtime_run_id,
                plan.attempt_id,
                self.dispatches.root_slot(root),
                "admitted",
                digest(root.model_dump(mode="json")),
                self.dispatches.root_metadata(root),
            )[0]
            is None
        ):
            fail()
        # This helper compares immutable original-owner identity as DATA. Every
        # authorization above and checkpoint read uses the actual operator.
        selections = history_for_owner(
            self.app.state.development_executor,
            row.actor_id,
            root,
            digest([plan.task_id, "queued-" + plan.plan_hash]),
            session,
        )
        queue = selections.get("publication")
        if (
            queue is None
            or queue.refs.get("worker_id") != row.worker_id
            or checkpoint(self.app.state.development_executor, actor, queue)[0] is None
        ):
            fail()
        entries = self.journal.entries(session, row, publication_id)
        current = fold(entries)  # Validate the ENTIRE current chain before any prefix selection.
        commit_queue = selections.get("commit")
        if commit_queue is not None and (
            commit_queue.refs.get("command_id") != current.plan.native_command_id
            or commit_queue.refs.get("expected_plan_hash") != current.plan.native_plan_hash
        ):
            fail()
        if current.operation_id != "publication-" + digest(
            dict(task=row.task_id, workspace=row.id, command=queue.refs["command_id"])
        ):
            fail()
        from app.operating_draft_publication import DRAFT_DECISION, require_retained_owner

        approval = session.get(AuditEventRow, queue.refs["approval_id"])
        if (
            approval is None
            or approval.event_type not in ("github.publication.approved", DRAFT_DECISION)
            or approval.task_id != row.task_id
            or approval.actor == row.actor_id
            or approval.payload["payload"]["plan"] != current.plan.model_dump(mode="json")
            or current.plan.plan_hash != queue.refs["expected_plan_hash"]
            or current.plan.attempt_id != queue.attempt_id
        ):
            fail()
        if approval.event_type == DRAFT_DECISION:
            if queue.queued_by != approval.actor:
                fail()
            # Only compare immutable provenance. The authenticated operator
            # above retains sole authority to decide this result review.
            require_retained_owner(
                self,
                session,
                approval,
                queue.actor_id,
                row,
                current.plan,
                SimpleNamespace(**queue.refs),
            )
        aggregate = self.runtime._load_current(row.runtime_run_id)
        snapshot = aggregate.snapshot
        if receipt is not None:
            if command is None:
                command = original_command
            if (
                snapshot.state.value
                != ("succeeded" if receipt.decision == "accept" else "cancelled")
                or task.status != ("completed" if receipt.decision == "accept" else "cancelled")
                or utc(task_row.updated_at) != receipt.reviewed_at
                or task.completedAt != receipt.reviewed_at
            ):
                fail()
            events = self.runtime.repository.list_events(row.runtime_run_id)
            original = replay_execution_ledger(
                [entry for entry in events if entry.run_version <= receipt.original_run_version]
            )
            if original is None:
                fail()
            snapshot = original.snapshot
        pause = snapshot.pause_reason
        if (
            snapshot.state != AgentRunState.PAUSED
            or pause is None
            or pause.code != "development_pull_request_review_required"
            or pause.resume_state != AgentRunState.RUNNING
            or snapshot.specification.task_id != row.task_id
            or snapshot.specification.agent_id != row.actor_id
            or snapshot.active_attempt_id != queue.attempt_id
            or task.result != "publication:" + publication_id
            or (receipt is None and task.status != "under_review")
            or session.get(TaskLeaseRow, row.task_id) is not None
        ):
            fail()
        frozen = next(
            (
                fold(entries[:index])
                for index, entry in enumerate(entries, 1)
                if entry.entry_digest == pause.metadata.get("publicationDigest")
            ),
            None,
        )
        if (
            frozen is None
            or frozen.pr_number is None
            or frozen.pr_url is None
            or self.journal.checkpoint(actor, frozen)[0] is None
        ):
            fail()
        metadata, proof = review_proof(queue, frozen)
        review_checkpoint, identifier = self.dispatches.checkpoint(
            actor,
            row.runtime_run_id,
            queue.attempt_id,
            queue.queue_id[:40],
            "native-review",
            proof,
            metadata,
        )
        if review_checkpoint is None or pause.metadata != metadata:
            fail()
        updated = utc(task_row.updated_at) if receipt is None else receipt.original_task_updated_at
        item = NativePublicationReviewItem(
            task_id=row.task_id,
            task_title=task.title,
            task_updated_at=updated,
            run_version=snapshot.version,
            queue_id=queue.queue_id,
            attempt_id=queue.attempt_id,
            review_proof_digest=proof,
            review_checkpoint_id=identifier,
            publication=frozen,
            receipt=receipt,
        )
        if command is not None and (
            command.run_id != row.runtime_run_id
            or command.workspace_id != row.id
            or command.publication_id != publication_id
            or command.expected_queue_id != queue.queue_id
            or command.expected_publication_digest != frozen.digest
            or command.expected_review_proof_digest != proof
            or command.expected_checkpoint_id != identifier
            or command.expected_attempt_id != queue.attempt_id
            or command.expected_run_version != snapshot.version
            or command.expected_task_updated_at != updated
        ):
            fail()
        if receipt is None:
            # Existing task/run/descendant finalization fence; the native row
            # supplies only task_id/runtime_run_id, never a ModelExecutionRow.
            self.app.state.result_review_service._fence(session, row)
        return item, task_row, task

    def preview(self, actor, workspace_id, publication_id):
        with self.sessions() as session:
            return self.position(session, actor, workspace_id, publication_id)[0]

    def preflight(self, actor, command):
        with self.leases._write() as session:
            if (
                session.scalar(
                    select(SystemStateRow).where(SystemStateRow.id == 1).with_for_update()
                )
                is None
            ):
                fail()
            return self.position(
                session, actor, command.workspace_id, command.publication_id, command
            )[0]

    def decide(self, actor, command):
        command = ReviewNativePublicationCommand.model_validate_json(command.model_dump_json())
        if command.actor_reference != actor.actor_id:
            fail("NATIVE_PUBLICATION_REVIEW_PERMISSION_DENIED", 403)

        def effects(session):
            item, task_row, task = self.position(
                session, actor, command.workspace_id, command.publication_id, command
            )
            if item.receipt is not None:
                fail()
            now = datetime.now(UTC)
            command_hash = stable_hash(command.model_dump(mode="json", exclude_none=False))
            receipt = NativePublicationReviewReceipt(
                id="native-pr-review-" + digest([command_hash, command.publication_id])[:40],
                task_id=task.id,
                workspace_id=command.workspace_id,
                publication_id=command.publication_id,
                queue_id=item.queue_id,
                publication_digest=item.publication.digest,
                review_proof_digest=item.review_proof_digest,
                checkpoint_id=item.review_checkpoint_id,
                attempt_id=item.attempt_id,
                run_id=command.run_id,
                command_id=command.command_id,
                command_hash=command_hash,
                actor_id=actor.actor_id,
                decision=command.decision,
                pr_number=item.publication.pr_number,
                pr_url=item.publication.pr_url,
                commit_sha=item.publication.plan.commit_sha,
                original_task_updated_at=item.task_updated_at,
                original_run_version=item.run_version,
                reviewed_at=now,
            )
            task.status = "completed" if command.decision == "accept" else "cancelled"
            task.statusMessage = (
                "Native PR delivery accepted"
                if command.decision == "accept"
                else "Native PR delivery rejected"
            )
            task.updatedAt = task.completedAt = now
            task.progress = 100 if command.decision == "accept" else task.progress
            task.error = None
            task_row.status, task_row.status_message = task.status, task.statusMessage
            task_row.updated_at = task_row.completed_at = now
            task_row.progress, task_row.error = task.progress, None
            task_row.payload = task.model_dump(mode="json")
            self.leases._add_event(
                session,
                REVIEWED,
                "Operator finalized native PR delivery only",
                task_id=task.id,
                actor_identity_id=actor.actor_id,
                previous="under_review",
                new=task.status,
                source="native-publication-review",
                payload={
                    "workspaceId": command.workspace_id,
                    "publicationId": command.publication_id,
                    "receipt": receipt.model_dump(mode="json"),
                    "command": command.model_dump(mode="json"),
                },
            )
            return receipt

        self.runtime.finalize_native_publication_review(
            command,
            authorize_review=lambda: self.preflight(actor, command),
            authorize_commit=lambda session, snapshot: self.position(
                session, actor, command.workspace_id, command.publication_id, command
            )[0],
            domain_effects=effects,
        )
        self.leases.repository.reload()
        item = self.preview(actor, command.workspace_id, command.publication_id)
        if item.receipt is None:
            fail()
        return item.receipt
