"""Bounded, one-shot discovery via an operator-managed SearXNG sidecar."""

import asyncio
import json
from collections.abc import Callable
from typing import Literal
from urllib.parse import urlsplit

import httpx
from pydantic import ValidationError

from app.core.errors import DomainError
from app.model_providers.security import redact_secrets
from app.models.research_search import SearchBudget, SearchCandidate, SearchQuery
from app.research.url_policy import normalize_url
from app.research_search import validate_provider_policy

_ENDPOINT = "http://127.0.0.1:8888/search"
_MAX_BYTES = 262_144
_MAX_PROVIDER_RESULTS = 100


def _error(code: str, message: str, status: int) -> DomainError:
    return DomainError(f"RESEARCH_SEARXNG_{code}", message, status)


def _invalid() -> DomainError:
    return _error("RESPONSE_INVALID", "Search sidecar returned an invalid response.", 502)


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    values = dict(pairs)
    if len(values) != len(pairs):
        raise ValueError("duplicate JSON field")
    return values


def _results(body: bytearray, maximum_results: int) -> tuple[SearchCandidate, ...]:
    try:
        value = json.loads(body.decode("utf-8"), object_pairs_hook=_unique_object)
        results = value["results"]
        unresponsive = value.get("unresponsive_engines", [])
        if (
            not isinstance(results, list)
            or len(results) > _MAX_PROVIDER_RESULTS
            or not isinstance(unresponsive, list)
            or len(unresponsive) > _MAX_PROVIDER_RESULTS
        ):
            raise ValueError("invalid results")
    except (KeyError, ValueError, TypeError, RecursionError):
        raise _invalid() from None
    if not results and unresponsive:
        raise _error("UNAVAILABLE", "Search engines were unable to return results.", 503)

    candidates = []
    seen = set()
    for result in results:
        if not isinstance(result, dict):
            raise _invalid()
        url, title = result.get("url"), result.get("title")
        if not isinstance(url, str) or not isinstance(title, str):
            continue
        try:
            destination = normalize_url(url).url
        except DomainError:
            continue
        # Query parameters often hold tracking IDs or private resource tokens.
        # Titles may also contain secrets or controls. Ignore provider snippets.
        if urlsplit(destination).query or redact_secrets(destination) != destination:
            continue
        title = " ".join(redact_secrets(title).split())[:200].rstrip()
        if destination in seen or not title:
            continue
        try:
            candidate = SearchCandidate(title=title, url=destination)
        except ValidationError:
            continue
        candidates.append(candidate)
        seen.add(destination)
        if len(candidates) == maximum_results:
            break
    if results and not candidates:
        raise _invalid()
    return tuple(candidates)


class SearxngSearch:
    key = "searxng"
    # The loopback peer forwards the query to external engines. Require the
    # remote search budget even though the first connection never leaves host.
    mode: Literal["remote"] = "remote"

    def __init__(
        self,
        budget: SearchBudget,
        *,
        guard: Callable[[], None],
        enabled: bool = False,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._budget = budget
        self._guard = guard
        self._enabled = enabled
        self._transport = transport

    def _check_authority(self) -> None:
        try:
            decision = self._guard()
        except DomainError:
            raise
        except Exception:
            raise _error(
                "AUTHORITY_DENIED", "Search requires current operator authority.", 403
            ) from None
        if decision is not None:
            if asyncio.iscoroutine(decision):
                decision.close()
            raise _error("AUTHORITY_DENIED", "Search requires current operator authority.", 403)

    async def search(
        self, query: SearchQuery, *, maximum_results: int
    ) -> tuple[SearchCandidate, ...]:
        if self._enabled is not True:
            raise _error("DISABLED", "Search sidecar is disabled.", 503)
        validate_provider_policy(self._budget, self)
        if type(maximum_results) is not int or not 1 <= maximum_results <= min(
            self._budget.maximumResultsPerQuery, self._budget.maximumTotalResults
        ):
            raise _error("LIMIT", "Search exceeds configured result limits.", 422)
        try:
            value = SearchQuery.model_validate({"query": query.query}).query
        except (AttributeError, ValidationError):
            raise _error("QUERY_INVALID", "Search query is invalid.", 422) from None
        if any(word.startswith("!") for word in value.split()):
            raise _error(
                "QUERY_INVALID", "Search engine and redirect directives are unavailable.", 422
            )
        if redact_secrets(value) != value:
            raise _error("QUERY_INVALID", "Search query may contain credentials.", 422)

        body = bytearray()
        try:
            async with (
                asyncio.timeout(self._budget.timeoutSeconds),
                httpx.AsyncClient(
                    trust_env=False,
                    follow_redirects=False,
                    transport=self._transport,
                    timeout=self._budget.timeoutSeconds,
                ) as client,
            ):
                self._check_authority()
                async with client.stream(
                    "POST",
                    _ENDPOINT,
                    data={"q": value, "format": "json", "categories": "general"},
                    headers={"Accept": "application/json", "Accept-Encoding": "identity"},
                ) as response:
                    self._check_authority()
                    if response.status_code == 429:
                        raise _error("RATE_LIMITED", "Search sidecar is rate limited.", 429)
                    if response.status_code in {401, 403, 404}:
                        raise _error(
                            "UNAVAILABLE", "Search sidecar JSON access is unavailable.", 503
                        )
                    if response.status_code != 200:
                        raise _error("UNAVAILABLE", "Search sidecar is unavailable.", 503)
                    content_type = response.headers.get_list("content-type")
                    encoding = response.headers.get_list("content-encoding")
                    lengths = response.headers.get_list("content-length")
                    if (
                        len(content_type) != 1
                        or content_type[0].partition(";")[0].strip().lower() != "application/json"
                        or encoding not in ([], ["identity"])
                        or len(lengths) > 1
                        or (lengths and (not lengths[0].isascii() or not lengths[0].isdecimal()))
                    ):
                        raise _invalid()
                    if lengths and (len(lengths[0]) > 6 or int(lengths[0]) > _MAX_BYTES):
                        raise _error(
                            "RESPONSE_LIMIT", "Search response exceeds its size limit.", 502
                        )
                    async for chunk in response.aiter_raw():
                        self._check_authority()
                        if len(body) + len(chunk) > _MAX_BYTES:
                            raise _error(
                                "RESPONSE_LIMIT", "Search response exceeds its size limit.", 502
                            )
                        body.extend(chunk)
                    if lengths and int(lengths[0]) != len(body):
                        raise _invalid()
        except (TimeoutError, httpx.TimeoutException):
            raise _error("TIMEOUT", "Search sidecar timed out.", 504) from None
        except httpx.RequestError:
            raise _error("UNAVAILABLE", "Search sidecar is unavailable.", 503) from None
        candidates = _results(body, maximum_results)
        self._check_authority()
        return candidates
