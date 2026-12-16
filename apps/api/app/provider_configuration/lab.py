"""One private testing session, no worker or local administration routes."""

import asyncio
import json
from base64 import b64decode, b64encode
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from hashlib import sha256

import httpx
from sqlalchemy import select, text

from app.core.errors import DomainError
from app.db.models import AuditEventRow, SystemStateRow
from app.model_providers.contracts import ModelExecutionRequest
from app.model_providers.errors import ModelProviderError
from app.model_providers.free_capacity import FreeCapacityRepository
from app.model_providers.free_endpoints import compatible_endpoint
from app.model_providers.openai_compatible import OpenAICompatibleProvider
from app.models.provider_lab import Observation, Report
from app.provider_configuration.metadata import _profile, check_metadata

BENCHMARKS = {
    "coding": "Python 3. What does print([x*x for x in range(6) if x % 2]) print? Return only the list, as JSON.",
    "reasoning": "A box has 17 balls. All but 9 are removed. How many remain? Return only the integer.",
    "structured": "Return only one JSON object containing exactly the key ready with boolean value true.",
}
EVENT = "model.lab.progress"


def score(test, text):
    if test not in BENCHMARKS:
        return None
    expected = {"coding": [1, 9, 25], "reasoning": 9, "structured": {"ready": True}}[test]
    try:
        return json.dumps(json.loads(text), sort_keys=True) == json.dumps(expected, sort_keys=True)
    except (ValueError, RecursionError):
        return False


class Busy(Exception):
    pass


