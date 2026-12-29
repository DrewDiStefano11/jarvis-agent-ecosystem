"""Read-only projections of provider counters and persisted qualification ledgers."""

import logging
import re
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import TypeAdapter
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import aliased

from app.core.errors import DomainError
from app.db.models import AuditEventRow, FreeQuotaRow
from app.model_providers import groq_rate_limits
from app.models.ai_capacity import AIHubMixManualAllowance, request_quota_units
from app.models.provider_configuration import (
    OpenRouterDailyQuotaObservation,
    ProviderQuotaBaseline,
    ProviderQuotaObservation,
)
from app.provider_configuration.groq_repository import rate_scope
from app.provider_configuration.owner_qualification import MODELS, confirmation
from app.provider_configuration.quota_account import count, openrouter_free_quota

_EVENT = "model.provider.quota_observed"
_LOG = logging.getLogger(__name__)
_WINDOWS = {1: "second", 60: "minute", 3600: "hour", 86400: "day"}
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
            try:
                seconds = groq_rate_limits.parse_duration(value)
            except ValueError:
                reset = parsedate_to_datetime(value)
                if reset.tzinfo is not None and observed <= reset <= observed + timedelta(days=31):
                    return reset
                return None
        return observed + timedelta(seconds=seconds)
    except (ValueError, OverflowError, TypeError):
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
                                scope="gateway",
                                label="rate_limit",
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
        if (total or remaining is not None) and (
            total is None or remaining is None or remaining <= total
        ):
            result.append(
                ProviderQuotaObservation(
                    source="provider",
                    label="rate_limit",
                    unit=unit,
                    window=window,
                    limit=total or None,
                    remaining=remaining,
                    used=total - remaining if total and remaining is not None else None,
                    resets_at=_reset(headers.get(f"x-ratelimit-reset-{suffix}"), observed),
                    observed_at=observed,
                )
            )
    return result


def gemini_daily_reset(observed):
    # Gemini documents daily requests resetting at midnight Pacific Time.
    try:
        pacific = observed.astimezone(ZoneInfo("America/Los_Angeles"))
    except ZoneInfoNotFoundError:
        return None
    return (
        pacific.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
    ).astimezone(UTC)


def gemini_quota_failure(body, model, observed):
    error = body.get("error")
    if not isinstance(error, dict) or error.get("status") != "RESOURCE_EXHAUSTED":
        return []
    details = error.get("details")
    if not isinstance(details, list):
        return []
    result = []
    for detail in details[:12]:
        if (
            not isinstance(detail, dict)
            or detail.get("@type") != "type.googleapis.com/google.rpc.QuotaFailure"
        ):
            continue
        violations = detail.get("violations")
        if not isinstance(violations, list):
            continue
        for item in violations[:12]:
            if not isinstance(item, dict):
                continue
            dimensions = item.get("quotaDimensions")
            if not isinstance(dimensions, dict) or dimensions.get("model") != model:
                continue
            dimension = {
                "GenerateRequestsPerDayPerProjectPerModel-FreeTier": ("requests", "day"),
                "GenerateRequestsPerMinutePerProjectPerModel-FreeTier": ("requests", "minute"),
                "GenerateContentInputTokensPerModelPerMinute-FreeTier": ("input_tokens", "minute"),
                "GenerateContentInputTokensPerModelPerDay-FreeTier": ("input_tokens", "day"),
            }.get(str(item.get("quotaId")))
            raw_limit = item.get("quotaValue")
            limit = _counter(raw_limit) if isinstance(raw_limit, str) else count(raw_limit)
            if dimension is not None:
                unit, window = dimension
                if limit is None and unit != "requests":
                    continue
                reset = gemini_daily_reset(observed) if dimension == ("requests", "day") else None
                validity = timedelta(minutes=1 if window == "minute" else 60)
                result.append(
                    ProviderQuotaObservation(
                        source="provider",
                        unit=unit,
                        window=window,
                        scope="project",
                        resets_at=reset,
                        valid_until=reset or observed + validity,
                        limit=limit or None,
                        remaining=0 if unit == "requests" or limit == 0 else None,
                        observed_at=observed,
                    )
                )
    return result


def record_observations(
    app,
    session,
    provider,
    integration,
    fingerprint,
    model,
    observations,
    usage=None,
    *,
    account_id=None,
):
    if not fingerprint or not (observations or usage):
        return
    if integration == "cloudflare":
        if not account_id:
            return
        account_id = account_id.lower()
    app.state.task_leases._add_event(
        session,
        _EVENT,
        "Provider quota and consumption observed",
        payload={
            "providerName": provider,
            "integration": integration,
            "credentialFingerprint": fingerprint,
            **({"accountId": account_id} if account_id else {}),
            "model": model,
            "observations": [entry.model_dump(mode="json") for entry in observations],
            "usage": usage,
        },
    )


