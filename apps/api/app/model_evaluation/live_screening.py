"""One explicitly approved, nonbillable screening suite using native adapters."""

import asyncio
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from hmac import compare_digest
from hmac import digest as hmac_digest
from secrets import token_bytes
from uuid import uuid4

from app.core.errors import DomainError
from app.db.models import IdentityAgentRow, SystemStateRow
from app.model_evaluation.runner import build_request
from app.model_evaluation.screening import score_screening_provider
from app.model_evaluation.screening_cases import SCREENING_CASES
from app.model_providers.errors import ModelProviderError, ProviderExecutionDisabledError
from app.model_providers.free_capacity import FreeCapacityRepository, require_allowance
from app.model_providers.free_endpoints import compatible_endpoint
from app.model_providers.openai_compatible import OpenAICompatibleProvider
from app.model_providers.security import redact_secrets
from app.models.screening_benchmark import (
    LiveScreeningPlan,
    LiveScreeningResult,
    PreparedLiveScreening,
)
from app.provider_configuration.bootstrap import ProviderRuntimeControls
from app.provider_configuration.groq_repository import rate_scope
from app.repositories.sqlalchemy import IdempotencyResult
from app.self_build.policy import digest

_COMMAND = "screening.live.consume"
_INTEGRATIONS = {"groq", "gemini", "openrouter"}
_RUN_CASES = tuple(item.case for item in SCREENING_CASES)


class _ScreeningProvider:
    inference_mode = "approved_provider"
    is_local = False

    def __init__(self, adapter, capacity, plan):
        self.adapter = adapter
        self.capacity = capacity
        self.timeout_seconds = plan.timeout_seconds_per_request
        self.requests = dict(zip((case.case_id for case in _RUN_CASES), plan.requests, strict=True))
        self.name = adapter.name
        self.model_name = adapter.default_model
        self.responses = {}
        self.failures = {}
        self.halted = False

    async def generate(self, request):
        case_id = request.task_id.split(":")[0]
        if self.halted:
            self.failures[case_id] = "skipped_after_provider_failure"
            raise ProviderExecutionDisabledError("screening stopped after a provider failure")
        request = request.model_copy(
            update={"model": self.model_name, "timeout_seconds": self.timeout_seconds}
        )
        expected = self.requests.pop(case_id, None)
        if expected is None or self.adapter.completion_payload(request) != expected:
            self.failures[case_id] = "approved_request_mismatch"
            self.halted = True
            raise ProviderExecutionDisabledError("screening request differs from the approved plan")
        try:
            result = await self.capacity.run(
                lambda: self.adapter.execute(request), timeout_seconds=self.timeout_seconds
            )
        except ModelProviderError as error:
            self.failures[case_id] = error.category.value
            self.halted = True
            raise
        except (Exception, asyncio.CancelledError):
            self.halted = True
            raise
        if result.model != self.model_name or (
            result.output_tokens is not None and result.output_tokens > request.max_output_tokens
        ):
            self.failures[case_id] = "invalid_model_or_usage"
            self.halted = True
            raise ProviderExecutionDisabledError(
                "response violated the approved model or token bound"
            )
        # The adapter rejects literal credential echoes before any response is scored.
        # Retain only the evaluator's bounded, redacted answer for the report.
        if len(result.content) <= 2048:
            self.responses[case_id] = redact_secrets(result.content)
        return result

    def response_for(self, case_id, repetition):
        return self.responses.get(case_id)


