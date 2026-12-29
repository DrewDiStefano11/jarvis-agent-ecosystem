"""A single, operator-requested, nonbillable synthetic Home conversation check."""

import asyncio
import re

from sqlalchemy import select

from app.conversation.qualified import (
    _PROMPT,
    _authorize,
    _safe,
    _unavailable,
    bounded_request,
    checked_reply,
    require_capacity,
)
from app.core.errors import DomainError
from app.db.models import AuditEventRow, SystemStateRow
from app.models.conversation import HomeScreenPlan
from app.provider_configuration import standing
from app.self_build.policy import digest

_QUESTION = (
    "A library opens at 9 am on weekdays and 11 am on weekends. "
    "If I go on Saturday, when does it open? Write one sentence in the form "
    "'The library opens at [hour] am on [day].' Use digits and no other text."
)
_SOURCE = "home-conversation-screen"
_PREFIX = "model.provider.home_screen_"
_ANSWER = r"The library opens at 11(?::00)? ?a\.?m\.? on Saturday\."


def _identity(state, grant, binding):
    # Construct only the sealed provider payload. Preview never checks out
    # a slot or transmits a message and this adapter cannot be dispatched.
    adapter = standing.make_adapter(
        state,
        grant,
        binding.key,
        lambda: False,
        capabilities=standing.AUTONOMOUS_ROLE_GRANTS["planning"],
    )
    request, bound = bounded_request(adapter, "home-screen", _QUESTION, binding.model, 2304)
    return {
        "maximumTotalTokens": bound,
        "upstreamTimeoutSeconds": request.timeout_seconds,
        "provider": grant.provider,
        "integration": grant.integration,
        "model": binding.model,
        "screenId": digest(
            {
                "case": "home-plain-text-v1",
                "system": _PROMPT,
                "question": _QUESTION,
                "response": _ANSWER,
                "wire": digest(adapter.completion_payload(request)),
                "bound": bound,
                "timeout": request.timeout_seconds,
                "output": 160,
                "planning": standing.role_binding_digest("planning", grant, binding),
            }
        ),
    }


def _status(session, key):
    rows = session.scalars(
        select(AuditEventRow)
        .where(
            AuditEventRow.event_type.in_(
                [_PREFIX + kind for kind in ("started", "passed", "failed")]
            ),
            AuditEventRow.payload["payload"]["screenId"].as_string() == key,
        )
        .order_by(AuditEventRow.sequence_number)
        .limit(3)
    ).all()
    if not rows:
        return "ready"
    if (
        len(rows) != 2
        or rows[0].event_type != _PREFIX + "started"
        or rows[0].sequence_number >= rows[1].sequence_number
        or rows[0].actor != rows[1].actor
        or rows[0].event_session_id != rows[1].event_session_id
        or any(row.payload["payload"].get("case") != "home-plain-text-v1" for row in rows)
    ):
        return "held"
    if rows[1].event_type == _PREFIX + "passed":
        return "passed"
    return "failed" if rows[1].event_type == _PREFIX + "failed" else "held"


def confirmed(state, session, grant, binding):
    return _status(session, _identity(state, grant, binding)["screenId"]) == "passed"


def _current(state, actor, session):
    name = state.settings.home_qualified_chat_provider
    service = state.provider_configuration_service
    service.authorize(actor, session)
    routes = state.standing_routes
    grant = routes.grants.get(name)
    if grant is None or service.credential_vault is not None:
        _unavailable()
    binding = routes._bound(session, grant)
    if not standing.autonomous_role_ready("planning", grant, binding):
        _unavailable()
    identity = _identity(state, grant, binding)
    label = f"hosted://{grant.integration}@{name}/{binding.model}"
    if len(label) > 200 or not _safe(label):
        _unavailable()
    return (
        grant,
        binding,
        HomeScreenPlan(
            **identity,
            system=_PROMPT,
            prompt=_QUESTION,
            status=_status(session, identity["screenId"]),
        ),
    )