def capture(app, grant, model, dispatched_at, response, body):
    if grant.integration == "groq":
        return
    observed = datetime.now(UTC)
    status = response.status_code if response is not None else None
    observations = (
        response_observations(grant.integration, response.headers, observed)
        if response is not None
        else []
    )
    if grant.integration == "gemini" and status == 429:
        try:
            error_body = response.json() if len(response.content) <= 32768 else None
        except (ValueError, RecursionError):
            error_body = None
        if isinstance(error_body, dict):
            observations += gemini_quota_failure(error_body, model, observed)
    valid_reply = (
        status is not None
        and 200 <= status < 300
        and isinstance(body, dict)
        and body.get("model") == model
        and isinstance(body.get("choices"), list)
        and bool(body["choices"])
    )
    if isinstance(grant, AIHubMixManualAllowance) and valid_reply:
        choice = body["choices"][0]
        message = choice.get("message") if isinstance(choice, dict) else None
        content = message.get("content") if isinstance(message, dict) else None
        if (
            isinstance(content, str)
            and "accounts that have not been recharged can only try 10 times" in content.casefold()
        ):
            observations.append(
                ProviderQuotaObservation(
                    source="provider",
                    unit="requests",
                    window="lifetime",
                    scope="account",
                    remaining=0,
                    observed_at=observed,
                )
            )
            valid_reply = False
        if (
            response.headers.get("x-aihubmix-fallback", "").casefold() == "true"
            or response.headers.get("x-aihubmix-model", model) != model
        ):
            valid_reply = False
    usage = {
        "at": dispatched_at.astimezone(UTC).isoformat(),
        "attempted": 1,
        "requests": int(valid_reply),
        "units": request_quota_units(grant) if valid_reply else 0,
    }
    if valid_reply and isinstance(body.get("usage"), dict):
        for name, field in (("input", "prompt_tokens"), ("output", "completion_tokens")):
            value = count(body["usage"].get(field))
            if value is not None:
                usage[name] = value
    try:
        with app.state.task_leases._write() as session:
            record_observations(
                app,
                session,
                grant.provider,
                grant.integration,
                grant.credential_fingerprint,
                model,
                observations,
                usage,
                account_id=grant.account_id,
            )
        app.state.repository.refresh_event_cursor()
    except (DomainError, SQLAlchemyError):
        _LOG.warning("Provider quota observation could not be persisted")


def _consumption(session, profile, profile_digest, model, since=None):
    payload = AuditEventRow.payload["payload"]
    usage = payload["usage"]
    fields = ("requests", "units", "input", "output")
    query = select(*(func.sum(usage[field].as_integer()) for field in fields)).where(
        AuditEventRow.event_type == _EVENT,
        payload["providerName"].as_string() == profile.provider_name,
        payload["credentialFingerprint"].as_string() == profile.credential_fingerprint,
        usage["at"].as_string().is_not(None),
    )
    if profile.integration == "cloudflare":
        query = query.where(
            payload["accountId"].as_string() == (profile.cloudflare_account_id or "").lower()
        )
    if model:
        query = query.where(payload["model"].as_string() == model)
    if since:
        query = query.where(usage["at"].as_string() >= since.astimezone(UTC).isoformat())
    requests, units, input_tokens, output_tokens = session.execute(query).one()
    if not profile_digest:
        return requests or 0, units or 0, input_tokens, output_tokens

    # Earlier qualification checkpoints already hold real provider replies.
    # New runs use adapter telemetry, including ambiguous requests, once per dispatch.
    admission = aliased(AuditEventRow)
    plan = admission.payload["payload"]
    attempt = payload["case"]["attempts"][0]
    legacy = (
        select(
            func.count(),
            func.sum(attempt["input_tokens"].as_integer()),
            func.sum(attempt["output_tokens"].as_integer()),
        )
        .select_from(AuditEventRow)
        .join(admission, plan["testId"].as_string() == payload["testId"].as_string())
        .where(
            AuditEventRow.event_type == "model.provider.qualification_case_completed",
            admission.event_type == "model.provider.qualification_authorized",
            plan["planHash"].as_string() == payload["planHash"].as_string(),
            plan["profileDigest"].as_string() == profile_digest,
            plan["plan"]["provider_name"].as_string() == profile.provider_name,
            plan["quotaTelemetry"].as_boolean().is_(None),
            attempt["response"].as_string().is_not(None),
        )
    )
    if model:
        legacy = legacy.where(plan["plan"]["model"].as_string() == model)
    if since:
        legacy = legacy.where(AuditEventRow.timestamp >= since)
    replies, legacy_input, legacy_output = session.execute(legacy).one()

    def combine(current, previous):
        return (
            (current or 0) + (previous or 0)
            if current is not None or previous is not None
            else None
        )

    return (
        (requests or 0) + replies,
        (units or 0) + replies,
        combine(input_tokens, legacy_input),
        combine(output_tokens, legacy_output),
    )


