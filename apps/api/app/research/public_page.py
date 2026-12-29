"""Bounded public-page orchestration over a separately authorized pinned transport."""

import asyncio
import hashlib
import inspect
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Protocol
from urllib.parse import urlsplit

from pydantic import TypeAdapter, ValidationError

from app.core.errors import DomainError
from app.models.research_retrieval import (
    Identity,
    PageEvidence,
    RedirectRecord,
    RetrievalLimits,
    RetrievalRequest,
    RetrievedText,
)
from app.research.page_evidence import extract_page_evidence
from app.research.url_policy import (
    ResearchDestination,
    normalize_url,
    public_address,
    redirect_destination,
    validate_dns_answers,
)

_REDIRECTS = frozenset({301, 302, 303, 307, 308})
DestinationGuard = Callable[[ResearchDestination], None]
_IDENTITY = TypeAdapter(Identity)


@dataclass(frozen=True)
class PageResponse:
    status: int
    peer_address: str
    body: bytes = field(default=b"", repr=False)
    media_type: str = ""
    encoding: str = ""
    location: str | None = None


@dataclass(frozen=True)
class RetrievedPage:
    evidence: PageEvidence
    body: bytes = field(repr=False)


class PinnedPageTransport(Protocol):
    """Perform one connection, without ambient credentials or automatic redirects.

    Implementations must pin the socket to the supplied address before sending,
    preserve Host and verified TLS identity, enforce framing, header and wire
    byte limits before buffering, and recheck the authority callback before
    effects. The orchestration layer also checks the observed peer after return.
    """

    async def resolve(
        self, destination: ResearchDestination, *, maximum_answers: int, guard: Callable[[], None]
    ) -> tuple[str, ...]: ...

    async def get(
        self,
        destination: ResearchDestination,
        address: str,
        *,
        limits: RetrievalLimits,
        guard: Callable[[], None],
    ) -> PageResponse: ...


def _require_destination(destination: ResearchDestination, guard: DestinationGuard) -> None:
    if urlsplit(destination.url).query:
        raise DomainError(
            "RESEARCH_URL_INVALID", "Public retrieval does not accept URL queries.", 422
        )
    try:
        decision = guard(destination)
    except DomainError:
        raise
    except Exception:
        decision = False
    if decision is not None:
        if inspect.iscoroutine(decision):
            decision.close()
        raise DomainError(
            "RESEARCH_AUTHORITY_DENIED", "Public retrieval requires current authority.", 403
        )


async def retrieve_public_page(
    request: RetrievalRequest,
    *,
    result_id: str,
    artifact_id: str,
    limits: RetrievalLimits,
    guard: DestinationGuard,
    transport: PinnedPageTransport,
) -> RetrievedPage:
    """Use the exact-plan guard at each hop, with no default network transport."""

    try:
        _IDENTITY.validate_python(result_id, strict=True)
        _IDENTITY.validate_python(artifact_id, strict=True)
    except ValidationError:
        raise DomainError(
            "RESEARCH_RESPONSE_INVALID", "Retrieval result identity is invalid.", 422
        ) from None
    current = normalize_url(request.sourceUrl)
    visited = {current.url}
    redirects = []
    try:
        async with asyncio.timeout(limits.totalTimeoutSeconds) as deadline:
            for connection in range(limits.maximumConnections):

                def recheck(destination=current):
                    _require_destination(destination, guard)

                recheck()
                async with asyncio.timeout(limits.dnsTimeoutSeconds):
                    answers = await transport.resolve(
                        current, maximum_answers=limits.maximumDnsAnswers, guard=recheck
                    )
                if type(answers) is not tuple or len(answers) > limits.maximumDnsAnswers:
                    raise DomainError(
                        "RESEARCH_ADDRESS_DENIED", "Research destination rejected by policy.", 422
                    )
                address = validate_dns_answers(current, answers)[0]
                recheck()
                response = await transport.get(current, address, limits=limits, guard=recheck)
                recheck()
                if public_address(response.peer_address) != address:
                    raise DomainError(
                        "RESEARCH_ADDRESS_DENIED",
                        "Retrieved peer did not match the approved address.",
                        422,
                    )
                if len(response.body) > limits.maximumResponseBytes:
                    raise DomainError(
                        "RESEARCH_RESPONSE_TOO_LARGE", "Page exceeds its byte limit.", 422
                    )
                if response.status == 200:
                    receipt = RetrievedText(
                        requestId=request.requestId,
                        resultId=result_id,
                        taskId=request.taskId,
                        runtimeRunId=request.runtimeRunId,
                        sourceUrl=request.sourceUrl,
                        finalUrl=current.url,
                        retrievedAt=datetime.now(UTC),
                        statusCode=200,
                        mediaType=response.media_type,
                        encoding=response.encoding,
                        contentDigest=hashlib.sha256(response.body).hexdigest(),
                        byteCount=len(response.body),
                        artifactId=artifact_id,
                        redirects=tuple(redirects),
                    )
                    evidence = extract_page_evidence(receipt, response.body, limits=limits)
                    recheck()
                    if asyncio.get_running_loop().time() >= deadline.when():
                        raise TimeoutError()
                    return RetrievedPage(evidence=evidence, body=response.body)
                if response.status not in _REDIRECTS:
                    raise DomainError(
                        "RESEARCH_NETWORK_UNAVAILABLE", "Page did not return usable content.", 502
                    )
                if connection + 1 == limits.maximumConnections:
                    break
                target = redirect_destination(
                    current,
                    response.location or "",
                    hops=len(redirects),
                    maximum_hops=limits.maximumRedirects,
                )
                if target.url in visited:
                    raise DomainError(
                        "RESEARCH_REDIRECT_DENIED", "Public retrieval redirect is cyclic.", 422
                    )
                visited.add(target.url)
                redirects.append(
                    RedirectRecord(
                        fromUrl=current.url, toUrl=target.url, statusCode=response.status
                    )
                )
                current = target
    except TimeoutError:
        raise DomainError("RESEARCH_TIMEOUT", "Public retrieval timed out.", 504) from None
    except OSError:
        raise DomainError(
            "RESEARCH_NETWORK_UNAVAILABLE", "Public retrieval could not connect.", 502
        ) from None
    except ValidationError:
        raise DomainError(
            "RESEARCH_CONTENT_UNSUPPORTED", "Page response metadata is unsupported.", 422
        ) from None
    raise DomainError(
        "RESEARCH_REDIRECT_LIMIT", "Public retrieval exceeds its connection limit.", 422
    )
