"""Default-off watch of bounded GitHub metadata after native PR delivery."""

from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from secrets import token_hex

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.agent_runtime.errors import AgentRuntimeError
from app.core.errors import DomainError
from app.db.models import AgentPermissionAssignmentRow, IdempotencyRecordRow
from app.github_publication.deployment import observation_profile
from app.github_publication.transport import GitHubRetry
from app.models.native_publication_observation import ObserveNativePublication
from app.models.native_publication_watch import (
    MAXIMUM_WATCH_LIFETIME,
    NativePublicationWatchCheckCount,
    NativePublicationWatchFailure,
    NativePublicationWatchPolicy,
    NativePublicationWatchReceipt,
    NativePublicationWatchTarget,
)
from app.repositories.process_slots import aware
from app.result_review import post_publication
from app.self_build.policy import digest

COMMAND = "github.observation.watch"
WATCH_PERMISSION = "self_build.github.watch"


def _unavailable():
    raise DomainError(
        "NATIVE_PUBLICATION_WATCH_UNAVAILABLE", "Watch authority is unavailable.", 409
    )


def _key(target):
    return "watch-" + digest(target.model_dump(mode="json"))


def _receipt_digest(body):
    return digest({"schema": "native-publication-watch-receipt/1", "receipt": body})


def _row(session, key):
    if session.bind is None or session.bind.dialect.name != "sqlite":
        _unavailable()
    return session.scalar(
        select(IdempotencyRecordRow).where(
            IdempotencyRecordRow.command_type == COMMAND,
            IdempotencyRecordRow.idempotency_key == key,
        )
    )


def _explicit_task_grant(session, decision, task_id):
    if not decision.allowed:
        return False
    for reference in decision.matched_grants:
        if reference.startswith("direct:"):
            grant = session.get(AgentPermissionAssignmentRow, reference.removeprefix("direct:"))
            if grant is not None and grant.resource_type == "task" and grant.resource_id == task_id:
                return True
    return False


def _failure(observation):
    if (
        not observation.complete
        or not observation.protection_known
        or observation.policy_blockers
        or observation.state != "open"
        or observation.base_sha != observation.approved_base_sha
    ):
        return None
    latest = {}
    for check in observation.checks:
        if check.head_sha == observation.head_sha and check.app_id is not None:
            latest.setdefault((check.context, check.app_id), []).append(check)
    failed = []
    counts = Counter()
    for requirement in observation.required_checks:
        candidates = latest.get((requirement.context, requirement.app_id), ())
        if len(candidates) != 1:
            return None
        check = candidates[0]
        if check.state in ("failed", "timed_out", "startup_failure"):
            failed.append((check.evidence_id, check.app_id, check.state))
            counts[check.state] += 1
    if 1 <= len(failed) <= 32:
        return NativePublicationWatchFailure(
            evidence_digest=digest(sorted(failed)),
            failed=counts["failed"],
            timed_out=counts["timed_out"],
            startup_failure=counts["startup_failure"],
        )
    return None


