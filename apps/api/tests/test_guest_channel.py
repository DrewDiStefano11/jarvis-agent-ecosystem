"""Bounded result framing over real sockets; no candidate execution."""

import socket
from threading import Thread

import pytest

from app.core.errors import DomainError
from app.validation_runner import guest_channel as channel


def receive_bytes(raw):
    first, second = socket.socketpair()
    with first, second:
        second.sendall(raw)
        second.shutdown(socket.SHUT_WR)
        return channel.receive_frame(first, authority_check=lambda: None)


def test_versioned_frame_roundtrip_and_fragmented_delivery():
    first, second = socket.socketpair()
    with first, second:
        raw = channel.encode_frame({"message": "native observation"})

        def send():
            for byte in raw:
                second.sendall(bytes([byte]))
            second.shutdown(socket.SHUT_WR)

        thread = Thread(target=send)
        thread.start()
        assert channel.receive_frame(first, authority_check=lambda: None) == {
            "message": "native observation"
        }
        thread.join(2)
        assert not thread.is_alive()


@pytest.mark.parametrize(
    "damage",
    ["version", "oversize", "empty", "truncated", "trailing", "json", "duplicate", "array"],
)
def test_bad_frames_fail_closed(damage):
    raw = channel.encode_frame({"ok": True})
    if damage == "version":
        raw = b"XXXXX" + raw[5:]
    if damage == "oversize":
        raw = channel.MAGIC + (channel.MAXIMUM_BYTES + 1).to_bytes(4, "big")
    if damage == "empty":
        raw = channel.MAGIC + bytes(4)
    if damage == "truncated":
        raw = raw[:-1]
    if damage == "trailing":
        raw += b"x"
    if damage == "json":
        raw = channel.MAGIC + (1).to_bytes(4, "big") + b"{"
    if damage == "duplicate":
        payload = b'{"x":1,"x":2}'
        raw = channel.MAGIC + len(payload).to_bytes(4, "big") + payload
    if damage == "array":
        raw = channel.MAGIC + (2).to_bytes(4, "big") + b"[]"
    with pytest.raises(DomainError) as error:
        receive_bytes(raw)
    assert error.value.code == "GUEST_CHANNEL_UNAVAILABLE"


def test_frame_timeout_and_authority_revocation():
    first, second = socket.socketpair()
    with first, second:
        with pytest.raises(DomainError):
            channel.receive_frame(first, authority_check=lambda: None, timeout_seconds=0.01)

        def stop():
            raise DomainError("EMERGENCY_STOP_ACTIVE", "stopped", 423)

        with pytest.raises(DomainError) as error:
            channel.receive_frame(first, authority_check=stop)
        assert error.value.code == "EMERGENCY_STOP_ACTIVE"


def test_frame_output_bound_and_nonfinite_values():
    for value in ({"huge": "x" * channel.MAXIMUM_BYTES}, {"nan": float("nan")}):
        with pytest.raises(DomainError):
            channel.encode_frame(value)


def test_native_transport_has_no_network_fallback(monkeypatch):
    monkeypatch.delattr(socket, "AF_HYPERV", raising=False)
    transport = channel.NativeGuestObservationChannel(
        authority_check=lambda: None, boundary_check=lambda binding: None
    )
    with pytest.raises(DomainError) as error:
        transport.receive({})
    assert error.value.code == "GUEST_CHANNEL_UNAVAILABLE"
