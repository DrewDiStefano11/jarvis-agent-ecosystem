"""Selector for one enrolled publisher pass. Never an authorization or a receipt of success."""

from hashlib import sha256
from typing import Literal

from pydantic import Field

from app.core.errors import DomainError
from app.models.development_validation import Contract, Digest

MAX_TICKET_BYTES = 512


def invalid():
    raise DomainError("GITHUB_DRAFT_TICKET_INVALID", "Draft publication ticket unavailable.", 409)


class DraftTicket(Contract):
    schema_version: Literal["1.0"] = "1.0"
    binding: Digest
    queue_id: Digest
    ordinal: int = Field(strict=True, ge=1, le=3)

    def encode(self) -> bytes:
        return self.model_dump_json().encode("ascii")

    @property
    def receipt_id(self) -> str:
        return sha256(b"jarvis-draft-ticket-v1\0" + self.encode()).hexdigest()


def decode_ticket(raw: bytes, *, binding: str) -> DraftTicket:
    """Accept only the exact wire representation at the protected OS boundary."""
    if type(raw) is not bytes or not 0 < len(raw) <= MAX_TICKET_BYTES or not raw.isascii():
        invalid()
    try:
        ticket = DraftTicket.model_validate_json(raw, strict=True)
    except ValueError:
        ticket = None
    if (
        ticket is None
        or type(binding) is not str
        or ticket.binding != binding
        or ticket.encode() != raw
    ):
        invalid()
    return ticket


def next_ordinal(rows, *, queue_id, actor_id, session_id):
    """The existing three-attempt ceiling also applies after a process restart."""
    if len(rows) >= 3:
        invalid()
    for index, row in enumerate(rows, 1):
        try:
            body = row.payload["payload"]
            if (
                type(body["ordinal"]) is not int
                or body != {"queueId": queue_id, "ordinal": index}
                or row.actor != actor_id
                or row.event_session_id != session_id
            ):
                invalid()
        except (KeyError, TypeError, AttributeError):
            invalid()
    return len(rows) + 1
