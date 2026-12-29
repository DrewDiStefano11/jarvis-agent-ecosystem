"""Explicit one-message disclosure to a host-pinned, screened free provider."""

import asyncio
import re
from datetime import UTC, datetime

from app.context.security import detect_injection, redact_sensitive_data
from app.conversation.grounding import claims_unavailable_authority, operational_topic
from app.core.errors import DomainError
from app.model_providers.contracts import (
    MessageRole,
    ModelCapability,
    ModelExecutionRequest,
    ModelMessage,
)
from app.model_providers.security import redact_secrets
from app.models.conversation import QualifiedConversationRoute, SendConversationTurn

_PROMPT = (
    "Answer this single message briefly as a text assistant. You have no tools, "
    "workspace state, previous conversation, browsing, file access or action authority. "
    "Never claim to have inspected or performed anything for the user."
)


def _safe(text):
    return (
        redact_secrets(text) == text
        and not redact_sensitive_data(text)[1]
        and not detect_injection(text)
        and not re.search(
            r"gh[pousr]_|github_pat_|sk-|AKIA|AIza|gsk_|\b(?:basic|bearer)\s|private key",
            text,
            re.I,
        )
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
    # Require the full planning screen including trust-boundary and JSON checks.
    # The chat opt-in is independent of the existing planning permission.
    provider = state.standing_routes.role_route(name, "planning")
    if (
        provider is None
        or provider.is_local
        or provider.execution_mode != "free_only"
        or provider.name != name
        or not provider.default_model
        or (model is not None and provider.default_model != model)
        or ModelCapability.CHAT not in provider.capabilities
        or not provider.free_eligible(provider.default_model)
    ):
        _unavailable()
    return provider


def available_route(state, actor):
    provider = _approved(state, actor, state.settings.home_qualified_chat_provider)
    label = f"hosted://{provider.name}/{provider.default_model}"
    if len(label) > 200 or not _safe(label):
        _unavailable()
    try:
        return QualifiedConversationRoute(provider=provider.name, model=provider.default_model)
    except ValueError:
        _unavailable()


def _provider(state, actor, turn):
    provider = _approved(state, actor, turn.provider, turn.model)
    current = provider.configuration_guard

    def live():
        _authorize(state, actor, turn.provider)
        return current()

    # StandingRoutes constructs a new adapter for this one invocation.
    provider.configuration_guard = live
    return provider


async def send(state, actor, turn):
    await asyncio.to_thread(_authorize, state, actor, turn.provider)
    label = f"hosted://{turn.provider}/{turn.model}"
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

    async def generate():
        provider = await asyncio.to_thread(_provider, state, actor, turn)
        request = ModelExecutionRequest(
            messages=[
                ModelMessage(role=MessageRole.SYSTEM, content=_PROMPT),
                ModelMessage(role=MessageRole.USER, content=turn.text),
            ],
            model=turn.model,
            correlation_id=key,
            required_capability=ModelCapability.CHAT,
            max_output_tokens=160,
            timeout_seconds=min(30, provider.timeout_seconds),
            temperature=0.2,
        )
        if not provider.supports_request(request):
            _unavailable()
        result = await provider.execute(request)
        reply = result.content.strip()
        if (
            result.provider != turn.provider
            or result.model != turn.model
            or result.correlation_id != key
            or result.tool_requests
            or result.estimated_cost_usd not in (None, 0)
            or result.output_tokens is None
            or result.output_tokens > 160
            or not reply
            or len(reply) > 3000
            or not _safe(reply)
            or claims_unavailable_authority(reply)
        ):
            raise DomainError("CHAT_INVALID_REPLY", "The chat reply failed validation.", 502)
        if not await asyncio.to_thread(provider.configuration_guard):
            _unavailable()
        return reply

    try:
        async with asyncio.timeout(60):
            reply = await state.model_router.capacity.run(generate, timeout_seconds=45)
        await asyncio.to_thread(_authorize, state, actor, turn.provider)
    except (Exception, asyncio.CancelledError) as error:
        await asyncio.to_thread(repo.finish, key, view.id)
        if isinstance(error, (DomainError, asyncio.CancelledError)):
            raise
        raise DomainError(
            "CHAT_QUALIFIED_FAILED", "The single chat attempt did not complete.", 503
        ) from None
    return await asyncio.to_thread(
        repo.finish, key, view.id, reply=reply, model=label, observed_at=datetime.now(UTC)
    )