def read_baselines(value):
    try:
        entries = TypeAdapter(list[ProviderQuotaBaseline]).validate_json(value)
    except ValueError:
        raise ValueError("Invalid provider quota baselines") from None
    if len(entries) > 100:
        raise ValueError("At most 100 provider quota baselines may be configured")
    return sorted(entries, key=lambda entry: entry.observed_at, reverse=True)


def baseline_observations(service, session, profile, current, model):
    now = datetime.now(UTC)
    seen = set()
    result = []
    for baseline in service.app.state.provider_quota_baselines:
        if (
            baseline.provider_name != profile.provider_name
            or baseline.integration != profile.integration
            or baseline.credential_fingerprint != profile.credential_fingerprint
            or (baseline.model and baseline.model != model)
            or baseline.observed_at > now
            or (baseline.resets_at and baseline.resets_at <= now)
        ):
            continue
        dimension = (baseline.model, baseline.unit, baseline.window)
        if dimension in seen:
            continue
        seen.add(dimension)
        # Provider credit and neuron tallies cannot be inferred from token counts.
        usage = None
        if baseline.unit in {"requests", "input_tokens", "tokens"}:
            requests, _, prompt, completion = _consumption(
                session,
                profile,
                current[0].private_digest if current else None,
                baseline.model,
                baseline.observed_at,
            )
            if baseline.unit == "requests":
                usage = requests
            elif baseline.unit == "input_tokens":
                usage = prompt
            elif prompt is not None and completion is not None:
                usage = prompt + completion
        result.append(
            ProviderQuotaObservation(
                source="estimated" if usage is not None else "documented",
                unit=baseline.unit,
                scope="model" if baseline.model else "account",
                window=baseline.window,
                limit=baseline.limit,
                remaining=max(0, baseline.remaining - (usage or 0)),
                used=usage,
                resets_at=baseline.resets_at,
                observed_at=baseline.observed_at,
            )
        )
    return result


def estimated_observations(session, profile, current, model, observations):
    now = datetime.now(UTC)
    profile_digest = current[0].private_digest if current else None
    requests, _, input_tokens, output_tokens = _consumption(
        session, profile, profile_digest, model, now - timedelta(days=30)
    )
    result = []
    if requests:
        result.append(
            ProviderQuotaObservation(
                source="observed",
                unit="requests",
                window="last_30_days",
                label="telemetry",
                used=requests,
                observed_at=now,
            )
        )
    if input_tokens is not None and output_tokens is not None:
        result.append(
            ProviderQuotaObservation(
                source="observed",
                unit="tokens",
                window="last_30_days",
                label="telemetry",
                used=input_tokens + output_tokens,
                observed_at=now,
            )
        )
    if input_tokens is not None:
        result.append(
            ProviderQuotaObservation(
                source="observed",
                unit="input_tokens",
                window="last_30_days",
                label="telemetry",
                used=input_tokens,
                observed_at=now,
            )
        )

    if profile.integration == "typhoon" and model in {
        MODELS["typhoon"],
        "typhoon-v2.1-12b-instruct",
    }:
        for window, seconds, limit in (("minute", 60, 200), ("second", 1, 5)):
            used, *_ = _consumption(
                session, profile, profile_digest, model, now - timedelta(seconds=seconds)
            )
            result.append(
                ProviderQuotaObservation(
                    source="estimated" if requests else "documented",
                    unit="requests",
                    window=window,
                    label="rate_limit",
                    limit=limit,
                    remaining=max(0, limit - used) if requests else None,
                    used=used if requests else None,
                    observed_at=now,
                )
            )
    if current and profile.integration == "cohere" and confirmation(session, *current):
        result.append(
            ProviderQuotaObservation(
                source="documented", unit="requests", window="month", scope="account", limit=1000
            )
        )
        if model == MODELS["cohere"]:
            used, *_ = _consumption(
                session, profile, profile_digest, model, now - timedelta(minutes=1)
            )
            result.append(
                ProviderQuotaObservation(
                    source="estimated" if requests else "documented",
                    unit="requests",
                    window="minute",
                    label="rate_limit",
                    limit=20,
                    used=used if requests else None,
                    remaining=max(0, 20 - used) if requests else None,
                    observed_at=now,
                )
            )
    if current and profile.integration == "aihubmix" and confirmation(session, *current):
        policy = next(
            (
                entry
                for entry in observations
                if entry.source == "documented"
                and entry.window == "lifetime"
                and entry.unit == "requests"
            ),
            None,
        )
        reported = next(
            (
                entry
                for entry in observations
                if entry.source == "provider"
                and entry.window == "lifetime"
                and entry.unit == "requests"
            ),
            None,
        )
        if policy is not None and reported is not None:
            reported.limit = policy.limit
        if policy is not None and reported is None:
            _, units, _, _ = _consumption(session, profile, profile_digest, None)
            if units:
                result.append(
                    policy.model_copy(
                        update={
                            "source": "estimated",
                            "used": units,
                            "remaining": max(0, policy.limit - units),
                        }
                    )
                )
    return result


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


