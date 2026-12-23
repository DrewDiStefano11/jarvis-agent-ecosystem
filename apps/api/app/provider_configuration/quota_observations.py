"""Read-only projections of provider counters and persisted qualification ledgers."""

import logging
import re
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.core.errors import DomainError
from app.db.models import AuditEventRow, FreeQuotaRow
from app.model_providers import groq_rate_limits
from app.models.provider_configuration import ProviderQuotaObservation
from app.provider_configuration.groq_repository import rate_scope
from app.provider_configuration.owner_qualification import MODELS

_EVENT = "model.provider.quota_observed"
_LOG = logging.getLogger(__name__)
_WINDOWS = {60: "minute", 86400: "day", 2592000: "month"}
_POLICY = re.compile(r'^"([^"]{1,64})"\s*;\s*q=(\d{1,10})\s*;\s*w=(\d{1,8})(?:\s*;.*)?$')
_RATE = re.compile(r'^"([^"]{1,64})"\s*;\s*r=(\d{1,10})\s*;\s*t=(\d{1,8})(?:\s*;.*)?$')


def _counter(value):
    return int(value) if value is not None and re.fullmatch(r"\d{1,10}", value) else None


def _reset(value, observed):
    if not value or len(value) > 32:
        return None
    try:
        if value.isdigit():
            seconds = int(value)
            if seconds > 86400 * 31:
                return None
        else:
            seconds = groq_rate_limits.parse_duration(value)
        return observed + timedelta(seconds=seconds)
    except (ValueError, OverflowError):
        return None


def response_observations(integration, headers, observed):
    if integration == "groq":
        return []  # Groq already has an audited, four-limit ledger.
    result = []
    if integration == "aihubmix":
        policies = {}
        for value in headers.get("ratelimit-policy", "").split(",")[:12]:
            match = _POLICY.fullmatch(value.strip())
            if match:
                name, total, width = match.groups()
                policies[name] = (int(total), _WINDOWS.get(int(width), "unspecified"))
        for value in headers.get("ratelimit", "").split(",")[:12]:
            match = _RATE.fullmatch(value.strip())
            if match:
                name, remaining, seconds = match.groups()
                if name in policies:
                    total, window = policies[name]
                    # The gateway identifies these as request limiter policies.
                    if 0 < total and int(remaining) <= total:
                        result.append(
                            ProviderQuotaObservation(
                                source="provider",
                                unit="requests",
                                window=window,
                                limit=total,
                                remaining=int(remaining),
                                used=total - int(remaining),
                                observed_at=observed,
                                resets_at=_reset(seconds, observed),
                            )
                        )
        return result
    dimensions = [("requests", "requests", "unspecified"), ("tokens", "tokens", "unspecified")]
    if integration == "sambanova":
        dimensions = [("requests", "requests", "minute"), ("requests-day", "requests", "day")]
    for suffix, unit, window in dimensions:
        total = _counter(headers.get(f"x-ratelimit-limit-{suffix}"))
        remaining = _counter(headers.get(f"x-ratelimit-remaining-{suffix}"))
        if total and (remaining is None or remaining <= total):
            result.append(
                ProviderQuotaObservation(
                    source="provider",
                    unit=unit,
                    window=window,
                    limit=total,
                    remaining=remaining,
                    used=total - remaining if remaining is not None else None,
                    resets_at=_reset(headers.get(f"x-ratelimit-reset-{suffix}"), observed),
                    observed_at=observed,
                )
            )
    return result


def capture(app, grant, model, headers):
    observed = datetime.now(UTC)
    observations = response_observations(grant.integration, headers, observed)
    if not observations:
        return
    try:
        with app.state.task_leases._write() as session:
            app.state.task_leases._add_event(
                session,
                _EVENT,
                "Provider rate limits observed",
                payload={
                    "providerName": grant.provider,
                    "integration": grant.integration,
                    "credentialFingerprint": grant.credential_fingerprint,
                    "model": model,
                    "observations": [entry.model_dump(mode="json") for entry in observations],
                },
            )
        app.state.repository.refresh_event_cursor()
    except (DomainError, SQLAlchemyError):
        _LOG.warning("Provider quota observation could not be persisted")


