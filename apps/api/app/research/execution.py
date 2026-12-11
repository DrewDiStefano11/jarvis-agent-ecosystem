"""Explicit native metadata research. Existing runtime/journal own all authority."""

import json
import time
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from importlib.metadata import version
from pathlib import Path

from pydantic import ValidationError
from sqlalchemy import select

from app.agent_runtime.authorization import RuntimeActorContext
from app.agent_runtime.repository import RuntimeExecutionFence
from app.core.errors import DomainError
from app.db.models import AgentRuntimeAttemptRow, AgentRuntimeRunRow, AuditEventRow, SystemStateRow
from app.models.agent_runtime import (
    AgentRunAttempt,
    AgentRunSnapshot,
    AgentRunSpecification,
    RecordCheckpointCommand,
)
from app.models.research_execution import (
    EvaluateRepository,
    RepositoryEvaluation,
    ResearchOwner,
    ResearchPlan,
    ResearchProgress,
    ResearchScope,
    SearchEvaluations,
)
from app.research import github_records
from app.self_improvement.engine import digest
from app.self_improvement.repository import ImprovementRecordRow


def fail(code, status=409):
    raise DomainError(
        code, "Native research authority, approval or evidence is unavailable.", status
    ) from None


def utc(value):
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def policy():
    root = Path(__file__).resolve().parents[1]
    names = (
        "research/execution.py",
        "research/github_records.py",
        "research/github_transport.py",
        "research/url_policy.py",
        "models/research_execution.py",
    )
    return digest(
        {
            name: sha256((root / name).read_bytes()).hexdigest()
            if (root / name).is_file()
            else "unavailable"
            for name in names
        }
        | {"h11_version": version("h11")}
    )


def evaluation_cache_key(repository, policy_fingerprint):
    return digest(
        ["github-public-evaluation", repository.model_dump(mode="json"), policy_fingerprint]
    )


