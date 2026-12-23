from __future__ import annotations

import ipaddress
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from math import isfinite
from sys import float_info
from typing import Any
from urllib.parse import urlsplit

import httpx

from app.model_providers.errors import (
    AuthenticationError,
    InvalidModelRequestError,
    ModelProviderError,
    ModelUnavailableError,
    ProviderUnavailableError,
    QuotaExhaustedError,
    RateLimitError,
    RequestTimeoutError,
    TransientProviderError,
)

HARD_QUOTA_TERMS = (
    "insufficient_quota",
    "daily quota",
    "per-day",
    "per day",
    "billing",
    "hard limit",
    "hard usage cap",
)
TEMPORARY_QUOTA_TERMS = ("per-minute", "per minute", "perminute", "rate_limit")


def is_loopback_endpoint(base_url: str) -> bool:
    hostname = urlsplit(base_url).hostname
    if hostname is None:
        return False
    normalized = hostname.rstrip(".").lower()
    if normalized == "localhost":
        return True
    try:
        return ipaddress.ip_address(normalized).is_loopback
    except ValueError:
        return False


def retry_after(response: httpx.Response) -> float | None:
    value = response.headers.get("retry-after")
    if value is None:
        return None
    value = value.strip()
    try:
        seconds = float(value)
    except ValueError:
        try:
            deadline = parsedate_to_datetime(value)
        except (ValueError, OverflowError):
            return None
        if deadline.tzinfo is None:
            return None
        return max(0.0, (deadline - datetime.now(UTC)).total_seconds())
    if isfinite(seconds):
        return seconds if seconds >= 0 else None
    if value.isascii() and value.isdecimal():
        # Keep overflowing delay-seconds above any allowed retry wait and JSON-safe.
        return float_info.max
    return None


def safe_error_signals(response: httpx.Response) -> tuple[str, ...]:
    try:
        payload = response.json()
    except (ValueError, TypeError):
        return ()
    if not isinstance(payload, dict):
        return ()
    error = payload.get("error", payload)
    if isinstance(error, str):
        return (error[:200].lower(),)
    if not isinstance(error, dict):
        return ()
    signals: list[str] = []

    def add(value: object) -> None:
        if isinstance(value, (str, int)) and not isinstance(value, bool):
            signals.append(str(value)[:200].lower())

    for key in ("code", "status", "type", "message"):
        add(error.get(key))
    details = error.get("details")
    if isinstance(details, list):
        for detail in details[:10]:
            if not isinstance(detail, dict):
                continue
            add(detail.get("@type"))
            violations = detail.get("violations")
            if isinstance(violations, list):
                for violation in violations[:20]:
                    if isinstance(violation, dict):
                        add(violation.get("quotaId"))
                        add(violation.get("quotaMetric"))
    return tuple(signals)


def translate_http_error(
    exc: Exception,
    *,
    provider: str,
    model: str,
    task_id: str | None = None,
    correlation_id: str | None = None,
) -> ModelProviderError:
    common: dict[str, Any] = {
        "provider": provider,
        "model": model,
        "task_id": task_id,
        "correlation_id": correlation_id,
    }
    if isinstance(exc, httpx.TimeoutException):
        return RequestTimeoutError("provider request timed out", **common)
    if isinstance(exc, httpx.NetworkError):
        return ProviderUnavailableError("provider network connection failed", **common)
    if not isinstance(exc, httpx.HTTPStatusError):
        return ProviderUnavailableError("provider request failed", **common)
    response = exc.response
    status = response.status_code
    common["status_code"] = status
    if status in (401, 403):
        return AuthenticationError("provider authentication or authorization failed", **common)
    if status == 402:
        return QuotaExhaustedError("provider requires payment", **common)
    if status in (400, 409, 422):
        return InvalidModelRequestError("provider rejected the model request", **common)
    if status == 404:
        return ModelUnavailableError("provider endpoint or model is unavailable", **common)
    if status in (408, 504):
        return RequestTimeoutError("provider request timed out", **common)
    if status == 429:
        text = " ".join(safe_error_signals(response))
        if any(term in text for term in HARD_QUOTA_TERMS):
            return QuotaExhaustedError("provider quota is exhausted", **common)
        error = RateLimitError(
            "provider rate limit reached",
            retry_after_seconds=retry_after(response),
            **common,
        )
        if response.headers.get("x-should-retry", "").strip().lower() == "false":
            error.retryable = False
        return error
    if status >= 500:
        return TransientProviderError("provider returned a transient server error", **common)
    return InvalidModelRequestError("provider rejected the request", **common)