class LiveScreeningService:
    def __init__(self, app, configuration, activation: ProviderRuntimeControls):
        self.app = app
        self.activation = activation
        self.configuration = configuration
        self.history = configuration.live_screening_history
        self.repository = app.state.repository
        self.capacity = app.state.model_router.capacity
        self.groq = app.state.groq_capacity
        self.free = FreeCapacityRepository(configuration.repository.sessions)
        # A restart invalidates unused plans. No signing key or credential enters the database.
        self._signing_key = token_bytes(32)

    def _binding(self, session, actor, body, expires_at):
        self.configuration.authorize(actor, session)
        system = session.get(SystemStateRow, 1)
        now = datetime.now(UTC)
        if (
            not self.activation.verified_cloud_requested
            or self.configuration.credential_vault is None
            or self.app.state.settings.verified_cloud_execution_allowed
            or system is None
            or system.emergency_stop
            or self.capacity is None
            or self.capacity.maximum != 1
        ):
            raise DomainError(
                "LIVE_SCREENING_DISABLED", "Isolated benchmark admission is unavailable.", 409
            )
        grant = body.evidence
        existing = self.configuration.repository.read(session, body.provider_name)
        if (
            not existing
            or existing[0].revision != body.expected_revision
            or existing[1].enabled
            or not existing[0].encrypted_credential
            or grant.provider != body.provider_name
            or grant.integration not in _INTEGRATIONS
            or grant.integration != existing[1].integration
            or grant.models != {existing[1].selected_model}
            or "chat" not in grant.capabilities
        ):
            raise DomainError(
                "LIVE_SCREENING_BINDING_CHANGED",
                "Current provider, model and profile revision are required.",
                409,
            )
        if grant.integration == "openrouter" and body.openrouter_byok_disabled is not True:
            raise DomainError(
                "LIVE_SCREENING_OPENROUTER_BYOK_UNVERIFIED",
                "Verify that the OpenRouter workspace has no configured upstream provider keys.",
                409,
            )
        row, profile = existing
        if (
            not grant.verified_at <= now < min(expires_at, grant.valid_until)
            or expires_at > now + timedelta(minutes=5)
            or now - grant.verified_at > timedelta(minutes=15)
        ):
            raise DomainError(
                "LIVE_SCREENING_EVIDENCE_EXPIRED",
                "Fresh account evidence and an unexpired plan are required.",
                409,
            )
        try:
            self.configuration.require_account_evidence(grant, profile.selected_model)
        except ModelProviderError:
            raise DomainError(
                "LIVE_SCREENING_EVIDENCE_INVALID",
                "Verified nonbillable eligibility is required.",
                409,
            ) from None
        key = self.configuration.open_credential(row, profile)
        raw = key.get_secret_value()
        if raw in grant.model_dump_json() or not compare_digest(
            sha256(raw.encode()).hexdigest(), grant.credential_fingerprint or ""
        ):
            raise DomainError(
                "LIVE_SCREENING_EVIDENCE_MISMATCH",
                "Account evidence must match the saved credential.",
                409,
            )
        if grant.integration == "groq":
            rate, _ = self.groq.repository.rate(
                session, rate_scope(grant.account_id, profile.selected_model)
            )
            _, accepted = self.groq.repository.acceptance(session, rate.acceptance_id)
            if (
                accepted.status != "succeeded"
                or not accepted.initialized_capacity
                or accepted.plan.evidence.credential_fingerprint != grant.credential_fingerprint
            ):
                raise DomainError(
                    "LIVE_SCREENING_GROQ_ACCEPTANCE_REQUIRED",
                    "Current credential must match a successful Groq acceptance.",
                    409,
                )
        else:
            if grant.shared_bucket != f"resources-screening:{grant.integration}":
                raise DomainError(
                    "LIVE_SCREENING_QUOTA_SCOPE",
                    "Use the fixed Resources quota scope for this integration.",
                    422,
                )
            if grant.remaining_requests < len(_RUN_CASES) or expires_at > grant.resets_at:
                raise DomainError(
                    "LIVE_SCREENING_QUOTA_UNAVAILABLE",
                    "Verified quota must cover the suite and plan window.",
                    409,
                )

        identity = session.get(IdentityAgentRow, actor.actor_id)
        return key, (row.private_digest, identity.version)

    def _fence(self, actor, body, expires_at, expected_binding):
        try:
            with self.configuration.repository.sessions() as session:
                _, binding = self._binding(session, actor, body, expires_at)
                return binding == expected_binding
        except DomainError:
            return False

    def _prepare(self, actor, body, run_id, expires_at):
        with self.configuration.repository.sessions() as session:
            key, binding = self._binding(session, actor, body, expires_at)
        grant = body.evidence
        model = next(iter(grant.models))
        base_url = compatible_endpoint(grant)
        timeout_seconds = self.app.state.settings.resources_screening_timeout_seconds
        adapter = OpenAICompatibleProvider(
            name=grant.provider,
            base_url=base_url,
            api_key=key,
            default_model=model,
            timeout_seconds=timeout_seconds,
            execution_mode="free_only",
            free_allowance=grant,
            free_capacity=self.free,
            groq_capacity=self.groq,
            configuration_guard=lambda: self._fence(actor, body, expires_at, binding),
            strict_screening=True,
        )
        plan = LiveScreeningPlan(
            run_id=run_id,
            provider_name=body.provider_name,
            integration=grant.integration,
            model=model,
            endpoint=base_url + "chat/completions",
            expires_at=expires_at,
            timeout_seconds_per_request=timeout_seconds,
            requests=[
                adapter.completion_payload(build_request(case, repetition=1, repair=False))
                for case in _RUN_CASES
            ],
        )
        evidence = grant.model_dump(mode="json")
        evidence["models"] = sorted(grant.models)
        evidence["capabilities"] = sorted(grant.capabilities)
        approval_hash = digest(
            {
                "plan": plan.model_dump(mode="json"),
                "operator": actor.actor_id,
                "profile_revision": body.expected_revision,
                "binding": binding,
                "eligibility": evidence,
                "openrouter_byok_disabled": body.openrouter_byok_disabled,
            }
        )
        signature = hmac_digest(self._signing_key, approval_hash.encode(), "sha256").hex()
        return (
            PreparedLiveScreening(plan=plan, plan_hash=approval_hash, plan_signature=signature),
            adapter,
            binding,
        )

    def prepare(self, actor, body):
        grant = body.evidence
        expires_at = min(datetime.now(UTC) + timedelta(minutes=5), grant.valid_until)
        if grant.integration != "groq" and grant.resets_at is not None:
            expires_at = min(expires_at, grant.resets_at)
        prepared, _, _ = self._prepare(actor, body, uuid4(), expires_at)
        return prepared

    async def execute(self, actor, body):
        prepared, adapter, binding = self._prepare(actor, body, body.run_id, body.expires_at)
        if not (
            compare_digest(body.expected_plan_hash, prepared.plan_hash)
            and compare_digest(body.plan_signature, prepared.plan_signature)
        ):
            raise DomainError(
                "LIVE_SCREENING_APPROVAL_MISMATCH", "Approve the current exact run plan.", 409
            )

        started_at = datetime.now(UTC)
        timeout_seconds = prepared.plan.timeout_seconds_per_request

        def authorize(session):
            _, current = self._binding(session, actor, body, body.expires_at)
            if current != binding:
                raise DomainError(
                    "LIVE_SCREENING_BINDING_CHANGED", "The approved run binding changed.", 409
                )

            self.history.start(
                session,
                actor,
                prepared.plan,
                prepared.plan_hash,
                started_at,
                body.expires_at
                + timedelta(seconds=timeout_seconds * prepared.plan.maximum_requests),
            )

        key = str(body.run_id)
        claim_payload = {"plan_hash": prepared.plan_hash}
        claim = self.repository.idempotency_claim(key, _COMMAND, claim_payload)
        if not claim.owned or claim.lease_expires_at is None:
            raise DomainError("LIVE_SCREENING_ALREADY_USED", "This plan was already consumed.", 409)
        # Mark the plan spent before admission. A crash or cancellation cannot
        # dispatch the same approval again, including after a claim lease expires.
        self.repository.complete_idempotency(
            IdempotencyResult(
                key=key,
                command=_COMMAND,
                payload=claim_payload,
                status=202,
                body={
                    "status": "consumed",
                    "operator_id": actor.actor_id,
                    "provider": prepared.plan.provider_name,
                    "model": prepared.plan.model,
                    "approved_at": started_at.isoformat(),
                },
                lease_expires_at=claim.lease_expires_at,
            ),
            authorize=authorize,
        )
        try:
            grant = body.evidence
            if grant.integration != "groq":
                require_allowance(grant, prepared.plan.model)
                self.free.configure([grant])
            provider = _ScreeningProvider(adapter, self.capacity, prepared.plan)
            scored = await score_screening_provider(
                provider,
                _RUN_CASES,
                1,
                response_for=provider.response_for,
                record_usage=True,
                timeout_seconds=timeout_seconds,
            )
            report = LiveScreeningResult(
                plan=prepared.plan,
                plan_hash=prepared.plan_hash,
                started_at=started_at,
                tasks=[
                    item.task.model_copy(update={"timeout_seconds": timeout_seconds})
                    for item in SCREENING_CASES
                ],
                result=scored,
                failure_categories=provider.failures,
            )
        except (Exception, asyncio.CancelledError):
            self.history.finish(actor, body.run_id)
            raise
        self.history.finish(actor, body.run_id, report)
        return report
