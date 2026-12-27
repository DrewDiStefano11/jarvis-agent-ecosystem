"""Operator-requested native qualification with no production routing authority."""

from datetime import datetime, timedelta
from hashlib import sha256
from statistics import mean
from uuid import UUID

from app.agent_runtime.errors import AgentRuntimeError
from app.core.errors import DomainError
from app.db.models import SystemStateRow
from app.model_evaluation.live_screening import ScreeningProvider
from app.model_evaluation.runner import build_request
from app.model_evaluation.screening import score_screening_provider
from app.model_evaluation.screening_cases import SCREENING_CASES
from app.model_providers.errors import ModelProviderError
from app.model_providers.free_capacity import bucket_key, window_key
from app.models.ai_capacity import (
    GROQ_ONBOARDING_ACCOUNT,
    AionLabsManualAllowance,
    FreeAllowance,
)
from app.models.screening_benchmark import GROQ_REASONING_DIAGNOSTIC_MODEL, LiveScreeningPlan
from app.provider_configuration.groq_repository import GroqRepository
from app.provider_configuration.metadata import mistral_api_budget_reason
from app.provider_configuration.owner_qualification import (
    MODELS,
    billing_blocked,
    confirmation,
)
from app.provider_configuration.standing import QUALIFICATION_SUPPORTED, fingerprint, make_adapter
from app.self_build.policy import digest

MODEL = GROQ_REASONING_DIAGNOSTIC_MODEL
WINDOW = timedelta(minutes=5)
_TIMEOUT = 8


def qualification_host_enabled(state, integration):
    controls = state.provider_runtime_controls
    return controls.verified_cloud_requested and (
        integration not in {"typhoon", "cloudflare"} or controls.native_qualification_enabled
    )


async def qualify_saved_groq(service, actor, name, revision, catalog, intent, authorize):
    """Return None for profiles outside this qualification path."""
    state = service.app.state
    if service.credential_vault is not None:
        return None
    repository = GroqRepository(service.app)
    standing = state.standing_routes.grants.get(name)

    def binding(session):
        authorize(session)
        service.authorize(actor, session)
        current = service.repository.read(session, name)
        if current is None or current[0].revision != revision:
            raise DomainError("MODEL_CONFIGURATION_CHANGED", "Provider revision changed.", 409)
        row, profile = current
        if profile.integration != "groq" or profile.enabled or profile.removed:
            return None
        if profile.standing_route_disabled:
            return {"reason": "qualification_authority_changed"}
        control = session.get(SystemStateRow, 1)
        if control is None or control.emergency_stop:
            return {"reason": "emergency_stop"}
        if profile.selected_model not in {"", MODEL}:
            return {"reason": "approved_model_not_in_catalog", "model": profile.selected_model}
        if not row.encrypted_credential:
            return {"reason": "credential_unavailable"}
        if billing_blocked(session, row):
            return {"reason": "payment_required"}
        key = service.open_credential(row, profile)
        key_hash = sha256(key.get_secret_value().encode()).hexdigest()
        receipt = (
            repository.qualification_receipt(
                session, name, MODEL, key_hash, account_id=standing.account_id
            )
            if standing is not None and standing.credential_fingerprint == key_hash
            else None
        )
        receipt = receipt or repository.qualification_receipt(session, name, MODEL, key_hash)
        if receipt is None:
            return {"reason": "groq_free_account_evidence_required"}
        evidence = receipt.plan.evidence
        verified_at = evidence.verified_at
        valid_until = evidence.valid_until
        if evidence.account_id == GROQ_ONBOARDING_ACCOUNT:
            return {"reason": "current_nonbillable_evidence_required"}
        if not qualification_host_enabled(state, profile.integration):
            return {"reason": "qualification_host_disabled"}
        account_binding = profile.allowance or state.standing_routes.grants.get(name)
        if account_binding is not None and (
            account_binding.account_id != evidence.account_id
            or account_binding.credential_fingerprint != key_hash
            or MODEL not in account_binding.models
        ):
            return {"reason": "current_nonbillable_evidence_required"}
        if not verified_at <= repository.now() < valid_until:
            return {"reason": "groq_free_account_evidence_expired"}
        return row.private_digest, receipt, key, verified_at, valid_until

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

    profile_digest, receipt, key, verified_at, valid_until = current
    evidence = receipt.plan.evidence
    expires_at = min(datetime.fromisoformat(intent["requested_at"]) + WINDOW, valid_until)
    grant = FreeAllowance(
        provider=name,
        integration="groq",
        account_id=evidence.account_id,
        shared_bucket="groq-native",
        models={MODEL},
        credential_env="GROQ_API_KEY",
        credential_fingerprint=evidence.credential_fingerprint,
        evidence_reference=evidence.evidence_references[0],
        verified_at=verified_at,
        valid_until=valid_until,
        nonbillable=True,
        automatic_recharge=False,
        credit_consumption=False,
        billing_enabled=False,
    )

    production_grant = None
    if standing is not None and (
        standing.account_id == evidence.account_id
        and standing.credential_fingerprint == evidence.credential_fingerprint
    ):
        try:
            service.require_account_evidence(standing, MODEL)
        except ModelProviderError:
            pass
        else:
            production_grant = standing
    return await _run(
        service,
        actor,
        revision,
        intent,
        grant,
        key,
        profile_digest,
        expires_at,
        lambda session: binding(session) == current,
        receipt_id=receipt.id,
        production_grant=production_grant,
    )