class NativePublicationWatcher:
    def __init__(self, app, policy: NativePublicationWatchPolicy, *, clock=None):
        self.app = app
        self.clock = clock or (lambda: datetime.now(UTC))
        self.policy = NativePublicationWatchPolicy.model_validate_json(policy.model_dump_json())
        if self.policy.enabled and self.policy.expires_at > self.clock() + MAXIMUM_WATCH_LIFETIME:
            raise ValueError("Native publication watch validity may not exceed seven days")

    def _live(self, policy, stopping=None):
        now = self.clock()
        return (
            self.policy is policy
            and policy.enabled
            and not (stopping is not None and stopping())
            and now < policy.expires_at <= now + MAXIMUM_WATCH_LIFETIME
        )

    def _watch_authority(self, session, item, actor, remote, publication, policy, stopping=None):
        if (
            not self._live(policy, stopping)
            or self.app.state.remote_control_service is not remote
            or observation_profile(self.app) is not publication
            or remote.access.actor_id != policy.operator_id
            or actor.actor_id != policy.operator_id
        ):
            _unavailable()
        decision = self.app.state.identity_service.check_permission_resource_access(
            actor.actor_id, WATCH_PERMISSION, "task", item.task_id, session=session
        )
        if not _explicit_task_grant(session, decision, item.task_id):
            _unavailable()

    def _source(self, session, target, actor, remote, publication, policy, stopping=None):
        request = ObserveNativePublication(expected_delivery_digest=target.delivery_digest)
        item = post_publication.authorize_observation(
            self.app,
            session,
            actor,
            target.workspace_id,
            target.publication_id,
            request,
            publication,
        )
        self._watch_authority(session, item, actor, remote, publication, policy, stopping)
        return item

    def _rate_record(self, session, publication):
        repository_id = publication.target.repository_id
        key = f"watch-rate-{repository_id}"
        row = _row(session, key)
        if row is not None and (
            row.response_status != 429
            or row.response_body != {"repository_id": repository_id}
            or row.expiration_at is None
        ):
            _unavailable()
        return key, row

    def _check_cooldown(self, session, publication):
        _, row = self._rate_record(session, publication)
        if row is not None and aware(row.expiration_at) > self.clock():
            _unavailable()

    def _record_cooldown(self, publication, retry_after):
        with self.app.state.task_leases._write() as session:
            key, row = self._rate_record(session, publication)
            now = self.clock()
            retry_at = now + timedelta(seconds=min(86_400, max(1, retry_after)))
            if row is None:
                body = {"repository_id": publication.target.repository_id}
                row = IdempotencyRecordRow(
                    idempotency_key=key,
                    command_type=COMMAND,
                    canonical_request_hash=digest(body),
                    response_status=429,
                    response_body=body,
                    created_at=now,
                    expiration_at=retry_at,
                )
                session.add(row)
            elif aware(row.expiration_at) < retry_at:
                row.expiration_at = retry_at

    def tick(
        self, *, stopping: Callable[[], bool] | None = None
    ) -> tuple[NativePublicationWatchReceipt, ...]:
        policy = self.policy
        if not self._live(policy, stopping):
            return ()
        remote = getattr(self.app.state, "remote_control_service", None)
        publication = observation_profile(self.app)
        if remote is None or remote.access.actor_id != policy.operator_id or publication is None:
            return ()
        try:
            actor = remote.access.authorizer.authenticate(policy.operator_id)
        except (AgentRuntimeError, DomainError, SQLAlchemyError):
            return ()
        receipts = []
        for target in policy.targets:
            if not self._live(policy, stopping):
                break
            try:
                receipt = self._one(target, actor, remote, publication, policy, stopping)
            except GitHubRetry as error:
                self._record_cooldown(publication, error.retry_after_seconds)
                break
            except (AgentRuntimeError, DomainError, SQLAlchemyError):
                continue
            if receipt is not None:
                receipts.append(receipt)
        return tuple(receipts)

    def _one(self, target, actor, remote, publication, policy, stopping):
        key = _key(target)
        target_body = target.model_dump(mode="json")
        write = self.app.state.task_leases._write
        with write() as session:
            previous = _row(session, key)
            if previous is not None:
                if previous.expiration_at is None or previous.response_status not in (0, 200):
                    _unavailable()
                if aware(previous.expiration_at) > self.clock():
                    return None
            self._source(session, target, actor, remote, publication, policy, stopping)
            self._check_cooldown(session, publication)
            now = self.clock()
            ends_at = now + timedelta(seconds=policy.interval_seconds)
            ownership = token_hex(32)
            row = previous
            if row is None:
                row = IdempotencyRecordRow(idempotency_key=key, command_type=COMMAND)
                session.add(row)
            row.canonical_request_hash = ownership
            row.response_status = 0
            row.created_at = now
            row.expiration_at = ends_at
            row.response_body = {"target": target_body}

        def current_claim(session):
            current = _row(session, key)
            if (
                current is None
                or current.response_status != 0
                or current.expiration_at is None
                or aware(current.expiration_at) != ends_at
                or not now <= self.clock() < ends_at
                or current.canonical_request_hash != ownership
                or current.response_body != {"target": target_body}
            ):
                _unavailable()
            return current

        def guard(session, item):
            self._watch_authority(session, item, actor, remote, publication, policy, stopping)
            self._check_cooldown(session, publication)
            current_claim(session)

        measured = post_publication.observe(
            self.app,
            actor,
            target.workspace_id,
            target.publication_id,
            ObserveNativePublication(expected_delivery_digest=target.delivery_digest),
            authority_guard=guard,
        )
        observation = measured.observation
        with write() as session:
            item = self._source(session, target, actor, remote, publication, policy, stopping)
            plan = item.publication.plan
            if (
                measured.workspace_id != target.workspace_id
                or measured.publication_id != target.publication_id
                or measured.delivery_digest != target.delivery_digest
                or measured.delivered_commit_sha != plan.commit_sha
                or observation.head_sha != plan.commit_sha
                or observation.head_sha_after_collection != plan.commit_sha
                or observation.repository_id != plan.repository_id
                or observation.pr_number != item.publication.pr_number
                or observation.approved_base_sha != plan.approved_base_sha
            ):
                _unavailable()
            counts = Counter(
                check.state for check in observation.checks if check.head_sha == plan.commit_sha
            )
            receipt = NativePublicationWatchReceipt(
                target=target,
                operator_id=actor.actor_id,
                window_started_at=now,
                window_ends_at=ends_at,
                observed_at=observation.observed_at,
                observation_digest=digest(observation.model_dump(mode="json")),
                repository_id=observation.repository_id,
                pr_number=observation.pr_number,
                delivered_commit_sha=plan.commit_sha,
                approved_base_sha=observation.approved_base_sha,
                observed_base_sha=observation.base_sha,
                pr_state=observation.state,
                complete=observation.complete,
                protection_known=observation.protection_known,
                check_counts=tuple(
                    NativePublicationWatchCheckCount(state=state, count=count)
                    for state, count in sorted(counts.items())
                ),
                failure=_failure(observation),
            )
            current = current_claim(session)
            self._watch_authority(session, item, actor, remote, publication, policy, stopping)
            current.response_body = receipt.model_dump(mode="json")
            current.canonical_request_hash = _receipt_digest(current.response_body)
            current.response_status = 200
        return receipt

    def authorized_source(self, session, actor, target):
        policy = self.policy
        if (
            not self._live(policy)
            or target not in policy.targets
            or actor.actor_id != policy.operator_id
        ):
            _unavailable()
        remote = getattr(self.app.state, "remote_control_service", None)
        publication = observation_profile(self.app)
        if remote is None or publication is None:
            _unavailable()
        return self._source(session, target, actor, remote, publication, policy)

    def current_receipt(self, session, target, item):
        row = _row(session, _key(target))
        now = self.clock()
        if (
            row is None
            or row.response_status != 200
            or not isinstance(row.response_body, dict)
            or row.expiration_at is None
            or aware(row.expiration_at) <= now
        ):
            return None
        if "failure" in row.response_body and row.canonical_request_hash != _receipt_digest(
            row.response_body
        ):
            return None
        receipt = NativePublicationWatchReceipt.model_validate(row.response_body)
        plan = item.publication.plan
        if (
            receipt.target != target
            or receipt.operator_id != self.policy.operator_id
            or receipt.window_started_at > now
            or receipt.window_started_at != aware(row.created_at)
            or receipt.window_ends_at != aware(row.expiration_at)
            or receipt.repository_id != plan.repository_id
            or receipt.pr_number != item.publication.pr_number
            or receipt.delivered_commit_sha != plan.commit_sha
            or receipt.approved_base_sha != plan.approved_base_sha
        ):
            return None
        return receipt

    def current(
        self, actor, target: NativePublicationWatchTarget
    ) -> NativePublicationWatchReceipt | None:
        """Read only the current window's scope-checked receipt."""
        reviews = self.app.state.native_publication_review_service
        try:
            with reviews.sessions() as session:
                item = self.authorized_source(session, actor, target)
                return self.current_receipt(session, target, item)
        except (AgentRuntimeError, DomainError, SQLAlchemyError, ValueError):
            return None
