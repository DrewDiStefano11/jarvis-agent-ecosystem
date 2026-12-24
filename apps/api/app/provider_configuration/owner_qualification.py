"""Owner consent for fixed, synthetic-only free-model scopes."""

from sqlalchemy import select

from app.db.models import AuditEventRow
from app.models.screening_benchmark import GROQ_REASONING_DIAGNOSTIC_MODEL

MODELS = {
    "groq": GROQ_REASONING_DIAGNOSTIC_MODEL,
    "gemini": "gemini-3.5-flash-lite",
    "openrouter": "google/gemma-4-31b-it:free",
    "kilo": "minimax/minimax-m2.1:free",
    "cohere": "command-r7b-12-2024",
    "aihubmix": "gemma-4-31b-it-free",
    "typhoon": "typhoon-v2.5-30b-a3b-instruct",
}
EVENT = "model.provider.owner_qualification_confirmed"


def confirmation(session, row, profile):
    model = MODELS.get(profile.integration)
    if model is None or profile.selected_model not in {"", model} or profile.removed:
        return None
    payload = AuditEventRow.payload["payload"]
    match = (
        select(AuditEventRow.id)
        .where(
            AuditEventRow.event_type == EVENT,
            payload["providerName"].as_string() == row.provider_name,
            payload["profileDigest"].as_string() == row.private_digest,
            payload["model"].as_string() == model,
        )
        .limit(1)
    )
    event_id = session.scalar(match)
    if event_id is not None or profile.integration != "groq":
        return event_id
    # Earlier exact Groq confirmations were recorded on the current revision's queued request.
    return session.scalar(
        select(AuditEventRow.id)
        .where(
            AuditEventRow.event_type == "model.provider.discovery_queued",
            payload["providerName"].as_string() == row.provider_name,
            payload["profileRevision"].as_integer() == row.revision,
            payload["confirmGroqFree"].as_boolean().is_(True),
        )
        .limit(1)
    )


def billing_blocked(session, row):
    payload = AuditEventRow.payload["payload"]
    return (
        session.scalar(
            select(AuditEventRow.id)
            .where(
                AuditEventRow.event_type == "model.provider.live_test_completed",
                payload["providerName"].as_string() == row.provider_name,
                payload["profileDigest"].as_string() == row.private_digest,
                payload["reason"].as_string() == "payment_required",
            )
            .limit(1)
        )
        is not None
    )
