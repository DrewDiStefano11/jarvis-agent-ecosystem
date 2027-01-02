"""Fixed family descriptions and non-bypassable execution denial."""

import os
from pathlib import Path

import pytest

from app.core.errors import DomainError
from app.development_validation.evidence import build_execution_plan
from app.development_validation.planner import digest
from app.models.development_validation import CodeState, FileChange
from app.models.validation_runner import RunnerAvailability
from app.validation_runner.catalog import (
    DisabledValidationRunner,
    describe_invocations,
    verify_invocations,
)
from tests.guest_evidence_testkit import frame_pair


def test_capsule_embeds_approved_plan_without_changing_legacy_payload(isolation_bundle):
    from app.validation_runner.isolation import build_capsule

    plan, owner, capsule, _ = isolation_bundle
    legacy = capsule.model_dump(mode="json")
    assert "execution_plan" not in legacy
    enriched = build_capsule(
        plan,
        owner=owner,
        journal_digest=capsule.journal_digest,
        native_inventory_digest=capsule.inventory_digest,
        files=capsule.files,
        include_execution_plan=True,
    )
    assert enriched.execution_plan == plan
    assert enriched.execution_plan_hash == capsule.execution_plan_hash
    assert enriched.capsule_digest != capsule.capsule_digest
    assert capsule.model_dump(mode="json") == legacy


@pytest.mark.parametrize("via_service", [False, True])
def test_media_context_reaches_existing_authenticated_executor(
    isolation_bundle, tmp_path, monkeypatch, via_service
):
    from datetime import UTC, datetime, timedelta

    from app.validation_runner import guest_command as guest
    from app.validation_runner import source_transfer as transfer
    from app.validation_runner.guest_evidence import GuestEvidenceCollector
    from app.validation_runner.guest_systemd import ProtectedGuestExecutor
    from app.validation_runner.isolation import build_capsule
    from app.validation_runner.media import build_source_media
    from tests.guest_evidence_testkit import binding, observations

    plan, owner, legacy, content = isolation_bundle
    capsule = build_capsule(
        plan,
        owner=owner,
        journal_digest=legacy.journal_digest,
        native_inventory_digest=legacy.inventory_digest,
        files=legacy.files,
        include_execution_plan=True,
    )
    selected = describe_invocations(plan)[0]
    expected = binding(plan, owner, capsule, selected)
    command = guest.seal_command(
        expected,
        key_id="host",
        key_provider=lambda: b"h" * 32,
        authority_check=lambda: None,
        execution_deadline=datetime.now(UTC) + timedelta(seconds=30),
    )
    payload = transfer.freeze_payload(
        capsule,
        [(capsule.files[0].path, capsule.files[0].mode, content)],
        authority_check=lambda: None,
    )
    medium = build_source_media(capsule, payload, authority_check=lambda: None)
    executor = object.__new__(ProtectedGuestExecutor)
    executor.source = tmp_path / "fixed-operator-source"
    executor.guard = lambda: None
    calls = []

    def imported(root, actual_capsule, actual_payload, *, authority_check):
        authority_check()
        assert root == executor.source and actual_capsule == capsule and actual_payload == payload
        calls.append("import")

    def execute(*args, **kwargs):
        assert calls == ["import"] and args[:2] == (plan, capsule)
        assert kwargs["execution_deadline"] == command.execution_deadline
        calls.append("execute")
        return {"observations": observations(owner, expected["command_run_id"], selected)}

    monkeypatch.setattr(transfer, "ensure_linux_guest_source", imported, raising=False)
    executor.execute = execute
    if via_service:
        import json

        from app.validation_runner import guest_service as service

        metadata = dict(binding=expected, command_key_id="host", observation_key_id="guest")
        enrolled = service._decode(
            json.dumps(metadata).encode(), b"h" * 32, b"g" * 32, expected["boot_id"], b"p" * 32
        )
        published = []
        monkeypatch.setattr(service, "_load", lambda: enrolled)
        monkeypatch.setattr(service, "receive_guest_command", lambda **kw: command)
        monkeypatch.setattr(
            service, "publish_guest_observation", lambda value, **kw: published.append(value)
        )
        service.serve_once(
            medium, executor=executor, authority_check=lambda: None, binding_check=lambda b: None
        )
        (signed,) = published
    else:
        signed = guest.execute_source_media_command(
            command,
            medium,
            executor=executor,
            enrollment_id=expected["enrollment_id"],
            vm_id=expected["vm_id"],
            boot_id=expected["boot_id"],
            host_keys={("fixture-enrollment", "host"): b"h" * 32},
            authority_check=lambda: None,
            binding_check=lambda checked: None,
            result_key_id="guest",
            result_key_provider=lambda: b"g" * 32,
        )
    collector = GuestEvidenceCollector(
        collector_id="host",
        key_id="host-receipt",
        key_provider=lambda: b"r" * 32,
        guest_keys={("fixture-enrollment", "guest"): b"g" * 32},
        boundary_check=lambda checked: None,
        authority_check=lambda: None,
    )
    collector.authenticate(signed, binding=expected, plan=plan, capsule=capsule)
    assert calls == ["import", "execute"]


@pytest.mark.skipif(
    __import__("sys").platform != "linux", reason="native Linux read-only source verification"
)
@pytest.mark.parametrize("attack", ["none", "extra", "mode", "content", "link"])
def test_native_readonly_guest_source_reverification(isolation_bundle, tmp_path, attack):
    import os
    from contextlib import ExitStack

    from app.tool_execution.filesystem import open_directory
    from app.validation_runner.source_transfer import _verify_guest_tree

    _, _, capsule, content = isolation_bundle
    source = tmp_path / "source"
    file = source / capsule.files[0].path
    file.parent.mkdir(parents=True)
    file.write_bytes(content if attack != "content" else b"altered")
    file.chmod(0o644 if attack == "mode" else 0o444)
    if attack == "extra":
        (source / "unexpected").write_bytes(b"extra")
    if attack == "link":
        file.unlink()
        file.symlink_to(tmp_path / "outside")
    directories = [source, *[path for path in source.rglob("*") if path.is_dir()]]
    for directory in directories:
        directory.chmod(0o555)
    try:
        with ExitStack() as stack:
            root = open_directory(stack, source, internal=True)
            if attack == "none":
                assert (
                    _verify_guest_tree(
                        root, capsule, owner_uid=os.geteuid(), authority_check=lambda: None
                    )
                    == capsule.capsule_digest
                )
            else:
                with pytest.raises((ValueError, DomainError, OSError)):
                    _verify_guest_tree(
                        root, capsule, owner_uid=os.geteuid(), authority_check=lambda: None
                    )
    finally:
        for directory in directories:
            directory.chmod(0o700)


@pytest.mark.parametrize(
    "attack",
    [
        "none",
        "signature",
        "enrollment",
        "vm",
        "boot",
        "capsule",
        "plan",
        "source",
        "trailing",
        "legacy",
    ],
)
def test_authenticated_guest_context_comes_from_fixed_media(isolation_bundle, attack):
    from datetime import UTC, datetime, timedelta

    from app.validation_runner import guest_command as guest
    from app.validation_runner.isolation import build_capsule
    from app.validation_runner.media import DATA_SECTOR, SECTOR, build_source_media
    from app.validation_runner.source_transfer import freeze_payload
    from tests.guest_evidence_testkit import binding

    plan, owner, legacy, content = isolation_bundle
    capsule = build_capsule(
        plan,
        owner=owner,
        journal_digest=legacy.journal_digest,
        native_inventory_digest=legacy.inventory_digest,
        files=legacy.files,
        include_execution_plan=attack != "legacy",
    )
    selected = describe_invocations(plan)[0]
    expected = binding(plan, owner, capsule, selected)
    if attack in {"capsule", "plan"}:
        expected["capsule_digest" if attack == "capsule" else "execution_plan_hash"] = "f" * 64
    command = guest.seal_command(
        expected,
        key_id="host",
        key_provider=lambda: b"h" * 32,
        authority_check=lambda: None,
        execution_deadline=datetime.now(UTC) + timedelta(seconds=30),
    ).model_dump(mode="json")
    if attack == "signature":
        command["authentication_tag"] = "0" * 64
    payload = freeze_payload(
        capsule,
        [(capsule.files[0].path, capsule.files[0].mode, content)],
        authority_check=lambda: None,
    )
    medium = build_source_media(capsule, payload, authority_check=lambda: None)
    if attack == "source":
        damaged = bytearray(medium)
        damaged[DATA_SECTOR * SECTOR + len(payload) - 1] ^= 1
        medium = bytes(damaged)
    if attack == "trailing":
        medium += b"x"
    identity = dict(
        enrollment_id=expected["enrollment_id"],
        vm_id=expected["vm_id"],
        boot_id=expected["boot_id"],
    )
    if attack == "enrollment":
        identity["enrollment_id"] = "other-enrollment"
    if attack in {"vm", "boot"}:
        identity[attack + "_id"] = "bbbbbbbb-1234-1234-1234-123456789abc"
    arguments = dict(
        **identity,
        host_keys={("fixture-enrollment", "host"): b"h" * 32},
        authority_check=lambda: None,
        binding_check=lambda checked: None,
    )
    if attack == "none":
        checked, decoded, actual_payload = guest.receive_guest_execution_context(
            command, medium, **arguments
        )
        assert checked.binding.capsule_digest == decoded.capsule_digest
        assert decoded == capsule and decoded.execution_plan == plan and actual_payload == payload
    else:
        with pytest.raises((DomainError, ValueError)):
            guest.receive_guest_execution_context(command, medium, **arguments)


def test_guest_execution_deadline_caps_monotonic_budget_and_refuses_unknown(monkeypatch):
    from datetime import UTC, datetime, timedelta
    from types import SimpleNamespace

    from app.validation_runner import guest_systemd as guest

    now = datetime.now(UTC)
    monkeypatch.setattr(guest, "datetime", SimpleNamespace(now=lambda zone: now))
    monkeypatch.setattr(guest, "monotonic", lambda: 100)
    assert guest.execution_budget_deadline(now + timedelta(seconds=3), 900) == 103
    assert guest.execution_budget_deadline(now + timedelta(seconds=30), 2) == 102
    for value in (None, now, now - timedelta(seconds=1), now.replace(tzinfo=None)):
        with pytest.raises(DomainError):
            guest.execution_budget_deadline(value, 900)


