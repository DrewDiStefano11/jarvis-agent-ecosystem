"""Run one synthetic planning check on an already activated, verified route."""

import asyncio
from datetime import UTC, datetime

from app.core.errors import DomainError
from app.model_evaluation.runner import EvalFailureCode, build_request, score_expectations
from app.model_evaluation.screening import select_cases
from app.model_providers.errors import ModelProviderError, UnknownProviderError
from app.model_providers.openai_compatible import OpenAICompatibleProvider
from app.model_providers.security import redact_secrets

_TIMEOUT = 15


async def test_active_planning_route(service, actor, name, revision, catalog, intent, authorize):
    state = service.app.state
    if service.credential_vault is not None or not state.settings.verified_cloud_execution_allowed:
        return {"status": "blocked", "reason": "verified_route_required"}
    if catalog is None or catalog.state != "catalog_confirmed":
        return {"status": "blocked", "reason": "catalog_unavailable"}

    def verified_profile():
        if not (
            state.settings.verified_cloud_execution_allowed
            and state.provider_runtime_controls.verified_cloud_requested
        ):
            return None
        with service.repository.sessions() as session:
            authorize(session)
            service.authorize(actor, session)
            current = service.repository.read(session, name)
            if current is None or current[0].revision != revision:
                return None
            _, profile = current
            if not profile.enabled or not state.provider_configuration.live(name):
                return None
            return profile

    profile = verified_profile()
    if profile is None or profile.allowance is None or not profile.selected_model:
        return {"status": "blocked", "reason": "verified_route_required"}
    model = profile.selected_model
    if model not in catalog.models or model not in profile.allowance.models:
        return {"status": "blocked", "reason": "approved_model_not_in_catalog", "model": model}
    try:
        registered = state.model_router.registry.get(name)
    except UnknownProviderError:
        return {"status": "blocked", "reason": "verified_route_required", "model": model}
    if (
        not isinstance(registered, OpenAICompatibleProvider)
        or registered.free_allowance != profile.allowance
        or registered.configuration_guard is None
        or "chat" not in profile.allowance.capabilities
    ):
        return {"status": "blocked", "reason": "verified_route_required", "model": model}

    def still_authorized():
        try:
            return verified_profile() == profile and registered.configuration_guard()
        except DomainError:
            return False

    output_cap = 256 if profile.allowance.integration == "cloudflare" else 512
    adapter = OpenAICompatibleProvider(
        name=registered.name,
        base_url=registered.base_url,
        api_key=registered.api_key,
        default_model=model,
        capabilities=registered.capabilities,
        execution_mode=registered.execution_mode,
        free_allowance=registered.free_allowance,
        free_capacity=registered.free_capacity,
        groq_capacity=registered.groq_capacity,
        quota_observer=registered.quota_observer,
        configuration_guard=still_authorized,
        strict_screening=True,
        groq_low_reasoning=profile.allowance.integration == "groq"
        and model == "openai/gpt-oss-120b"
        and profile.allowance.models == {model},
    )
    case = select_cases(["planning"])[0].case
    request = build_request(case, repetition=1, repair=False).model_copy(
        update={
            "model": model,
            "max_output_tokens": output_cap,
            "timeout_seconds": _TIMEOUT,
            "correlation_id": intent["test_id"],
        }
    )
    prompt = f"{case.system_prompt}\n\n{case.user_prompt}"
    details = {"model": model, "prompt": prompt}
    try:
        async with asyncio.timeout(_TIMEOUT):
            result = await state.model_router.capacity.run(
                lambda: adapter.execute(request), timeout_seconds=_TIMEOUT
            )
    except ModelProviderError as error:
        return {**details, "status": "failed", "reason": error.category.value}
    except TimeoutError:
        return {**details, "status": "failed", "reason": "timeout"}
    if (
        result.model != model
        or result.tool_requests
        or (result.output_tokens is not None and result.output_tokens > output_cap)
        or len(result.content) > 2048
    ):
        return {**details, "status": "failed", "reason": "malformed_provider_response"}
    _, verdict = score_expectations(case.expectations, result.content)
    return {
        **details,
        "status": "passed" if verdict == EvalFailureCode.OK else "failed",
        "reason": None if verdict == EvalFailureCode.OK else verdict.value,
        "planning_passed": verdict == EvalFailureCode.OK,
        "response": redact_secrets(result.content)[:2048],
        "latency_ms": round(result.latency_ms),
        "input_tokens": result.input_tokens,
        "output_tokens": result.output_tokens,
        **(
            {"last_successful_at": datetime.now(UTC).isoformat()}
            if verdict == EvalFailureCode.OK
            else {}
        ),
    }
