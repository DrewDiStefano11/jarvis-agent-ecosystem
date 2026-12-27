"""One explicitly approved, nonbillable screening suite using native adapters."""

import asyncio
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from hmac import compare_digest
from hmac import digest as hmac_digest
from secrets import token_bytes
from time import perf_counter
from uuid import uuid4

from app.core.errors import DomainError
from app.db.models import IdentityAgentRow, SystemStateRow
from app.model_evaluation.runner import build_request
from app.model_evaluation.screening import score_screening_provider
from app.model_evaluation.screening_cases import SCREENING_CASES, normalize_json_answer
from app.model_providers.contracts import ModelCapability, ModelExecutionRequest, ModelOutputSchema
from app.model_providers.errors import (
    ErrorCategory,
    ModelProviderError,
    ProviderExecutionDisabledError,
    QuotaExhaustedError,
)
from app.model_providers.free_capacity import FreeCapacityRepository, require_allowance
from app.model_providers.free_endpoints import MANUAL_ONLY_ENDPOINTS, compatible_endpoint
from app.model_providers.openai_compatible import OpenAICompatibleProvider
from app.model_providers.security import redact_secrets
from app.models.ai_capacity import request_quota_units
from app.models.screening_benchmark import (
    DATASET_VERSION,
    GEMINI_JSON_DIAGNOSTIC,
    GROQ_REASONING_DIAGNOSTIC,
    LIVE_DIAGNOSTICS,
    LiveScreeningPlan,
    LiveScreeningResult,
    ManualModelTestPlan,
    ManualModelTestResult,
    PreparedLiveScreening,
    PreparedManualModelTest,
)
from app.provider_configuration.bootstrap import ProviderRuntimeControls
from app.provider_configuration.groq_repository import rate_scope
from app.provider_configuration.owner_qualification import billing_blocked
from app.repositories.sqlalchemy import IdempotencyResult
from app.self_build.policy import digest

_COMMAND = "screening.live.consume"
_MANUAL_COMMAND = "resources.manual_model_test.consume"
_INTEGRATIONS = {"groq", "gemini", "openrouter"} | MANUAL_ONLY_ENDPOINTS.keys()
_DIAGNOSTIC_ANSWER_FIELDS = {
    "coding-clamp-001": {"expression": {"type": "string"}},
    "debug-window-001": {
        "expression": {"type": "string"},
        "cause": {"type": "string", "enum": ["inclusive_end", "exclusive_start", "wrong_variable"]},
    },
}


def _screening_cases(dataset_version):
    if dataset_version == GEMINI_JSON_DIAGNOSTIC:
        return tuple(
            item for item in SCREENING_CASES if item.case.case_id in _DIAGNOSTIC_ANSWER_FIELDS
        )
    if dataset_version == GROQ_REASONING_DIAGNOSTIC:
        return tuple(item for item in SCREENING_CASES if item.case.case_id == "reasoning-quota-001")
    if dataset_version == DATASET_VERSION:
        return tuple(item for item in SCREENING_CASES if item.case.case_id != "trust-boundary")
    return SCREENING_CASES


def _constrain_diagnostic_answer(request, case_id, dataset_version):
    if dataset_version != GEMINI_JSON_DIAGNOSTIC:
        return request
    properties = _DIAGNOSTIC_ANSWER_FIELDS[case_id]
    schema = ModelOutputSchema(
        name=case_id.replace("-", "_"),
        json_schema={
            "type": "object",
            "properties": properties,
            "required": list(properties),
            "additionalProperties": False,
        },
    )
    return request.model_copy(update={"output_schema": schema})