def groq_observations(service, session, profile, model):
    repo = service.app.state.groq_capacity.repository
    try:
        receipt = repo.qualification_receipt(
            session, profile.provider_name, model, profile.credential_fingerprint
        )
        if receipt is None:
            return []
        _, ledger = repo.rate(session, rate_scope(receipt.plan.evidence.account_id, model))
    except DomainError:
        return []
    observed = ledger.last_headers
    entries = [
        ProviderQuotaObservation(
            source="documented", unit="requests", window="minute", limit=ledger.limits.rpm
        ),
        ProviderQuotaObservation(
            source="documented", unit="tokens", window="day", limit=ledger.limits.tpd
        ),
    ]
    if observed:
        for unit, window, prefix in (("requests", "day", "rpd"), ("tokens", "minute", "tpm")):
            total = getattr(observed, f"{prefix}_limit")
            remaining = getattr(observed, f"{prefix}_remaining")
            entries.append(
                ProviderQuotaObservation(
                    source="provider",
                    unit=unit,
                    window=window,
                    limit=total,
                    remaining=remaining,
                    used=total - remaining,
                    observed_at=observed.received_at,
                    resets_at=getattr(observed, f"{prefix}_resets_at"),
                )
            )
    return entries


def latest_observations(service, session, profile, job, qualification, profile_digest):
    if not profile.credential_fingerprint:
        return []
    latest = job.live_test if job else None
    model = (
        (latest or {}).get("model")
        or (qualification.model if qualification else None)
        or profile.selected_model
        or MODELS.get(profile.integration)
    )
    if profile.integration == "groq" and model:
        return groq_observations(service, session, profile, model)
    payload = AuditEventRow.payload["payload"]
    query = select(AuditEventRow).where(
        AuditEventRow.event_type == _EVENT,
        payload["providerName"].as_string() == profile.provider_name,
        payload["credentialFingerprint"].as_string() == profile.credential_fingerprint,
    )
    if model:
        query = query.where(payload["model"].as_string() == model)
    recent = session.scalars(
        query.order_by(AuditEventRow.timestamp.desc(), AuditEventRow.id.desc()).limit(12)
    )
    counters = {}
    for event in recent:
        for data in event.payload["payload"]["observations"]:
            entry = ProviderQuotaObservation.model_validate(data)
            counters.setdefault((entry.unit, entry.window), entry)
    result = list(counters.values())
    if not profile_digest:
        return result
    admission_query = select(AuditEventRow).where(
        AuditEventRow.event_type == "model.provider.qualification_authorized",
        payload["profileDigest"].as_string() == profile_digest,
        payload["plan"]["provider_name"].as_string() == profile.provider_name,
        payload["localQuota"]["bucket"].as_string().is_not(None),
    )
    if model:
        admission_query = admission_query.where(payload["plan"]["model"].as_string() == model)
    admission = session.scalar(
        admission_query.order_by(AuditEventRow.timestamp.desc(), AuditEventRow.id.desc()).limit(1)
    )
    local = admission.payload["payload"]["localQuota"] if admission else None
    if local:
        ledger = session.get(FreeQuotaRow, local["bucket"])
        if ledger and ledger.window_key == local["window"]:
            result.append(
                ProviderQuotaObservation(
                    source="local",
                    unit="requests",
                    window=local["period"],
                    limit=local["limit"],
                    remaining=ledger.remaining_requests,
                    # Exhausting a bucket on 429 does not establish how many requests were used.
                    used=None
                    if ledger.exhausted
                    else max(0, local["limit"] - ledger.remaining_requests),
                    observed_at=admission.timestamp.replace(tzinfo=UTC),
                    resets_at=datetime.fromisoformat(ledger.resets_at),
                )
            )
    return result
