"""Host-only integration of a validated, acknowledged operating-policy draft.

The independent controller owns this composition and its credential. No web
route, repository hook, model prompt or worker settings can configure it.
"""

from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from hmac import compare_digest
from types import SimpleNamespace

from sqlalchemy import select

from app.core.errors import DomainError
from app.db.models import AuditEventRow, TaskRow
from app.development_agent.native_queue import checkpoint, original_state, review_record
from app.github_publication.journal import PublicationJournal
from app.github_publication.transport import GitHubReader
from app.github_publication.validation_consumer import require_guard
from app.github_publication.windows_credential_reader import WindowsCredentialBroker
from app.operating_draft_publication import DRAFT_DECISION, require_retained_provenance
from app.operating_standing import require_scope
from app.operational_authorization import POLICY_REVOKED
from app.routine_changes import routine_path
from app.routine_integration import (
    Result,
    RoutineIntegrator,
    _changes,
    _strict,
    confirmed_reviews,
    readiness_identity,
    require,
)
from app.self_build.commit_journal import NativeCommitJournal
from app.self_build.policy import digest
from app.self_improvement.draft_capacity import settled_review_draft

ISSUER = "protected-routine-integrator"
MERGE_CLAIM = "routine_release.merge_claimed"
READY_CLAIM = "routine_release.ready_claimed"
READY_CONFIRMED = "routine_release.ready_confirmed"
MERGED = "routine_release.merged"
WAITING = "routine_release.waiting"


class StableCredential:
    """Re-read the broker at every call but never switch principals mid-pass."""

    def __init__(self, broker):
        self.broker = broker
        self._pin = None

    def resolve(self):
        token = self.broker.resolve()
        observed = sha256(token.get_secret_value().encode("ascii")).digest()
        if self._pin is None:
            self._pin = observed
        require(compare_digest(observed, self._pin), "ROUTINE_CREDENTIAL_CHANGED")
        return token


def integration_fingerprint(scope, target):
    value = asdict(scope)
    value["target"] = asdict(target)
    if target.reviewer_app is not None:
        value["target"]["reviewer_app"]["proof_path"] = str(target.reviewer_app.proof_path)
    if scope.second_reviewer is not None:
        value["second_reviewer"]["proof_path"] = str(scope.second_reviewer.proof_path)
    return digest(value)


def require_enrollment(standing, scope, target):
    require(
        standing is not None
        and standing.draft_publication is not None
        and standing.integration_scope_sha256 == integration_fingerprint(scope, target)
        and target.repository_id == standing.draft_publication.repository_id
        and target.reviewer_app is not None
        and type(scope.workflow_id) is int
        and scope.workflow_id > 0
        and type(scope.integrator_id) is int
        and scope.integrator_id > 0
        and scope.integrator_id not in scope.publisher_ids
        and scope.allowed_paths
        and all(routine_path(path) for path in scope.allowed_paths)
        and set(scope.allowed_paths).issubset(standing.source_validation.allowed_paths),
        "ROUTINE_INTEGRATION_DISABLED",
    )


@dataclass(frozen=True)
class DraftReference:
    policy_id: str
    workspace_id: str
    operation_id: str