_QUALIFICATION_BLOCKERS = {
    "sambanova": "sambanova_free_account_unverified",
    "aionlabs": "aionlabs_free_account_unverified",
    "siliconflow": "siliconflow_region_pricing_unverified",
    "hyperbolic": "hyperbolic_free_account_unverified",
    "cloudflare": "cloudflare_neuron_budget_required",
    "opencode": "opencode_free_models_require_opencode",
}


async def qualify_saved_provider(
    service, actor, name, revision, catalog, intent, authorize, *, client=None
):
    state = service.app.state
    if service.credential_vault is not None:
        return None
    with service.repository.sessions() as session:
        service.authorize(actor, session)
        authorize(session)
        existing = service.repository.read(session, name)
    if existing is None or existing[0].revision != revision:
        return {"status": "blocked", "reason": "qualification_authority_changed"}
    saved_row, profile = existing
    if profile.integration == "groq":
        return await qualify_saved_groq(service, actor, name, revision, catalog, intent, authorize)
    if profile.enabled and name not in state.standing_routes.grants:
        return None
    if catalog is None or catalog.state != "catalog_confirmed":
        return {
            "status": "blocked",
            "reason": catalog.state if catalog is not None else "catalog_unavailable",
        }
    if catalog.credential_authenticated is False:
        return {"status": "blocked", "reason": "provider_key_not_verified"}
    if profile.integration == "mistral" and catalog.credential_authenticated is True:
        with service.repository.sessions() as session:
            authorize(session)
            service.authorize(actor, session)
            current = service.repository.read(session, name)
            if (
                current is None
                or current[0].revision != revision
                or not current[0].encrypted_credential
            ):
                return {"status": "blocked", "reason": "qualification_authority_changed"}
            key = service.open_credential(*current)
        reason = await mistral_api_budget_reason(key, client=client)
        return {"status": "blocked", "reason": reason}
    grant = state.standing_routes.qualification_grants.get(name)
    if grant is None:
        reason = _QUALIFICATION_BLOCKERS.get(profile.integration, "verified_free_route_required")
        if profile.integration in MODELS:
            with service.repository.sessions() as session:
                authorize(session)
                service.authorize(actor, session)
                reason = (
                    "current_nonbillable_evidence_required"
                    if profile.integration == "typhoon" or confirmation(session, saved_row, profile)
                    else "confirm_free_model_in_provider_settings"
                )
        if profile.integration == "cloudflare":
            reason = "current_nonbillable_evidence_required"
        return {"status": "blocked", "reason": reason}
    if grant.integration not in QUALIFICATION_SUPPORTED:
        return {"status": "blocked", "reason": "verified_free_route_required"}
    if not qualification_host_enabled(state, grant.integration):
        return {"status": "blocked", "reason": "qualification_host_disabled"}
    if grant.integration == "cloudflare" and catalog.credential_authenticated is not True:
        return {"status": "blocked", "reason": "provider_key_not_verified"}
    model = next(iter(grant.models))
    if model not in catalog.models:
        return {"status": "blocked", "reason": "approved_model_not_in_catalog", "model": model}
    if (
        grant.integration == "cloudflare"
        and catalog.cloudflare_account_id != grant.account_id.lower()
    ):
        return {"status": "blocked", "reason": "qualification_authority_changed", "model": model}
    if isinstance(grant, AionLabsManualAllowance) and grant.remaining_free_tokens < 8192:
        return {"status": "blocked", "reason": "qualification_quota_unavailable", "model": model}

    def binding(session):
        authorize(session)
        service.authorize(actor, session)
        saved = service.repository.read(session, name)
        control = session.get(SystemStateRow, 1)
        if saved is None or control is None or control.emergency_stop:
            return None
        if (
            not qualification_host_enabled(state, grant.integration)
            or state.standing_routes.qualification_grants.get(name) != grant
        ):
            return None
        row, configuration = saved
        if (
            row.revision != revision
            or configuration.removed
            or configuration.standing_route_disabled
            or not row.encrypted_credential
            or configuration.integration != grant.integration
            or configuration.selected_model not in {"", model}
            or (
                configuration.allowance is not None
                and (
                    configuration.allowance.account_id != grant.account_id
                    or configuration.allowance.credential_fingerprint
                    != grant.credential_fingerprint
                    or model not in configuration.allowance.models
                )
            )
            or (
                grant.integration == "cloudflare"
                and (configuration.cloudflare_account_id or "").lower() != grant.account_id.lower()
            )
            or billing_blocked(session, row)
        ):
            return None
        service.require_account_evidence(grant, model)
        key = service.open_credential(row, configuration)
        if sha256(key.get_secret_value().encode()).hexdigest() != grant.credential_fingerprint:
            return None
        return row.private_digest, key

    try:
        with service.repository.sessions() as session:
            current = binding(session)
    except ModelProviderError:
        return {"status": "blocked", "reason": "verified_free_allowance_expired", "model": model}
    if current is None:
        return {"status": "blocked", "reason": "qualification_authority_changed", "model": model}
    expires = min(
        datetime.fromisoformat(intent["requested_at"]) + WINDOW,
        grant.valid_until,
        grant.resets_at,
    )
    return await _run(
        service,
        actor,
        revision,
        intent,
        grant,
        current[1],
        current[0],
        expires,
        lambda session: binding(session) == current,
        production_grant=grant if state.standing_routes.grants.get(name) == grant else None,
    )


