"""Owner consent for fixed, synthetic-only free-model scopes."""

from datetime import UTC, datetime, timedelta
from hashlib import sha256

from sqlalchemy import select

from app.db.models import AuditEventRow
from app.models.ai_capacity import (
    AIHUBMIX_TRIAL_END,
    AIHUBMIX_TRIAL_START,
    AIHubMixManualAllowance,
    CohereManualAllowance,
    FreeAllowance,
    KiloManualAllowance,
    TyphoonManualAllowance,
)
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


def qualification_allowance(profile, key, proof, requested_at):
    """Supply a conservative local cap; the provider still enforces its own allowance."""
    integration = profile.integration
    if integration not in MODELS or integration == "groq":
        return None
    if proof is None and integration != "typhoon":
        return None
    model = MODELS[integration]
    if profile.selected_model not in {"", model}:
        return None
    now = datetime.fromisoformat(requested_at).astimezone(UTC)
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + timedelta(days=1)
    limit = 5
    allowance = FreeAllowance
    extra = {}
    if integration == "typhoon":
        allowance = TyphoonManualAllowance
        limit = 10
    elif integration == "kilo":
        allowance = KiloManualAllowance
        extra = {"external_billing_enabled": False}
    elif integration == "cohere":
        allowance = CohereManualAllowance
        start = start.replace(day=1)
        end = (start + timedelta(days=32)).replace(day=1)
        limit = 10
        extra = {"key_tier": "trial"}
    elif integration == "aihubmix":
        allowance = AIHubMixManualAllowance
        start, end = AIHUBMIX_TRIAL_START, AIHUBMIX_TRIAL_END
        limit = 10
        extra = {"fallback_disabled": True, "request_weight": 1}
    return allowance(
        provider=profile.provider_name,
        integration=integration,
        account_id=f"jarvis-local-qualification-{integration}",
        shared_bucket="synthetic-screening",
        models={model},
        credential_env="JARVIS_PROTECTED_PROVIDER_KEY",
        credential_fingerprint=sha256(key.get_secret_value().encode()).hexdigest(),
        evidence_reference=(
            f"jarvis:owner-qualification/{proof}"
            if proof
            else "https://docs.opentyphoon.ai/en/faq/"
        ),
        verified_at=now,
        valid_until=end,
        window_start=start,
        resets_at=end,
        remaining_requests=limit,
        nonbillable=True,
        automatic_recharge=False,
        credit_consumption=False,
        billing_enabled=False,
        **extra,
    )