class ProtectedIntegration:
    """One reconciliation pass under an independently installed, revocable guard."""

    def __init__(self, publication, scope, *, installation_guard):
        self.service = publication
        self.app = publication.native.app
        self.auth = self.app.state.operating_authorization
        self.leases = self.auth.leases
        self.scope = scope
        self.guard = installation_guard
        self.journal = PublicationJournal(publication)

    def authorized(self, session, ref):
        require_guard(self.guard, "ROUTINE_INSTALLATION_CHANGED")
        trust = self.auth.trust()
        standing = trust.standing
        require_enrollment(standing, self.scope, self.service.target)
        approved = self.auth.approval_record(session, ref.policy_id)
        require(
            approved.policy.verifier_trust_sha256 == digest(trust.model_dump(mode="json"))
            and approved.policy.artifacts == trust.approved_artifacts
            and approved.policy.standing_evidence_sha256 is not None
            and standing.draft_publication.publisher_policy_sha256 == self.service.policy_digest
            and self.auth.linked_event(session, approved, POLICY_REVOKED) is None
            and self.service.publisher_ids == self.scope.publisher_ids,
            "ROUTINE_AUTHORITY_CHANGED",
        )
        # The old short-lived worker grant never extends to integration. The
        # protected controller needs current scope, current validation and a
        # historical, checkpointed draft. No fresh worker lease is issued.
        require_scope(session, approved, trust, self.app)
        sponsor = self.app.state.agent_runtime_service.authorizer.authenticate(approved.approved_by)
        self.auth.operator(sponsor, session)
        self.app.state.self_build_workspace_service.authorize(
            sponsor, approved.policy.task_id, session, write=True
        )
        return approved

    def _handoff(self, session, actor, row, snapshot):
        task = session.get(TaskRow, row.task_id)
        require(
            task is not None and settled_review_draft(session, task), "ROUTINE_HANDOFF_REQUIRED"
        )
        executor = self.app.state.development_executor
        run = self.app.state.agent_runtime_service.read_run_authorized(row.runtime_run_id, actor)
        require(run.state == "paused" and run.pause_reason is not None, "ROUTINE_HANDOFF_REQUIRED")
        queue, retained, _ = review_record(executor, actor, row, run, session)
        require(
            retained == snapshot
            and queue.attempt_id == snapshot.plan.attempt_id
            and checkpoint(executor, actor, queue)[0] is not None,
            "ROUTINE_HANDOFF_CHANGED",
        )
        return queue

    def _publication(self, ref, reader):
        with self.leases.session_factory() as session:
            approved = self.authorized(session, ref)
            actor = self.app.state.agent_runtime_service.authenticate_actor(
                approved.policy.runtime_actor_id
            )
            row = self.service.native.repository.lookup(session, ref.workspace_id)
            draft = self.auth.linked_event(session, approved, DRAFT_DECISION)
            require(draft is not None and row.task_id == approved.policy.task_id)
            snapshot = self.journal.read(actor, ref.workspace_id, ref.operation_id)
            plan = snapshot.plan
            self.service.configured(plan)
            require(
                snapshot.branch_published
                and snapshot.pr_number is not None
                and plan.branch == "codex/" + ref.workspace_id
                and plan.validation_base_sha == plan.parent_sha == plan.approved_base_sha
                and plan.approved_base_sha == approved.policy.base_sha
                and plan.actor_id == actor.actor_id
                and plan.repository_id == self.service.target.repository_id
                and plan.publisher_ids == self.scope.publisher_ids,
                "ROUTINE_DRAFT_REQUIRED",
            )
            queue = self._handoff(session, actor, row, snapshot)
            data = draft.payload["payload"]["decision"]
            require(
                queue.queued_by == draft.actor
                and queue.refs.get("approval_id") == draft.id
                and queue.refs.get("command_id") == data["command_id"]
                and queue.refs.get("expected_plan_hash") == plan.plan_hash
                and queue.refs.get("worker_id") == row.worker_id
                and queue.validation_journal_id == plan.validation_journal_id
                and queue.validation_execution_plan_hash == plan.validation_execution_plan_hash,
                "ROUTINE_HANDOFF_CHANGED",
            )
            recorded = SimpleNamespace(
                approval_id=draft.id,
                expected_plan_hash=plan.plan_hash,
                worker_id=row.worker_id,
                command_id=data["command_id"],
            )
            require_retained_provenance(self.service, session, draft, actor, row, plan, recorded)
            require(
                self.journal.acknowledged_draft(session, actor, row, recorded, plan) == snapshot
            )
        # The worker released its lease at handoff. Derive the exact source
        # from acknowledged native history and independently verify each remote
        # byte. Never reopen the workspace or resurrect an execution lease.
        native = (
            NativeCommitJournal(self.service.native)
            .history(actor, plan.workspace_id, plan.native_command_id)
            .current
        )
        proposal = native.plan.preparation.plan.proposal
        require(
            native.state == "checkpointed"
            and native.command_id == plan.native_command_id
            and native.workspace_id == plan.workspace_id
            and native.plan.plan_hash == plan.native_plan_hash
            and native.plan.snapshot_digest == plan.source_snapshot_digest
            and proposal.prospective_commit_sha == plan.commit_sha
            and proposal.parent_sha == plan.parent_sha,
            "ROUTINE_COMMIT_CHANGED",
        )
        code = original_state(native.plan).model_copy(update={"head_sha": plan.commit_sha})
        require(
            code.repository_identity == plan.repository_identity
            and code.base_sha == plan.validation_base_sha
        )
        _changes(reader, code, self.scope.allowed_paths)

        def retained_state(workspace, session):
            self.authorized(session, ref)
            require(
                (workspace.id, workspace.runtime_run_id, workspace.task_id, workspace.actor_id)
                == (plan.workspace_id, plan.runtime_run_id, plan.task_id, plan.actor_id)
                and self._handoff(session, actor, workspace, snapshot) == queue,
                "ROUTINE_HANDOFF_CHANGED",
            )
            return code

        checked = self.service.validation.require(
            actor, plan, protected_state_reader=retained_state
        )
        require(checked.intent.plan.code_state == code, "ROUTINE_VALIDATED_BYTES_CHANGED")
        return snapshot, checked

    def _fresh(self, kind, evidence, snapshot, validation, reviews):
        # The remote reads run before acquiring the writer. Recheck the local
        # proof and the already authenticated final journal immediately at claim.
        require(
            validation is not None and validation.digest == snapshot.plan.validation_journal_digest,
            "ROUTINE_VALIDATION_CHANGED",
        )
        if kind == MERGE_CLAIM:
            require(
                confirmed_reviews(
                    self.service.target,
                    self.scope,
                    evidence["pr"],
                    validation.intent.plan.code_state,
                    evidence["risk"],
                    reviews,
                )
                == evidence["review_ids"],
                "ROUTINE_REVIEWS_CHANGED",
            )
        now = datetime.now(UTC)
        # Same inclusive one-hour window as ValidationJournalService.assess.
        require(
            validation.steps
            and all(
                step.receipt is not None
                and timedelta(0) <= now - step.receipt.measurement.finished_at <= timedelta(hours=1)
                for step in validation.steps
            ),
            "ROUTINE_VALIDATION_EXPIRED",
        )

    def _ready_binding(self, approved, evidence):
        return {
            **readiness_identity(evidence),
            "policy_sha256": approved.policy_sha256,
            "scope_sha256": integration_fingerprint(self.scope, self.service.target),
        }

    def _require_ready(self, session, ref, approved, evidence, *, merge=None):
        claim = self.auth.linked_event(session, approved, READY_CLAIM)
        confirmed = self.auth.linked_event(session, approved, READY_CONFIRMED)
        current = self.auth.system(session).event_session_id
        require(
            claim
            and confirmed
            and claim.event_session_id == confirmed.event_session_id == current
            and claim.sequence_number < confirmed.sequence_number
            and (
                merge is None
                or (
                    merge.event_session_id == current
                    and confirmed.sequence_number < merge.sequence_number
                    and evidence.get("ready_confirmation_id") == confirmed.id
                )
            ),
            "ROUTINE_READINESS_REQUIRED",
        )
        original = self.evidence(claim, ref)
        require(
            self.evidence(confirmed, ref) == {**original, "ready_claim_id": claim.id}
            and original.get("binding") == self._ready_binding(approved, evidence)
            and readiness_identity(original) == readiness_identity(evidence),
            "ROUTINE_READINESS_CHANGED",
        )
        return confirmed.id

    def _event(
        self, ref, kind, evidence, *, snapshot=None, validation=None, reviews=(), before_send=False
    ):
        receipt = None
        with self.leases._write() as session:
            approved = self.authorized(session, ref)
            prior = self.auth.linked_event(session, approved, kind)
            if before_send:
                require(
                    kind == READY_CLAIM
                    and prior is not None
                    and prior.event_session_id == self.auth.system(session).event_session_id,
                    "ROUTINE_RELEASE_RECORD_INVALID",
                )
            else:
                require(prior is None, "ROUTINE_RELEASE_CLAIMED")
            if kind in {READY_CLAIM, READY_CONFIRMED, MERGE_CLAIM}:
                require(snapshot is not None, "ROUTINE_HANDOFF_REQUIRED")
                actor = self.app.state.agent_runtime_service.authenticate_actor(
                    approved.policy.runtime_actor_id
                )
                row = self.service.native.repository.lookup(session, ref.workspace_id)
                require(
                    row.task_id == approved.policy.task_id
                    and snapshot.operation_id == ref.operation_id
                    and snapshot.pr_number == evidence["pr"]
                    and snapshot.plan.commit_sha == evidence["head"]
                    and snapshot.plan.approved_base_sha
                    == evidence["base"]
                    == approved.policy.base_sha,
                    "ROUTINE_HANDOFF_CHANGED",
                )
                # Operator rejection and the claim serialize on the same writer.
                self._handoff(session, actor, row, snapshot)
                evidence = {**evidence, "binding": self._ready_binding(approved, evidence)}
                if kind == READY_CONFIRMED:
                    claim = self.auth.linked_event(session, approved, READY_CLAIM)
                    require(
                        claim
                        and claim.event_session_id == self.auth.system(session).event_session_id
                        and evidence == {**self.evidence(claim, ref), "ready_claim_id": claim.id},
                        "ROUTINE_READINESS_CHANGED",
                    )
                elif kind == MERGE_CLAIM:
                    evidence["ready_confirmation_id"] = self._require_ready(
                        session, ref, approved, evidence
                    )
                    receipt = readiness_identity(evidence)
                if kind in {READY_CLAIM, MERGE_CLAIM}:
                    self._fresh(kind, evidence, snapshot, validation, reviews)
            if before_send:
                # Recheck the committed claim after credential resolution. Exit
                # the local transaction before the transport is allowed to send.
                require(self.evidence(prior, ref) == evidence, "ROUTINE_RELEASE_RECORD_INVALID")
                return
            data = {**asdict(ref), "evidence": evidence, "at": datetime.now(UTC).isoformat()}
            event_id = self.auth.emit(
                session,
                kind,
                approved.policy.task_id,
                ISSUER,
                {**data, "digest": digest(data)},
            )
        self.leases.repository.refresh_event_cursor()
        return event_id if kind == READY_CLAIM else receipt

    @staticmethod
    def evidence(event, ref):
        data = event.payload["payload"]
        require(
            event.actor == ISSUER
            and all(data.get(k) == v for k, v in asdict(ref).items())
            and data["digest"] == digest({k: v for k, v in data.items() if k != "digest"}),
            "ROUTINE_RELEASE_RECORD_INVALID",
        )
        return data["evidence"]

    def _due(self, session, ref, approved):
        row = session.scalar(
            select(AuditEventRow)
            .where(
                AuditEventRow.event_type == WAITING,
                AuditEventRow.event_session_id == self.auth.system(session).event_session_id,
                AuditEventRow.task_id == approved.policy.task_id,
                AuditEventRow.payload["payload"]["policy_id"].as_string() == ref.policy_id,
            )
            .order_by(AuditEventRow.sequence_number.desc())
            .limit(1)
        )
        if row is None:
            return 0
        value = self.evidence(row, ref)
        require(datetime.now(UTC) >= datetime.fromisoformat(value["retry_at"]), "ROUTINE_DEFERRED")
        return value["attempt"]

    def _defer(self, ref, error, attempts):
        delay = max(min(60 * 2 ** min(attempts, 6), 3600), getattr(error, "retry_after_seconds", 0))
        with self.leases._write() as session:
            approved = self.authorized(session, ref)
            require(self._due(session, ref, approved) == attempts)
            now = datetime.now(UTC)
            evidence = {
                "attempt": attempts + 1,
                "reason": error.code,
                "retry_at": (now + timedelta(seconds=delay)).isoformat(),
            }
            data = {**asdict(ref), "evidence": evidence, "at": now.isoformat()}
            self.auth.emit(
                session,
                WAITING,
                approved.policy.task_id,
                ISSUER,
                {**data, "digest": digest(data)},
            )
        self.leases.repository.refresh_event_cursor()

    def advance(self, ref):
        with self.leases.session_factory() as session:
            approval = self.authorized(session, ref)
            final = self.auth.linked_event(session, approval, MERGED)
            if final:
                return Result(**self.evidence(final, ref)["result"])
            attempts = self._due(session, ref, approval)
            claim = self.auth.linked_event(session, approval, MERGE_CLAIM)
            pending = self.evidence(claim, ref) if claim else None
            if claim:
                self._require_ready(session, ref, approval, pending, merge=claim)

        reader = GitHubReader(
            self.service.target,
            StableCredential(WindowsCredentialBroker("Jarvis/GitHub/routine-integration")),
        )
        try:
            engine = RoutineIntegrator(reader, self.scope)
            snapshot, validation = self._publication(ref, reader)
            code = validation.intent.plan.code_state

            def revalidate():
                checked, current = self._publication(ref, reader)
                require(checked == snapshot and current == validation, "ROUTINE_DRAFT_CHANGED")
                return current.intent.plan.code_state

            def acquire(phase, evidence, *, reviews=(), before_send=False):
                require_guard(self.service.hosted_ci_guard, "GITHUB_HOSTED_CI_COST_UNVERIFIED")
                kind = {
                    "ready": READY_CLAIM,
                    "ready_confirmed": READY_CONFIRMED,
                    "merge": MERGE_CLAIM,
                }[phase]
                return self._event(
                    ref,
                    kind,
                    evidence,
                    snapshot=snapshot,
                    validation=validation,
                    reviews=reviews,
                    before_send=before_send,
                )

            if pending:
                require(
                    pending["pr"] == snapshot.pr_number
                    and pending["head"] == code.head_sha
                    and pending["base"] == code.base_sha
                )
                _strict(reader)
                result = engine.reconcile(pending, snapshot.plan.branch)
            else:
                result = engine.advance(
                    snapshot.pr_number,
                    snapshot.plan.branch,
                    code,
                    revalidate=revalidate,
                    claim=acquire,
                )
            if result.state == "merged":
                self._event(
                    ref,
                    MERGED,
                    {
                        "result": asdict(result),
                        "code": code.model_dump(mode="json"),
                        "pr": snapshot.pr_number,
                        "repository_id": snapshot.plan.repository_id,
                        "validation": snapshot.plan.validation_journal_digest,
                    },
                )
            return result
        except DomainError as error:
            self._defer(ref, error, attempts)
            raise
        finally:
            reader.close()
