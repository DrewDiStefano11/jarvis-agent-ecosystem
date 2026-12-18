"""Bounded result framing over real sockets; no candidate execution."""

import socket
from threading import Thread

import pytest

from app.core.errors import DomainError
from app.validation_runner import guest_channel as channel
from tests.guest_evidence_testkit import frame_pair


def receive_bytes(raw):
    first, second = frame_pair()
    with first, second:
        second.sendall(raw)
        second.shutdown(socket.SHUT_WR)
        return channel.receive_frame(first, authority_check=lambda: None)


def test_versioned_frame_roundtrip_and_fragmented_delivery():
    first, second = frame_pair()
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
    first, second = frame_pair()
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


@pytest.mark.parametrize("case", ["ready", "expired", "revoked", "partial", "legacy", "uncertain"])
def test_result_connect_only_retries_pre_exchange_refusal(monkeypatch, case):
    from contextlib import nullcontext
    from datetime import UTC, datetime, timedelta
    from types import SimpleNamespace

    attempts = []
    reads = []
    now = [100.0]
    target = ("machine", "service")
    binding = object()

    def connect(addr):
        assert addr == target
        attempts.append(addr)
        if case == "uncertain":
            raise TimeoutError
        if len(attempts) == 1:
            raise ConnectionRefusedError

    def read(*args):
        reads.append(args)
        if case == "partial":
            raise ConnectionRefusedError
        return SimpleNamespace(binding=binding)

    def wait(duration):
        now[0] += duration if case != "expired" else 120

    def guard():
        if attempts and case == "revoked":
            raise PermissionError

    peer = SimpleNamespace(connect=connect, settimeout=lambda t: None, getpeername=lambda: target)
    monkeypatch.setattr(
        channel,
        "socket",
        SimpleNamespace(
            socket=lambda *args: nullcontext(peer), AF_HYPERV=34, SOCK_STREAM=1, HV_PROTOCOL_RAW=1
        ),
    )
    monkeypatch.setattr(channel, "monotonic", lambda: now[0])
    monkeypatch.setattr(channel, "sleep", wait)
    monkeypatch.setattr(channel, "_receive", read)
    monkeypatch.setattr(
        channel, "SignedGuestObservation", SimpleNamespace(model_validate=lambda v: v)
    )
    end = None if case == "legacy" else datetime.now(UTC) + timedelta(seconds=60)
    c = channel.NativeGuestObservationChannel(
        authority_check=guard, boundary_check=lambda b: None, execution_deadline=end
    )
    if case == "ready":
        assert c._receive_once(target, binding, guard).binding is binding
    else:
        with pytest.raises(
            {
                "legacy": DomainError,
                "expired": DomainError,
                "revoked": PermissionError,
                "partial": ConnectionRefusedError,
                "uncertain": TimeoutError,
            }[case]
        ):
            c._receive_once(target, binding, guard)
    assert len(attempts) == (2 if case in {"ready", "partial"} else 1)
    assert len(reads) == int(case in {"ready", "partial"})


@pytest.mark.parametrize(
    "change",
    [
        "none",
        "other_guest",
        "host",
        "receipt",
        "missing",
        "activation",
        "startup",
        "keys",
        "hash",
        "zero",
        "owner",
        "duplicate",
    ],
)
def test_controller_offline_registry_fails_closed(change):
    import json
    from hashlib import sha256
    from uuid import UUID

    from app.models.hyper_v_control import HyperVBinding
    from app.validation_runner.guest_registry import _RECORDS, _decode, _verify_creation

    h = "aaaaaaaa-1234-4234-8234-123456789abc"
    v = "bbbbbbbb-1234-4234-8234-123456789abc"
    binding = HyperVBinding(
        host_identity="protected",
        host_machine_guid=h,
        vm_id=v,
        ownership_digest="a" * 64,
        provisioning_digest="d" * 64,
        capsule_digest="c" * 64,
    )
    record = dict(
        schemaVersion="1.0",
        enrollmentId="guest-" + "f" * 32,
        role="offline-validation",
        hostMachineGuid=h,
        vmId=v,
        vmName="jarvis-validation-" + "c" * 32,
        ownershipDigest="a" * 64,
        parentSha256="b" * 64,
        childSha256="d" * 64,
        cpuCount=2,
        memoryBytes=4 << 30,
        diskBytes=32 << 30,
        records={name: "c" * 64 for name in _RECORDS},
        registeredUtc="2026-12-13T03:59:00Z",
        executionEnabled=False,
        automaticStartEnabled=False,
        productionKeysEnrolled=False,
        additionalSpendingCents=0,
    )
    plan = {
        k: record[k]
        for k in (
            "hostMachineGuid",
            "vmName",
            "ownershipDigest",
            "cpuCount",
            "memoryBytes",
            "diskBytes",
            "additionalSpendingCents",
        )
    }
    plan.update(imageSha256=record["parentSha256"], existingImageLicenseConfirmed=True)
    receipt = dict(
        state="off", ownershipDigest=record["ownershipDigest"], vmId=v, executionEnabled=False
    )
    if change == "receipt":
        receipt["vmId"] = h
    if change == "other_guest":
        record["vmId"] = h
    if change == "owner":
        record["ownershipDigest"] = "7" * 64
    if change == "host":
        record["hostMachineGuid"] = v
    if change == "missing":
        del record["records"]["probe-report-v5.json"]
    if change == "zero":
        record["vmId"] = str(UUID(int=0))
    if change == "activation":
        record["executionEnabled"] = True
    if change == "startup":
        record["automaticStartEnabled"] = True
    if change == "keys":
        record["productionKeysEnrolled"] = True
    raw = json.dumps(record).encode()
    if change == "duplicate":
        raw = raw[:-1] + b',"executionEnabled":false}'
    expected = sha256(raw).hexdigest()
    if change == "hash":
        raw += b" "

    def verify():
        entry = _decode(raw, expected, binding)
        _verify_creation(entry, plan, receipt)
        return entry

    if change == "none":
        assert verify().executionEnabled is False
    else:
        with pytest.raises((ValueError, DomainError)):
            verify()