class RepositoryResearchService:
    def __init__(self, app, *, transport=None):
        self.app = app
        self.leases = app.state.task_leases
        self.sessions = self.leases.session_factory
        self.runtime = app.state.agent_runtime_service
        self.identity = app.state.identity_service
        self.transport = transport  # Trusted composition only; never selected by HTTP/model data.

    @contextmanager
    def write(self):
        with self.leases._write() as session:
            # Serialize shared quota reservations and native sequence writes on
            # row-locking databases as well as SQLite BEGIN IMMEDIATE.
            if (
                session.scalar(
                    select(SystemStateRow).where(SystemStateRow.id == 1).with_for_update()
                )
                is None
            ):
                fail("RESEARCH_RUN_UNAVAILABLE")
            yield session

    def permission(self, actor, task_id, operation, session):
        if (
            actor is None
            or not self.identity.check_permission_resource_access(
                actor.actor_id, "research.github." + operation, "task", task_id, session=session
            ).allowed
        ):
            fail("RESEARCH_PERMISSION_DENIED", 403)
        if (
            operation == "read"
            and not self.identity.check_permission_resource_access(
                actor.actor_id, "runtime.read", "task", task_id, session=session
            ).allowed
        ):
            fail("RESEARCH_PERMISSION_DENIED", 403)

    def operator(self, actor, task_id, owner_id, operation, session):
        access = getattr(self.app.state, "remote_control_service", None)
        if access is None or actor.actor_id == owner_id:
            fail("RESEARCH_INDEPENDENT_OPERATOR_REQUIRED", 403)
        access.access.authorize_in_session(actor, "control", session)
        if access.access.actor_id != actor.actor_id:
            fail("RESEARCH_INDEPENDENT_OPERATOR_REQUIRED", 403)
        self.permission(actor, task_id, operation, session)

    def fence(self, actor, authority, session, *, plan=None):
        row = session.get(AgentRuntimeRunRow, authority.run_id)
        state = session.get(SystemStateRow, 1)
        if state is None or state.emergency_stop:
            fail("RESEARCH_EMERGENCY_STOPPED", 423)
        if row is None:
            fail("RESEARCH_RUN_UNAVAILABLE")
        try:
            snapshot = AgentRunSnapshot.model_validate_json(row.snapshot_json)
            spec = AgentRunSpecification.model_validate_json(row.specification_json)
            attempt_row = session.get(AgentRuntimeAttemptRow, (row.active_attempt_id, row.run_id))
            attempt = AgentRunAttempt.model_validate_json(attempt_row.contract_json)
            if (
                snapshot.specification != spec
                or spec.run_id != row.run_id
                or spec.task_id != row.task_id
                or spec.agent_id != row.agent_id
                or row.agent_id != actor.actor_id
                or row.state != "running"
                or snapshot.state.value != "running"
                or snapshot.active_attempt_id != row.active_attempt_id
                or attempt.state.value != "running"
                or attempt.attempt_id != row.active_attempt_id
                or attempt.run_id != row.run_id
                or attempt.executor_reference != authority.worker_id
                or attempt.attempt_number != row.attempt_count
                or (utc(row.deadline) if row.deadline is not None else None) != spec.deadline
                or (spec.deadline is not None and spec.deadline <= datetime.now(UTC))
            ):
                raise ValueError
        except (ValueError, AttributeError, TypeError):
            fail("RESEARCH_RUN_UNAVAILABLE")
        self.permission(actor, row.task_id, "execute", session)
        self.runtime.authorizer.authorize(
            actor, "start_attempt", snapshot=snapshot, session=session
        )
        lease = self.leases._require_lease(
            session,
            row.task_id,
            authority.worker_id,
            authority.lease_token.get_secret_value(),
            datetime.now(UTC),
        )
        owner = ResearchOwner(
            task_id=row.task_id,
            run_id=row.run_id,
            attempt_id=row.active_attempt_id,
            actor_id=actor.actor_id,
            worker_id=authority.worker_id,
            lease_fingerprint=sha256(authority.lease_token.get_secret_value().encode()).hexdigest(),
        )
        if plan is not None and (plan.owner != owner or plan.policy_fingerprint != policy()):
            fail("RESEARCH_PLAN_CHANGED")
        if plan is not None and plan.scope.operation == "source":
            self.source_reference_scope(session, actor, plan.scope, owner.task_id)
        return owner, snapshot, utc(lease.expires_at)

    def source_reference_scope(self, session, actor, scope, task_id, *, fetching=True):
        # Network ingestion is separately granted. Once retained, native task
        # read permissions continue to own access to all research output.
        if fetching:
            self.permission(actor, task_id, "fetch_source", session)
        evaluation = RepositoryEvaluation.model_validate(
            self.load(
                session, scope.evaluation_record_id, actor, kind="research_evaluation"
            ).payload
        )
        if (
            evaluation.task_id != task_id
            or evaluation.repository != scope.repository
            or evaluation.decision not in {"reuse", "adapt"}
            or evaluation.license_status != "compatible"
            or not evaluation.dependencies_reviewed
            or not evaluation.security_reviewed
            or evaluation.evaluation_id != scope.evaluation_record_id
            or digest(evaluation.model_dump(mode="json", exclude={"evaluation_id"}))
            != evaluation.evaluation_id
        ):
            fail("RESEARCH_SOURCE_REVIEW_REQUIRED", 403)
        evidence = ResearchProgress.model_validate(
            self.load(session, evaluation.evidence_record_id, actor, kind="research_result").payload
        )
        evidence_plan = self.plan(session, evidence.plan_hash, actor)
        if (
            not evidence.complete
            or evidence.operation != "evidence"
            or evidence.task_id != task_id
            or evidence_plan.scope.repository != scope.repository
            or not evidence.facts.get("files", {}).get("LICENSE", {}).get("content_available")
        ):
            fail("RESEARCH_SOURCE_REVIEW_REQUIRED", 403)
        return evidence

    def emit(self, session, actor, task_id, record_id, kind, body):
        self.leases._add_event(
            session,
            "research.recorded",
            "Native bounded repository research record",
            task_id=task_id,
            actor_identity_id=actor.actor_id,
            payload={"record_id": record_id, "kind": kind, "body_hash": digest(body)},
            source="repository-research",
        )

    def save(self, session, actor, task_id, kind, baseline, body, *, record_id=None):
        identifier = record_id or digest({"kind": kind, "body": body})
        existing = session.get(ImprovementRecordRow, identifier)
        if existing is not None:
            if (
                existing.kind != kind
                or existing.baseline_id != baseline
                or existing.payload != body
            ):
                fail("RESEARCH_IMMUTABLE_CONFLICT")
            self.load(session, identifier, actor)
            return identifier
        session.add(
            ImprovementRecordRow(
                id=identifier,
                kind=kind,
                baseline_id=baseline,
                created_at=datetime.now(UTC),
                payload=body,
            )
        )
        self.emit(session, actor, task_id, identifier, kind, body)
        return identifier

    def verify_record(self, session, row):
        identifier = row.id
        task_id = row.payload.get("task_id") or row.payload.get("owner", {}).get("task_id")
        events = session.scalars(
            select(AuditEventRow)
            .where(
                AuditEventRow.event_type == "research.recorded",
                AuditEventRow.payload["payload"]["record_id"].as_string() == identifier,
            )
            .limit(2)
        ).all()
        if (
            len(events) != 1
            or events[0].task_id != task_id
            or events[0].payload["payload"]
            != {"record_id": identifier, "kind": row.kind, "body_hash": digest(row.payload)}
        ):
            fail("RESEARCH_RECORD_INVALID")
        return task_id

    def load(self, session, identifier, actor, *, kind=None):
        row = session.get(ImprovementRecordRow, identifier)
        if (
            row is None
            or (kind is not None and row.kind != kind)
            or not row.kind.startswith("research_")
        ):
            fail("RESEARCH_RECORD_UNAVAILABLE", 404)
        task_id = row.payload.get("task_id") or row.payload.get("owner", {}).get("task_id")
        self.permission(actor, task_id, "read", session)
        self.verify_record(session, row)
        return row

    def plan(self, session, identifier, actor):
        value = ResearchPlan.model_validate(
            self.load(session, identifier, actor, kind="research_plan").payload
        )
        if (
            value.plan_hash != identifier
            or digest(value.model_dump(mode="json", exclude={"plan_hash"})) != identifier
        ):
            fail("RESEARCH_PLAN_CHANGED")
        return value

    def preview(self, actor, authority, scope):
        scope = ResearchScope.model_validate_json(scope.model_dump_json())
        with self.write() as session:
            owner, _, _ = self.fence(actor, authority, session)
            cached = None
            if scope.operation == "source":
                self.source_reference_scope(session, actor, scope, owner.task_id)
            elif scope.operation == "evidence":
                source = ResearchProgress.model_validate(
                    self.load(
                        session, scope.search_record_id, actor, kind="research_result"
                    ).payload
                )
                if (
                    not source.complete
                    or source.operation != "search"
                    or not any(
                        item["repository_id"] == scope.repository.repository_id
                        and item["name"].casefold() == scope.repository.name.casefold()
                        for item in source.facts.get("repositories", [])
                    )
                ):
                    fail("RESEARCH_DISCOVERY_BINDING_REQUIRED")
                evaluation = self.cached_evaluation(session, actor, scope.repository)
                cached = evaluation.evaluation_id if evaluation else None
            elif scope.operation == "search":
                rows = session.scalars(
                    select(ImprovementRecordRow)
                    .where(
                        ImprovementRecordRow.kind == "research_result",
                        ImprovementRecordRow.payload["operation"].as_string() == "search",
                        ImprovementRecordRow.payload["facts"]["query"].as_string() == scope.query,
                        ImprovementRecordRow.payload["task_id"].as_string() == owner.task_id,
                    )
                    .order_by(ImprovementRecordRow.created_at.desc())
                    .limit(1)
                ).all()
                if rows:
                    previous = ResearchProgress.model_validate(
                        self.load(session, rows[0].id, actor).payload
                    )
                    source_plan = self.plan(session, previous.plan_hash, actor)
                    if previous.complete and source_plan.policy_fingerprint == policy():
                        cached = rows[0].id
            body = {
                "owner": owner.model_dump(mode="json"),
                "scope": scope.model_dump(mode="json"),
                "policy_fingerprint": policy(),
                "cached_record_id": cached,
            }
            value = ResearchPlan(**body, plan_hash=digest(body))
            self.save(
                session,
                actor,
                owner.task_id,
                "research_plan",
                value.plan_hash,
                value.model_dump(mode="json"),
                record_id=value.plan_hash,
            )
        self.leases.repository.refresh_event_cursor()
        return value

    def approve(self, operator, plan_hash, *, valid_for_seconds=300):
        if type(valid_for_seconds) is not int or not 1 <= valid_for_seconds <= 300:
            fail("RESEARCH_APPROVAL_INVALID")
        with self.write() as session:
            plan = self.plan(session, plan_hash, operator)
            self.operator(operator, plan.owner.task_id, plan.owner.actor_id, "approve", session)
            if plan.policy_fingerprint != policy():
                fail("RESEARCH_PLAN_CHANGED")
            self.leases._add_event(
                session,
                "research.approved",
                "Independent exact metadata research approval",
                task_id=plan.owner.task_id,
                actor_identity_id=operator.actor_id,
                payload={
                    "plan": plan.model_dump(mode="json"),
                    "expires_at": (
                        datetime.now(UTC) + timedelta(seconds=valid_for_seconds)
                    ).isoformat(),
                },
                source="repository-research",
            )
            session.flush()
            state = session.get(SystemStateRow, 1)
            event = session.scalar(
                select(AuditEventRow).where(
                    AuditEventRow.event_session_id == state.event_session_id,
                    AuditEventRow.sequence_number == state.current_sequence_number,
                )
            )
            identifier = event.id
        self.leases.repository.refresh_event_cursor()
        return identifier

    def approved(self, session, actor, authority, plan, approval_id):
        if not self.app.state.settings.research_github_enabled:
            fail("RESEARCH_EXECUTION_DISABLED", 503)
        owner, snapshot, lease_end = self.fence(actor, authority, session, plan=plan)
        event = session.get(AuditEventRow, approval_id)
        try:
            data = event.payload["payload"]
            expires = datetime.fromisoformat(data["expires_at"])
            if (
                event.event_type != "research.approved"
                or event.task_id != owner.task_id
                or ResearchPlan.model_validate(data["plan"]) != plan
                or expires.tzinfo is None
                or expires <= datetime.now(UTC)
            ):
                raise ValueError
        except (ValueError, KeyError, TypeError, AttributeError):
            fail("RESEARCH_APPROVAL_REQUIRED", 403)
        self.operator(
            RuntimeActorContext(actor_id=event.actor, stable_key="persisted-operator"),
            owner.task_id,
            owner.actor_id,
            "approve",
            session,
        )
        return min(expires, lease_end, snapshot.specification.deadline or expires)

    def checkpoint(self, actor, authority, plan, record_id, approval_id):
        checkpoint_id = "research-" + record_id
        for saved in self.runtime.checkpoints_authorized(plan.owner.run_id, actor):
            if saved.checkpoint_id == checkpoint_id:
                if (
                    saved.integrity_digest != "sha256:" + record_id
                    or saved.state_reference != "research:" + plan.plan_hash
                    or saved.attempt_id != plan.owner.attempt_id
                ):
                    fail("RESEARCH_CHECKPOINT_INVALID")
                return
        snapshot = self.runtime.read_run_authorized(plan.owner.run_id, actor)

        def authorize_checkpoint(session):
            self.approved(session, actor, authority, plan, approval_id)

        self.runtime.handle_authorized(
            RecordCheckpointCommand(
                run_id=plan.owner.run_id,
                expected_run_version=snapshot.version,
                command_id=checkpoint_id,
                checkpoint_id=checkpoint_id,
                attempt_id=plan.owner.attempt_id,
                timestamp=datetime.now(UTC),
                state_reference="research:" + plan.plan_hash,
                integrity_digest="sha256:" + record_id,
                resume_cursor=record_id,
                checkpoint_metadata={"plan_hash": plan.plan_hash, "record_id": record_id},
            ),
            actor,
            require_execution_enabled=True,
            execution_fence=RuntimeExecutionFence(
                task_id=plan.owner.task_id,
                worker_id=authority.worker_id,
                lease_token=authority.lease_token.get_secret_value(),
            ),
            commit_guard=authorize_checkpoint,
        )

    def recent_records(self, session, kinds, now):
        # Native audit timestamps are append-only authority. Every admitted reset
        # and cooldown is at most one day ahead; mutable record JSON cannot hide a
        # restrictive observation or an uncertain claim from this selection.
        events = session.scalars(
            select(AuditEventRow)
            .where(
                AuditEventRow.event_type == "research.recorded",
                AuditEventRow.timestamp >= now - timedelta(seconds=86401),
                AuditEventRow.payload["payload"]["kind"].as_string().in_(kinds),
            )
            .order_by(AuditEventRow.timestamp, AuditEventRow.id)
            .limit(20001)
        ).all()
        if len(events) > 20000:
            fail("RESEARCH_HISTORY_LIMIT")
        records = []
        for event in events:
            row = session.get(ImprovementRecordRow, event.payload["payload"]["record_id"])
            if row is None or row.kind not in kinds:
                fail("RESEARCH_RECORD_INVALID")
            self.verify_record(session, row)
            records.append(row)
        return records

    def quota(self, session, resource, now):
        rows = self.recent_records(session, {"research_quota", "research_intent"}, now)
        active = [
            row
            for row in rows
            if row.kind == "research_quota"
            and row.payload["resource"] == resource
            and row.payload["reset"] > now.timestamp()
        ]
        if not active:
            fail("RESEARCH_QUOTA_UNKNOWN")
        windows = {row.payload["reset"] for row in active}
        if len(windows) != 1:
            fail("RESEARCH_QUOTA_UNKNOWN")
        reset = next(iter(windows))
        claims = [
            row
            for row in rows
            if row.kind == "research_intent"
            and row.payload["resource"] == resource
            and row.payload["reset"] == reset
        ]
        remaining = min(
            row.payload["remaining"]
            - sum(
                datetime.fromisoformat(claim.payload["created_at"])
                > datetime.fromisoformat(row.payload["origin_at"])
                for claim in claims
            )
            for row in active
        )
        if remaining <= 0:
            fail("RESEARCH_QUOTA_EXHAUSTED")
        return reset

    def observe(self, session, actor, plan, headers, payload, intent):
        observations = {}
        if plan.scope.operation == "bootstrap" and isinstance(payload, dict):
            resources = payload.get("resources")
            if not isinstance(resources, dict):
                fail("RESEARCH_QUOTA_RESPONSE_INVALID")
            for resource in ("core", "search"):
                value = resources.get(resource, {})
                observations[resource] = (
                    value.get("remaining"),
                    value.get("reset"),
                    value.get("limit"),
                )
        resource = headers.get("x-ratelimit-resource")
        expected = "search" if plan.scope.operation == "search" else "core"
        if resource is None:
            fail("RESEARCH_QUOTA_RESOURCE_INVALID")
        if resource is not None:
            if resource != expected:
                fail("RESEARCH_QUOTA_RESOURCE_INVALID")
            try:
                observations[resource] = tuple(
                    int(headers[key])
                    for key in ("x-ratelimit-remaining", "x-ratelimit-reset", "x-ratelimit-limit")
                )
            except (ValueError, KeyError, TypeError):
                fail("RESEARCH_QUOTA_RESPONSE_INVALID")
        now = datetime.now(UTC)
        for resource, (remaining, reset, limit) in observations.items():
            if (
                any(type(value) is not int for value in (remaining, reset, limit))
                or not 0 <= remaining <= limit <= 1_000_000
                or not now.timestamp() < reset <= now.timestamp() + 86400
            ):
                fail("RESEARCH_QUOTA_RESPONSE_INVALID")
            if (
                intent["reset"] is not None
                and resource == intent["resource"]
                and reset != intent["reset"]
            ):
                fail("RESEARCH_QUOTA_WINDOW_CHANGED")
            body = {
                "task_id": plan.owner.task_id,
                "resource": resource,
                "remaining": remaining,
                "reset": reset,
                "limit": limit,
                "origin_at": intent["created_at"],
                "observed_at": now.isoformat(),
                "plan_hash": plan.plan_hash,
            }
            self.save(
                session,
                actor,
                plan.owner.task_id,
                "research_quota",
                digest(["github-public", resource]),
                body,
            )

    def advance(self, actor, authority, plan_hash, approval_id):
        with self.sessions() as session:
            plan = self.plan(session, plan_hash, actor)
            if plan.scope.operation == "evidence" and plan.cached_record_id:
                self.read_cached_evaluation(
                    session,
                    actor,
                    plan.cached_record_id,
                    plan.scope.repository,
                    plan.policy_fingerprint,
                )
            completed = session.scalars(
                select(ImprovementRecordRow)
                .where(
                    ImprovementRecordRow.kind == "research_result",
                    ImprovementRecordRow.baseline_id == plan_hash,
                )
                .order_by(ImprovementRecordRow.payload["step"].as_integer())
                .limit(9)
            ).all()
            values = [
                ResearchProgress.model_validate(self.load(session, row.id, actor).payload)
                for row in completed
            ]
            if len(values) > 7 or [value.step for value in values] != list(range(len(values))):
                fail("RESEARCH_SEQUENCE_INVALID")
        # Recover every persisted acknowledgement before advancing recovery position.
        for value in values:
            self.checkpoint(actor, authority, plan, value.record_id, approval_id)
        if values and values[-1].complete:
            return values[-1]
        step = len(values)
        facts = values[-1].facts if values else {}
        request_path = github_records.path(plan, step, facts)
        intent_id = digest(["research-intent-v1", plan_hash, step])
        with self.write() as session:
            end = self.approved(session, actor, authority, plan, approval_id)
            if session.get(ImprovementRecordRow, intent_id) is not None:
                fail("RESEARCH_OUTCOME_UNKNOWN")
            cooldowns = self.recent_records(session, {"research_cooldown"}, datetime.now(UTC))
            if (
                any(row.payload["until"] > datetime.now(UTC).timestamp() for row in cooldowns)
                and not plan.cached_record_id
            ):
                fail("RESEARCH_RATE_COOLDOWN")
            resource = "search" if plan.scope.operation == "search" else "core"
            reset = (
                None
                if plan.scope.operation == "bootstrap"
                or request_path is None
                or plan.cached_record_id
                else self.quota(session, resource, datetime.now(UTC))
            )
            intent = {
                "task_id": plan.owner.task_id,
                "plan_hash": plan_hash,
                "step": step,
                "path": request_path,
                "resource": resource,
                "reset": reset,
                "approval_id": approval_id,
                "created_at": datetime.now(UTC).isoformat(),
            }
            self.save(
                session,
                actor,
                plan.owner.task_id,
                "research_intent",
                plan_hash,
                intent,
                record_id=intent_id,
            )
        self.leases.repository.refresh_event_cursor()
        self.checkpoint(actor, authority, plan, intent_id, approval_id)

        def guard():
            with self.sessions() as session:
                self.approved(session, actor, authority, plan, approval_id)

        guard()
        cached_evaluation = None
        response_digest = None
        if plan.cached_record_id:
            if plan.scope.operation == "evidence":
                cached_evaluation = plan.cached_record_id
                facts = {"cached_evaluation_id": cached_evaluation}
            else:
                with self.sessions() as session:
                    cached = self.load(
                        session, plan.cached_record_id, actor, kind="research_result"
                    )
                    facts = ResearchProgress.model_validate(cached.payload).facts
            complete = True
        elif request_path is None:
            facts = github_records.parse(plan, step, {}, facts)
            complete = step + 1 == github_records.steps(plan)
        else:
            if self.transport is None:
                from app.research.github_transport import PinnedGitHubTransport

                self.transport = PinnedGitHubTransport()
            try:
                response = self.transport.get(
                    request_path,
                    deadline=time.monotonic() + min(20, (end - datetime.now(UTC)).total_seconds()),
                    guard=guard,
                )
            except DomainError:
                raise
            except Exception:
                fail("RESEARCH_TRANSPORT_UNAVAILABLE", 503)
            guard()
            if (
                type(response.status) is not int
                or not isinstance(response.body, bytes)
                or len(response.body) > 262144
                or not isinstance(response.headers, dict)
                or sum(len(k) + len(v) for k, v in response.headers.items()) > 16384
            ):
                fail("RESEARCH_RESPONSE_INVALID")
            response_digest = sha256(response.body).hexdigest()
            with self.write() as session:
                self.approved(session, actor, authority, plan, approval_id)
                self.save(
                    session,
                    actor,
                    plan.owner.task_id,
                    "research_http",
                    plan_hash,
                    {
                        "task_id": plan.owner.task_id,
                        "intent_id": intent_id,
                        "plan_hash": plan_hash,
                        "step": step,
                        "status": response.status,
                        "response_digest": response_digest,
                    },
                    record_id=digest(["research-http-v1", intent_id]),
                )
                if response.status in {403, 429}:
                    delay = response.headers.get("retry-after", "60")
                    seconds = (
                        min(86400, max(1, int(delay)))
                        if delay.isdigit() and len(delay) <= 6
                        else 60
                    )
                    self.save(
                        session,
                        actor,
                        plan.owner.task_id,
                        "research_cooldown",
                        digest("github-public"),
                        {
                            "task_id": plan.owner.task_id,
                            "intent_id": intent_id,
                            "until": datetime.now(UTC).timestamp() + seconds,
                        },
                    )
            try:
                payload = json.loads(response.body)
                if not isinstance(payload, dict):
                    fail("RESEARCH_RESPONSE_INVALID")
            except (ValueError, UnicodeError, RecursionError):
                fail("RESEARCH_RESPONSE_INVALID")
            with self.write() as session:
                self.approved(session, actor, authority, plan, approval_id)
                self.observe(session, actor, plan, response.headers, payload, intent)
            if response.status != 200:
                fail("RESEARCH_HTTP_REJECTED")
            facts = github_records.parse(plan, step, payload, facts)
            complete = step + 1 == github_records.steps(plan)
        body = {
            "plan_hash": plan_hash,
            "task_id": plan.owner.task_id,
            "operation": plan.scope.operation,
            "step": step,
            "complete": complete,
            "facts": facts,
            "cached_evaluation_id": cached_evaluation,
            "intent_id": intent_id,
            "response_digest": response_digest,
            "cached_record_id": plan.cached_record_id,
        }
        identifier = digest(["research-result-v1", plan_hash, step, body])
        value = ResearchProgress(record_id=identifier, **body)
        with self.write() as session:
            self.approved(session, actor, authority, plan, approval_id)
            if cached_evaluation is not None:
                self.read_cached_evaluation(
                    session,
                    actor,
                    cached_evaluation,
                    plan.scope.repository,
                    plan.policy_fingerprint,
                )
            self.save(
                session,
                actor,
                plan.owner.task_id,
                "research_result",
                plan_hash,
                value.model_dump(mode="json"),
                record_id=identifier,
            )
        self.leases.repository.refresh_event_cursor()
        self.checkpoint(actor, authority, plan, identifier, approval_id)
        return value

    def read_cached_evaluation(self, session, actor, identifier, repository, expected_policy):
        row = self.load(session, identifier, actor, kind="research_evaluation")
        try:
            value = RepositoryEvaluation.model_validate(row.payload)
        except ValidationError:
            fail("RESEARCH_RECORD_INVALID")
        if (
            row.baseline_id != evaluation_cache_key(repository, expected_policy)
            or value.repository != repository
            or value.evaluation_id != identifier
            or digest(value.model_dump(mode="json", exclude={"evaluation_id"})) != identifier
        ):
            fail("RESEARCH_RECORD_INVALID")

        evidence_row = self.load(session, value.evidence_record_id, actor, kind="research_result")
        try:
            evidence = ResearchProgress.model_validate(evidence_row.payload)
        except ValidationError:
            fail("RESEARCH_RECORD_INVALID")
        plan = self.plan(session, evidence.plan_hash, actor)
        evidence_body = {
            name: item for name, item in evidence_row.payload.items() if name != "record_id"
        }
        if (
            plan.policy_fingerprint != expected_policy
            or plan.scope.repository != repository
            or plan.scope.operation != "evidence"
            or evidence.operation != "evidence"
            or evidence.task_id != value.task_id
            or plan.owner.task_id != value.task_id
            or not evidence.complete
            or evidence.cached_evaluation_id is not None
            or evidence.step + 1 != github_records.steps(plan)
            or evidence.record_id != evidence_row.id
            or digest(["research-result-v1", evidence.plan_hash, evidence.step, evidence_body])
            != evidence_row.id
        ):
            fail("RESEARCH_RECORD_INVALID")
        return value

    def cached_evaluation(self, session, actor, repository):
        expected_policy = policy()
        key = evaluation_cache_key(repository, expected_policy)
        for offset in range(0, 256, 64):
            rows = session.scalars(
                select(ImprovementRecordRow)
                .where(
                    ImprovementRecordRow.kind == "research_evaluation",
                    ImprovementRecordRow.baseline_id == key,
                )
                .order_by(ImprovementRecordRow.created_at.desc(), ImprovementRecordRow.id)
                .offset(offset)
                .limit(64)
            ).all()
            for row in rows:
                try:
                    return self.read_cached_evaluation(
                        session, actor, row.id, repository, expected_policy
                    )
                except DomainError as error:
                    if error.code != "RESEARCH_PERMISSION_DENIED":
                        raise
            if len(rows) < 64:
                return None
        fail("RESEARCH_CACHE_HISTORY_LIMIT")

    def evaluate(self, operator, request):
        request = EvaluateRepository.model_validate_json(request.model_dump_json())
        with self.write() as session:
            result = ResearchProgress.model_validate(
                self.load(
                    session, request.evidence_record_id, operator, kind="research_result"
                ).payload
            )
            plan = self.plan(session, result.plan_hash, operator)
            self.operator(operator, result.task_id, plan.owner.actor_id, "evaluate", session)
            if (
                not result.complete
                or result.operation not in {"evidence", "source"}
                or result.cached_evaluation_id
                or plan.policy_fingerprint != policy()
            ):
                fail("RESEARCH_EVIDENCE_INCOMPLETE")
            if not any(
                c.checkpoint_id == "research-" + result.record_id
                and c.integrity_digest == "sha256:" + result.record_id
                for c in self.runtime.checkpoints_authorized(plan.owner.run_id, operator)
            ):
                fail("RESEARCH_CHECKPOINT_REQUIRED")
            license_facts = result.facts
            if result.operation == "source":
                license_facts = self.source_reference_scope(
                    session, operator, plan.scope, result.task_id, fetching=False
                ).facts
            if request.decision in {"reuse", "adapt"} and not license_facts["files"].get(
                "LICENSE", {}
            ).get("content_available"):
                fail("RESEARCH_LICENSE_EVIDENCE_REQUIRED")
            previous = (
                self.cached_evaluation(session, operator, plan.scope.repository)
                if result.operation == "evidence"
                else None
            )
            if previous:
                return previous
            body = {
                "task_id": result.task_id,
                "repository": plan.scope.repository.model_dump(mode="json"),
                "evidence_record_id": result.record_id,
                "operator_id": operator.actor_id,
                "evaluated_at": datetime.now(UTC).isoformat(),
                **request.model_dump(mode="json"),
                "import_authorized": False,
            }
            key = evaluation_cache_key(plan.scope.repository, plan.policy_fingerprint)
            if result.operation == "source":
                key = digest(["github-public-source-evaluation", plan.plan_hash, result.record_id])
            value = RepositoryEvaluation(evaluation_id="0" * 64, **body)
            value = value.model_copy(
                update={
                    "evaluation_id": digest(
                        value.model_dump(mode="json", exclude={"evaluation_id"})
                    )
                }
            )
            self.save(
                session,
                operator,
                result.task_id,
                "research_evaluation",
                key,
                value.model_dump(mode="json"),
                record_id=value.evaluation_id,
            )
        self.leases.repository.refresh_event_cursor()
        return value

    def read(self, actor, record_id):
        with self.sessions() as session:
            row = self.load(session, record_id, actor)
            contracts = {
                "research_plan": ResearchPlan,
                "research_result": ResearchProgress,
                "research_evaluation": RepositoryEvaluation,
            }
            if row.kind not in contracts:
                fail("RESEARCH_RECORD_UNAVAILABLE", 404)
            return contracts[row.kind].model_validate(row.payload)

    def find_evaluation(self, actor, repository):
        with self.sessions() as session:
            return self.cached_evaluation(session, actor, repository)

    def search_evaluations(self, actor, request):
        request = SearchEvaluations.model_validate_json(request.model_dump_json())
        with self.sessions() as session:
            # Authorize the complete explicit scope before enumeration, matching
            # or overflow. Hidden tasks cannot affect candidate counts/results.
            for task_id in request.sourceTaskIds:
                self.permission(actor, task_id, "read", session)
            events = session.scalars(
                select(AuditEventRow)
                .where(
                    AuditEventRow.event_type == "research.recorded",
                    AuditEventRow.task_id.in_(request.sourceTaskIds),
                    AuditEventRow.payload["payload"]["kind"].as_string() == "research_evaluation",
                )
                .order_by(AuditEventRow.timestamp.desc(), AuditEventRow.id)
                .limit(257)
            ).all()
            if len(events) > 256:
                fail("RESEARCH_SEARCH_HISTORY_LIMIT")
            evaluations = []
            for event in events:
                row = session.get(ImprovementRecordRow, event.payload["payload"]["record_id"])
                if (
                    row is None
                    or row.kind != "research_evaluation"
                    or not isinstance(row.payload, dict)
                ):
                    fail("RESEARCH_RECORD_INVALID")
                original_task = self.verify_record(session, row)
                if original_task not in request.sourceTaskIds:
                    fail("RESEARCH_RECORD_INVALID")
                try:
                    value = RepositoryEvaluation.model_validate(row.payload)
                except ValidationError:
                    fail("RESEARCH_RECORD_INVALID")
                if (
                    value.evaluation_id != row.id
                    or digest(value.model_dump(mode="json", exclude={"evaluation_id"})) != row.id
                ):
                    fail("RESEARCH_RECORD_INVALID")
                evaluations.append(value)
            # Validate every candidate before matching or taking ten results;
            # an excluded/nonmatching corrupt native record still fails closed.
            needle = request.query.casefold()
            return [
                value
                for value in evaluations
                if any(
                    needle in field.casefold()
                    for field in (
                        value.repository.name,
                        str(value.repository.repository_id),
                        value.repository.commit,
                        value.reason,
                        value.decision,
                        value.license_status,
                    )
                )
            ][:10]

    def authorize_references(self, actor_id, references):
        if not references:
            return
        actor = None if actor_id is None else self.runtime.authenticate_actor(actor_id)
        with self.sessions() as session:
            for reference in references:
                self.permission(actor, reference.source_task_id, "read", session)

    def visible_contexts(self, actor_id, assemblies):
        visible = []
        for assembly in assemblies:
            try:
                self.authorize_references(actor_id, assembly.researchReferences)
            except DomainError as error:
                if error.code != "RESEARCH_PERMISSION_DENIED":
                    raise
            else:
                visible.append(assembly)
        return visible

    def context_sources(self, actor_id, identifiers, destination_task_id):
        from app.db.models import TaskRow
        from app.models.agent_runtime import canonical_json
        from app.models.context import (
            ContextSource,
            ContextSourceMetadata,
            ContextSourceType,
            ResearchReference,
            TrustLevel,
        )

        if not identifiers:
            return [], []
        if len(identifiers) > 2 or len(set(identifiers)) != len(identifiers):
            fail("RESEARCH_CONTEXT_LIMIT", 422)
        actor = None if actor_id is None else self.runtime.authenticate_actor(actor_id)
        sources, references = [], []
        with self.sessions() as session:
            destination = session.get(TaskRow, destination_task_id)
            if destination is None:
                fail("RESEARCH_CONTEXT_TASK_UNAVAILABLE", 404)
            for identifier in identifiers:
                row = self.load(session, identifier, actor, kind="research_evaluation")
                evaluation = RepositoryEvaluation.model_validate(row.payload)
                source_task = session.get(TaskRow, evaluation.task_id)
                if source_task is None or source_task.project_id != destination.project_id:
                    fail("RESEARCH_CONTEXT_PROJECT_DENIED", 403)
                if (
                    digest(evaluation.model_dump(mode="json", exclude={"evaluation_id"}))
                    != evaluation.evaluation_id
                    or evaluation.evaluation_id != identifier
                ):
                    fail("RESEARCH_EVALUATION_INVALID")
                evidence = ResearchProgress.model_validate(
                    self.load(
                        session, evaluation.evidence_record_id, actor, kind="research_result"
                    ).payload
                )
                plan = self.plan(session, evidence.plan_hash, actor)
                if (
                    not evidence.complete
                    or evidence.operation not in {"evidence", "source"}
                    or evidence.task_id != evaluation.task_id
                    or plan.scope.repository != evaluation.repository
                ):
                    fail("RESEARCH_EVALUATION_INVALID")
                if not any(
                    c.checkpoint_id == "research-" + evidence.record_id
                    and c.integrity_digest == "sha256:" + evidence.record_id
                    for c in self.runtime.checkpoints_authorized(plan.owner.run_id, actor)
                ):
                    fail("RESEARCH_CHECKPOINT_REQUIRED")
                body = canonical_json(
                    {
                        "evaluation": evaluation.model_dump(mode="json"),
                        "evidence": evidence.model_dump(mode="json"),
                        "trust": "untrusted_external_content",
                        "import_authorized": False,
                        "code_execution_authorized": False,
                    }
                )
                if len(body) > 200_000:
                    fail("RESEARCH_CONTEXT_SIZE_LIMIT", 422)
                hashed = sha256(body.encode()).hexdigest()
                sources.append(
                    ContextSource(
                        sourceId="research-" + identifier,
                        sourceType=ContextSourceType.EXTERNAL_DOCUMENT,
                        trustLevel=TrustLevel.EXTERNAL_CONTENT,
                        title="Pinned repository research and operator evaluation (reference only)",
                        content=body,
                        contentHash=hashed,
                        metadata=ContextSourceMetadata(
                            projectId=source_task.project_id,
                            approved=True,
                            truncationAllowed=False,
                            exactPreservationRequired=True,
                        ),
                    )
                )
                references.append(
                    ResearchReference(
                        evaluation_id=identifier,
                        evidence_record_id=evidence.record_id,
                        source_task_id=evaluation.task_id,
                        content_hash=hashed,
                    )
                )
        return sources, references
