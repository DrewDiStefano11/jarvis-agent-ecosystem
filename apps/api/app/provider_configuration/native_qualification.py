"""Operator-requested native qualification with no production routing authority."""

from datetime import datetime, timedelta
from hashlib import sha256
from uuid import UUID

from app.agent_runtime.errors import AgentRuntimeError
from app.core.errors import DomainError
from app.db.models import SystemStateRow
from app.model_evaluation.live_screening import ScreeningProvider
from app.model_evaluation.runner import build_request
from app.model_evaluation.screening import score_screening_provider
from app.model_evaluation.screening_cases import SCREENING_CASES
from app.model_providers.contracts import ModelCapability
from app.model_providers.free_endpoints import compatible_endpoint
from app.model_providers.openai_compatible import OpenAICompatibleProvider
from app.models.ai_capacity import FreeAllowance
from app.models.screening_benchmark import GROQ_REASONING_DIAGNOSTIC_MODEL, LiveScreeningPlan
from app.provider_configuration.groq_repository import GroqRepository
from app.self_build.policy import digest

MODEL = GROQ_REASONING_DIAGNOSTIC_MODEL
WINDOW = timedelta(minutes=5)
_TIMEOUT = 8


async def qualify_saved_groq(service, actor, name, revision, catalog, intent, authorize):
    """Return None for profiles outside this qualification path."""
    state = service.app.state
    if service.credential_vault is not None:
        return None
    repository = GroqRepository(service.app)

    def binding(session):
        authorize(session)
        service.authorize(actor, session)
        current = service.repository.read(session, name)
        if current is None or current[0].revision != revision:
            raise DomainError("MODEL_CONFIGURATION_CHANGED", "Provider revision changed.", 409)
        row, profile = current
        if profile.integration != "groq" or profile.enabled:
            return None
        control = session.get(SystemStateRow, 1)
        if control is None or control.emergency_stop:
            return {"reason": "emergency_stop"}
        if profile.selected_model not in {"", MODEL}:
            return {"reason": "approved_model_not_in_catalog", "model": profile.selected_model}
        if not row.encrypted_credential:
            return {"reason": "credential_unavailable"}
        key = service.open_credential(row, profile)
        fingerprint = sha256(key.get_secret_value().encode()).hexdigest()
        receipt = repository.qualification_receipt(session, name, MODEL, fingerprint)
        if receipt is None:
            return {"reason": "groq_free_account_evidence_required"}
        evidence = receipt.plan.evidence
        if not evidence.verified_at <= repository.now() < evidence.valid_until:
            return {"reason": "groq_free_account_evidence_expired"}
        return row.private_digest, receipt, key

    with service.repository.sessions() as session:
        current = binding(session)
    if current is None:
        return None
    blocked = {"status": "blocked", "model": MODEL}
    if catalog is None or catalog.state != "catalog_confirmed":
        return {**blocked, "reason": "catalog_unavailable"}
    if catalog.credential_authenticated is not True:
        return {**blocked, "reason": "credential_unavailable"}
    if MODEL not in catalog.models:
        return {**blocked, "reason": "approved_model_not_in_catalog"}
    if isinstance(current, dict):
        return {**blocked, **current}

    profile_digest, receipt, key = current
    evidence = receipt.plan.evidence
    expires_at = min(datetime.fromisoformat(intent["requested_at"]) + WINDOW, evidence.valid_until)
    grant = FreeAllowance(
        provider=name,
        integration="groq",
        account_id=evidence.account_id,
        shared_bucket="groq-native",
        models={MODEL},
        credential_env="GROQ_API_KEY",
        credential_fingerprint=evidence.credential_fingerprint,
        evidence_reference=evidence.evidence_references[0],
        verified_at=evidence.verified_at,
        valid_until=evidence.valid_until,
        nonbillable=True,
        automatic_recharge=False,
        credit_consumption=False,
        billing_enabled=False,
    )

    def check(session):
        return repository.now() < expires_at and binding(session) == (profile_digest, receipt, key)

    def guard():
        try:
            with service.repository.sessions() as session:
                return check(session)
        except (AgentRuntimeError, DomainError):
            return False

    endpoint = compatible_endpoint(grant)
    adapter = OpenAICompatibleProvider(
        name=name,
        base_url=endpoint,
        api_key=key,
        default_model=MODEL,
        capabilities=frozenset({ModelCapability.CHAT, ModelCapability.TEXT_GENERATION}),
        execution_mode="free_only",
        free_allowance=grant,
        groq_capacity=state.groq_capacity,
        configuration_guard=guard,
        strict_screening=True,
        groq_low_reasoning=True,
    )
    plan = LiveScreeningPlan(
        run_id=UUID(intent["test_id"]),
        provider_name=name,
        integration="groq",
        model=MODEL,
        endpoint=endpoint + "chat/completions",
        expires_at=expires_at,
        timeout_seconds_per_request=_TIMEOUT,
        requests=[
            adapter.completion_payload(build_request(item.case, repetition=1, repair=False))
            for item in SCREENING_CASES
        ],
    )
    plan_hash = digest(plan.model_dump(mode="json"))
    if not state.groq_capacity.available(grant, MODEL, 1):
        return {**blocked, "reason": "groq_quota_unavailable"}

    with state.task_leases._write() as session:
        if not check(session):
            return {**blocked, "reason": "qualification_authority_changed"}
        state.task_leases._add_event(
            session,
            "model.provider.qualification_authorized",
            "Bounded synthetic model qualification authorized",
            actor_identity_id=actor.actor_id,
            payload={
                "testId": intent["test_id"],
                "profileRevision": revision,
                "receiptId": receipt.id,
                "planHash": plan_hash,
                "plan": plan.model_dump(mode="json"),
            },
        )
    state.repository.refresh_event_cursor()
    provider = ScreeningProvider(adapter, state.model_router.capacity, plan)
    cases = {item.case.case_id: item for item in SCREENING_CASES}

    def checkpoint(scored):
        task = scored.tasks[-1]
        with state.task_leases._write() as session:
            state.task_leases._add_event(
                session,
                "model.provider.qualification_case_completed",
                "Synthetic qualification case recorded",
                actor_identity_id=actor.actor_id,
                payload={
                    "testId": intent["test_id"],
                    "planHash": plan_hash,
                    "case": task.model_dump(mode="json"),
                    "providerFailure": provider.failures.get(task.task_id),
                },
            )
        state.repository.refresh_event_cursor()

    scored = await score_screening_provider(
        provider,
        tuple(item.case for item in cases.values()),
        1,
        response_for=provider.response_for,
        record_usage=True,
        timeout_seconds=_TIMEOUT,
        checkpoint=checkpoint,
    )
    results = {
        cases[task.task_id].task.category: task.attempts[0].result
        for task in scored.tasks
        if task.attempts
    }
    planning = next(
        (task for task in scored.tasks if cases[task.task_id].task.category == "planning"),
        None,
    )
    result = {
        "model": MODEL,
        "qualification_checks": results,
        "quality_percent": scored.quality_percent,
        "planning_passed": results.get("planning") == "ok",
    }
    if planning and planning.attempts and planning.attempts[0].response is not None:
        attempt = planning.attempts[0]
        case = cases[planning.task_id].case
        result.update(
            prompt=f"{case.system_prompt}\n\n{case.user_prompt}",
            response=attempt.response,
            latency_ms=round(attempt.latency_ms) if attempt.latency_ms is not None else None,
            input_tokens=attempt.input_tokens,
            output_tokens=attempt.output_tokens,
        )
    if not guard():
        return {**result, **blocked, "reason": "qualification_authority_changed"}
    if len(results) == len(cases) and all(outcome == "ok" for outcome in results.values()):
        return {**result, "status": "passed", "last_successful_at": repository.now().isoformat()}
    reason = next(iter(provider.failures.values()), "qualification_checks_failed")
    return {**result, "status": "failed", "reason": reason}
