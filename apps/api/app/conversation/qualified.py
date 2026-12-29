"""Explicit one-message disclosure to a host-pinned, screened free provider."""

import asyncio
import re
from datetime import UTC, datetime

from app.context.security import detect_injection, redact_sensitive_data
from app.conversation.grounding import claims_unavailable_authority, operational_topic
from app.conversation.service import has_credential_marker
from app.core.errors import DomainError
from app.model_providers.contracts import (
    MessageRole,
    ModelCapability,
    ModelExecutionRequest,
    ModelMessage,
)
from app.model_providers.errors import (
    ProviderUnavailableError,
    QuotaExhaustedError,
    RateLimitError,
    RequestTimeoutError,
    TransientProviderError,
)
from app.model_providers.openai_compatible import completion_token_bound
from app.model_providers.security import redact_secrets
from app.models.conversation import QualifiedConversationRoute, SendConversationTurn

_PROMPT = (
    "Answer this single message briefly as a text assistant. You have no tools, "
    "workspace state, previous conversation, browsing, file access or action authority. "
    "Never claim to have inspected or performed anything for the user."
)
_DISCLOSED_SECRET = re.compile(
    r"\b(?:my |the )?(?:password|secret|api[ _-]*key|access[ _-]*token)\s+(?:is|was)\b",
    re.I,
)


def _safe(text):
    return (
        redact_secrets(text) == text
        and not redact_sensitive_data(text)[1]
        and not detect_injection(text)
        and not has_credential_marker(text)
        and not _DISCLOSED_SECRET.search(text)
    )


def _unavailable():
    raise DomainError("CHAT_QUALIFIED_UNAVAILABLE", "The approved chat route is unavailable.", 503)


def _authorize(state, actor, name):
    settings = state.settings
    if (
        not name
        or settings.home_qualified_chat_provider != name
        or not settings.verified_cloud_execution_allowed
        or state.model_router.capacity is None
    ):
        _unavailable()
    state.conversation_service._require_clear_stop()
    with state.repository.session_factory() as session:
        state.provider_configuration_service.authorize(actor, session)


def _approved(state, actor, name, model=None):
    _authorize(state, actor, name)
    # Requires the planning screen plus an exact synthetic Home check.
    provider = state.standing_routes.role_route(name, "conversation")
    if (
        provider is None
        or provider.is_local
        or provider.execution_mode != "free_only"
        or provider.name != name
        or getattr(provider, "free_allowance", None) is None
        or not provider.default_model
        or (model is not None and provider.default_model != model)
        or ModelCapability.CHAT not in provider.capabilities
        or not provider.free_eligible(provider.default_model)
    ):
        _unavailable()
    return provider


def available_route(state, actor):
    provider = _approved(state, actor, state.settings.home_qualified_chat_provider)
    integration = provider.free_allowance.integration
    label = f"hosted://{integration}@{provider.name}/{provider.default_model}"
    if len(label) > 200 or not _safe(label):
        _unavailable()
    try:
        return QualifiedConversationRoute(
            integration=integration, provider=provider.name, model=provider.default_model
        )
    except ValueError:
        _unavailable()


def _provider(state, actor, turn):
    provider = _approved(state, actor, turn.provider, turn.model)

    def disclosed():
        if (
            provider.name != turn.provider
            or provider.default_model != turn.model
            or provider.free_allowance.integration != turn.integration
        ):
            _unavailable()

    disclosed()
    current = provider.configuration_guard

    def live():
        _authorize(state, actor, turn.provider)
        valid = current()
        disclosed()
        return valid

    # StandingRoutes constructs a new adapter for this one invocation.
    provider.configuration_guard = live
    return provider


def bounded_request(provider, key, text, model, ceiling):
    """Apply the same wire budget to preview, admission and actual dispatch."""
    request = ModelExecutionRequest(
        messages=[
            ModelMessage(role=MessageRole.SYSTEM, content=_PROMPT),
            ModelMessage(role=MessageRole.USER, content=text),
        ],
        model=model,
        correlation_id=key,
        required_capability=ModelCapability.CHAT,
        max_output_tokens=160,
        timeout_seconds=min(30, provider.timeout_seconds),
        temperature=0.2,
    )
    bound = completion_token_bound(provider.completion_payload(request), request)
    if bound > ceiling or not provider.supports_request(request):
        _unavailable()
    return request, bound