async def _run(
    service,
    actor,
    revision,
    intent,
    grant,
    key,
    profile_digest,
    expires_at,
    authorized,
    *,
    receipt_id=None,
    production_grant=None,
):
    state = service.app.state
    model = next(iter(grant.models))
    name = grant.provider
    blocked = {"status": "blocked", "model": model}
    now = GroqRepository.now

    def check(session):
        return (
            now() < expires_at
            and qualification_host_enabled(state, grant.integration)
            and authorized(session)
        )

    def guard():
        try:
            with service.repository.sessions() as session:
                return check(session)
        except (AgentRuntimeError, DomainError, ModelProviderError):
            return False

    timeout = 14 if grant.integration == "typhoon" else _TIMEOUT
    adapter = make_adapter(state, grant, key, guard, screening=True, timeout=timeout)
    plan = LiveScreeningPlan(
        run_id=UUID(intent["test_id"]),
        provider_name=name,
        integration=grant.integration,
        model=model,
        endpoint=adapter.base_url + "chat/completions",
        expires_at=expires_at,
        timeout_seconds_per_request=timeout,
        dataset_version="jarvis-screening/2",
        requests=[
            adapter.completion_payload(build_request(item.case, repetition=1, repair=False))
            for item in SCREENING_CASES
        ],
    )
    plan_hash = digest(plan.model_dump(mode="json"))
    local_quota = None
    if grant.integration == "groq":
        if not state.groq_capacity.available(grant, model, 1):
            return {**blocked, "reason": "groq_quota_unavailable"}
    else:
        adapter.free_capacity.configure([grant])
        minimum_requests = 1 if grant.integration == "typhoon" else len(SCREENING_CASES)
        if not adapter.free_capacity.available(grant, model, required_requests=minimum_requests):
            return {**blocked, "reason": "qualification_quota_unavailable"}
        local_quota = {
            "bucket": bucket_key(grant),
            "window": window_key(grant),
            "limit": grant.remaining_requests,
            "period": "unspecified",
        }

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
                "profileDigest": profile_digest,
                "receiptId": receipt_id,
                "qualificationAuthority": "verified_allowance",
                "accountEvidenceReference": grant.evidence_reference,
                "planHash": plan_hash,
                "plan": plan.model_dump(mode="json"),
                "localQuota": local_quota,
                "quotaTelemetry": adapter.quota_observer is not None,
            },
        )
    state.repository.refresh_event_cursor()
    provider = ScreeningProvider(
        adapter,
        state.model_router.capacity,
        plan,
        require_full_quota=grant.integration != "typhoon",
        normalize_json=True,
    )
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

    # New providers start with the small structured response case. The existing
    # Groq sequence stays fixed to its previously verified benchmark.
    ordered_cases = tuple(cases.values())
    if grant.integration != "groq":
        ordered_cases = tuple(
            sorted(ordered_cases, key=lambda item: item.task.category != "instruction_following")
        )
    scored = await score_screening_provider(
        provider,
        tuple(item.case for item in ordered_cases),
        1,
        response_for=provider.response_for,
        record_usage=True,
        timeout_seconds=timeout,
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
        "model": model,
        "qualification_authority": "verified_allowance",
        "qualification_checks": results,
        "quality_percent": scored.quality_percent,
        "planning_passed": results.get("planning") == "ok",
    }
    responses = [
        attempt
        for task in scored.tasks
        for attempt in task.attempts
        if attempt.response is not None
    ]
    bare_json_checks = {
        cases[task.task_id].task.category: cases[task.task_id]
        .case.expectations[0]
        .check(task.attempts[0].response, None)
        .passed
        for task in scored.tasks
        if task.attempts and task.attempts[0].response is not None
    }
    latencies = [attempt.latency_ms for attempt in responses if attempt.latency_ms is not None]
    usage = {
        field: [getattr(attempt, field) for attempt in responses]
        for field in ("input_tokens", "output_tokens")
    }
    result.update(
        measured_responses=len(responses),
        expected_responses=len(cases),
        structured_responses=sum(bare_json_checks.values()),
        instruction_response_bare_json=bare_json_checks.get("instruction_following"),
        mean_latency_ms=round(mean(latencies)) if latencies else None,
        **{
            f"reported_{field}": sum(values)
            for field, values in usage.items()
            if values and all(value is not None for value in values)
        },
    )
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
        return {
            **result,
            "status": "passed",
            "screened_role": "bounded_text_planning",
            "last_successful_at": now().isoformat(),
            **(
                {"route_authority": fingerprint(production_grant), "profile_digest": profile_digest}
                if production_grant is not None
                else {}
            ),
        }
    reason = next(
        (
            value
            for value in provider.failures.values()
            if value != "skipped_after_provider_failure"
        ),
        "timeout" if "timeout" in results.values() else "qualification_checks_failed",
    )
    return {
        **result,
        "status": "failed",
        "reason": reason,
        **(
            {"route_authority": fingerprint(production_grant), "profile_digest": profile_digest}
            if production_grant is not None and reason == "qualification_checks_failed"
            else {}
        ),
    }
