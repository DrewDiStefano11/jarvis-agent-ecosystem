"""Four-field controller protocol. Fixtures never grant publication."""

from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.core.errors import DomainError
from app.github_publication.draft_ticket import DraftTicket, decode_ticket, next_ordinal

BINDING = "a" * 64
QUEUE = "b" * 64
EXAMPLE = (
    b'{"schema_version":"1.0","binding":"'
    + BINDING.encode()
    + b'","queue_id":"'
    + QUEUE.encode()
    + b'","ordinal":1}'
)


def test_windows_ticket_vector_is_canonical_and_purpose_separated():
    ticket = decode_ticket(EXAMPLE, binding=BINDING)
    assert ticket == DraftTicket(binding=BINDING, queue_id=QUEUE, ordinal=1)
    assert ticket.encode() == EXAMPLE
    assert ticket.receipt_id == "5970b410cde9cedb8781a3083d1923e7b7951a0f9c4697b69da037d0906e9741"
    assert (
        len(
            {
                decode_ticket(EXAMPLE[:-2] + bytes([n]) + b"}", binding=BINDING).receipt_id
                for n in b"123"
            }
        )
        == 3
    )
    with pytest.raises(DomainError):
        decode_ticket(EXAMPLE, binding="f" * 64)


@pytest.mark.parametrize(
    "raw",
    [
        None,
        EXAMPLE.decode(),
        bytearray(EXAMPLE),
        b"\x00",
        b"{}",
        EXAMPLE + b"\n",
        b"\xef\xbb\xbf" + EXAMPLE,
        EXAMPLE + b" " * 512,
        b"[" * 512,
        EXAMPLE.replace(b'"1.0"', b'"1.1"'),
        EXAMPLE.replace(b'",', b'", ', 1),
        EXAMPLE.replace(BINDING.encode(), BINDING.upper().encode()),
        EXAMPLE.replace(QUEUE.encode(), b"c" * 63),
        EXAMPLE.replace(QUEUE.encode(), b"Z" * 64),
        EXAMPLE.replace(b"ordinal", b"ordin\\u0061l"),
        EXAMPLE.replace(b'"ordinal"', b'"ordinal":2,"ordinal"'),
        EXAMPLE[:-1] + b',"actor":"example"}',
        EXAMPLE[:-1] + b',"token":"example"}',
        EXAMPLE[:-1] + b',"endpoint":"untrusted"}',
        EXAMPLE[:-1] + b',"command":"untrusted"}',
        *(
            EXAMPLE[:-2] + value + b"}"
            for value in (b"true", b"1.0", b"0", b"-1", b'"1"', b"4", b"NaN", b"1e0")
        ),
    ],
)
def test_noncanonical_or_extended_tickets_are_not_requests(raw):
    with pytest.raises(DomainError, match="Draft publication ticket") as error:
        decode_ticket(raw, binding=BINDING)
    assert "example" not in str(error.value)


@pytest.mark.parametrize("ordinal", [0, True, False, "1", 3.0, 4])
def test_ticket_creation_never_coerces_ordinals(ordinal):
    with pytest.raises(ValidationError):
        DraftTicket(binding=BINDING, queue_id=QUEUE, ordinal=ordinal)


def attempt(ordinal, *, actor="worker", session="session", queue=QUEUE):
    return SimpleNamespace(
        actor=actor,
        event_session_id=session,
        payload={"payload": {"queueId": queue, "ordinal": ordinal}},
    )


@pytest.mark.parametrize(
    "rows,expected", [([], 1), ([attempt(1)], 2), ([attempt(1), attempt(2)], 3)]
)
def test_ticket_ordinal_is_derived_from_the_durable_attempts(rows, expected):
    assert next_ordinal(rows, queue_id=QUEUE, actor_id="worker", session_id="session") == expected


@pytest.mark.parametrize(
    "rows",
    [
        [attempt(True)],
        [attempt(2)],
        [attempt(1), attempt(1)],
        [attempt(1), attempt(2), attempt(3)],
        [attempt(1, actor="other")],
        [attempt(1, session="retired")],
        [attempt(1, queue="c" * 64)],
        [SimpleNamespace(payload={})],
    ],
)
def test_ambiguous_or_exhausted_attempts_never_authorize_a_new_ticket(rows):
    with pytest.raises(DomainError):
        next_ordinal(rows, queue_id=QUEUE, actor_id="worker", session_id="session")