@pytest.mark.parametrize(
    "case",
    [
        "ok",
        "digest",
        "foreign",
        "disabled",
        "original_disk",
        "spend",
        "foreign_storage",
        "no_storage",
        "versioned",
        "wrong_disk_name",
    ],
)
def test_protected_activation_is_bound_to_original_enrollment(case):
    import json
    from hashlib import sha256
    from types import SimpleNamespace

    from app.validation_runner.guest_registry import _check_activation

    enrollment = SimpleNamespace(enrollmentId="guest-" + "4" * 32, childSha256="1" * 64)
    record = {
        "role": "protected-validation",
        "enrollmentId": enrollment.enrollmentId,
        "enrollmentSha256": "2" * 64,
        "executionEnabled": True,
        "additionalSpendingCents": 0,
        "serviceDiskSha256": "3" * 64,
        "storageSha256": "6" * 64,
    }
    if case == "foreign":
        record["enrollmentId"] = "guest-" + "9" * 32
    if case == "disabled":
        record["executionEnabled"] = False
    if case == "original_disk":
        record["serviceDiskSha256"] = enrollment.childSha256
    if case == "spend":
        record["additionalSpendingCents"] = 1
    if case == "foreign_storage":
        record["storageSha256"] = "7" * 64
    if case == "no_storage":
        del record["storageSha256"]
    if case == "versioned":
        record["serviceDiskName"] = "service-" + "6" * 64 + ".vhdx"
    if case == "wrong_disk_name":
        record["serviceDiskName"] = "service-" + "7" * 64 + ".vhdx"
    raw = json.dumps(record).encode()
    digest = "5" * 64 if case == "digest" else sha256(raw).hexdigest()
    versioned = case in {"versioned", "wrong_disk_name"}
    if case in {"ok", "versioned"}:
        _check_activation(
            raw, digest, "2" * 64, enrollment, storage_digest="6" * 64, versioned=versioned
        )
    else:
        with pytest.raises(DomainError) as error:
            _check_activation(
                raw, digest, "2" * 64, enrollment, storage_digest="6" * 64, versioned=versioned
            )
        assert error.value.code == "HYPERV_ACTIVATION_UNAVAILABLE"


@pytest.mark.parametrize("case", ["ok", "uncertain", "running", "revoked"])
def test_enrolled_media_lifetime_excludes_uncertain_detach(case, monkeypatch):
    from contextlib import contextmanager
    from types import SimpleNamespace

    from app.validation_journal.native_delivery import NativeDeliveryJournal
    from app.validation_runner import guest_registry as registry
    from app.validation_runner import media

    effects = object.__new__(NativeDeliveryJournal)
    effects.prepare = lambda *a: "intent"
    log = []

    @contextmanager
    def pin(*a, **kw):
        log.append("pin")
        try:
            yield "offline"
        finally:
            log.append("release")

    monkeypatch.setattr(registry, "pinned_offline_vm", pin)
    monkeypatch.setattr(media, "pinned_source_media", pin)

    def authority():
        if case == "revoked" and "bound" in log:
            raise PermissionError

    adapter = SimpleNamespace(
        inspect=lambda b: SimpleNamespace(state="running" if case == "running" else "off")
    )
    delivery = media.NativeMediaDelivery(
        adapter, root="protected", authority_check=lambda *a: None, durable_effect=effects
    )
    delivery.attach = lambda *a, **kw: log.append("attach")
    delivery.detach = lambda *a, **kw: log.append("detach")

    def run():
        with registry.enrolled_source_session(
            "registry",
            "a" * 64,
            delivery,
            SimpleNamespace(binding="vm"),
            "capsule",
            "plan",
            image_digest="d" * 64,
            image_byte_count=65536,
            authority_check=authority,
        ) as pair:
            assert pair == ("offline", "intent")
            log.append("bound")
            if case == "uncertain":
                raise OSError

    if case == "ok":
        run()
    else:
        with pytest.raises(
            {"uncertain": OSError, "running": DomainError, "revoked": PermissionError}[case]
        ):
            run()
    assert log == ["pin", "pin", "attach", "bound"] + (["detach"] if case == "ok" else []) + [
        "release",
        "release",
    ]