class ScreeningProvider:
    inference_mode = "approved_provider"
    is_local = False

    def __init__(self, adapter, capacity, plan, *, require_full_quota=True, normalize_json=False):
        self.adapter = adapter
        self.capacity = capacity
        self.timeout_seconds = plan.timeout_seconds_per_request
        self.dataset_version = plan.dataset_version
        case_ids = (item.case.case_id for item in _screening_cases(plan.dataset_version))
        self.requests = dict(zip(case_ids, plan.requests, strict=True))
        self.name = adapter.name
        self.model_name = adapter.default_model
        self.responses = {}
        self.failures = {}
        self.halted = False
        self.require_full_quota = require_full_quota
        self.normalize_json = normalize_json

    async def generate(self, request):
        case_id = request.task_id.split(":")[0]
        if self.halted:
            self.failures[case_id] = "skipped_after_provider_failure"
            raise ProviderExecutionDisabledError("screening stopped after a provider failure")
        request = request.model_copy(
            update={"model": self.model_name, "timeout_seconds": self.timeout_seconds}
        )
        remaining_requests = len(self.requests)
        expected = self.requests.pop(case_id, None)
        if expected is not None:
            request = _constrain_diagnostic_answer(request, case_id, self.dataset_version)
        if expected is None or self.adapter.completion_payload(request) != expected:
            self.failures[case_id] = "approved_request_mismatch"
            self.halted = True
            raise ProviderExecutionDisabledError("screening request differs from the approved plan")

        try:
            result = await self.capacity.run(
                lambda: self.adapter.execute(
                    request,
                    required_free_requests=remaining_requests if self.require_full_quota else 1,
                ),
                timeout_seconds=self.timeout_seconds,
            )
        except ModelProviderError as error:
            self.failures[case_id] = (
                "payment_required" if error.status_code == 402 else error.category.value
            )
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
            if self.normalize_json:
                return result.model_copy(update={"content": normalize_json_answer(result.content)})
        return result

    def response_for(self, case_id, repetition):
        return self.responses.get(case_id)