class Lab:
    def __init__(self, core, actor, transport=None):
        self.core = core
        self.actor = actor
        self.service = core.state.provider_configuration_service
        self.capacity = FreeCapacityRepository(self.service.repository.sessions)
        self.transport = transport
        self.lock = asyncio.Lock()
        self.active = None

    @contextmanager
    def exclusive(self):
        # Serialize writes across overlapping Render revisions. Never share a
        # session-level lock through a transaction-pooling proxy.
        engine = self.core.state.engine
        if engine.dialect.name == "postgresql":
            with engine.begin() as connection:
                if not connection.scalar(text("SELECT pg_try_advisory_xact_lock(60261216)")):
                    raise Busy()
                yield
        else:
            yield

    def verify_vault(self):
        vault = self.service.vault
        event = "model.lab.initialized"
        with self.core.state.task_leases._write() as session:
            self.service.authorize(self.actor, session)
            row = session.scalar(select(AuditEventRow).where(AuditEventRow.event_type == event))
            if row is None:
                if self.service.repository.names(session):
                    raise DomainError("FOREIGN_DATABASE", "Use a dedicated empty database.", 409)
                self.core.state.task_leases._add_event(
                    session,
                    event,
                    "Private lab key binding",
                    actor_identity_id=self.actor.actor_id,
                    payload={"check": b64encode(vault.seal("check", b"jarvis")).decode()},
                )
            elif vault.open("check", b64decode(row.payload["payload"]["check"])) != b"jarvis":
                raise DomainError("WRONG_KEY", "Check workspace key.", 409)

    def last_bootstrap(self):
        from app.provider_configuration.groq_repository import GroqAcceptanceRow

        with self.service.repository.sessions() as session:
            self.service.authorize(self.actor, session)
            profile = self.service.repository.read(session, "groq")
            if not profile or not profile[0].encrypted_credential:
                return None
            row = session.scalar(
                select(GroqAcceptanceRow)
                .where(
                    GroqAcceptanceRow.payload["plan"]["profile_revision"].as_integer()
                    == profile[0].revision
                )
                .order_by(GroqAcceptanceRow.payload["plan"]["created_at"].as_string().desc())
                .limit(1)
            )
            if row:
                return self.core.state.groq_acceptance_service.repository.acceptance(
                    session, row.id
                )[1]
            return None

    def guard(self, session):
        self.service.authorize(self.actor, session)
        if session.get(SystemStateRow, 1).emergency_stop:
            raise DomainError("STOPPED", "Emergency stop active.", 409)

    def record(self, report, *, initial=False):
        with self.core.state.task_leases._write() as session:
            self.service.authorize(self.actor, session)
            if initial:
                self.guard(session)
                if session.scalar(
                    select(AuditEventRow.id)
                    .where(
                        AuditEventRow.event_type == EVENT,
                        AuditEventRow.payload["payload"]["run"].as_string() == report.id,
                    )
                    .limit(1)
                ):
                    raise DomainError("DUPLICATE", "Run already recorded.", 409)
            sealed = self.service.vault.seal(
                "report/" + report.id, report.model_dump_json().encode()
            )
            self.core.state.task_leases._add_event(
                session,
                EVENT,
                "Private provider test progress",
                actor_identity_id=self.actor.actor_id,
                payload={"run": report.id, "sealed": b64encode(sealed).decode()},
            )
        self.core.state.repository.refresh_event_cursor()

    def history(self):
        with self.service.repository.sessions() as session:
            self.service.authorize(self.actor, session)
            latest = (
                select(AuditEventRow.payload)
                .where(AuditEventRow.event_type == EVENT)
                .order_by(AuditEventRow.sequence_number.desc())
                .limit(180)
            )
            seen = {}
            for item in session.scalars(latest):
                data = item["payload"]
                name = data["run"]
                if name in seen:
                    continue
                report = Report.model_validate_json(
                    self.service.vault.open("report/" + name, b64decode(data["sealed"]))
                )
                if report.status == "running" and name != self.active:
                    report.status = "interrupted • delivery uncertain, never retried"
                seen[name] = report
                if len(seen) == 10:
                    break
            return list(seen.values())

    async def metadata(self, t):
        async with httpx.AsyncClient(
            transport=self.transport, trust_env=False, follow_redirects=False
        ) as client:
            return await check_metadata(
                self.service,
                self.actor,
                t.name,
                t.revision,
                client=client,
                free_check=bool(t.allowance),
            )

    def binding(self, t):
        with self.service.repository.sessions() as session:
            self.guard(session)
            row, profile = _profile(self.service, self.actor, session, t.name, t.revision)
            if (
                profile.integration != t.name
                or profile.selected_model != t.model
                or not row.encrypted_credential
                or profile.enabled
            ):
                raise DomainError("STALE", "Refresh the provider.", 409)
            return self.service.decrypt(row), profile

    async def inference(self, t, test, prompt):
        key, profile = self.binding(t)
        grant = t.allowance
        if (
            not grant
            or grant.shared_bucket != t.name
            or datetime.now(UTC) - grant.verified_at > timedelta(minutes=15)
            or grant.integration != t.name
            or grant.provider != t.name
            or grant.models != {t.model}
            or "chat" not in grant.capabilities
            or grant.credential_fingerprint != sha256(key.get_secret_value().encode()).hexdigest()
            or (t.name == "cloudflare" and profile.cloudflare_account_id != grant.account_id)
        ):
            raise DomainError("EVIDENCE", "Verified account and model evidence required.", 409)
        self.service.require_account_evidence(grant, t.model)
        if t.name != "groq":
            self.capacity.configure([grant])
        else:
            store = self.core.state.groq_capacity.repository
            from app.provider_configuration.groq_repository import rate_scope

            with store.sessions() as session:
                row, _ = store.rate(session, rate_scope(grant.account_id, t.model))
                _, receipt = store.acceptance(session, row.acceptance_id)
                if (
                    # The bootstrap establishes the rate ledger only. Each new
                    # request separately needs a fresh bound nonbillable grant.
                    receipt.plan.profile_revision != t.revision
                    or receipt.plan.evidence.credential_fingerprint != grant.credential_fingerprint
                ):
                    raise DomainError("EVIDENCE", "Groq approval is stale.", 409)
        url = compatible_endpoint(grant)
        async with httpx.AsyncClient(
            base_url=url, transport=self.transport, trust_env=False, follow_redirects=False
        ) as client:
            adapter = OpenAICompatibleProvider(
                name=t.name,
                base_url=url,
                api_key=key,
                default_model=t.model,
                execution_mode="free_only",
                free_allowance=grant,
                free_capacity=self.capacity,
                groq_capacity=self.core.state.groq_capacity,
                configuration_guard=lambda: self.binding(t)[0] == key,
                client=client,
            )
            async with asyncio.timeout(30):
                answer = await adapter.execute(
                    ModelExecutionRequest(
                        prompt=prompt, model=t.model, max_output_tokens=256, timeout_seconds=25
                    )
                )
        usage = self.service.usage(profile.model_copy(update={"allowance": grant}))
        return Observation(
            remaining_requests=usage.remaining_requests if usage else None,
            reset_at=usage.resets_at.isoformat() if usage and usage.resets_at else None,
            provider=t.name,
            model=t.model,
            test=test,
            status="answered",
            response=answer.content[:8000],
            input_tokens=answer.input_tokens,
            output_tokens=answer.output_tokens,
            latency_ms=answer.latency_ms,
            passed=score(test, answer.content),
        )

    async def run(self, plan):
        if self.lock.locked():
            raise DomainError("BUSY", "Another approved run is active.", 409)
        async with self.lock:
            tests = (
                BENCHMARKS
                if plan.mode == "compare"
                else {"prompt": plan.goal}
                if plan.mode == "prompt"
                else {}
            )
            report = Report(
                id=str(plan.id),
                goal=plan.goal,
                status="running",
                steps=sum(1 + (len(tests) if t.allowance else 0) for t in plan.targets),
                observations=[],
            )
            self.record(report, initial=True)
            self.active = report.id
            try:
                for t in plan.targets:
                    test = "catalog"
                    try:
                        self.binding(t)
                        catalog = await self.metadata(t)
                        report.observations.append(
                            Observation(
                                provider=t.name,
                                model=t.model,
                                test=test,
                                status=(
                                    "model_missing"
                                    if catalog.exact_model_available is False
                                    else catalog.state
                                ),
                                models=catalog.models,
                            )
                        )
                        self.record(report)
                        if not catalog.exact_model_available or not t.allowance:
                            continue
                        for test, prompt in tests.items():
                            report.observations.append(await self.inference(t, test, prompt))
                            self.record(report)
                    except (
                        DomainError,
                        ModelProviderError,
                        ValueError,
                        TimeoutError,
                        httpx.HTTPError,
                    ) as exc:
                        reason = (
                            exc.category.value
                            if isinstance(exc, ModelProviderError)
                            else "timeout"
                            if isinstance(exc, TimeoutError)
                            else "check evidence, revision and access"
                        )
                        report.observations.append(
                            Observation(
                                provider=t.name,
                                model=t.model,
                                test=test,
                                status=reason,
                                retry_after=getattr(exc, "retry_after_seconds", None),
                            )
                        )
                        self.record(report)
                report.status = "finished"
                self.record(report)
                return report
            finally:
                self.active = None