def preview(state, actor):
    _authorize(state, actor, state.settings.home_qualified_chat_provider)
    with state.repository.session_factory() as session:
        return _current(state, actor, session)[2]


def _record(state, actor, body, *, outcome=None, latency_ms=None):
    _authorize(state, actor, body.provider)
    # Serialize the one-use decision with native state and persist intent
    # before the model request. A missing outcome is never retried.
    with state.task_leases._write() as session:
        control = session.scalar(
            select(SystemStateRow).where(SystemStateRow.id == 1).with_for_update()
        )
        if control is None or control.emergency_stop:
            _unavailable()
        grant, binding, plan = _current(state, actor, session)
        if any(
            getattr(plan, field) != getattr(body, field)
            for field in ("provider", "integration", "model", "screenId")
        ):
            _unavailable()
        expected = "ready" if outcome is None else "held"
        if plan.status != expected:
            raise DomainError("CHAT_SCREEN_CLAIMED", "Check the existing Home screen receipt.", 409)
        state.task_leases._add_event(
            session,
            _PREFIX + (outcome or "started"),
            "Synthetic Home check " + (outcome or "started"),
            source=_SOURCE,
            actor_identity_id=actor.actor_id,
            payload={
                "case": "home-plain-text-v1",
                "screenId": plan.screenId,
                "qualificationEvent": binding.event_id,
                "latencyMs": latency_ms,
            },
        )
    state.repository.refresh_event_cursor()
    return grant, binding, plan


def _adapter(state, actor, grant, binding):
    def live():
        _authorize(state, actor, grant.provider)
        return state.standing_routes._role_current(grant, binding, "planning")

    return standing.make_adapter(
        state,
        grant,
        binding.key,
        live,
        capabilities=standing.AUTONOMOUS_ROLE_GRANTS["planning"],
    )


async def run(state, actor, body):
    await asyncio.to_thread(_authorize, state, actor, body.provider)

    def check():
        with state.repository.session_factory() as session:
            grant, binding, plan = _current(state, actor, session)
        if plan.status != "ready" or any(
            getattr(body, field) != getattr(plan, field)
            for field in ("provider", "integration", "model", "screenId")
        ):
            raise DomainError("CHAT_SCREEN_CHANGED", "Read the Home screen plan again.", 409)
        provider = _adapter(state, actor, grant, binding)
        request, bound = bounded_request(
            provider, body.screenId, _QUESTION, body.model, plan.maximumTotalTokens
        )
        require_capacity(provider, request, bound)

    prepared = None

    async def claim():
        nonlocal prepared
        # Fail closed before consuming the one-use claim. Rebuild the bound
        # adapter from the same write transaction as the immutable intent.
        await asyncio.to_thread(check)
        grant, binding, plan = await asyncio.to_thread(_record, state, actor, body)
        provider = _adapter(state, actor, grant, binding)
        request, bound = bounded_request(
            provider, body.screenId, _QUESTION, body.model, plan.maximumTotalTokens
        )
        if (
            request.timeout_seconds != plan.upstreamTimeoutSeconds
            or bound != plan.maximumTotalTokens
        ):
            _unavailable()
        prepared = provider, request, bound

    async def once():
        if prepared is None:
            _unavailable()
        result = await checked_reply(*prepared, body)
        passed = bool(re.fullmatch(_ANSWER, result.content.strip(), flags=re.I | re.ASCII))
        await asyncio.to_thread(
            _record,
            state,
            actor,
            body,
            outcome="passed" if passed else "failed",
            latency_ms=result.latency_ms,
        )
        return await asyncio.to_thread(preview, state, actor)

    try:
        async with asyncio.timeout(60):
            await asyncio.to_thread(check)
            return await state.model_router.capacity.run(
                once, timeout_seconds=45, before_dispatch=claim
            )
    except DomainError:
        raise
    except Exception:
        raise DomainError(
            "CHAT_SCREEN_INCOMPLETE",
            "Home screen incomplete. Inspect its receipt before further qualification.",
            503,
        ) from None