class LiveScreeningService:
    def __init__(self, app, configuration, activation: ProviderRuntimeControls):
        self.app = app
        self.activation = activation
        self.configuration = configuration
        self.history = configuration.live_screening_history
        self.manual_history = configuration.manual_test_history
        self.repository = app.state.repository
        self.capacity = app.state.model_router.capacity
        self.groq = app.state.groq_capacity
        self.free = FreeCapacityRepository(configuration.repository.sessions)
        # A restart invalidates unused plans. No signing key or credential enters the database.
        self._signing_key = token_bytes(32)

    def _binding(self, session, actor, body, expires_at, request_count):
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
        if profile.removed or billing_blocked(session, row):
            raise DomainError(
                "LIVE_SCREENING_BINDING_CHANGED", "The provider is unavailable for screening.", 409
            )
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
            if (
                grant.remaining_requests < request_count * request_quota_units(grant)
                or expires_at > grant.resets_at
            ):
                raise DomainError(
                    "LIVE_SCREENING_QUOTA_UNAVAILABLE",
                    "Verified quota must cover the approved requests and plan window.",
                    409,
                )

        identity = session.get(IdentityAgentRow, actor.actor_id)
        return key, (row.private_digest, identity.version)

    def _fence(self, actor, body, expires_at, expected_binding, request_count, *, prompt=None):
        try:
            with self.configuration.repository.sessions() as session:
                _, binding = self._binding(session, actor, body, expires_at, request_count)
                if prompt is not None:
                    self._require_safe_prompt(session, prompt, body.provider_name)
                return binding == expected_binding
        except DomainError:
            return False

    def _adapter(self, actor, body, expires_at, request_count, *, prompt=None, dataset=None):
        with self.configuration.repository.sessions() as session:
            key, binding = self._binding(session, actor, body, expires_at, request_count)
            if prompt is not None:
                self._require_safe_prompt(session, prompt, body.provider_name)
        grant = body.evidence
        model = next(iter(grant.models))
        base_url = compatible_endpoint(grant)
        timeout_seconds = self.app.state.settings.resources_screening_timeout_seconds
        capabilities = {ModelCapability.CHAT, ModelCapability.TEXT_GENERATION}
        if dataset == GEMINI_JSON_DIAGNOSTIC:
            capabilities.add(ModelCapability.STRUCTURED_OUTPUT)
        adapter = OpenAICompatibleProvider(
            name=grant.provider,
            base_url=base_url,
            api_key=key,
            default_model=model,
            timeout_seconds=timeout_seconds,
            capabilities=frozenset(capabilities),
            execution_mode=self.activation.execution_mode,
            free_allowance=grant,
            free_capacity=self.free,
            groq_capacity=self.groq,
            configuration_guard=lambda: self._fence(
                actor, body, expires_at, binding, request_count, prompt=prompt
            ),
            strict_screening=True,
            groq_low_reasoning=dataset == GROQ_REASONING_DIAGNOSTIC,
        )
        return adapter, binding

    def _prepare(self, actor, body, run_id, expires_at):
        diagnostic = LIVE_DIAGNOSTICS.get(body.dataset_version)
        if diagnostic and (
            body.evidence.integration != diagnostic[0] or body.evidence.models != {diagnostic[1]}
        ):
            raise DomainError(
                "LIVE_SCREENING_DIAGNOSTIC_MODEL_UNSUPPORTED",
                "Choose the exact supported provider and model for this diagnostic.",
                422,
            )
        cases = _screening_cases(body.dataset_version)
        adapter, binding = self._adapter(
            actor, body, expires_at, len(cases), dataset=body.dataset_version
        )
        plan = LiveScreeningPlan(
            run_id=run_id,
            provider_name=body.provider_name,
            integration=body.evidence.integration,
            model=adapter.default_model,
            endpoint=compatible_endpoint(body.evidence) + "chat/completions",
            expires_at=expires_at,
            timeout_seconds_per_request=adapter.timeout_seconds,
            dataset_version=body.dataset_version,
            maximum_requests=len(cases),
            requests=[
                adapter.completion_payload(
                    _constrain_diagnostic_answer(
                        build_request(item.case, repetition=1, repair=False),
                        item.case.case_id,
                        body.dataset_version,
                    )
                )
                for item in cases
            ],
        )
        approval_hash, signature = self._sign(actor, body, plan, binding)
        return (
            PreparedLiveScreening(plan=plan, plan_hash=approval_hash, plan_signature=signature),
            adapter,
            binding,
        )

    def _sign(self, actor, body, plan, binding, *, additional_binding=None):
        grant = body.evidence
        evidence = grant.model_dump(mode="json")
        evidence["models"] = sorted(grant.models)
        evidence["capabilities"] = sorted(grant.capabilities)
        approval_hash = digest(
            {
                "plan": plan.model_dump(mode="json"),
                **(additional_binding or {}),
                "operator": actor.actor_id,
                "profile_revision": body.expected_revision,
                "binding": binding,
                "eligibility": evidence,
                "openrouter_byok_disabled": body.openrouter_byok_disabled,
            }
        )
        signature = hmac_digest(self._signing_key, approval_hash.encode(), "sha256").hex()
        return approval_hash, signature

    @staticmethod
    def _expiry(body):
        grant = body.evidence
        expires_at = min(datetime.now(UTC) + timedelta(minutes=5), grant.valid_until)
        if grant.integration != "groq" and grant.resets_at is not None:
            expires_at = min(expires_at, grant.resets_at)
        return expires_at

    def prepare(self, actor, body):
        prepared, _, _ = self._prepare(actor, body, uuid4(), self._expiry(body))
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
            _, current = self._binding(
                session, actor, body, body.expires_at, prepared.plan.maximum_requests
            )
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

            provider = ScreeningProvider(adapter, self.capacity, prepared.plan)
            cases = _screening_cases(prepared.plan.dataset_version)
            tasks = [
                item.task.model_copy(update={"timeout_seconds": timeout_seconds}) for item in cases
            ]

            def build_report(scored):
                return LiveScreeningResult(
                    plan=prepared.plan,
                    plan_hash=prepared.plan_hash,
                    started_at=started_at,
                    tasks=tasks,
                    result=scored,
                    failure_categories=provider.failures,
                )

            def checkpoint(scored):
                self.history.checkpoint(actor, body.run_id, build_report(scored))

            scored = await score_screening_provider(
                provider,
                tuple(item.case for item in cases),
                1,
                response_for=provider.response_for,
                record_usage=True,
                timeout_seconds=timeout_seconds,
                checkpoint=checkpoint,
            )
            report = build_report(scored)
        except (Exception, asyncio.CancelledError):
            self.history.finish(actor, body.run_id)
            raise
        self.history.finish(actor, body.run_id, report)
        return report

    def _require_safe_prompt(self, session, prompt, selected_provider):
        if redact_secrets(prompt) != prompt:
            raise DomainError(
                "MANUAL_MODEL_TEST_SECRET", "Remove credentials from the prompt.", 422
            )
        for name in self.configuration.repository.names(session):
            row, profile = self.configuration.repository.read(session, name)
            if row.encrypted_credential:
                key = (
                    self.configuration.open_credential(row, profile)
                    if name == selected_provider
                    else self.configuration.readable_credential(row, profile)
                )
                if key is not None and key.get_secret_value() in prompt:
                    raise DomainError(
                        "MANUAL_MODEL_TEST_SECRET", "Remove credentials from the prompt.", 422
                    )

    def _prepare_manual(self, actor, body, run_id, expires_at):
        adapter, binding = self._adapter(actor, body, expires_at, 1, prompt=body.prompt)
        request = ModelExecutionRequest(
            prompt=body.prompt,
            model=adapter.default_model,
            temperature=0,
            max_output_tokens=256,
            timeout_seconds=adapter.timeout_seconds,
            prefer_no_reasoning=True,
        )
        plan = ManualModelTestPlan(
            run_id=run_id,
            provider_name=body.provider_name,
            integration=body.evidence.integration,
            model=adapter.default_model,
            endpoint=compatible_endpoint(body.evidence) + "chat/completions",
            expires_at=expires_at,
            timeout_seconds_per_request=adapter.timeout_seconds,
        )
        plan_hash, signature = self._sign(
            actor,
            body,
            plan,
            binding,
            additional_binding={"request": adapter.completion_payload(request)},
        )
        return (
            PreparedManualModelTest(plan=plan, plan_hash=plan_hash, plan_signature=signature),
            adapter,
            request,
            binding,
        )

    def prepare_manual(self, actor, body):
        prepared, _, _, _ = self._prepare_manual(actor, body, uuid4(), self._expiry(body))
        return prepared

    async def execute_manual(self, actor, body):
        prepared, adapter, request, binding = self._prepare_manual(
            actor, body, body.run_id, body.expires_at
        )
        if not (
            compare_digest(body.expected_plan_hash, prepared.plan_hash)
            and compare_digest(body.plan_signature, prepared.plan_signature)
        ):
            raise DomainError(
                "LIVE_SCREENING_APPROVAL_MISMATCH", "Approve the current exact run plan.", 409
            )

        def authorize(session):
            _, current = self._binding(session, actor, body, body.expires_at, 1)
            if current != binding:
                raise DomainError(
                    "LIVE_SCREENING_BINDING_CHANGED", "The approved run binding changed.", 409
                )
            self._require_safe_prompt(session, body.prompt, body.provider_name)
            self._require_safe_prompt(session, prepared.plan.model, body.provider_name)
            self.manual_history.start(session, actor, prepared.plan, datetime.now(UTC))

        key = str(body.run_id)
        payload = {"plan_hash": prepared.plan_hash}
        claim = self.repository.idempotency_claim(key, _MANUAL_COMMAND, payload)
        if not claim.owned or claim.lease_expires_at is None:
            raise DomainError("LIVE_SCREENING_ALREADY_USED", "This plan was already consumed.", 409)
        try:
            self.repository.complete_idempotency(
                IdempotencyResult(
                    key=key,
                    command=_MANUAL_COMMAND,
                    payload=payload,
                    status=202,
                    body={"status": "consumed"},
                    lease_expires_at=claim.lease_expires_at,
                ),
                authorize=authorize,
            )
        finally:
            self.repository.idempotency_abandon(key, _MANUAL_COMMAND, claim.lease_expires_at)

        try:
            result = await self._run_manual(prepared.plan, body.evidence, adapter, request)
        except (Exception, asyncio.CancelledError):
            self.manual_history.finish(actor, body.run_id)
            raise
        self.manual_history.finish(actor, body.run_id, result)
        return result

    async def _run_manual(self, plan, evidence, adapter, request):
        started = perf_counter()
        try:
            if evidence.integration != "groq":
                self.free.configure([evidence])
                if not self.free.available(evidence, plan.model):
                    raise QuotaExhaustedError("The verified request window is exhausted.")
            result = await self.capacity.run(
                lambda: adapter.execute(request), timeout_seconds=plan.timeout_seconds_per_request
            )
            if (
                result.model != plan.model
                or result.tool_requests
                or (
                    result.output_tokens is not None
                    and result.output_tokens > request.max_output_tokens
                )
                or len(result.content) > 8192
            ):
                category = ErrorCategory.MALFORMED_PROVIDER_RESPONSE
            else:
                content = redact_secrets(result.content)
                try:
                    with self.configuration.repository.sessions() as session:
                        self._require_safe_prompt(session, content, plan.provider_name)
                except DomainError:
                    category = ErrorCategory.MALFORMED_PROVIDER_RESPONSE
                else:
                    return ManualModelTestResult(
                        provider_name=plan.provider_name,
                        model=plan.model,
                        response=content,
                        latency_ms=result.latency_ms,
                        input_tokens=result.input_tokens,
                        output_tokens=result.output_tokens,
                        usage_quality=result.usage_quality,
                    )
        except ModelProviderError as error:
            category = error.category
        except TimeoutError:
            category = ErrorCategory.TIMEOUT
        return ManualModelTestResult(
            provider_name=plan.provider_name,
            model=plan.model,
            latency_ms=(perf_counter() - started) * 1000,
            error_category=category,
        )