def require_capacity(provider, request, bound):
    grant = provider.free_allowance
    if not provider.free_eligible(request.model) or (
        grant.integration == "groq"
        and not provider.groq_capacity.available(grant, request.model, bound)
    ):
        _unavailable()


async def checked_reply(provider, request, bound, expected):
    """Apply identical completion and safety requirements to the probe and actual chat."""
    result = await provider.execute(request)
    reply = result.content.strip()
    if (
        result.provider != expected.provider
        or result.model != expected.model
        or result.correlation_id != request.correlation_id
        or result.finish_reason != "stop"
        or result.tool_requests
        or result.estimated_cost_usd not in (None, 0)
        or result.input_tokens is None
        or result.input_tokens <= 0
        or result.total_tokens is None
        or result.total_tokens > bound
        or result.output_tokens is None
        or not 0 < result.output_tokens <= 160
        or not reply
        or len(reply) > 3000
        or not _safe(reply)
        or claims_unavailable_authority(reply)
    ):
        raise DomainError("CHAT_INVALID_REPLY", "The chat reply failed validation.", 502)
    if not await asyncio.to_thread(provider.configuration_guard):
        _unavailable()
    return result


async def send(state, actor, turn):
    await asyncio.to_thread(_authorize, state, actor, turn.provider)
    label = f"hosted://{turn.integration}@{turn.provider}/{turn.model}"
    if (
        len(label) > 200
        or not _safe(label)
        or not _safe(turn.text)
        or len(turn.text.encode("utf-8")) > 3000
        or operational_topic(turn.text) is not None
    ):
        raise DomainError("CHAT_LOCAL_REQUIRED", "Keep this message on the local route.", 422)
    repo = state.conversation_service.repository
    key = str(turn.requestId)
    view, replay = await asyncio.to_thread(
        repo.begin,
        SendConversationTurn(requestId=turn.requestId, text=turn.text),
        hosted_route=label,
    )
    if replay:
        return view

    prepared = None

    async def prepare():
        nonlocal prepared
        provider = await asyncio.to_thread(_provider, state, actor, turn)
        request, bound = bounded_request(provider, key, turn.text, turn.model, 7500)
        await asyncio.to_thread(require_capacity, provider, request, bound)
        prepared = provider, request, bound

    async def generate():
        if prepared is None:
            _unavailable()
        result = await checked_reply(*prepared, turn)
        return result.content.strip()

    try:
        async with asyncio.timeout(60):
            reply = await state.model_router.capacity.run(
                generate, timeout_seconds=45, before_dispatch=prepare
            )
        if prepared is None:
            _unavailable()
        # Reuse the dispatched adapter's exact role guard. Looking up a new
        # route could substitute another approval or demand one more request.
        return await asyncio.to_thread(
            repo.finish,
            key,
            view.id,
            reply=reply,
            model=label,
            observed_at=datetime.now(UTC),
            before_complete=prepared[0].configuration_guard,
        )
    except (Exception, asyncio.CancelledError) as error:
        await asyncio.to_thread(repo.finish, key, view.id)
        if isinstance(error, (DomainError, asyncio.CancelledError)):
            raise
        if isinstance(error, (RequestTimeoutError, TimeoutError)):
            message = "The hosted model did not answer in time."
        elif isinstance(error, RateLimitError):
            message = "The hosted provider rate limited this request."
        elif isinstance(error, QuotaExhaustedError):
            message = "The hosted provider route encountered a quota or cost restriction."
        elif isinstance(error, (ProviderUnavailableError, TransientProviderError)):
            message = "The hosted provider is temporarily unavailable."
        else:
            message = "The single chat attempt did not complete."
        raise DomainError("CHAT_QUALIFIED_FAILED", message, 503) from None