@pytest.mark.parametrize("delay", [2, 8])
def test_native_guest_control_rechecks_expiry_after_authorization(tmp_path, monkeypatch, delay):
    from types import SimpleNamespace

    from app.validation_runner import guest_systemd as guest

    clock, calls = [100], []
    monkeypatch.setattr(guest, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(guest.os, "geteuid", lambda: 0, raising=False)
    monkeypatch.setattr(guest, "monotonic", lambda: clock[0])

    def command_guard(arguments):
        calls.append("authorization")
        clock[0] = 100 + delay

    def no_image(*args):
        raise AssertionError("kernel runtime must fit before touching executable image")

    monkeypatch.setattr(guest, "pinned_image", no_image)

    control = guest.NativeSystemdControl(
        systemd_run=tmp_path / "run",
        systemd_run_digest="a" * 64,
        systemctl=tmp_path / "ctl",
        systemctl_digest="b" * 64,
        authority_check=lambda: None,
        cleanup_authority_check=lambda _: None,
        command_authority_check=command_guard,
    )
    with pytest.raises(DomainError):
        # Second case is still live, but an old 10s RuntimeMaxSec would outlive it.
        control.invoke(
            "run",
            ["--property=RuntimeMaxSec=" + ("1" if delay == 2 else "10")],
            execution_deadline=101 if delay == 2 else 110,
        )
    assert calls == ["authorization"]


def test_legacy_signed_command_cannot_execute_without_native_deadline(isolation_bundle):
    from app.validation_runner.guest_command import execute_command, seal_command
    from app.validation_runner.guest_systemd import ProtectedGuestExecutor
    from tests.guest_evidence_testkit import binding

    plan, owner, capsule, _ = isolation_bundle
    expected = binding(plan, owner, capsule, describe_invocations(plan)[0])
    command = seal_command(
        expected, key_id="host", key_provider=lambda: b"h" * 32, authority_check=lambda: None
    )
    executor = object.__new__(ProtectedGuestExecutor)
    with pytest.raises(DomainError):
        execute_command(
            command,
            executor=executor,
            binding=expected,
            plan=plan,
            capsule=capsule,
            host_keys={("fixture-enrollment", "host"): b"h" * 32},
            authority_check=lambda: None,
            binding_check=lambda checked: None,
            result_key_id="guest",
            result_key_provider=lambda: b"g" * 32,
        )


def test_native_guest_control_keeps_expiry_guard_after_process_started(tmp_path, monkeypatch):
    import io
    from contextlib import contextmanager
    from types import SimpleNamespace

    from app.validation_runner import guest_systemd as guest

    clock, observations = [100], []
    monkeypatch.setattr(guest, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(guest.os, "geteuid", lambda: 0, raising=False)
    monkeypatch.setattr(guest, "monotonic", lambda: clock[0])

    @contextmanager
    def image(*args):
        yield "native-image-fixture"

    @contextmanager
    def process(argv, *, authority_check, **kwargs):
        assert "--property=RuntimeMaxSec=9" in argv
        authority_check()  # Physical launch fence while original9s fits remaining10s.

        def poll():
            clock[0] = 105
            observations.append("poll")
            return None if len(observations) == 1 else 0

        yield SimpleNamespace(stdout=io.BytesIO(), stderr=io.BytesIO(), returncode=0, poll=poll)

    monkeypatch.setattr(guest, "pinned_image", image)
    monkeypatch.setattr(guest, "limited_process", process)
    control = guest.NativeSystemdControl(
        systemd_run=tmp_path / "run",
        systemd_run_digest="a" * 64,
        systemctl=tmp_path / "ctl",
        systemctl_digest="b" * 64,
        authority_check=lambda: None,
        cleanup_authority_check=lambda _: None,
        command_authority_check=lambda args: None,
    )
    assert control.invoke("run", ["--property=RuntimeMaxSec=9"], execution_deadline=110) == b""
    assert len(observations) == 2


@pytest.mark.parametrize("phase", ["source", "claim"])
def test_guest_setup_expiry_prevents_first_unit(isolation_bundle, monkeypatch, phase):
    from datetime import UTC, datetime, timedelta
    from pathlib import PurePosixPath
    from types import SimpleNamespace

    from app.validation_runner import guest_systemd as guest

    plan, owner, capsule, _ = isolation_bundle
    now, elapsed, calls = datetime.now(UTC), [0], []
    monkeypatch.setattr(guest, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(guest.os, "geteuid", lambda: 0, raising=False)
    monkeypatch.setattr(guest, "monotonic", lambda: 100 + elapsed[0])
    monkeypatch.setattr(
        guest, "datetime", SimpleNamespace(now=lambda zone: now + timedelta(seconds=elapsed[0]))
    )
    executor = object.__new__(guest.ProtectedGuestExecutor)
    executor.rootfs, executor.source, executor.spool = map(
        PurePosixPath, ("/rootfs", "/source", "/spool")
    )
    executor.limits = SimpleNamespace(wall_seconds=30, output_bytes=65536)
    executor.guard = lambda: None

    def source(*args):
        if phase == "source":
            elapsed[0] = 2

    def claim(*args, **kwargs):
        if phase == "claim":
            elapsed[0] = 2
        kwargs["authority_check"]()

    executor.source_check = source
    monkeypatch.setattr(guest, "verify_linux_guest_source", lambda *args, **kwargs: None)
    executor.claim = lambda *args: calls.append("authority")
    executor._run = lambda *args: calls.append("launch")
    monkeypatch.setattr(guest, "claim_execution_once", claim)
    with pytest.raises(DomainError):
        executor.execute(
            plan,
            capsule,
            owner,
            "command",
            "backend_ruff",
            execution_deadline=now + timedelta(seconds=1),
        )
    assert not calls


@pytest.mark.parametrize(
    "attack", ["none", "tag", "boot", "expired", "future", "key", "stop", "deadline"]
)
def test_original_host_command_signature_and_binding(isolation_bundle, attack):
    from datetime import UTC, datetime, timedelta

    from app.models.guest_observation import GuestCommandBinding
    from app.validation_runner.guest_command import authenticate_command, seal_command
    from tests.guest_evidence_testkit import binding

    plan, owner, capsule, _ = isolation_bundle
    selected = describe_invocations(plan)[0]
    expected = GuestCommandBinding(**binding(plan, owner, capsule, selected))
    now = datetime.now(UTC)
    issued = now - timedelta(seconds=60) if attack == "expired" else now
    if attack == "future":
        issued += timedelta(seconds=60)
    message = seal_command(
        expected,
        key_id="host-command",
        key_provider=lambda: b"h" * 32,
        authority_check=lambda: None,
        now=issued,
    ).model_dump(mode="json")
    assert "execution_deadline" not in message  # Legacy signed history is byte-compatible.
    if attack == "tag":
        message["authentication_tag"] = "0" * 64
    if attack == "boot":
        message["binding"]["boot_id"] = "bbbbbbbb-1234-1234-1234-123456789abc"
    if attack == "deadline":
        message["execution_deadline"] = (now + timedelta(seconds=60)).isoformat()

    def guard():
        if attack == "stop":
            raise DomainError("EMERGENCY_STOP_ACTIVE", "stop", 423)

    arguments = dict(
        binding=expected,
        plan=plan,
        capsule=capsule,
        host_keys={
            (expected.enrollment_id, "host-command"): b"x" * 32 if attack == "key" else b"h" * 32
        },
        authority_check=guard,
        binding_check=lambda checked: None,
        now=now,
    )
    if attack == "none":
        assert authenticate_command(message, **arguments).binding == expected
    else:
        with pytest.raises(DomainError):
            authenticate_command(message, **arguments)


@pytest.mark.parametrize(
    "attack", ["none", "peer", "wildcard", "stop", "slow", "expired", "interrupted"]
)
def test_native_host_command_uses_fixed_concrete_vm(isolation_bundle, monkeypatch, attack):
    import socket
    from types import SimpleNamespace

    from app.validation_runner import guest_command as native
    from app.validation_runner.guest_channel import receive_frame
    from tests.guest_evidence_testkit import binding

    plan, owner, capsule, _ = isolation_bundle
    expected = binding(plan, owner, capsule, describe_invocations(plan)[0])
    if attack == "wildcard":
        expected["vm_id"] = "00000000-0000-0000-0000-000000000000"
    command = native.seal_command(
        expected, key_id="host", key_provider=lambda: b"h" * 32, authority_check=lambda: None
    )
    first, second = frame_pair()
    from datetime import UTC, datetime, timedelta

    from app.validation_runner import guest_channel

    calls = []
    hardware = []
    started = datetime.now(UTC)
    elapsed = 0

    class Clock(datetime):
        @classmethod
        def now(cls, tz):
            assert tz is UTC
            return started + timedelta(seconds=elapsed)

    def authority():
        nonlocal elapsed
        hardware.append(elapsed)
        if attack in {"slow", "expired"}:
            elapsed += 16 if attack == "expired" else 4

    monkeypatch.setattr(guest_channel, "monotonic", lambda: elapsed)
    monkeypatch.setattr(native, "datetime", Clock)
    target = (expected["vm_id"], native.SERVICE_ID)

    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            first.close()

        def settimeout(self, seconds):
            first.settimeout(seconds)

        def connect(self, address):
            calls.append(address)

        def getpeername(self):
            return ("foreign", native.SERVICE_ID) if attack == "peer" else target

        def send(self, raw):
            return first.send(raw)

        def shutdown(self, how):
            first.shutdown(how)

    def guard():
        if attack == "stop" or (attack == "interrupted" and calls):
            raise DomainError("EMERGENCY_STOP_ACTIVE", "stop", 423)

    with first, second:
        monkeypatch.setattr(native, "os", SimpleNamespace(name="nt"))
        monkeypatch.setattr(socket, "AF_HYPERV", 34, raising=False)
        monkeypatch.setattr(socket, "HV_PROTOCOL_RAW", 1, raising=False)

        def create(family, kind, protocol):
            assert (family, kind, protocol) == (34, socket.SOCK_STREAM, 1)
            return Connection()

        monkeypatch.setattr(socket, "socket", create)
        channel = native.NativeGuestCommandChannel(
            authority_check=guard, boundary_check=lambda checked: None
        )
        if attack in {"none", "slow"}:
            channel.send(command, authority_check=authority)
            assert receive_frame(second, authority_check=lambda: None) == command.model_dump(
                mode="json"
            )
        else:
            with pytest.raises(DomainError):
                channel.send(command, authority_check=authority)
        if attack == "slow":
            assert hardware == [0]
        assert calls == ([] if attack in {"wildcard", "stop", "expired"} else [target])


@pytest.mark.parametrize("foreign", [False, True])
def test_root_guest_command_listener_accepts_host_only(isolation_bundle, monkeypatch, foreign):
    import socket
    from types import SimpleNamespace

    from app.validation_runner import guest_command as native
    from app.validation_runner.guest_channel import encode_frame
    from tests.guest_evidence_testkit import binding

    plan, owner, capsule, _ = isolation_bundle
    command = native.seal_command(
        binding(plan, owner, capsule, describe_invocations(plan)[0]),
        key_id="host",
        key_provider=lambda: b"h" * 32,
        authority_check=lambda: None,
    )
    first, second = frame_pair()
    addresses = []

    class Listener:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def bind(self, address):
            addresses.append(address)

        def listen(self, backlog):
            assert backlog == 1

        def settimeout(self, timeout):
            assert 0 < timeout <= 0.1

        def accept(self):
            return first, (99 if foreign else 2, 3000)

    with first, second:
        second.sendall(encode_frame(command.model_dump(mode="json")))
        second.shutdown(socket.SHUT_WR)
        monkeypatch.setattr(native, "os", SimpleNamespace(geteuid=lambda: 0))
        monkeypatch.setattr(native, "sys", SimpleNamespace(platform="linux"))
        for name, value in (
            ("AF_VSOCK", 40),
            ("VMADDR_CID_ANY", 0xFFFFFFFF),
            ("VMADDR_CID_HOST", 2),
        ):
            monkeypatch.setattr(socket, name, value, raising=False)
        monkeypatch.setattr(socket, "socket", lambda family, kind, protocol: Listener())
        if foreign:
            with pytest.raises(DomainError):
                native.receive_guest_command(authority_check=lambda: None)
        else:
            assert native.receive_guest_command(authority_check=lambda: None) == command
        assert addresses == [(0xFFFFFFFF, 19031)]


@pytest.mark.parametrize(
    "attack",
    [
        "signature",
        "unsigned_resource",
        "boot",
        "vm",
        "owner",
        "started",
        "command",
        "invocation_digest",
        "missing",
        "reordered",
        "duplicate",
        "populated",
        "output",
        "outcome",
    ],
)
def test_authenticated_guest_observations_reject_tamper_and_wrong_lineage(isolation_bundle, attack):
    from copy import deepcopy
    from datetime import UTC, datetime, timedelta

    from app.validation_runner.guest_evidence import GuestEvidenceCollector, seal_observations
    from tests.guest_evidence_testkit import binding, observations

    plan, owner, capsule, _ = isolation_bundle
    selected = describe_invocations(plan)[0]
    expected = binding(plan, owner, capsule, selected)
    changed = deepcopy(expected)
    observed = list(observations(owner, expected["command_run_id"], selected))
    if attack in {"boot", "vm"}:
        changed[attack + "_id"] = "bbbbbbbb-1234-1234-1234-123456789abc"
    elif attack == "owner":
        changed["owner"]["lease_fingerprint"] = "f" * 64
    elif attack in {"started", "invocation_digest"}:
        changed["started_digest" if attack == "started" else attack] = "f" * 64
    elif attack == "command":
        changed["command_run_id"] = "foreign"
    elif attack == "missing":
        observed.pop()
    elif attack == "reordered":
        observed.reverse()
    elif attack == "duplicate":
        observed[1] = observed[0]
    elif attack == "populated":
        observed[0]["populated"] = 1
    elif attack == "output":
        observed[0]["output_bytes"] = selected.command.output_limit_bytes
    signed = seal_observations(
        changed,
        observed,
        key_id="guest-key",
        key_provider=lambda: b"g" * 32,
        authority_check=lambda: None,
    ).model_dump(mode="json")
    if attack == "signature":
        signed["authentication_tag"] = "0" * 64
    elif attack == "unsigned_resource":
        signed["observations"][0]["peak_memory_bytes"] += 1
    elif attack == "outcome":
        signed["outcome"] = "passed"

    def no_host_key_read():
        raise AssertionError("invalid observations must never reach receipt signing")

    collector = GuestEvidenceCollector(
        collector_id="fixture",
        key_id="host-key",
        key_provider=no_host_key_read,
        guest_keys={("fixture-enrollment", "guest-key"): b"g" * 32},
        boundary_check=lambda checked: None,
        authority_check=lambda: None,
    )
    now = datetime.now(UTC)
    with pytest.raises(DomainError, match="reconciliation"):
        collector.capture(
            signed,
            binding=expected,
            plan=plan,
            capsule=capsule,
            started_at=now - timedelta(seconds=1),
            finished_at=now,
        )


@pytest.mark.parametrize(
    "change,outcome",
    [
        ({"exit_code": 7, "native_result": "exit-code"}, "failed"),
        ({"exit_code": None, "native_result": "signal"}, "unmeasured"),
        ({"native_result": "exit-code"}, "unmeasured"),
        ({"oom_kill": 1}, "unmeasured"),
        ({"process_limit_events": 1}, "unmeasured"),
        ({"peak_memory_bytes": 2147483649}, "failed"),
        (
            {"exit_code": None, "native_result": "oom-kill", "peak_memory_bytes": 2147483649},
            "failed",
        ),
    ],
)
def test_authenticated_guest_outcome_uses_native_exit_and_resources(
    isolation_bundle, change, outcome
):
    from datetime import UTC, datetime, timedelta

    from app.validation_runner.guest_evidence import GuestEvidenceCollector, seal_observations
    from tests.guest_evidence_testkit import binding, observations

    plan, owner, capsule, _ = isolation_bundle
    selected = describe_invocations(plan)[0]
    expected = binding(plan, owner, capsule, selected)
    observed = list(observations(owner, expected["command_run_id"], selected))
    observed[0].update(change)
    signed = seal_observations(
        expected,
        observed,
        key_id="guest-key",
        key_provider=lambda: b"g" * 32,
        authority_check=lambda: None,
    )
    collector = GuestEvidenceCollector(
        collector_id="fixture",
        key_id="host-key",
        key_provider=lambda: b"h" * 32,
        guest_keys={("fixture-enrollment", "guest-key"): b"g" * 32},
        boundary_check=lambda checked: None,
        authority_check=lambda: None,
    )
    now = datetime.now(UTC)
    result = collector.capture(
        signed,
        binding=expected,
        plan=plan,
        capsule=capsule,
        started_at=now - timedelta(seconds=1),
        finished_at=now,
    )
    assert result.measurement.outcome == outcome
    if change.get("exit_code", 0) is None:
        assert result.measurement.exit_code is None


def test_native_guest_authenticated_path_requires_exact_original_command(isolation_bundle):
    from datetime import UTC, datetime, timedelta

    from app.validation_runner.guest_evidence import GuestEvidenceCollector
    from app.validation_runner.guest_systemd import ProtectedGuestExecutor
    from tests.guest_evidence_testkit import binding, observations

    plan, owner, capsule, _ = isolation_bundle
    selected = describe_invocations(plan)[0]
    expected = binding(plan, owner, capsule, selected)
    executor = object.__new__(ProtectedGuestExecutor)
    calls = []
    executor.guard = lambda: calls.append("authority")

    deadline = datetime.now(UTC) + timedelta(seconds=30)

    def execute(*args, **kwargs):
        assert kwargs["execution_deadline"] == deadline
        calls.append("execute")
        return {"observations": observations(owner, expected["command_run_id"], selected)}

    executor.execute = execute
    signed = executor.execute_authenticated(
        plan,
        capsule,
        owner,
        expected["command_run_id"],
        selected.gate,
        binding=expected,
        key_id="guest-key",
        key_provider=lambda: b"g" * 32,
        binding_check=lambda checked: calls.append("binding"),
        execution_deadline=deadline,
    )
    collector = GuestEvidenceCollector(
        collector_id="fixture",
        key_id="host-key",
        key_provider=lambda: b"h" * 32,
        guest_keys={("fixture-enrollment", "guest-key"): b"g" * 32},
        boundary_check=lambda checked: None,
        authority_check=lambda: None,
    )
    collector.authenticate(signed, binding=expected, plan=plan, capsule=capsule)
    assert calls.count("execute") == 1
    with pytest.raises(DomainError):
        executor.execute_authenticated(
            plan,
            capsule,
            owner,
            "foreign",
            selected.gate,
            binding=expected,
            key_id="guest-key",
            key_provider=lambda: b"g" * 32,
            binding_check=lambda checked: None,
        )
    assert calls.count("execute") == 1


def test_authenticated_guest_measurement_consumes_exact_native_observations(isolation_bundle):
    from datetime import UTC, datetime, timedelta

    from app.development_validation.evidence import ReceiptVerifier
    from app.validation_runner.guest_evidence import GuestEvidenceCollector, seal_observations

    plan, owner, capsule, _ = isolation_bundle
    selected = describe_invocations(plan)[0]
    binding = dict(
        enrollment_id="fixture-enrollment",
        vm_id="12345678-1234-1234-1234-123456789abc",
        boot_id="aaaaaaaa-1234-1234-1234-123456789abc",
        owner=owner.model_dump(mode="json"),
        journal_id="journal-fixture",
        started_digest="a" * 64,
        capsule_digest=capsule.capsule_digest,
        execution_plan_hash=plan.execution_plan_hash,
        command_run_id="command-fixture",
        gate=selected.gate,
        invocation_digest=selected.invocation_digest,
    )
    from tests.guest_evidence_testkit import observations

    guards = []

    def guard():
        guards.append(True)

    signed = seal_observations(
        binding,
        observations(owner, binding["command_run_id"], selected),
        key_id="guest-key",
        key_provider=lambda: b"g" * 32,
        authority_check=guard,
    )
    collector = GuestEvidenceCollector(
        collector_id="fixture",
        key_id="host-key",
        key_provider=lambda: b"h" * 32,
        guest_keys={("fixture-enrollment", "guest-key"): b"g" * 32},
        boundary_check=lambda checked: guards.append(checked),
        authority_check=guard,
    )
    started = datetime.now(UTC) - timedelta(seconds=1)
    receipt = collector.capture(
        signed,
        binding=binding,
        plan=plan,
        capsule=capsule,
        started_at=started,
        finished_at=started + timedelta(seconds=1),
    )
    measurement = ReceiptVerifier({("fixture", "host-key"): b"h" * 32}).verify(receipt)
    assert measurement.outcome == "passed" and measurement.exit_code == 0
    assert measurement.resources.cpu_time_ms == len(selected.invocations) * 5
    assert measurement.resources.peak_memory_bytes == 4096
    assert measurement.output_bytes == len(selected.invocations) * 2
    assert measurement.task_id == owner.task_id
    assert len(guards) >= 6


@pytest.fixture
def isolation_bundle():
    from hashlib import sha256

    from app.models.validation_isolation import CapsuleFile
    from app.models.validation_journal import JournalOwner
    from app.validation_runner.isolation import build_capsule

    content = b"value = 1\n"
    file = CapsuleFile(
        path="apps/api/app/example.py",
        mode="100644",
        content_digest=sha256(content).hexdigest(),
        byte_count=len(content),
    )
    state = CodeState(
        repository_identity="github.com/example/jarvis",
        head_sha="a" * 40,
        base_sha="b" * 40,
        changes=(
            FileChange(
                path=file.path,
                before_hash=None,
                before_mode=None,
                after_hash=file.content_digest,
                after_mode=file.mode,
            ),
        ),
    )
    expected = build_execution_plan(state)
    owner = JournalOwner(
        workspace_id="workspace",
        task_id="task",
        runtime_run_id="run",
        attempt_id="attempt",
        worker_id="worker",
        approval_id="approval",
        lease_fingerprint="d" * 64,
    )
    inventory = digest([file.model_dump(mode="json")])
    capsule = build_capsule(
        expected,
        owner=owner,
        journal_digest="e" * 64,
        native_inventory_digest=inventory,
        files=[file],
    )
    return expected, owner, capsule, content


def test_source_payload_roundtrip_and_noncanonical_order(isolation_bundle):
    from app.validation_runner.source_transfer import freeze_payload, receive_payload

    _, _, capsule, content = isolation_bundle
    calls = []

    def guard():
        calls.append("guard")

    records = [(capsule.files[0].path, "100644", content)]
    payload = freeze_payload(capsule, records, authority_check=guard)
    assert type(payload) is bytes
    assert receive_payload(capsule, payload, authority_check=guard) == tuple(records)
    assert len(calls) >= 6


@pytest.mark.parametrize("damage", [None, "boot", "path", "extra", "content", "extent", "padding"])
def test_optical_source_media_fixed_filesystem_and_integrity(isolation_bundle, damage):
    from app.validation_runner.media import (
        DATA_SECTOR,
        SECTOR,
        build_source_media,
        receive_source_media,
    )
    from app.validation_runner.source_transfer import freeze_payload

    _, _, capsule, content = isolation_bundle
    payload = freeze_payload(
        capsule, [(capsule.files[0].path, "100644", content)], authority_check=lambda: None
    )
    medium = build_source_media(capsule, payload, authority_check=lambda: None)
    assert medium[16 * SECTOR : 16 * SECTOR + 7] == b"\x01CD001\x01"
    assert medium[17 * SECTOR : 17 * SECTOR + 7] == b"\xffCD001\x01"
    if damage is None:
        assert receive_source_media(capsule, medium, authority_check=lambda: None) == payload
        assert len(medium) % SECTOR == 0
        return
    data = bytearray(medium)
    if damage == "boot":
        data[16 * SECTOR] = 0
    elif damage == "path":
        data[20 * SECTOR + 68 + 33] = ord("/")
    elif damage == "extra":
        data += b"\0" * SECTOR
    elif damage == "extent":
        data[20 * SECTOR + 68 + 2] = 0
    elif damage == "content":
        data[DATA_SECTOR * SECTOR + len(payload) - 1] ^= 1
    else:
        data[-1] = 1
    with pytest.raises(ValueError):
        receive_source_media(capsule, bytes(data), authority_check=lambda: None)


def test_watchdog_reopens_capsule_from_authenticated_media(isolation_bundle, monkeypatch):
    from contextlib import contextmanager
    from hashlib import sha256
    from types import SimpleNamespace

    from app.validation_runner import media
    from app.validation_runner.source_transfer import freeze_payload

    _, _, capsule, content = isolation_bundle

    def guard():
        return None

    payload = freeze_payload(
        capsule, [(capsule.files[0].path, "100644", content)], authority_check=guard
    )
    image = media.build_source_media(capsule, payload, authority_check=guard)
    intent = SimpleNamespace(
        registration=object(),
        image_digest=sha256(image).hexdigest(),
        image_byte_count=len(image),
        capsule_digest=capsule.capsule_digest,
    )

    @contextmanager
    def pin(root, registration, digest, size, authority_check):
        assert root == "protected-root" and registration is intent.registration
        assert (digest, size) == (intent.image_digest, len(image))
        assert authority_check is guard
        yield "source.iso", image

    monkeypatch.setattr(media, "_pinned_registered_image", pin)
    assert media.reopen_source_capsule("protected-root", intent, authority_check=guard) == capsule
    intent.capsule_digest = "0" * 64
    with pytest.raises(ValueError, match="CAPSULE_CONTEXT_BINDING_MISMATCH"):
        media.reopen_source_capsule("protected-root", intent, authority_check=guard)


@pytest.mark.parametrize("revoked", [None, 1, 2, 3, 4, 5])
@pytest.mark.parametrize("supervised", [False, True])
def test_windows_source_stage_uses_original_native_handles(
    isolation_bundle, tmp_path, revoked, supervised, monkeypatch
):
    import csv
    import ctypes
    import os
    import subprocess
    from hashlib import sha256
    from pathlib import Path

    from app.models.hyper_v_control import HyperVBinding
    from app.models.native_delivery import NativeDeliveryIntent
    from app.models.validation_cleanup import RegisteredValidationVm
    from app.validation_runner import source_storage
    from app.validation_runner.media import build_source_media, reopen_source_capsule
    from app.validation_runner.source_transfer import freeze_payload

    if os.name != "nt":
        pytest.skip("Windows native source staging")
    whoami = Path(os.environ["SystemRoot"]) / "System32/whoami.exe"
    result = subprocess.run(
        [str(whoami), "/user", "/fo", "csv", "/nh"], check=True, capture_output=True, text=True
    )
    ((_, sid),) = csv.reader(result.stdout.splitlines())
    if supervised:
        # Substitute only the test owner. Keep native descriptors, per-VM
        # read rights, creation, identity, content and reopen checks real.
        from app.validation_runner import cleanup, guest_registry

        monkeypatch.setattr(source_storage, "ADMINISTRATORS", sid)
        monkeypatch.setattr(cleanup, "ADMINISTRATORS", sid)

        def registry_acl(fd, expected):
            assert expected == "S-1-5-32-544"
            cleanup.private_acl(fd, sid)

        monkeypatch.setattr(guest_registry, "private_acl", registry_acl)
    registry, storage = tmp_path / "registry", tmp_path / "storage"
    with source_storage._private_creation(sid) as (create_directory, _, security, _):
        for root in (registry, storage):
            assert create_directory(str(root), ctypes.byref(security))

    plan, owner, capsule, content = isolation_bundle
    if supervised:
        from app.validation_runner.isolation import build_capsule

        capsule = build_capsule(
            plan,
            owner=owner,
            journal_digest=capsule.journal_digest,
            native_inventory_digest=capsule.inventory_digest,
            files=capsule.files,
            include_execution_plan=True,
        )
    binding = HyperVBinding(
        host_identity="fixture-host",
        host_machine_guid="aaaaaaaa-1234-1234-1234-123456789abc",
        vm_id="12345678-1234-1234-1234-123456789abc",
        ownership_digest="a" * 64,
        provisioning_digest="b" * 64,
        capsule_digest=capsule.capsule_digest,
    )

    def guard():
        return None

    payload = freeze_payload(
        capsule, [(capsule.files[0].path, "100644", content)], authority_check=guard
    )
    medium = build_source_media(capsule, payload, authority_check=guard)
    calls = 0

    def live_guard():
        nonlocal calls
        calls += 1
        if calls == revoked:
            raise DomainError("TEST_REVOKED", "Staging authority ended.", 409)

    args = (storage, registry, binding, "journal-fixture", capsule, medium, sid, live_guard)
    if revoked:
        with pytest.raises(DomainError) as denied:
            source_storage._stage_files(*args, supervised=supervised, started_digest="c" * 64)
        assert denied.value.code == "TEST_REVOKED"
        # Directory, image create/write and registration create/write each
        # need fresh authority. Never trust or overwrite a partial allocation.
        if revoked == 1:
            assert not list(storage.iterdir())
            return
        (allocation,) = storage.iterdir()
        image = allocation / "source.iso"
        if revoked == 2:
            assert not image.exists()
        else:
            assert image.read_bytes() == (b"" if revoked == 3 else medium)
        if revoked == 5:
            (empty,) = registry.iterdir()
            assert empty.read_bytes() == b""
        else:
            assert not list(registry.iterdir())
        with pytest.raises(OSError):
            source_storage._stage_files(*args, supervised=supervised, started_digest="c" * 64)
        return

    staged = source_storage._stage_files(*args, supervised=supervised, started_digest="c" * 64)
    if supervised:
        reopen = (storage, registry, binding, "journal-fixture", capsule, medium, live_guard)
        assert (
            source_storage._reopen_staged_files(
                *reopen, started_digest="c" * 64, registration_digest=staged.registration_digest
            )
            == staged
        )
        with pytest.raises(DomainError):
            source_storage._reopen_staged_files(
                *reopen, started_digest="d" * 64, registration_digest=staged.registration_digest
            )
        with pytest.raises(DomainError):
            source_storage._reopen_staged_files(
                *reopen, started_digest="c" * 64, registration_digest="a" * 64
            )
        image = storage / staged.registration.registration.allocation_name / "source.iso"
        with image.open("rb") as stream, pytest.raises(DomainError):
            cleanup.private_acl(stream.fileno(), sid)  # ISO grant cannot be a host-only record.
    registered = staged.registration.registration
    record = registry / f"controller-storage-{staged.registration_digest}.json"
    raw = record.read_bytes()
    assert sha256(raw).hexdigest() == staged.registration_digest
    assert RegisteredValidationVm.model_validate_json(raw) == staged.registration
    assert registered.execution_authorized is False
    assert len(registered.entries) == 1
    intent = NativeDeliveryIntent(
        effect_id="delivery-fixture",
        registration=registered,
        validation_journal_id=staged.registration.journal_id,
        execution_plan_hash=plan.execution_plan_hash,
        capsule_digest=capsule.capsule_digest,
        operation="attach_media",
        image_digest=staged.image_digest,
        image_byte_count=staged.image_byte_count,
    )
    assert reopen_source_capsule(storage, intent, authority_check=guard) == capsule
    with pytest.raises(OSError):
        source_storage._stage_files(*args, supervised=supervised, started_digest="c" * 64)
    assert record.read_bytes() == raw
    assert len(list(storage.iterdir())) == 1
    assert len(list(registry.iterdir())) == 1
    next_gate = source_storage._stage_files(*args, supervised=supervised, started_digest="d" * 64)
    assert next_gate.registration.registration.journal_digest == registered.journal_digest
    assert next_gate.registration.registration.allocation_name != registered.allocation_name
    assert next_gate.registration_digest != staged.registration_digest


@pytest.mark.parametrize("case", ["valid", "swapped", "inert"])
def test_partition_key_seal_requires_the_exact_assigned_slot_layout(tmp_path, case):
    import json
    from hashlib import sha256

    from app.validation_runner.guest_image_slots import (
        BLOCK_SIZE,
        CREDENTIAL_NAMES,
        KEY_SIZE,
        seal_key_slots,
        slot_marker,
    )
    from app.validation_runner.guest_partition import _assigned_layout

    offsets = {name: BLOCK_SIZE * (index + 1) for index, name in enumerate(CREDENTIAL_NAMES)}
    initial = bytearray(4 * BLOCK_SIZE + 512)
    for name, offset in offsets.items():
        initial[offset : offset + KEY_SIZE] = slot_marker(name)
    input_sha = sha256(initial).hexdigest()
    requested = dict(offsets)
    if case == "swapped":
        first, second, _ = CREDENTIAL_NAMES
        requested[first], requested[second] = requested[second], requested[first]
    raw = json.dumps(
        {
            "state": "inert-reservations" if case == "inert" else "assigned-reservations",
            "imageSha256": input_sha,
            "imageByteCount": len(initial),
            "offsets": requested,
            "bundleSha256": "a" * 64,
            "templateSha256": "b" * 64,
        }
    ).encode("ascii")
    layout_sha = sha256(raw).hexdigest()
    if case == "inert":
        with pytest.raises(DomainError):
            _assigned_layout(raw, layout_sha, "a" * 64)
        return
    with pytest.raises(DomainError):
        _assigned_layout(raw, layout_sha, "0" * 64, template_digest="b" * 64)
    with pytest.raises(DomainError):
        _assigned_layout(raw, layout_sha, "a" * 64, template_digest="0" * 64)
    digest, size, validated = _assigned_layout(raw, layout_sha, "a" * 64, template_digest="b" * 64)
    keys = {name: bytes([index + 1]) * KEY_SIZE for index, name in enumerate(CREDENTIAL_NAMES)}
    path = tmp_path / "partition.ext4"
    path.write_bytes(initial)

    def seal():
        with path.open("r+b") as image:
            return seal_key_slots(
                image,
                offsets=validated,
                image_length=size,
                image_sha256=digest,
                keys=keys,
                authority_check=lambda: None,
            )

    if case == "swapped":
        with pytest.raises(ValueError, match="marker changed"):
            seal()
        assert path.read_bytes() == initial
        return
    expected = bytearray(initial)
    for name, offset in offsets.items():
        expected[offset : offset + KEY_SIZE] = keys[name]
    assert seal() == sha256(expected).hexdigest()
    assert path.read_bytes() == expected
    with pytest.raises(ValueError, match="digest changed"):
        seal()


def test_guest_unit_user_preserves_all_identity_bits():
    import base64
    import re

    from app.validation_runner.guest_systemd import unit_user

    for token in ("0" * 32, "f" * 32, "0" * 31 + "1", "1" + "0" * 31):
        user = unit_user(f"jarvis-validation-{token}.service")
        assert re.fullmatch("jv-[a-z2-7]{26}", user)
        assert base64.b32decode(user[3:].upper() + "======").hex() == token
    with pytest.raises(DomainError):
        unit_user("jarvis-validation-" + "a" * 31 + ".service")


def test_guest_unit_fixed_profile_contains_no_host_channels(isolation_bundle):
    from app.validation_runner.guest_systemd import unit_arguments

    expected, _, _, _ = isolation_bundle
    invocation = next(
        item for item in describe_invocations(expected) if item.gate == "backend_tests"
    ).invocations[0]
    args = unit_arguments(
        "jarvis-validation-" + "a" * 32 + ".service",
        invocation,
        executable="/opt/jarvis/bin/python",
        rootfs="/srv/jarvis/rootfs",
        source="/srv/jarvis/source",
        stdout="/srv/jarvis/spool/stdout",
        stderr="/srv/jarvis/spool/stderr",
        memory_bytes=1073741824,
        process_count=32,
        cpu_count=1,
        timeout_seconds=30,
        disk_bytes=1073741824,
        output_paths=("apps/web/dist",),
    )
    (user,) = [arg.split("=", 2)[2] for arg in args if arg.startswith("--property=User=")]
    assert len(user) <= 31
    assert "--unit=jarvis-validation-" + "a" * 32 + ".service" in args
    assert "--slice=jv" + "a" * 32 + ".slice" in args
    assert "--property=InaccessiblePaths=/tmp /var/tmp" in args
    assert "--setenv=TMPDIR=/scratch" in args
    assert "--setenv=HOME=/scratch" in args
    (temporary,) = [a for a in args if a.startswith("--property=TemporaryFileSystem=")]
    assert temporary.removeprefix("--property=TemporaryFileSystem=") == (
        "/scratch:rw,nosuid,nodev,mode=1777,size=536870912 "
        "/workspace/apps/web/dist:rw,nosuid,nodev,mode=1777,size=536870912"
    )
    for property in (
        "DynamicUser=yes",
        "NoNewPrivileges=yes",
        "CapabilityBoundingSet=",
        "PrivateNetwork=yes",
        "PrivateDevices=yes",
        "ProtectControlGroups=yes",
        "RestrictNamespaces=yes",
        "RootDirectory=/srv/jarvis/rootfs",
        "RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6",
        "MemoryMax=1073741824",
        "TasksMax=32",
        "CPUQuota=100%",
        "KillMode=control-group",
    ):
        assert "--property=" + property in args
    assert "--expand-environment=no" in args and "--no-block" in args
    assert not any(arg.startswith("--setenv=pnpm_config_") for arg in args)
    assert args[-len(invocation.arguments) :] == list(invocation.arguments)
    assert not any("AF_VSOCK" in arg or "--shell" in arg for arg in args)


@pytest.mark.parametrize("mounted", [True, False])
def test_pnpm_requires_readonly_dependencies_without_install(mounted):
    from app.models.validation_runner import InvocationDescription
    from app.validation_runner.guest_systemd import unit_arguments

    invocation = InvocationDescription(
        program="pnpm", working_directory="apps/web", arguments=("test",)
    )

    def build():
        return unit_arguments(
            "jarvis-validation-" + "b" * 32 + ".service",
            invocation,
            executable="/opt/jarvis/pnpm/bin/pnpm.mjs",
            rootfs="/srv/jarvis/rootfs",
            source="/srv/jarvis/source",
            stdout="/srv/jarvis/spool/stdout",
            stderr="/srv/jarvis/spool/stderr",
            memory_bytes=536870912,
            process_count=32,
            cpu_count=1,
            timeout_seconds=30,
            disk_bytes=67108864,
            dependencies=(("/srv/modules", "/workspace/apps/web/node_modules"),) if mounted else (),
        )

    if not mounted:
        with pytest.raises(DomainError):
            build()
        return
    args = build()
    assert "--setenv=pnpm_config_verify_deps_before_run=false" in args
    assert "--setenv=pnpm_config_offline=true" in args
    assert "--property=ProtectSystem=strict" in args
    assert "--property=PrivateNetwork=yes" in args
    assert (
        "--property=BindReadOnlyPaths=/srv/jarvis/source:/workspace /srv/modules:/workspace/apps/web/node_modules"
        in args
    )
    assert args[-2:] == ["/opt/jarvis/pnpm/bin/pnpm.mjs", "test"]


@pytest.mark.parametrize(
    "unsafe",
    [
        "/etc",
        "../secret",
        "apps/api/app",
        "apps/web/src",
        "apps/web/node_modules/.vite-temp",
        "apps/web/node_modules/.vite",
    ],
)
def test_guest_unit_refuses_writable_source_or_escape(isolation_bundle, unsafe):
    from app.validation_runner.guest_systemd import unit_arguments

    expected, _, _, _ = isolation_bundle
    invocation = describe_invocations(expected)[0].invocations[0]
    with pytest.raises((ValueError, DomainError)):
        unit_arguments(
            "jarvis-validation-" + "a" * 32 + ".service",
            invocation,
            executable="/opt/jarvis/bin/python",
            rootfs="/srv/jarvis/rootfs",
            source="/srv/jarvis/source",
            stdout="/srv/jarvis/spool/stdout",
            stderr="/srv/jarvis/spool/stderr",
            memory_bytes=1073741824,
            process_count=32,
            cpu_count=1,
            timeout_seconds=30,
            disk_bytes=1073741824,
            output_paths=(unsafe,),
        )


def test_guest_systemd_rejects_duplicate_native_status_and_unknown_fields(monkeypatch):
    from app.validation_runner.guest_systemd import NativeSystemdControl

    control = NativeSystemdControl(
        systemd_run="C:/native/systemd-run",
        systemd_run_digest="a" * 64,
        systemctl="C:/native/systemctl",
        systemctl_digest="b" * 64,
        authority_check=lambda: None,
        cleanup_authority_check=lambda _: None,
        command_authority_check=lambda _: None,
    )
    unit = "jarvis-validation-" + "a" * 32 + ".service"
    for raw in (
        b"LoadState=loaded\nExecMainStatus=0\nExecMainStatus=1\n",
        b"LoadState=loaded\nmodelPassed=true\n",
    ):
        monkeypatch.setattr(control, "invoke", lambda *_, value=raw, **__: value)
        with pytest.raises(DomainError):
            control.show(unit)


def test_guest_native_control_never_runs_on_windows(tmp_path):
    import sys

    from app.validation_runner.guest_systemd import NativeSystemdControl

    if sys.platform == "linux":
        pytest.skip("Windows-specific unavailable guest check")
    calls = []
    control = NativeSystemdControl(
        systemd_run=tmp_path / "systemd-run",
        systemd_run_digest="a" * 64,
        systemctl=tmp_path / "systemctl",
        systemctl_digest="b" * 64,
        authority_check=lambda: calls.append("guard"),
        cleanup_authority_check=lambda _: None,
        command_authority_check=lambda _: None,
    )
    with pytest.raises(DomainError):
        control.invoke("run", ["--shell", "arbitrary"])
    assert not calls


def test_optical_source_guest_import_unavailable_on_development_windows(isolation_bundle, tmp_path):
    import sys

    from app.validation_runner.media import import_optical_source

    if sys.platform == "linux":
        pytest.skip("Windows unavailable-guest check")
    _, _, capsule, _ = isolation_bundle
    with pytest.raises(DomainError):
        import_optical_source(
            "/dev/sr0",
            tmp_path,
            capsule,
            image_digest="a" * 64,
            image_byte_count=1,
            device_number=1,
            authority_check=lambda: None,
        )
    assert not tuple(tmp_path.iterdir())


@pytest.mark.parametrize(
    "case",
    [
        "attach",
        "detach",
        "network",
        "integration",
        "foreign",
        "running",
        "tamper",
        "inspect-attached",
        "inspect-detached",
        "inspect-tamper",
        "inspect-foreign",
        "inspect-late-foreign",
        "inspect-late-running",
        "inspect-late-network",
        "inspect-late-checkpoint",
        "inspect-late-integration",
        "inspect-late-memory",
        "inspect-late-startup",
        "inspect-late-owner",
        "inspect-late-generation",
        "inspect-late-identity",
    ],
)
def test_native_powershell_media_protocol_uses_no_guest_services(tmp_path, isolation_bundle, case):
    import json
    import os
    import subprocess
    from hashlib import sha256
    from pathlib import Path

    from app.validation_runner.media import build_source_media
    from app.validation_runner.source_transfer import freeze_payload

    if os.name != "nt":
        pytest.skip("Native Windows fixed-script fixture")
    _, _, capsule, content = isolation_bundle
    payload = freeze_payload(
        capsule, [(capsule.files[0].path, "100644", content)], authority_check=lambda: None
    )
    medium = build_source_media(capsule, payload, authority_check=lambda: None)
    path = tmp_path / "source.iso"
    path.write_bytes(medium)
    script = Path(__file__).resolve().parents[3] / "scripts/hyper-v-validation-control.ps1"

    def quote(value):
        return "'" + str(value).replace("'", "''") + "'"

    code = (
        """
$global:vm = [pscustomobject]@{Id=[Guid]'12345678-1234-1234-1234-123456789abc';
 Notes='jarvis-validation-v1:"""
        + "a" * 64
        + """';State='Off';Generation=2;AutomaticStartAction='Nothing'}
$global:dvd = $null
function Import-Module { }
function Get-ItemProperty { @{MachineGuid='aaaaaaaa-1234-1234-1234-123456789abc'} }
function Get-VM { $global:vm }
function Get-VMNetworkAdapter { }
function Get-VMSnapshot { }
function Get-VMIntegrationService { }
function Get-VMMemory { @{DynamicMemoryEnabled=$false} }
function Get-VMDvdDrive { if ($global:dvd) { $global:dvd } }
function Add-VMDvdDrive { param($VM,[string]$Path); $global:dvd=[pscustomobject]@{Path=$Path} }
function Set-VMDvdDrive { param($VMDvdDrive,[string]$Path); $global:dvd.Path=$Path }
"""
    )
    if case == "network":
        code += "function Get-VMNetworkAdapter { @{ SwitchId=[Guid]::Empty } }\n"
    elif case == "integration":
        code += "function Get-VMIntegrationService { @{ Enabled=$true } }\n"
    elif case == "running":
        code += "$global:vm.State='Running'\n"
    elif case == "foreign":
        code += "$global:dvd=[pscustomobject]@{Path='C:\\foreign.iso'}\n"
    elif case == "detach":
        code += "$global:dvd=[pscustomobject]@{Path=" + quote(path) + "}\n"
    elif case in {"inspect-attached", "inspect-tamper"}:
        code += "$global:dvd=[pscustomobject]@{Path=" + quote(path) + "}\n"
    elif case == "inspect-foreign":
        code += "$global:dvd=[pscustomobject]@{Path='C:\\foreign.iso'}\n"
    elif case == "inspect-late-foreign":
        code += "$global:reads=0\nfunction Get-VMDvdDrive { $global:reads++; "
        code += "if ($global:reads -gt 1) { [pscustomobject]@{Path='C:\\foreign.iso'} } }\n"
    elif case.startswith("inspect-late-"):
        code += "$global:dvd=[pscustomobject]@{Path=" + quote(path) + "}\n"
        changes = {
            "inspect-late-running": "$global:vm.State='Running'",
            "inspect-late-startup": "$global:vm.AutomaticStartAction='Start'",
            "inspect-late-owner": "$global:vm.Notes='foreign'",
            "inspect-late-generation": "$global:vm.Generation=1",
            "inspect-late-identity": "$global:vm.Id=[Guid]'bbbbbbbb-1234-1234-1234-123456789abc'",
        }
        code += "$global:vmReads=0\nfunction Get-VM { $global:vmReads++; "
        code += "if ($global:vmReads -gt 1) { " + changes.get(case, "") + " }; $global:vm }\n"
        late_callbacks = {
            "inspect-late-network": "function Get-VMNetworkAdapter { if ($global:vmReads -gt 1) { @{SwitchId=[Guid]::Empty} } }",
            "inspect-late-checkpoint": "function Get-VMSnapshot { if ($global:vmReads -gt 1) { @{Id='late'} } }",
            "inspect-late-integration": "function Get-VMIntegrationService { if ($global:vmReads -gt 1) { @{Enabled=$true} } }",
            "inspect-late-memory": "function Get-VMMemory { @{DynamicMemoryEnabled=($global:vmReads -gt 1)} }",
        }
        code += late_callbacks.get(case, "") + "\n"
    if case.startswith("inspect-"):
        # A read-only recovery must not call any mutating Hyper-V operation.
        code += "function Add-VMDvdDrive { throw 'unexpected mutation' }\n"
        code += "function Set-VMDvdDrive { throw 'unexpected mutation' }\n"
        code += "function Start-VM { throw 'unexpected startup' }\n"
    image_digest = "f" * 64 if case in {"tamper", "inspect-tamper"} else sha256(medium).hexdigest()
    action = (
        "inspect_media"
        if case.startswith("inspect-")
        else "detach_media"
        if case == "detach"
        else "attach_media"
    )
    code += (
        "& "
        + quote(script)
        + " -Operation "
        + action
        + " -VmId 12345678-1234-1234-1234-123456789abc -OwnershipDigest "
        + "a" * 64
    )
    code += " -HostMachineGuid aaaaaaaa-1234-1234-1234-123456789abc -MediaPath " + quote(path)
    code += " -MediaDigest " + image_digest + " -MediaBytes " + str(len(medium))
    executable = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    result = subprocess.run(
        [str(executable), "-NoProfile", "-NonInteractive", "-Command", code],
        capture_output=True,
        timeout=20,
    )
    if case in {"attach", "detach", "inspect-attached", "inspect-detached"}:
        assert result.returncode == 0, result.stderr.decode(errors="replace")
        observed = json.loads(result.stdout)
        assert observed["mediaState"] == (
            "attached" if case in {"attach", "inspect-attached"} else "detached"
        )
        assert observed["commandOutcome"] == "unmeasured" and not observed["executionAuthorized"]
    else:
        assert result.returncode != 0 and b"HYPERV_NATIVE_CONTROL_UNAVAILABLE" in result.stderr


@pytest.mark.parametrize("damage", ["truncated", "trailing", "content", "magic", "manifest"])
def test_source_payload_rejects_corrupt_or_incomplete_input(isolation_bundle, damage):
    from app.validation_runner.source_transfer import MAGIC, freeze_payload, receive_payload

    _, _, capsule, content = isolation_bundle

    def guard():
        pass

    payload = freeze_payload(
        capsule, [(capsule.files[0].path, "100644", content)], authority_check=guard
    )
    if damage == "truncated":
        payload = payload[:-1]
    elif damage == "trailing":
        payload += b"forged success"
    elif damage == "content":
        payload = payload[:-1] + b"!"
    elif damage == "magic":
        payload = b"!" + payload[1:]
    else:
        index = len(MAGIC) + 4
        payload = payload[:index] + b"!" + payload[index + 1 :]
    with pytest.raises(ValueError):
        receive_payload(capsule, payload, authority_check=guard)


@pytest.mark.parametrize(
    "binding", ["workspace_id", "attempt_id", "approval_id", "lease_fingerprint"]
)
def test_source_payload_rejects_cross_authority_substitution(isolation_bundle, binding):
    from app.models.validation_isolation import SourceCapsule
    from app.validation_runner.source_transfer import freeze_payload, receive_payload

    _, owner, capsule, content = isolation_bundle
    payload = freeze_payload(
        capsule, [(capsule.files[0].path, "100644", content)], authority_check=lambda: None
    )
    value = "f" * 64 if binding == "lease_fingerprint" else "foreign"
    changed = capsule.model_dump(mode="json", exclude={"capsule_digest"})
    changed["owner"] = owner.model_copy(update={binding: value}).model_dump(mode="json")
    other = SourceCapsule.model_validate({**changed, "capsule_digest": digest(changed)})
    with pytest.raises(ValueError, match="BINDING_MISMATCH"):
        receive_payload(other, payload, authority_check=lambda: None)


@pytest.mark.parametrize("bad", ["duplicate", "missing", "mutable", "mode", "unexpected"])
def test_source_freeze_never_exposes_partial_invalid_transfer(isolation_bundle, bad):
    from app.validation_runner.source_transfer import freeze_payload

    _, _, capsule, content = isolation_bundle
    record = (capsule.files[0].path, "100644", content)
    records = {
        "duplicate": [record, record],
        "missing": [],
        "mutable": [(record[0], record[1], bytearray(content))],
        "mode": [(record[0], "120000", content)],
        "unexpected": [(".ssh/id_rsa", "100644", content)],
    }[bad]
    with pytest.raises(ValueError):
        freeze_payload(capsule, records, authority_check=lambda: None)


def test_native_source_snapshot_rechecks_authority_and_freezes_bytes(isolation_bundle, tmp_path):
    from app.validation_runner.source_transfer import export_snapshot, receive_payload

    plan, owner, capsule, content = isolation_bundle
    path = tmp_path / capsule.files[0].path
    path.parent.mkdir(parents=True)
    path.write_bytes(content)
    calls = []

    def guard(root, checked):
        assert root == tmp_path and checked == capsule
        calls.append("guard")

    payload = export_snapshot(
        tmp_path,
        capsule,
        plan,
        owner=owner,
        journal_digest=capsule.journal_digest,
        native_inventory_digest=capsule.inventory_digest,
        authority_check=guard,
    )
    path.write_bytes(b"!" * len(content))
    assert receive_payload(capsule, payload, authority_check=lambda: None)[0][2] == content
    assert len(calls) >= 5
    with pytest.raises(ValueError, match="SOURCE_CHANGED|TOOL_IO_LIMIT"):
        export_snapshot(
            tmp_path,
            capsule,
            plan,
            owner=owner,
            journal_digest=capsule.journal_digest,
            native_inventory_digest=capsule.inventory_digest,
            authority_check=guard,
        )


def test_source_snapshot_foreign_root_and_revocation_deny_before_export(isolation_bundle, tmp_path):
    from app.validation_runner.source_transfer import export_snapshot

    plan, owner, capsule, _ = isolation_bundle

    def denied(root, checked):
        raise DomainError("AUTHORITY_REVOKED", "Scope revoked", 403)

    with pytest.raises(DomainError, match="Scope revoked"):
        export_snapshot(
            tmp_path,
            capsule,
            plan,
            owner=owner,
            journal_digest=capsule.journal_digest,
            native_inventory_digest=capsule.inventory_digest,
            authority_check=denied,
        )


def test_source_transfer_lease_loss_before_return_denies_payload(isolation_bundle):
    from app.validation_runner.source_transfer import freeze_payload

    _, _, capsule, content = isolation_bundle
    calls = []

    def guard():
        calls.append(1)
        if len(calls) == 3:
            raise DomainError("LEASE_EXPIRED", "Lease expired", 409)

    with pytest.raises(DomainError):
        freeze_payload(capsule, [(capsule.files[0].path, "100644", content)], authority_check=guard)


def test_linux_guest_import_refuses_windows_and_no_host_files(isolation_bundle, tmp_path):
    import sys

    from app.validation_runner.source_transfer import import_linux_guest

    if sys.platform == "linux":
        pytest.skip("Windows-specific unavailable adapter check")
    _, _, capsule, _ = isolation_bundle
    with pytest.raises(ValueError, match="GUEST_IMPORT_UNAVAILABLE"):
        import_linux_guest(tmp_path, capsule, b"invalid", authority_check=lambda: None)
    assert not tuple(tmp_path.iterdir())


def test_native_source_snapshot_refuses_hard_link(isolation_bundle, tmp_path):
    import os

    from app.validation_runner.source_transfer import export_snapshot

    plan, owner, capsule, content = isolation_bundle
    foreign = tmp_path / "foreign"
    foreign.write_bytes(content)
    path = tmp_path / capsule.files[0].path
    path.parent.mkdir(parents=True)
    os.link(foreign, path)
    with pytest.raises(DomainError):
        export_snapshot(
            tmp_path,
            capsule,
            plan,
            owner=owner,
            journal_digest=capsule.journal_digest,
            native_inventory_digest=capsule.inventory_digest,
            authority_check=lambda *_: None,
        )


def test_source_freeze_rejects_duplicate_before_consuming_unbounded_input(isolation_bundle):
    from app.validation_runner.source_transfer import freeze_payload

    _, _, capsule, content = isolation_bundle
    count = []

    def endless():
        while True:
            count.append(1)
            yield capsule.files[0].path, "100644", content

    with pytest.raises(ValueError, match="TRANSFER_PATH"):
        freeze_payload(capsule, endless(), authority_check=lambda: None)
    assert len(count) == 2


@pytest.mark.parametrize(
    "failure",
    [None, "unexpected", "occupied", "unprotected", "revoked", "name_limit", "unicode_name"],
)
def test_guest_import_descriptor_operations_and_failure_quarantine(
    isolation_bundle, tmp_path, monkeypatch, failure
):
    """Deterministic syscall fixture, never real guest acceptance."""
    import os
    import stat
    from contextlib import contextmanager
    from types import SimpleNamespace

    from app.validation_runner import source_transfer as transfer

    plan, owner, capsule, content = isolation_bundle
    if failure == "unicode_name":
        from app.validation_runner.isolation import build_capsule

        files = [capsule.files[0], capsule.files[0].model_copy(update={"path": "😀" * 70 + ".py"})]
        capsule = build_capsule(
            plan,
            owner=owner,
            journal_digest=capsule.journal_digest,
            native_inventory_digest=digest([file.model_dump(mode="json") for file in files]),
            files=files,
        )
    payload = transfer.freeze_payload(
        capsule,
        [(file.path, "100644", content) for file in capsule.files],
        authority_check=lambda: None,
    )
    root = tmp_path / "private-guest"
    paths, infos, children, data, operations = {}, {}, {}, {}, []

    def directory(path, *, private=False):
        fd = len(infos) + 1
        paths[path] = fd
        infos[fd] = SimpleNamespace(
            st_uid=0, st_dev=1, st_mode=stat.S_IFDIR | (0o700 if private else 0o755)
        )
        children[fd] = set()
        return fd

    for path in (*reversed(root.parents), root):
        directory(path, private=path == root)
    if failure == "unprotected":
        infos[paths[root]].st_mode |= 0o002

    def open_directory(stack, path, parent=None, leaf=None, **kwargs):
        if parent is not None:
            assert path == parent.path / leaf and "/" not in leaf and "\\" not in leaf
        return SimpleNamespace(path=path, fd=paths[path])

    def mkdir(leaf, *, mode, dir_fd):
        operations.append("mkdir")
        if failure == "occupied":
            raise FileExistsError("Unexpected pre-existing entry")
        parent = next(path for path, fd in paths.items() if fd == dir_fd)
        directory(parent / leaf, private=True)
        children[dir_fd].add(leaf)

    @contextmanager
    def open_file(parent, leaf, flags, **kwargs):
        key = (parent.fd, leaf)
        if flags & os.O_CREAT:
            assert flags & os.O_EXCL
            fd = len(infos) + 1
            infos[fd] = SimpleNamespace(st_uid=0, st_dev=1, st_mode=stat.S_IFREG | 0o600)
            data[key] = [fd, b""]
            children[parent.fd].add(leaf)
        yield data[key][0]

    def write(fd, chunk):
        operations.append("write")
        entry = next(value for value in data.values() if value[0] == fd)
        entry[1] += chunk
        return len(chunk)

    def chmod(fd, mode):
        infos[fd].st_mode = stat.S_IFMT(infos[fd].st_mode) | mode

    def listdir(fd):
        result = set(children[fd])
        if failure == "unexpected" and data and fd == paths[root]:
            result.add("forged-result.json")
        return list(result)

    def guard():
        if failure == "revoked" and "write" in operations:
            raise DomainError("LEASE_EXPIRED", "Lease expired", 409)

    monkeypatch.setattr(transfer.sys, "platform", "linux")
    monkeypatch.setattr(transfer, "open_directory", open_directory)
    monkeypatch.setattr(transfer, "open_file", open_file)
    monkeypatch.setattr(
        transfer, "read_bytes", lambda fd, maximum: next(v[1] for v in data.values() if v[0] == fd)
    )
    monkeypatch.setattr(
        transfer,
        "os",
        SimpleNamespace(
            geteuid=lambda: 0,
            fstat=lambda fd: infos[fd],
            fpathconf=lambda fd, key: 3 if failure == "name_limit" else 255,
            mkdir=mkdir,
            write=write,
            fchmod=chmod,
            fsync=lambda fd: operations.append("fsync"),
            listdir=listdir,
            O_WRONLY=os.O_WRONLY,
            O_CREAT=os.O_CREAT,
            O_EXCL=os.O_EXCL,
            O_RDONLY=os.O_RDONLY,
        ),
    )
    if failure:
        with pytest.raises((ValueError, FileExistsError, DomainError)):
            transfer.import_linux_guest(root, capsule, payload, authority_check=guard)
        if failure in {"occupied", "unprotected", "name_limit", "unicode_name"}:
            assert "write" not in operations
        if failure in {"name_limit", "unicode_name"}:
            assert "mkdir" not in operations
        # No cleanup effects are available: uncertainty cannot erase evidence.
    else:
        assert (
            transfer.import_linux_guest(root, capsule, payload, authority_check=guard)
            == capsule.capsule_digest
        )
        entry = next(iter(data.values()))
        assert entry[1] == content and stat.S_IMODE(infos[entry[0]].st_mode) == 0o444
        assert stat.S_IMODE(infos[paths[root]].st_mode) == 0o555


@pytest.mark.parametrize(
    "path",
    [
        "../secret",
        "C:/private",
        ".env",
        ".ssh/key",
        ".aws/credentials",
        ".codex/token",
        "a\\b",
        "NUL",
        "alias~1/file",
        "file:stream",
        ".jarvis-owner/x",
    ],
)
def test_isolation_transfer_contract_refuses_escape_and_credential_paths(path):
    from app.models.validation_isolation import CapsuleFile

    with pytest.raises(ValueError):
        CapsuleFile(path=path, mode="100644", content_digest="a" * 64, byte_count=1)


@pytest.mark.parametrize("count", [129, 4096])
def test_directory_pin_budget_refuses_export_and_import_before_filesystem_effects(
    isolation_bundle, tmp_path, monkeypatch, count
):
    from app.validation_runner import source_transfer as transfer
    from app.validation_runner.isolation import build_capsule

    plan, owner, original, content = isolation_bundle
    files = [original.files[0]] + [
        original.files[0].model_copy(update={"path": f"dir-{index:04d}/source.py"})
        for index in range(count - 1)
    ]
    capsule = build_capsule(
        plan,
        owner=owner,
        journal_digest=original.journal_digest,
        native_inventory_digest=digest([file.model_dump(mode="json") for file in files]),
        files=files,
    )
    payload = transfer.freeze_payload(
        capsule,
        [(file.path, file.mode, content) for file in files],
        authority_check=lambda: None,
    )
    monkeypatch.setattr(
        transfer, "open_directory", lambda *a, **kw: pytest.fail("No pins before preflight")
    )
    with pytest.raises(ValueError, match="DIRECTORY_PIN_LIMIT"):
        transfer.export_snapshot(
            tmp_path,
            capsule,
            plan,
            owner=owner,
            journal_digest=capsule.journal_digest,
            native_inventory_digest=capsule.inventory_digest,
            authority_check=lambda *a: None,
        )
    monkeypatch.setattr(transfer.sys, "platform", "linux")
    monkeypatch.setattr(transfer.os, "geteuid", lambda: 0, raising=False)
    with pytest.raises(ValueError, match="DIRECTORY_PIN_LIMIT"):
        transfer.import_linux_guest(tmp_path, capsule, payload, authority_check=lambda: None)


def test_directory_pin_preflight_stops_at_budget_before_consuming_oversized_tail(tmp_path):
    from types import SimpleNamespace

    from app.validation_runner.source_transfer import MAX_DIRECTORY_PINS, preflight_directory_pins

    def inventory():
        for index in range(MAX_DIRECTORY_PINS + 1):
            yield SimpleNamespace(path=f"directory-{index}/file.py")
        pytest.fail("Preflight must refuse before consuming the remaining oversized inventory")

    with pytest.raises(ValueError, match="DIRECTORY_PIN_LIMIT"):
        preflight_directory_pins(tmp_path, inventory())


def test_isolation_capsule_exact_transfer_and_authority(isolation_bundle):
    from app.validation_runner.isolation import verify_capsule, verify_transfer

    expected, owner, capsule, content = isolation_bundle
    assert (
        verify_transfer(capsule, [(capsule.files[0].path, "100644", content)])
        == capsule.capsule_digest
    )
    assert (
        verify_capsule(
            capsule,
            expected,
            owner=owner,
            journal_digest="e" * 64,
            native_inventory_digest=capsule.inventory_digest,
        )
        == capsule
    )
    for foreign in [
        owner.model_copy(update={"attempt_id": "foreign"}),
        owner.model_copy(update={"approval_id": "foreign"}),
        owner.model_copy(update={"lease_fingerprint": "f" * 64}),
    ]:
        with pytest.raises(ValueError):
            verify_capsule(
                capsule,
                expected,
                owner=foreign,
                journal_digest="e" * 64,
                native_inventory_digest=capsule.inventory_digest,
            )


@pytest.mark.parametrize("attack", ["missing", "extra", "duplicate", "content", "mode", "link"])
def test_isolation_transfer_adversarial_inputs(isolation_bundle, attack):
    from app.validation_runner.isolation import verify_transfer

    _, _, capsule, content = isolation_bundle
    good = (capsule.files[0].path, "100644", content)
    stream = {
        "missing": [],
        "extra": [good, ("../host", "100644", b"x")],
        "duplicate": [good, good],
        "content": [(good[0], good[1], b"tampered")],
        "mode": [(good[0], "100755", content)],
        "link": [(good[0], "120000", b"../host")],
    }[attack]
    with pytest.raises(ValueError):
        verify_transfer(capsule, stream)


@pytest.mark.parametrize(
    "field",
    [
        "external_network",
        "host_network",
        "host_credentials",
        "clipboard",
        "devices",
        "writable_host_mounts",
        "enhanced_session",
    ],
)
def test_isolation_provisioning_refuses_escape_configuration(field):
    from app.models.validation_isolation import IsolationProvisioning

    with pytest.raises(ValueError):
        IsolationProvisioning(
            backend="hyper_v_vm",
            image_digest="a" * 64,
            dependency_digest="b" * 64,
            collector_identity="collector",
            existing_image_license_confirmed=True,
            limits=dict(
                memory_bytes=2147483648,
                cpu_count=1,
                disk_bytes=1073741824,
                process_count=16,
                wall_seconds=60,
                output_bytes=1024,
            ),
            **{field: True},
        )


def test_isolation_uncertainty_never_relaunches_and_cleanup_is_owned(isolation_bundle):
    from app.models.validation_isolation import IsolationLifecycle
    from app.validation_runner.isolation import advance_lifecycle

    _, owner, capsule, _ = isolation_bundle
    previous = IsolationLifecycle(
        isolation_id="vm",
        owner=owner,
        journal_digest="e" * 64,
        capsule_digest=capsule.capsule_digest,
        provisioning_digest="a" * 64,
        sequence=1,
        phase="started",
    )
    seen = []

    def guard():
        seen.append(True)

    unknown = advance_lifecycle(
        previous, "uncertain", owner=owner, journal_digest="e" * 64, authority_check=guard
    )
    with pytest.raises(ValueError):
        advance_lifecycle(
            unknown, "started", owner=owner, journal_digest="e" * 64, authority_check=guard
        )
    cleanup = advance_lifecycle(
        unknown, "cleanup_requested", owner=owner, journal_digest="e" * 64, authority_check=guard
    )
    final = advance_lifecycle(
        cleanup, "destroyed", owner=owner, journal_digest="e" * 64, authority_check=guard
    )
    assert not final.execution_authorized and len(seen) == 7

    def stopped():
        raise RuntimeError("emergency stop")

    with pytest.raises(RuntimeError):
        advance_lifecycle(
            previous, "stopped", owner=owner, journal_digest="e" * 64, authority_check=stopped
        )


def test_quarantined_collector_cannot_promote_guest_json_or_forged_pass(isolation_bundle):
    from datetime import UTC, datetime, timedelta

    from app.development_validation.evidence import ReceiptVerifier, assess_receipts
    from app.validation_runner.collector import QuarantinedEvidenceCollector

    expected, owner, capsule, _ = isolation_bundle
    key = b"fixture-only-key-outside-candidate"
    collector = QuarantinedEvidenceCollector(
        collector_id="fixture", key_id="key", key_provider=lambda: key, authority_check=lambda: None
    )
    now = datetime.now(UTC)
    signed = collector.capture(
        plan=expected,
        owner=owner,
        command=expected.commands[0],
        command_run_id="command",
        started_at=now - timedelta(seconds=1),
        finished_at=now,
        stdout=[b'{"outcome":"passed","exit_code":0,"secret":"candidate"}'],
        stderr=[],
        capsule=capsule,
        journal_digest="e" * 64,
        native_inventory_digest=capsule.inventory_digest,
    )
    verifier = ReceiptVerifier({("fixture", "key"): key})
    assert verifier.verify(signed).outcome == "unmeasured"
    assert "candidate" not in signed.model_dump_json()
    assert not assess_receipts(
        expected.code_state,
        expected,
        [signed],
        verifier,
        now=now,
        expected_execution_plan_hash=expected.execution_plan_hash,
    ).ready
    forged = signed.model_copy(
        update={
            "measurement": signed.measurement.model_copy(
                update={"outcome": "passed", "exit_code": 0}
            )
        }
    )
    with pytest.raises(ValueError):
        verifier.verify(forged)


def test_quarantined_collector_bounds_output_and_rechecks_stop(isolation_bundle):
    from datetime import UTC, datetime, timedelta

    from app.validation_runner.collector import QuarantinedEvidenceCollector

    expected, owner, capsule, _ = isolation_bundle
    now = datetime.now(UTC)
    calls = []

    def guard():
        calls.append(True)
        if len(calls) == 3:
            raise RuntimeError("lease lost")

    collector = QuarantinedEvidenceCollector(
        collector_id="fixture", key_id="key", key_provider=lambda: b"x" * 32, authority_check=guard
    )
    with pytest.raises(RuntimeError):
        collector.capture(
            plan=expected,
            owner=owner,
            command=expected.commands[0],
            command_run_id="command",
            started_at=now - timedelta(seconds=1),
            finished_at=now,
            stdout=[b"a", b"b"],
            stderr=[],
            capsule=capsule,
            journal_digest="e" * 64,
            native_inventory_digest=capsule.inventory_digest,
        )


@pytest.mark.parametrize("chunks", [[b"x" * 65537], [b""] * 4097])
def test_collector_output_flood_is_bounded_before_signing(isolation_bundle, chunks):
    from datetime import UTC, datetime

    from app.validation_runner.collector import QuarantinedEvidenceCollector

    expected, owner, capsule, _ = isolation_bundle

    def no_key_read():
        pytest.fail("invalid capture must not reach key provider")

    collector = QuarantinedEvidenceCollector(
        collector_id="fixture", key_id="key", key_provider=no_key_read, authority_check=lambda: None
    )
    now = datetime.now(UTC)
    with pytest.raises(ValueError):
        collector.capture(
            plan=expected,
            owner=owner,
            command=expected.commands[0],
            command_run_id="command",
            started_at=now,
            finished_at=now,
            stdout=chunks,
            stderr=[],
            capsule=capsule,
            journal_digest="e" * 64,
            native_inventory_digest=capsule.inventory_digest,
        )


@pytest.mark.parametrize("blob", [b"", b"not base64!", b"eA==", b"x" * 129])
def test_collector_key_invalid_bytes_never_leak(blob):
    from app.validation_runner.windows_credential_store import decode_key

    with pytest.raises(ValueError, match="COLLECTOR_KEY_UNAVAILABLE"):
        decode_key(blob)


def test_collector_windows_key_fixed_target_and_native_buffer_release(monkeypatch):
    import base64
    import ctypes
    from types import SimpleNamespace

    from app.validation_runner import windows_credential_store as credentials

    held, freed, targets = [], [], []

    class Function:
        def __init__(self, fn):
            self.fn = fn

        def __call__(self, *args):
            return self.fn(*args)

    def read(target, kind, flags, destination):
        targets.append((target, kind, flags))
        record_type = destination._obj._type_
        blob = base64.b64encode(b"x" * 32)
        data = (ctypes.c_ubyte * len(blob))(*blob)
        record = record_type(
            Type=1,
            TargetName=target,
            CredentialBlobSize=len(blob),
            CredentialBlob=ctypes.cast(data, ctypes.POINTER(ctypes.c_ubyte)),
        )
        held.extend((data, record))
        ctypes.cast(destination, ctypes.POINTER(ctypes.POINTER(record_type)))[0] = ctypes.pointer(
            record
        )
        return True

    api = SimpleNamespace(
        CredReadW=Function(read), CredFree=Function(lambda pointer: freed.append(bool(pointer)))
    )

    def load(name, *, winmode):
        assert name == "advapi32.dll" and winmode == 0x00000800
        return api

    monkeypatch.setattr(credentials, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(credentials.ctypes, "WinDLL", load, raising=False)
    assert credentials.WindowsCollectorKey()() == b"x" * 32
    assert targets == [(credentials.TARGET, 1, 0)] and freed == [True]


@pytest.mark.parametrize("case", ["ok", "duplicate", "missing", "unsafe_acl", "wrong_release"])
def test_staged_guest_keys_use_fixed_private_files(monkeypatch, tmp_path, case):
    from contextlib import nullcontext
    from types import SimpleNamespace

    from app.validation_runner import windows_credential_store as credentials

    names = {"boot.key": b"a" * 32, "command.key": b"b" * 32, "observation.key": b"c" * 32}
    if case == "duplicate":
        names["observation.key"] = names["boot.key"]
    events = []
    monkeypatch.setattr(credentials, "os", SimpleNamespace(name="nt", O_RDONLY=0))

    def directory(path, *, internal):
        assert internal
        return nullcontext(202 if path.name == "release-abc1234" else 101)

    def directory_acl(handle, sid):
        assert handle == 202 and sid == "S-1-5-32-544"

    def file(directory, name, flags, *, internal):
        assert directory.path == tmp_path / "release-abc1234" and flags == 0 and internal
        events.append(name)
        if case == "missing" and name == "observation.key":
            raise FileNotFoundError
        return nullcontext(name)

    def acl(fd, sid):
        assert sid == "S-1-5-32-544"
        if case == "unsafe_acl" and fd == "command.key":
            raise DomainError("TEST_ACL", "denied", 409)

    monkeypatch.setattr(credentials, "windows_directory", directory)
    monkeypatch.setattr(credentials, "private_windows_acl", directory_acl)
    monkeypatch.setattr(credentials, "open_file", file)
    monkeypatch.setattr(credentials, "private_acl", acl)
    monkeypatch.setattr(credentials, "read_bytes", lambda fd, limit: names[fd][:limit])

    def load():
        return credentials.load_staged_guest_channel_keys(
            tmp_path,
            "../foreign" if case == "wrong_release" else "release-abc1234",
            authority_check=lambda: events.append("authority"),
        )

    if case == "ok":
        keys = load()
        assert (keys.boot, keys.command, keys.observation) == tuple(names.values())
        assert repr(keys.boot) not in repr(keys)
        assert events == ["authority", *names, "authority"]
    else:
        with pytest.raises(DomainError) as rejected:
            load()
        assert rejected.value.code == "GUEST_KEYS_UNAVAILABLE"
        if case == "wrong_release":
            assert not events


@pytest.mark.parametrize(
    "field,value",
    [
        ("cpu_count", 0),
        ("cpu_count", 100),
        ("process_count", 0),
        ("process_count", 10000),
        ("memory_bytes", 2**40),
        ("disk_bytes", 2**60),
        ("wall_seconds", 86400),
        ("output_bytes", 2**30),
    ],
)
def test_provisioning_process_and_resource_escape_is_rejected(field, value):
    from app.models.validation_isolation import IsolationLimits

    values = dict(
        memory_bytes=2147483648,
        cpu_count=1,
        disk_bytes=1073741824,
        process_count=16,
        wall_seconds=60,
        output_bytes=1024,
    )
    with pytest.raises(ValueError):
        IsolationLimits(**{**values, field: value})


def test_portable_host_admission_supports_one_lightweight_vm_without_laptop_assumptions():
    from datetime import UTC, datetime, timedelta

    from app.models.validation_isolation import HostCapacity, IsolationProvisioning
    from app.validation_runner.isolation import assess_host_capacity

    now = datetime.now(UTC)
    provision = IsolationProvisioning(
        backend="hyper_v_vm",
        image_digest="a" * 64,
        dependency_digest="b" * 64,
        collector_identity="collector",
        existing_image_license_confirmed=True,
        limits=dict(
            memory_bytes=2147483648,
            cpu_count=1,
            disk_bytes=1073741824,
            process_count=16,
            wall_seconds=60,
            output_bytes=1024,
        ),
    )
    host = HostCapacity(
        host_identity="small-production-host",
        deployment_role="production",
        observed_at=now,
        physical_memory_bytes=4 * 1024**3,
        available_memory_bytes=3 * 1024**3,
        logical_cpu_count=2,
        available_cpu_count=1,
        available_storage_bytes=3 * 1024**3,
        hypervisor_present=True,
        hyper_v_feature="enabled",
        sandbox_feature="disabled",
        required_services_available=True,
    )
    result = assess_host_capacity(provision, host, now=now)
    assert not result.blockers and not result.execution_authorized
    assert (
        result.deployment_role == "production" and result.host_identity == "small-production-host"
    )
    parallel = provision.model_copy(
        update={"limits": provision.limits.model_copy(update={"concurrency": 2})}
    )
    denied = assess_host_capacity(parallel, host, now=now)
    assert "insufficient_available_memory" in denied.blockers
    assert "insufficient_available_cpu" in denied.blockers
    assert (
        "host_capacity_stale"
        in assess_host_capacity(provision, host, now=now + timedelta(seconds=61)).blockers
    )
    unknown = host.model_copy(
        update={
            "hyper_v_feature": "unknown",
            "required_services_available": False,
            "hypervisor_present": False,
        }
    )
    denied = assess_host_capacity(provision, unknown, now=now)
    assert {
        "required_windows_feature_unverified",
        "required_services_unavailable",
        "virtualization_unverified",
    } <= set(denied.blockers)
    changed = host.model_copy(
        update={"host_identity": "development-laptop", "deployment_role": "development"}
    )
    assert assess_host_capacity(provision, changed, now=now).deployment_role == "development"


def test_collector_key_provider_error_is_sanitized(isolation_bundle):
    from datetime import UTC, datetime

    from app.validation_runner.collector import QuarantinedEvidenceCollector

    expected, owner, capsule, _ = isolation_bundle

    def unavailable():
        raise RuntimeError("private-provider-key-material")

    collector = QuarantinedEvidenceCollector(
        collector_id="fixture", key_id="key", key_provider=unavailable, authority_check=lambda: None
    )
    now = datetime.now(UTC)
    with pytest.raises(DomainError) as caught:
        collector.capture(
            plan=expected,
            owner=owner,
            command=expected.commands[0],
            command_run_id="command",
            started_at=now,
            finished_at=now,
            stdout=[],
            stderr=[],
            capsule=capsule,
            journal_digest="e" * 64,
            native_inventory_digest=capsule.inventory_digest,
        )
    assert caught.value.code == "COLLECTOR_KEY_UNAVAILABLE"
    assert "private-provider-key-material" not in str(caught.value)
    assert caught.value.__suppress_context__


def test_capsule_subset_cannot_replace_trusted_complete_inventory(isolation_bundle):
    from app.validation_runner.isolation import build_capsule, verify_capsule

    expected, owner, capsule, _ = isolation_bundle
    with pytest.raises(ValueError):
        verify_capsule(
            capsule,
            expected,
            owner=owner,
            journal_digest="e" * 64,
            native_inventory_digest="f" * 64,
        )
    with pytest.raises(ValueError):
        build_capsule(
            expected,
            owner=owner,
            journal_digest="e" * 64,
            native_inventory_digest=capsule.inventory_digest,
            files=[],
        )


@pytest.fixture
def hyperv_binding():
    from app.models.hyper_v_control import HyperVBinding

    return HyperVBinding(
        host_identity="test-host",
        host_machine_guid="aaaaaaaa-1234-1234-1234-123456789abc",
        vm_id="12345678-1234-1234-1234-123456789abc",
        ownership_digest="a" * 64,
        provisioning_digest="b" * 64,
        capsule_digest="c" * 64,
    )


def test_native_hyperv_mock_measures_vm_only_and_does_not_invent_guest_success(hyperv_binding):
    from datetime import UTC, datetime

    from app.validation_runner.hyper_v import NativeHyperVAdapter

    calls = []

    class Transport:
        def invoke(self, binding, operation):
            calls.append(operation)
            return dict(
                vmId=str(binding.vm_id),
                ownershipDigest=binding.ownership_digest,
                hostMachineGuid=str(binding.host_machine_guid),
                observedAt=datetime.now(UTC).isoformat(),
                state="off",
                memoryAssignedBytes=0,
                memoryStartupBytes=2147483648,
                cpuCount=1,
                hostVmUptimeSeconds=0,
                hostCpuUsagePercent=0,
                connectedNetworkAdapters=0,
                checkpointCount=0,
                dynamicMemory=False,
                automaticStart="nothing",
            )

    adapter = NativeHyperVAdapter(Transport(), authority_check=lambda binding, operation: None)
    measured = adapter.inspect(hyperv_binding)
    assert measured.command_outcome == "unmeasured" and not measured.execution_authorized
    assert adapter.stop(hyperv_binding).state == "off"
    assert calls == ["inspect", "stop", "inspect"]
    with pytest.raises(DomainError):
        adapter.execute(hyperv_binding)


def test_native_hyperv_refuses_foreign_vm_and_live_authority_loss(hyperv_binding):
    from app.validation_runner.hyper_v import NativeHyperVAdapter

    class Foreign:
        def invoke(self, binding, operation):
            return dict(vmId="foreign", ownershipDigest=binding.ownership_digest)

    adapter = NativeHyperVAdapter(Foreign(), authority_check=lambda binding, operation: None)
    with pytest.raises(DomainError) as caught:
        adapter.inspect(hyperv_binding)
    assert caught.value.code == "HYPERV_OWNER_MISMATCH"

    def revoked(binding, operation):
        raise DomainError("EMERGENCY_STOP_ACTIVE", "Stopped.", 409)

    adapter.guard = revoked
    with pytest.raises(DomainError) as caught:
        adapter.stop(hyperv_binding)
    assert caught.value.code == "EMERGENCY_STOP_ACTIVE"


@pytest.mark.parametrize("payload", [[], "private-native-message"])
def test_native_hyperv_malformed_response_is_sanitized(hyperv_binding, payload):
    from app.validation_runner.hyper_v import NativeHyperVAdapter

    class Transport:
        def invoke(self, binding, operation):
            return payload

    adapter = NativeHyperVAdapter(Transport(), authority_check=lambda binding, operation: None)
    with pytest.raises(DomainError) as caught:
        adapter.inspect(hyperv_binding)
    assert caught.value.code == "HYPERV_OBSERVATION_INVALID"
    assert "private-native-message" not in str(caught.value)


def test_native_hyperv_child_uses_the_os_computer_name(tmp_path, monkeypatch, hyperv_binding):
    import socket
    from contextlib import nullcontext
    from io import BytesIO
    from types import SimpleNamespace

    from app.validation_runner import hyper_v

    system_root = tmp_path / "Windows"
    executable = system_root / "System32/WindowsPowerShell/v1.0/powershell.exe"
    monkeypatch.setenv("COMPUTERNAME", "inherited-name")
    monkeypatch.setattr(hyper_v, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(socket, "gethostname", lambda: "local-host")
    monkeypatch.setattr(hyper_v, "pinned_image", lambda *_: nullcontext({}))

    def launch(_argv, *, env, **_kwargs):
        assert env == {
            "COMPUTERNAME": "local-host",
            "SystemRoot": str(system_root),
            "WINDIR": str(system_root),
            "PATH": str(system_root / "System32"),
            "PSModulePath": str(executable.parent / "Modules"),
        }
        return nullcontext(
            SimpleNamespace(stdout=BytesIO(b"{}"), stderr=BytesIO(), poll=lambda: 0, returncode=0)
        )

    monkeypatch.setattr(hyper_v, "limited_process", launch)
    transport = hyper_v.NativeHyperVTransport(
        executable=executable,
        executable_digest="a" * 64,
        script=tmp_path / "control.ps1",
        script_digest="b" * 64,
        system_root=system_root,
        authority_check=lambda *_: None,
    )
    assert transport.invoke(hyperv_binding, "inspect") == {}


def test_real_hyperv_operator_enrolled_vm_configuration_only():
    """Opt-in read-only real VM check. No creation/start/source execution occurs."""
    import json
    import os
    from pathlib import Path

    from app.models.hyper_v_control import HyperVBinding
    from app.validation_runner.hyper_v import NativeHyperVAdapter, NativeHyperVTransport

    location = os.environ.get("JARVIS_HYPERV_READONLY_ACCEPTANCE")
    if not location:
        pytest.skip("Requires operator-enrolled VM and protected native transport config")
    data = Path(location).read_bytes()
    if len(data) > 16384:
        pytest.fail("Native acceptance configuration exceeds bound")
    config = json.loads(data)
    binding = HyperVBinding.model_validate(config["binding"])

    def read_only(current, operation):
        if current != binding or operation != "inspect":
            raise DomainError("HYPERV_ACCEPTANCE_READ_ONLY", "Read-only inspection required.", 409)

    transport = NativeHyperVTransport(**config["transport"], authority_check=read_only)
    result = NativeHyperVAdapter(transport, authority_check=read_only).inspect(binding)
    assert result.state == "off"
    assert result.connected_network_adapters == 0 and result.checkpoint_count == 0
    assert not result.dynamic_memory and result.automatic_start == "nothing"
    assert result.command_outcome == "unmeasured" and not result.execution_authorized


@pytest.mark.parametrize(
    "operation",
    [
        "inspect",
        "stop",
        "unregister",
        "foreign-owner",
        "absence",
        "absence-present",
        "absence-error",
    ],
)
def test_native_powershell_control_with_mock_hyperv_cmdlets(operation):
    """Exercise the actual fixed script, with no real Hyper-V invocation."""
    import json
    import os
    import subprocess
    from pathlib import Path

    if os.name != "nt":
        pytest.skip("Native Windows PowerShell mock protocol test")
    executable = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    script = Path(__file__).resolve().parents[3] / "scripts/hyper-v-validation-control.ps1"
    quoted = str(script).replace("'", "''")
    code = (
        """
$global:removed = $false
$global:fakeVm = [pscustomobject]@{ Id=[Guid]'12345678-1234-1234-1234-123456789abc';
    Notes='jarvis-validation-v1:"""
        + "a" * 64
        + """'; State='Off'; MemoryAssigned=[long]0;
    AutomaticStartAction='Nothing'; Uptime=[TimeSpan]::Zero; CPUUsage=0 }
function Import-Module { }
function Get-ItemProperty { @{ MachineGuid='aaaaaaaa-1234-1234-1234-123456789abc' } }
function Get-VM { if (-not $global:removed) { $global:fakeVm } }
function Get-VMNetworkAdapter { }
function Get-VMSnapshot { }
function Get-VMProcessor { @{ Count=1 } }
function Get-VMMemory { @{ Startup=[long]2147483648; DynamicMemoryEnabled=$false } }
function Stop-VM { $global:fakeVm.State='Off' }
function Remove-VM { $global:removed=$true }
"""
    )
    if operation == "foreign-owner":
        code += "$global:fakeVm.Notes='foreign'\n"
    elif operation == "absence":
        code += "$global:removed=$true\n"
    elif operation == "absence-error":
        code += "function Get-VM { throw 'native inventory unavailable' }\n"
    action = (
        "inspect"
        if operation == "foreign-owner"
        else "absence"
        if operation.startswith("absence")
        else operation
    )
    code += (
        "& '"
        + quoted
        + "' -Operation "
        + action
        + " -VmId 12345678-1234-1234-1234-123456789abc -OwnershipDigest "
        + "a" * 64
        + " -HostMachineGuid aaaaaaaa-1234-1234-1234-123456789abc"
    )
    completed = subprocess.run(
        [str(executable), "-NoProfile", "-NonInteractive", "-Command", code],
        capture_output=True,
        timeout=20,
        check=False,
    )
    if operation in {"foreign-owner", "absence-present", "absence-error"}:
        assert completed.returncode != 0
        assert b"HYPERV_NATIVE_CONTROL_UNAVAILABLE" in completed.stderr
    else:
        assert completed.returncode == 0, completed.stderr.decode(errors="replace")
        observed = json.loads(completed.stdout)
        if operation == "unregister":
            assert observed["absent"] and not observed["storageCleanupComplete"]
        elif operation == "absence":
            assert observed["absent"]
        else:
            assert observed["state"] == "off" and observed["connectedNetworkAdapters"] == 0


def plan(**options):
    state = CodeState(
        repository_identity="github.com/example/jarvis",
        head_sha="a" * 40,
        base_sha="b" * 40,
        changes=(
            FileChange(
                path="apps/api/app/example.py",
                before_hash=None,
                before_mode=None,
                after_hash="c" * 64,
                after_mode="100644",
            ),
        ),
    )
    return build_execution_plan(state, **options)


def test_fixed_families_cover_every_publication_gate_and_browser():
    expected = plan(boundary="publication", browser_required=True)
    invocations = describe_invocations(expected)
    assert len(invocations) == 9
    assert verify_invocations(expected, invocations) == invocations
    assert {g.gate for g in invocations} == set(DisabledValidationRunner.availability().gates)
    ruff = next(g for g in invocations if g.gate == "backend_ruff")
    assert ruff.invocations[0].arguments[-1] == "--check"
    assert ruff.invocations[1].arguments[1:3] == ("ruff", "check")
    assert next(g for g in invocations if g.gate == "frontend_build").invocations[0].arguments == (
        "build",
    )


def test_focused_targets_come_only_from_deterministic_plan():
    expected = plan(affected_backend_tests=("apps/api/tests/test_api.py",))
    backend = next(g for g in describe_invocations(expected) if g.gate == "backend_tests")
    assert backend.invocations[0].arguments == (
        "-m",
        "pytest",
        "tests/test_api.py",
        "--timeout=300",
    )
    full = next(
        g
        for g in describe_invocations(
            plan(boundary="publication", affected_backend_tests=("apps/api/tests/test_api.py",))
        )
        if g.gate == "backend_tests"
    )
    assert full.invocations[0].arguments == ("-m", "pytest", "tests", "--timeout=300")


@pytest.mark.parametrize("packaged_file", ["catalog.py", "validation_runner.py"])
def test_approved_execution_plan_rejects_packaged_invocation_policy_drift(
    monkeypatch, packaged_file
):
    from pathlib import Path

    from app.development_validation.evidence import verify_plan

    approved = plan(boundary="publication")
    read_text = Path.read_text

    def updated(path, *args, **kwargs):
        text = read_text(path, *args, **kwargs)
        return text + "\n# updated invocation policy\n" if path.name == packaged_file else text

    monkeypatch.setattr(Path, "read_text", updated)
    assert plan(boundary="publication").execution_plan_hash != approved.execution_plan_hash
    with pytest.raises(ValueError):
        verify_plan(approved)
    with pytest.raises(ValueError):
        describe_invocations(approved)


def test_browser_acceptance_requires_browser_and_office_invocations():
    expected = plan(boundary="publication", browser_required=True)
    browser = next(g for g in describe_invocations(expected) if g.gate == "browser_acceptance")
    assert len(browser.invocations) == 2
    normal, office = browser.invocations
    assert normal.arguments == office.arguments == ("scripts/smoke-local-planning.py",)
    assert normal.environment == (("JARVIS_SMOKE_BROWSER", "true"),)
    assert office.environment == (
        ("JARVIS_SMOKE_BROWSER", "true"),
        ("JARVIS_SMOKE_OFFICE", "true"),
    )


@pytest.mark.parametrize(
    "field,value",
    [
        ("arguments", ("-c", "arbitrary python")),
        ("working_directory", "."),
        ("program", "python"),
    ],
)
def test_rehashed_forged_invocations_rejected(field, value):
    expected = plan(boundary="publication")
    groups = list(describe_invocations(expected))
    index = next(i for i, g in enumerate(groups) if g.gate == "frontend_build")
    group = groups[index]
    altered = group.invocations[0].model_copy(update={field: value})
    forged = group.model_copy(update={"invocations": (altered,)})
    forged = forged.model_copy(
        update={
            "invocation_digest": digest(
                forged.model_dump(mode="json", exclude={"invocation_digest"})
            )
        }
    )
    groups[index] = forged
    with pytest.raises(ValueError):
        verify_invocations(expected, groups)


def test_caller_claims_never_enable_execution_or_invoke_callbacks(monkeypatch):
    calls = []
    runner = DisabledValidationRunner()
    monkeypatch.setenv("JARVIS_VALIDATION_EXECUTION_ENABLED", "true")
    for invocation_parameters in [
        dict(),
        dict(approved=True, sandbox_verified=True),
        dict(launch=lambda *args: calls.append(args)),
        dict(plan=plan(), invocations=describe_invocations(plan())),
    ]:
        with pytest.raises(DomainError) as failure:
            runner.execute(**invocation_parameters)
        assert failure.value.code == "VALIDATION_EXECUTION_ISOLATION_UNAVAILABLE"
    assert not calls
    assert not runner.availability().enabled and not runner.availability().isolation_implemented
    with pytest.raises(ValueError):
        RunnerAvailability(gates=runner.availability().gates, enabled=True)


def test_invocation_iterator_is_bounded_before_candidate_materialization():
    expected = plan(boundary="publication")
    item = describe_invocations(expected)[0]
    consumed = []

    def unbounded_candidates():
        while True:
            consumed.append(1)
            yield item

    with pytest.raises(ValueError):
        verify_invocations(expected, unbounded_candidates())
    assert len(consumed) <= 10


@pytest.mark.parametrize("valid", [True, False])
def test_native_hyperv_absence_requires_fresh_successful_binding(hyperv_binding, valid):
    from app.validation_runner.hyper_v import NativeHyperVAdapter

    calls = []

    class Transport:
        def invoke(self, binding, operation):
            assert operation == "absence"
            calls.append(operation)
            return {
                "absent": valid,
                "vmId": str(binding.vm_id),
                "hostMachineGuid": str(binding.host_machine_guid),
                "ownershipDigest": binding.ownership_digest,
            }

    adapter = NativeHyperVAdapter(Transport(), authority_check=lambda *_: None)
    if valid:
        adapter.require_absent(hyperv_binding)
        adapter.require_absent(hyperv_binding)
        assert calls == ["absence", "absence"]
    else:
        with pytest.raises(DomainError):
            adapter.require_absent(hyperv_binding)


@pytest.mark.parametrize(
    "failure",
    [
        None,
        "extra",
        "identity",
        "acl",
        "running",
        "revoked",
        "interrupted",
        "hardlink",
        "ads",
        "nested",
    ],
)
def test_native_registered_storage_cleanup_fixture(
    isolation_bundle, hyperv_binding, tmp_path, monkeypatch, failure
):
    """Real Windows fixture handles/deletion; ACL and VM guards are mocks."""
    import os

    from app.models.validation_cleanup import (
        OwnedStorageEntry,
        StorageIdentity,
        StorageRegistration,
    )
    from app.validation_runner import cleanup
    from app.validation_runner.cleanup import cleanup_registered_storage

    if os.name != "nt":
        pytest.skip("Native Windows cleanup fixture")
    _, owner, capsule, _ = isolation_bundle
    root = tmp_path / "dedicated"
    root.mkdir()
    allocation = root / ("jarvis-validation-" + "a" * 32)
    allocation.mkdir()
    file_parent = allocation
    if failure == "nested":
        file_parent = allocation / "VirtualMachines"
        file_parent.mkdir()
    file = file_parent / "guest.vhdx"
    file.write_bytes(b"owned temporary fixture only")
    service_sid = "S-1-5-21-1-2-3-4567"

    def acl(fd, expected_sid):
        if failure == "acl" or expected_sid != service_sid:
            cleanup.refuse()

    monkeypatch.setattr(cleanup, "private_acl", acl)

    def identity(path):
        info = path.stat()
        return StorageIdentity(volume_id=info.st_dev, file_id=info.st_ino)

    record = StorageRegistration(
        binding=hyperv_binding,
        owner=owner,
        journal_digest=capsule.journal_digest,
        dedicated_root_identity=identity(root),
        allocation_identity=identity(allocation),
        allocation_name=allocation.name,
        service_sid=service_sid,
        entries=(
            (
                OwnedStorageEntry(
                    path="VirtualMachines", kind="directory", identity=identity(file_parent)
                ),
            )
            if failure == "nested"
            else ()
        )
        + (
            OwnedStorageEntry(
                path=file.relative_to(allocation).as_posix(), kind="file", identity=identity(file)
            ),
        ),
    )
    if failure == "extra":
        (allocation / "unexpected.bin").write_bytes(b"never delete unknown content")
    elif failure == "hardlink":
        os.link(file, tmp_path / "external-link")
    elif failure == "ads":
        type(file)(str(file) + ":forged").write_bytes(b"unexpected alternate stream")
    elif failure == "identity":
        record = record.model_copy(
            update={
                "entries": (
                    record.entries[0].model_copy(
                        update={
                            "identity": record.entries[0].identity.model_copy(
                                update={"file_id": 1}
                            ),
                        }
                    ),
                )
            }
        )
    guard_calls = []

    def guard(*_):
        guard_calls.append(1)
        if failure == "revoked" and len(guard_calls) >= 3:
            raise DomainError("CLEANUP_REVOKED", "Cleanup permission revoked", 409)
        if failure == "interrupted" and len(guard_calls) == 4:
            raise DomainError("CLEANUP_CRASH", "Simulated interruption", 409)

    def absent(_):
        if failure == "running":
            raise DomainError("VM_REGISTERED", "VM still registered", 409)

    if failure and failure != "nested":
        with pytest.raises(DomainError):
            cleanup_registered_storage(
                root, record, authority_check=guard, require_vm_absent=absent
            )
        if failure == "interrupted":
            assert not file.exists() and allocation.exists()
            outcome = cleanup_registered_storage(
                root, record, authority_check=guard, require_vm_absent=absent
            )
            assert outcome["registered_storage_absent"] and not allocation.exists()
        else:
            assert file.exists() and allocation.exists()
    else:
        outcome = cleanup_registered_storage(
            root, record, authority_check=guard, require_vm_absent=absent
        )
        assert outcome["registered_storage_absent"] and not outcome["capacity_released"]
        assert root.exists() and not allocation.exists()
        repeated = cleanup_registered_storage(
            root, record, authority_check=guard, require_vm_absent=absent
        )
        assert repeated["registered_storage_absent"] and not repeated["capacity_released"]


def test_native_acl_refuses_unenrolled_owner_without_deletion(tmp_path):
    import os

    from app.validation_runner.cleanup import private_acl

    if os.name != "nt":
        pytest.skip("Native Windows ACL inspection")
    file = tmp_path / "unregistered.bin"
    file.write_bytes(b"preserve")
    fd = os.open(file, os.O_RDONLY | os.O_BINARY)
    try:
        with pytest.raises(DomainError):
            private_acl(fd, "S-1-5-21-1-2-3-4567")
    finally:
        os.close(fd)
    assert file.read_bytes() == b"preserve"


@pytest.mark.parametrize(
    "case",
    [
        "valid",
        "owner",
        "public",
        "unprotected",
        "callback",
        "error",
        "media",
        "other_vm",
        "executable",
        "inherit",
        "write",
        "foreign_media",
        "ordinary_file",
    ],
)
def test_cleanup_acl_policy_deterministically_rejects_unsafe_descriptors(monkeypatch, case):
    import ctypes
    import sys
    from types import SimpleNamespace
    from uuid import UUID

    from app.validation_runner import cleanup

    vm = UUID("00000001-0002-0000-0300-000004000000")
    assert cleanup.vm_reader(vm) == "S-1-5-83-1-1-2-3-4"
    media = case in {
        "media",
        "other_vm",
        "executable",
        "inherit",
        "write",
        "foreign_media",
        "ordinary_file",
    }
    service = "S-1-5-21-1-2-3-4567" if not media or case == "foreign_media" else "S-1-5-32-544"
    owner = ctypes.create_string_buffer(16)
    descriptor = ctypes.create_string_buffer(16)
    dacl = ctypes.create_string_buffer(8)
    ctypes.c_ushort.from_buffer(dacl, 4).value = 1
    entry = ctypes.create_string_buffer(32)
    entry[0] = b"\x09" if case == "callback" else b"\x00"
    strings, freed = [], []
    if media:
        ctypes.c_uint32.from_buffer(entry, 4).value = 0x120089 | {"executable": 32, "write": 2}.get(
            case, 0
        )
        if case == "inherit":
            entry[1] = b"\x10"

    def get(handle, kind, flags, owner_out, group_out, dacl_out, sacl_out, descriptor_out):
        owner_out._obj.value = ctypes.addressof(owner)
        dacl_out._obj.value = ctypes.addressof(dacl)
        descriptor_out._obj.value = ctypes.addressof(descriptor)
        return 5 if case == "error" else 0

    def control(pointer, flags_out, revision_out):
        flags_out._obj.value = 0 if case == "unprotected" else 0x1000
        return 1

    def ace(pointer, index, entry_out):
        entry_out._obj.value = ctypes.addressof(entry)
        return 1

    def convert(pointer, output):
        address = pointer.value if hasattr(pointer, "value") else pointer
        sid = service
        if case == "owner" and address == ctypes.addressof(owner):
            sid = "S-1-5-21-9-9-9-9"
        if case == "public" and address == ctypes.addressof(entry) + 8:
            sid = "S-1-1-0"
        if media and address == ctypes.addressof(entry) + 8:
            sid = cleanup.vm_reader(vm) if case != "other_vm" else "S-1-5-83-1-1-2-3-5"
        text = ctypes.create_unicode_buffer(sid)
        strings.append(text)
        output._obj.value = ctypes.addressof(text)
        return 1

    def free(pointer):
        freed.append(pointer.value)

    advapi = SimpleNamespace(
        GetSecurityInfo=get,
        GetSecurityDescriptorControl=control,
        GetAce=ace,
        ConvertSidToStringSidW=convert,
    )
    kernel = SimpleNamespace(LocalFree=free)
    monkeypatch.setitem(sys.modules, "msvcrt", SimpleNamespace(get_osfhandle=lambda fd: fd))
    monkeypatch.setattr(
        ctypes, "WinDLL", lambda name, **_: advapi if name == "advapi32" else kernel, raising=False
    )
    allowed = vm if media and case != "ordinary_file" else None
    if case in {"valid", "media"}:
        cleanup.private_acl(123, service, media_vm=allowed)
    else:
        with pytest.raises(DomainError):
            cleanup.private_acl(123, service, media_vm=allowed)
    assert ctypes.addressof(descriptor) in freed


@pytest.mark.parametrize("isolation_wall,command_wall", [(2, 30), (30, 2)])
@pytest.mark.parametrize("isolation_output,command_output", [(7, 100), (100, 7)])
@pytest.mark.parametrize("authority_seconds", [1, 30])
def test_guest_execution_shares_stricter_limits_across_invocations(
    isolation_bundle,
    monkeypatch,
    isolation_wall,
    command_wall,
    isolation_output,
    command_output,
    authority_seconds,
):
    from datetime import UTC, datetime, timedelta
    from pathlib import PurePosixPath
    from types import SimpleNamespace

    from app.models.validation_isolation import IsolationLimits
    from app.validation_runner import guest_systemd as guest

    plan, owner, capsule, _ = isolation_bundle
    command = SimpleNamespace(timeout_seconds=command_wall, output_limit_bytes=command_output)
    selected = SimpleNamespace(
        gate="backend_ruff",
        command=command,
        invocations=("first", "second"),
        invocation_digest="a" * 64,
    )
    monkeypatch.setattr(guest, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(guest.os, "geteuid", lambda: 0, raising=False)
    monkeypatch.setattr(guest, "describe_invocations", lambda _: (selected,))
    monkeypatch.setattr(guest, "verify_linux_guest_source", lambda *args, **kwargs: None)
    # Kernel/namespace fixture: concrete durable persistence has separate native
    # Linux filesystem tests; never claim this fake root is an accepted guest.
    claims = []
    monkeypatch.setattr(guest, "claim_execution_once", lambda *args, **kwargs: claims.append(args))
    monkeypatch.setattr(guest, "monotonic", lambda: 100)
    now = datetime.now(UTC)
    monkeypatch.setattr(guest, "datetime", SimpleNamespace(now=lambda zone: now))
    executor = guest.ProtectedGuestExecutor(
        None,
        rootfs="/rootfs",
        source_root="/source",
        spool_root="/spool",
        programs={},
        limits=IsolationLimits(
            memory_bytes=2147483648,
            cpu_count=1,
            disk_bytes=1073741824,
            process_count=8,
            wall_seconds=isolation_wall,
            output_bytes=isolation_output,
        ),
        authority_check=lambda: None,
        source_check=lambda *_: None,
        claim_execution=lambda *_: claims.append("native-authority"),
    )
    executor.rootfs, executor.source, executor.spool = map(
        PurePosixPath, ("/rootfs", "/source", "/spool")
    )
    calls = []

    def run(unit, invocation, selected_command, deadline, output):
        assert len(claims) == 2 and claims[1] == "native-authority"
        assert deadline == 100 + min(2, authority_seconds)
        assert selected_command is command
        calls.append(invocation)
        # Combined stdout/stderr fits on the first invocation, but not the second.
        output.consume(b"out")
        output.consume(b"err")
        return {"output_bytes": 6}

    monkeypatch.setattr(executor, "_run", run)
    with pytest.raises(DomainError, match="Protected guest execution"):
        executor.execute(
            plan,
            capsule,
            owner,
            "command",
            "backend_ruff",
            execution_deadline=now + timedelta(seconds=authority_seconds),
        )
    assert calls == ["first", "second"]


def test_guest_output_budget_accepts_exact_combined_limit_then_refuses():
    from app.validation_runner.guest_systemd import _OutputBudget

    output = _OutputBudget(7)
    output.consume(b"stdout")
    output.consume(b"e")
    assert output.remaining == 0
    with pytest.raises(DomainError):
        output.consume(b"x")
    assert output.remaining == 0


def test_concrete_guest_claim_refuses_unsupported_host_before_io(
    isolation_bundle, tmp_path, monkeypatch
):
    from types import SimpleNamespace

    from app.validation_runner import guest_systemd as guest

    plan, owner, _, _ = isolation_bundle
    monkeypatch.setattr(guest, "sys", SimpleNamespace(platform="win32"))
    with pytest.raises(DomainError):
        guest.claim_execution_once(
            tmp_path, owner, "command", describe_invocations(plan)[0], authority_check=lambda: None
        )
    assert list(tmp_path.iterdir()) == []


@pytest.mark.skipif(__import__("sys").platform != "linux", reason="native Linux directory fsync")
@pytest.mark.parametrize("attack", ["none", "partial", "file_sync", "directory_sync", "stop"])
def test_native_guest_claim_is_exclusive_and_durable(tmp_path, monkeypatch, attack):
    import os
    from contextlib import ExitStack

    from app.tool_execution.filesystem import open_directory
    from app.validation_runner import guest_systemd as guest

    calls, sync = [], os.fsync

    def fsync(fd):
        calls.append(fd)
        if (attack == "file_sync" and len(calls) == 1) or (
            attack == "directory_sync" and len(calls) == 2
        ):
            raise OSError("storage unavailable")
        sync(fd)

    def guard():
        if attack == "stop" and calls:
            raise DomainError("EMERGENCY_STOP_ACTIVE", "stop", 423)

    monkeypatch.setattr(guest.os, "fsync", fsync)
    name = ".jarvis-command-" + "a" * 64
    if attack == "partial":
        (tmp_path / name).write_bytes(b"partial")
    with ExitStack() as stack:
        root = open_directory(stack, tmp_path, internal=True)
        if attack == "none":
            guest._persist_execution_claim(root, name, b"original command", guard)
            assert (tmp_path / name).read_bytes() == b"original command"
            assert len(calls) == 2 and calls[-1] == root.fd
        else:
            with pytest.raises(DomainError):
                guest._persist_execution_claim(root, name, b"original command", guard)
        # No successful retry after an earlier write, partial record or sync loss.
        with pytest.raises(DomainError):
            guest._persist_execution_claim(root, name, b"replacement command", lambda: None)
    assert (tmp_path / name).exists()


@pytest.mark.skipif(__import__("sys").platform != "linux", reason="native Linux directory fsync")
def test_native_guest_claim_competing_threads_and_child_restart(tmp_path):
    import os
    import subprocess
    import sys
    from concurrent.futures import ThreadPoolExecutor
    from contextlib import ExitStack

    from app.tool_execution.filesystem import open_directory
    from app.validation_runner.guest_systemd import _persist_execution_claim

    name = ".jarvis-command-" + "b" * 64
    with ExitStack() as stack:
        root = open_directory(stack, tmp_path, internal=True)

        def claim():
            try:
                _persist_execution_claim(root, name, b"command", lambda: None)
                return True
            except DomainError:
                return False

        with ThreadPoolExecutor(max_workers=4) as pool:
            assert sum(pool.map(lambda _: claim(), range(4))) == 1
        assert (tmp_path / name).read_bytes() == b"command"

    other = ".jarvis-command-" + "c" * 64
    script = """import os, sys
from contextlib import ExitStack
from pathlib import Path
from app.tool_execution.filesystem import open_directory
from app.validation_runner.guest_systemd import _persist_execution_claim
with ExitStack() as stack:
    root = open_directory(stack, Path(sys.argv[1]), internal=True)
    _persist_execution_claim(root, sys.argv[2], b"original", lambda: None)
    os._exit(75)
"""
    result = subprocess.run(
        [sys.executable, "-c", script, str(tmp_path), other],
        env={**os.environ, "PYTHONPATH": os.getcwd()},
        timeout=30,
    )
    assert result.returncode == 75
    with ExitStack() as stack:
        root = open_directory(stack, tmp_path, internal=True)
        with pytest.raises(DomainError):
            _persist_execution_claim(root, other, b"replayed", lambda: None)
    assert (tmp_path / other).read_bytes() == b"original"


@pytest.mark.skipif(__import__("sys").platform != "linux", reason="native Linux directory fsync")
@pytest.mark.parametrize("link", ["symbolic", "hard"])
def test_native_guest_claim_cannot_overwrite_linked_files(tmp_path, link):
    import os
    from contextlib import ExitStack

    from app.tool_execution.filesystem import open_directory
    from app.validation_runner.guest_systemd import _persist_execution_claim

    target = tmp_path / "original"
    target.write_bytes(b"untouched")
    name = ".jarvis-command-" + "d" * 64
    if link == "symbolic":
        (tmp_path / name).symlink_to(target)
    else:
        os.link(target, tmp_path / name)
    with ExitStack() as stack:
        root = open_directory(stack, tmp_path, internal=True)
        with pytest.raises(DomainError):
            _persist_execution_claim(root, name, b"replacement", lambda: None)
    assert target.read_bytes() == b"untouched"


@pytest.mark.parametrize("mismatch", ["none", "absent", "lock", "manifest", "extra"])
def test_guest_frontend_inputs_bound_to_protected_image(mismatch):
    from types import SimpleNamespace

    from app.validation_runner.guest_systemd import verify_frontend_inputs

    def file(name, digest):
        return SimpleNamespace(path="apps/web/" + name, content_digest=digest)

    files = [file("package.json", "a" * 64), file("pnpm-lock.yaml", "b" * 64)]
    if mismatch == "absent":
        files.pop()
    if mismatch == "extra":
        files.append(file("pnpm-workspace.yaml", "c" * 64))
    pins = (
        ("c" if mismatch == "manifest" else "a") * 64,
        ("d" if mismatch == "lock" else "b") * 64,
    )
    capsule = SimpleNamespace(files=files)
    if mismatch == "none":
        verify_frontend_inputs(capsule, pins)
        with pytest.raises(DomainError):
            verify_frontend_inputs(capsule, None)
    else:
        with pytest.raises(DomainError):
            verify_frontend_inputs(capsule, pins)


@pytest.mark.parametrize(
    "bad", ["../../etc", "system.slice", "jarvis-validation-" + "0" * 31 + ".service"]
)
def test_guest_slice_rejects_foreign_identity(bad):
    from app.validation_runner.guest_systemd import unit_slice

    with pytest.raises(DomainError):
        unit_slice(bad)


def test_enrolled_guest_powershell_prestart_boundaries():
    """Evaluate only the inspected read-only preflight with synthetic Hyper-V objects."""
    import os
    import subprocess
    from pathlib import Path

    if os.name != "nt":
        pytest.skip("Windows PowerShell only")
    script = Path(__file__).resolve().parents[3] / "scripts/start-enrolled-guest.ps1"
    executable = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    text = script.read_text()
    assert text.count("Start-VM -VM $vm ") == 1
    assert text.index("[IO.FileMode]::CreateNew") < text.index("Start-VM -VM $vm ")
    check = (
        "function Assert-Current {"
        + text.split("function Assert-Current {", 1)[1].split("\n}\ntry {", 1)[0]
        + "\n}"
    )
    assert "Start-VM" not in check
    code = (
        r"""
$ErrorActionPreference='Stop'
$PSModuleAutoLoadingPreference='None'
function Get-VM { $item }
function Get-VMFirmware { $fw }
function Get-VMHardDiskDrive { @{Path=$osDisk} }
function Get-VMDvdDrive { @{Path=$source} }
function Get-VMNetworkAdapter { if ($case -eq 'network'){1} }
function Get-VMIntegrationService { }
function Get-VMComPort { }
function Get-VMSnapshot { }
function Get-VHD { $disk }
$VmId=[Guid]::NewGuid()
$OwnerDigest='a'*64
$osDisk='C:\fixed\service.vhdx'
$source='C:\fixed\source.iso'
$base='C:\fixed\base.vhdx'
$enrolled=@{vmName='fixed';memoryBytes=4GB;cpuCount=2;diskBytes=32GB}
"""
        + check
        + r"""
foreach($case in 'pass','network','owner','disk','firmware','order','running','capacity','expiry'){
 $DeadlineMs=[DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()+120000
 $item=@{Name='fixed';Notes="jarvis-validation-v1:$OwnerDigest";State='Off';Generation=2;AutomaticStartAction='Nothing';AutomaticStopAction='TurnOff';CheckpointType='Disabled';AutomaticCheckpointsEnabled=$false;DynamicMemoryEnabled=$false;MemoryStartup=4GB;ProcessorCount=2}
 $fw=@{SecureBoot='On';SecureBootTemplate='MicrosoftUEFICertificateAuthority';BootOrder=@(@{Device=@{Path=$osDisk}})}
 $disk=@{VhdType='Differencing';ParentPath=$base;Attached=$false;Size=32GB}
 switch($case){
  'owner' {$item.Notes='foreign'}
  'disk' {$disk.ParentPath='other'}
  'firmware' {$fw.SecureBoot='Off'}
  'order' {$fw.BootOrder[0].Device.Path=$source}
  'running' {$item.State='Running'}
  'capacity' {$item.MemoryStartup=8GB}
  'expiry' {$DeadlineMs=0}
 }
 $ok=$false
 try{$r=Assert-Current;$ok=($r.Name -eq 'fixed')}catch{if($case -eq 'pass'){throw}}
 if($ok -ne ($case -eq 'pass')){throw "unexpected $case"}
}
'passed'
"""
    )
    result = subprocess.run(
        [str(executable), "-NoProfile", "-NonInteractive", "-Command", code],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    assert result.stdout.strip() == "passed"


def _blank_supervised_template():
    import json
    from hashlib import sha256

    from app.validation_runner.guest_image_slots import BLOCK_SIZE, CREDENTIAL_NAMES, slot_marker
    from app.validation_runner.guest_template import SIZES, read_layout

    image = bytearray(BLOCK_SIZE)
    credentials = {}
    for name in CREDENTIAL_NAMES:
        credentials[name] = len(image)
        image.extend(slot_marker(name).ljust(BLOCK_SIZE, b"\0"))
    slots = {}
    for name, size in SIZES.items():
        slots[name] = list(range(len(image), len(image) + size, BLOCK_SIZE))
        image.extend(b" " * size)
    # Preserve the real 512-byte-aligned Ubuntu partition tail.
    image.extend(b"t" * 3584)
    digest = sha256(image).hexdigest()
    raw = json.dumps(
        dict(
            schema="jarvis-supervised-template-v1",
            imageByteCount=len(image),
            imageSha256=digest,
            credentials=credentials,
            configuration=slots,
        )
    ).encode()
    return bytes(image), read_layout(raw, sha256(raw).hexdigest(), digest)


def _template_bundle():
    from app.validation_runner.guest_unit_generator import DROP_IN

    name = "jv" + "a" * 32 + ".slice"
    units = {
        name: "[Unit]\nDescription=Jarvis single invocation accounting\n"
        "[Slice]\nCPUAccounting=yes\nMemoryAccounting=yes\nTasksAccounting=yes\n"
        "CPUQuota=200%\nMemoryMax=2123000000\nTasksMax=44\n",
        DROP_IN: f"[Unit]\nRequires={name}\nAfter={name}\n[Service]\nRestart=no\n"
        "LoadCredential=assignment.json:/etc/jarvis-validation/assignment.json\n"
        "LoadCredential=command.key:/etc/jarvis-validation/command.key\n"
        "LoadCredential=observation.key:/etc/jarvis-validation/observation.key\n"
        "LoadCredential=boot.key:/etc/jarvis-validation/boot.key\n",
    }
    return {"profile": {"test": 1}, "assignment": {"test": 2}, "units": units}


def test_supervised_template_replays_only_an_identical_protected_copy(tmp_path):
    import io
    import json
    from hashlib import sha256

    from app.validation_runner.guest_template import assignment_blocks, copy_partition

    image, layout = _blank_supervised_template()
    bundle = json.dumps(_template_bundle()).encode()
    checks = []
    keys = {k: bytes([i]) * 32 for i, k in enumerate(layout["credentials"], 1)}
    expected = bytearray(image)
    for offset, data in assignment_blocks(layout, bundle).items():
        expected[offset : offset + 4096] = data
    for name, offset in layout["credentials"].items():
        expected[offset : offset + 32] = keys[name]
    path = tmp_path / "private"
    args = layout, bundle, keys, lambda: checks.append(True)
    with path.open("x+b") as f:
        pin = copy_partition(io.BytesIO(image), f, *args)
    assert (
        pin == sha256(expected).hexdigest() and path.read_bytes() == expected and len(checks) >= 3
    )
    with path.open("rb") as f:
        assert copy_partition(io.BytesIO(image), f, *args, replay=True) == pin
    path.write_bytes(expected[:-1])
    with path.open("rb") as f, pytest.raises(DomainError):
        copy_partition(io.BytesIO(image), f, *args, replay=True)


@pytest.mark.parametrize(
    "case",
    [
        "digest",
        "overflow",
        "overlap",
        "alignment",
        "extra",
        "length",
        "mutable_marker",
        "key",
        "revoked",
        "injected_slice",
        "injected_dropin",
        "oversize",
    ],
)
def test_supervised_template_rejects_wrong_layout_or_assignment(case, tmp_path):
    import io
    import json
    from hashlib import sha256

    from app.validation_runner.guest_template import DROP_IN, copy_partition, read_layout

    image, layout = _blank_supervised_template()
    bundle = _template_bundle()
    keys = {k: bytes([i]) * 32 for i, k in enumerate(layout["credentials"], 1)}
    configuration = layout["configuration"]["profile.json"]
    if case == "digest":
        image = b"x" + image[1:]
    elif case == "overflow":
        configuration[0] = len(image)
    elif case == "overlap":
        configuration[0] = layout["credentials"]["boot.key"]
    elif case == "alignment":
        configuration[0] += 1
    elif case == "extra":
        layout["executable"] = "custom"
    elif case == "length":
        configuration.pop()
    elif case == "mutable_marker":
        image = image[:-3585] + b"!" + image[-3584:]
        layout["imageSha256"] = sha256(image).hexdigest()
    elif case == "key":
        keys["observation.key"] = keys["command.key"]
    elif case == "injected_slice":
        bundle["units"]["../custom.service"] = "foreign"
    elif case == "injected_dropin":
        bundle["units"][DROP_IN] += "Restart=always\n"
    elif case == "oversize":
        bundle["profile"]["test"] = "x" * 16385

    def guard():
        if case == "revoked":
            raise PermissionError

    raw = json.dumps(layout).encode()
    with (
        (tmp_path / "private").open("x+b") as f,
        pytest.raises((DomainError, ValueError, PermissionError)),
    ):
        current = read_layout(raw, sha256(raw).hexdigest(), layout["imageSha256"])
        copy_partition(io.BytesIO(image), f, current, json.dumps(bundle).encode(), keys, guard)
    assert not (tmp_path / "private").read_bytes()


@pytest.mark.skipif(os.name != "nt", reason="Requires Windows PowerShell file sharing")
def test_supervised_disk_interlock_prevents_start_after_abort(tmp_path):
    import subprocess

    scripts = Path(__file__).resolve().parents[3] / "scripts"
    start = (scripts / "start-enrolled-guest.ps1").read_text()
    install = (scripts / "install-supervised-gate.ps1").read_text()
    assert (
        start.index("$gate=New-LaunchMarker")
        < start.index("$file=New-LaunchMarker")
        < start.index("Start-VM -VM $vm")
    )
    assert '("gate-"+$active.storageSha256+".claim")' in start
    check = install[
        install.index("function Read-LaunchMarker") : install.index("function Restore-AbortedDisk")
    ]
    assert "Start-VM -VM" not in check and "Set-VM" not in check
    # Exercise real Windows CreateNew/exclusive sharing, using the temporary
    # test user's ACL. No Hyper-V module, real enrollment or protected files.
    check = (
        check[: check.index("        $acl = ")]
        + """
        $stream = [IO.File]::Open($marker,'CreateNew','Write','None')
"""
        + check[check.index("        try {\n            $raw = ") :]
    )
    runner = tmp_path / "check.ps1"
    runner.write_text(
        r"""
$ErrorActionPreference='Stop'
Set-StrictMode -Version Latest
$root=$PSScriptRoot
$SealSha256='1'*64
$claim='2'*64
function Assert-PrivateItem([string]$Path) {
    if ([IO.Path]::GetDirectoryName($Path) -cne $root) { throw 'Foreign path' }
}
function Get-CimInstance { @{ LastBootUpTime=[datetime]::UtcNow.AddHours(-1) } }
function Assert-Closed {
    $failed=$false
    try { $null=Close-AssignedStart } catch { $failed=$true }
    if (-not $failed) { throw 'Unresolved state accepted' }
}
"""
        + check
        + r"""
$StorageSha256='a'*64
if ((Close-AssignedStart) -cne 'blocked-before-start') { throw 'Unprotected disk' }
if ((Close-AssignedStart) -cne 'blocked-before-start') { throw 'Retry failed' }
$failed=$false
try {
    $file=[IO.File]::Open("$root\gate-$StorageSha256.claim",'CreateNew','Write','None')
    $file.Dispose()
} catch [IO.IOException] { $failed=$true }
if (-not $failed) { throw 'Reissued after abort' }
$StorageSha256='b'*64
$marker="$root\gate-$StorageSha256.claim"
$busy=[IO.File]::Open($marker,'CreateNew','Write','None')
try { Assert-Closed } finally { $busy.Dispose() }
Assert-Closed
[IO.File]::WriteAllText($marker,"boot:$claim")
if ((Close-AssignedStart) -cne 'blocked-before-native-claim') { throw 'Lost pre-claim stop' }
$pending="$root\start-$claim.claim"
[IO.File]::WriteAllBytes($pending,[byte[]]@(0))
Assert-Closed
[IO.File]::WriteAllText($pending,("running:"+'c'*64))
Assert-Closed
foreach ($state in @("running:$claim","closed:$claim")) {
    [IO.File]::WriteAllText($pending,$state)
    if ((Close-AssignedStart) -cne $state) { throw 'Lost claim' }
    if ([IO.File]::ReadAllText($pending) -cne $state) { throw 'Overwritten evidence' }
}
""",
        encoding="ascii",
    )
    executable = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    subprocess.run(
        [executable, "-NoProfile", "-NonInteractive", "-File", runner],
        cwd=tmp_path,
        check=True,
        timeout=30,
    )


@pytest.mark.skipif(os.name != "nt", reason="Windows PowerShell enrollment procedure")
def test_supervised_offline_media_upgrade_and_exact_restore(tmp_path):
    import subprocess

    release = (
        Path(__file__).resolve().parents[3] / "scripts/install-supervised-release.ps1"
    ).read_text()
    functions = release[
        release.index("function Get-MediaLayout") : release.index("function Assert-Runtime")
    ]
    assert "Start-VM" not in functions
    # Only extracted functions with local, non-elevated Hyper-V test doubles.
    runner = tmp_path / "media.ps1"
    runner.write_text(
        r"""
$ErrorActionPreference='Stop'
Set-StrictMode -Version Latest
$root=$PSScriptRoot
$enrollment='fixture'
$enrollmentPin='1'*64
$start='start'
$oldStart='2'*64
$ManifestSha256='3'*64
function Read-Manifest { @{vmId=[guid]::Empty; vmName='trial';ownershipDigest='fixed'} }
function Assert-Pin {}
function Confirm-Action {}
function Assert-OfflineBaseline {}
function Assert-ProtectedItem([string]$File,[switch]$Strict) {
    if ([IO.Path]::GetDirectoryName($File) -cne $root) {throw 'wrong path'}
}
function Save-PrivateFile([string]$File,[IO.Stream]$Content) {
    Assert-ProtectedItem $File
    [IO.File]::WriteAllBytes($File,$Content.ToArray())
}
$item=[pscustomobject]@{State='Off';Name='trial';Notes='jarvis-validation-v1:fixed'}
$disk=[pscustomobject]@{Id='disk';Path=(Join-Path $root 'trial\guest.vhdx');ControllerNumber=0;ControllerLocation=0}
$dvd=[pscustomobject]@{Id='dvd';Path=$null;ControllerNumber=0;ControllerLocation=1}
function Get-VM { $script:item }
function Get-VMFirmware {
    $boot=@(foreach($d in $script:sequence){[pscustomobject]@{Device=$d}})
    return @{SecureBoot='On';SecureBootTemplate='MicrosoftUEFICertificateAuthority';BootOrder=$boot}
}
function Get-VMHardDiskDrive { $script:disk }
function Get-VMDvdDrive { if ($script:exists) { $script:dvd } }
function Add-VMDvdDrive {
    if ($script:exists) { throw 'duplicate drive' }
    $script:exists=$true
    $script:sequence=@($script:disk,$script:dvd)
}
function Set-VMFirmware($VM,$BootOrder){$script:sequence=$BootOrder}
function Remove-VMDvdDrive($VMDvdDrive){
    if ($VMDvdDrive.Id -cne 'dvd') {throw 'unrelated drive'}
    $script:exists=$false
    $script:sequence=@($script:disk)
}
"""
        + functions
        + r"""
foreach ($case in 'missing','opticalFirst','diskOnly'){
    $manifest=@{commit=$case}
    $exists=$case -ne 'missing'
    $sequence=@($disk)
    if ($case -eq 'opticalFirst') { $sequence=@($dvd,$disk) }
    $initial=Get-MediaLayout
    $Action='PrepareMedia'
    Set-ReviewedMedia
    Set-ReviewedMedia
    $installed=Get-MediaLayout
    if (-not $exists -or $installed.Order -cne 'disk') { throw 'setup failed' }
    if ($case -eq 'diskOnly') {
        if (Test-Path -LiteralPath (Join-Path $root 'media-before-diskOnly.json')) { throw 'changed known-good layout' }
        continue
    }
    $Action='RestoreMedia'
    $dvd.Path='foreign'
    $failed=$false
    try { Set-ReviewedMedia } catch { $failed=$true }
    if (-not $failed) { throw 'mounted media modified' }
    $dvd.Path=$null
    $item.State='Running'
    $failed=$false
    try { Set-ReviewedMedia } catch { $failed=$true }
    if (-not $failed) { throw 'running guest modified' }
    $item.State='Off'
    Set-ReviewedMedia
    $restored=Get-MediaLayout
    if ($restored.Order -cne $initial.Order -or $restored.Media.Count -ne $initial.Media.Count) { throw 'wrong rollback' }
}
""",
        encoding="ascii",
    )
    executable = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    subprocess.run(
        [executable, "-NoProfile", "-NonInteractive", "-File", runner],
        cwd=tmp_path,
        check=True,
        timeout=30,
    )