def observation_model(profile, job, qualification):
    latest = job.live_test if job else None
    return (
        (latest or {}).get("model")
        or (qualification.model if qualification else None)
        or profile.selected_model
        or MODELS.get(profile.integration)
    )


def latest_observations(service, session, profile, job, qualification, current):
    profile_digest = current[0].private_digest if current else None
    if not profile.credential_fingerprint:
        return []
    model = observation_model(profile, job, qualification)
    if profile.integration == "groq" and model:
        return groq_observations(service, session, profile, model)
    payload = AuditEventRow.payload["payload"]
    query = select(AuditEventRow).where(
        AuditEventRow.event_type == _EVENT,
        payload["providerName"].as_string() == profile.provider_name,
        payload["credentialFingerprint"].as_string() == profile.credential_fingerprint,
    )
    if profile.integration == "cloudflare":
        account = profile.cloudflare_account_id
        if not account and current and profile.credential_evidence_matches and current[1].allowance:
            account = current[1].allowance.account_id
        if not account:
            return []
        query = query.where(payload["accountId"].as_string() == account.lower())
    gemini_success = None
    if model and profile.integration == "gemini":
        gemini_success = session.scalar(
            query.with_only_columns(func.max(payload["usage"]["at"].as_string())).where(
                payload["model"].as_string() == model,
                payload["usage"]["requests"].as_integer() > 0,
            )
        )
    if gemini_success:
        gemini_success = datetime.fromisoformat(gemini_success)
    now = datetime.now(UTC)
    if model:
        query = query.where(
            (payload["model"].as_string() == model) | payload["model"].as_string().is_(None)
        )
    query = query.where(payload["observations"][0]["source"].as_string().is_not(None))
    recent = session.scalars(
        query.order_by(AuditEventRow.timestamp.desc(), AuditEventRow.id.desc()).limit(12)
    )
    counters = {}
    for event in recent:
        for data in event.payload["payload"]["observations"]:
            entry = ProviderQuotaObservation.model_validate(data)
            if (
                entry.source == "documented"
                and profile.integration == "aihubmix"
                and (current is None or not confirmation(session, *current))
            ):
                continue
            counters.setdefault(
                (entry.source, entry.unit, entry.window, entry.scope, entry.label), entry
            )
    result = []
    for entry in counters.values():
        expiry = entry.valid_until or entry.resets_at
        if (
            profile.integration == "gemini"
            and entry.source == "provider"
            and entry.scope == "project"
            and entry.observed_at is not None
        ):
            # Bound legacy audit entries too. A successful later request
            # supersedes request exhaustion without establishing a balance.
            expiry = (
                expiry
                or (
                    gemini_daily_reset(entry.observed_at)
                    if entry.unit == "requests" and entry.window == "day"
                    else None
                )
                or entry.observed_at + timedelta(minutes=1 if entry.window == "minute" else 60)
            )
            if (
                entry.unit == "requests"
                and entry.remaining == 0
                and gemini_success is not None
                and gemini_success >= entry.observed_at
            ):
                continue
        if expiry is None or now < expiry:
            result.append(entry)
    if (
        job
        and job.catalog
        and profile.integration == "openrouter"
        and not any(
            entry.scope == "account" and entry.unit == "requests" and entry.window == "day"
            for entry in result
        )
    ):
        fallback = (job.catalog or {}).get("openrouter_daily_quota")
        if fallback:
            result.append(
                openrouter_free_quota(OpenRouterDailyQuotaObservation.model_validate(fallback))
            )
    result.extend(baseline_observations(service, session, profile, current, model))
    result.extend(estimated_observations(session, profile, current, model, result))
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
