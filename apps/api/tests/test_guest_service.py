import json

import pytest

from app.core.errors import DomainError
from app.validation_runner import guest_service as service
from app.validation_runner.catalog import describe_invocations
from tests.guest_evidence_testkit import binding
from tests.test_validation_runner import isolation_bundle as isolation_bundle


def test_service_requires_distinct_credentials_and_native_boot(isolation_bundle):
    plan, owner, capsule, _ = isolation_bundle
    expected = binding(plan, owner, capsule, describe_invocations(plan)[0])
    data = dict(binding=expected, command_key_id="host", observation_key_id="guest")
    raw = json.dumps(data).encode()
    boot = expected["boot_id"]
    a, b = b"h" * 32, b"g" * 32
    valid = service._decode(raw, a, b, boot, b"p" * 32)
    assert str(valid.assignment.binding.vm_id) == expected["vm_id"]
    assert "hhhhhh" not in repr(valid) and "gggggg" not in repr(valid)
    for args in (
        (raw, a, b, expected["vm_id"]),
        (raw, a, a, boot),
        (raw, b"", b, boot),
        (raw, a, bytes(32), boot),
        (raw, a, b + b, boot),
        (raw[:-1] + b',"command_key_id":"host"}', a, b, boot),
        (json.dumps(dict(data, observation_key_id="host")).encode(), a, b, boot),
        (json.dumps(dict(data, path="/tmp")).encode(), a, b, boot),
    ):
        with pytest.raises(DomainError):
            service._decode(*args, b"p" * 32)


def test_service_rejects_another_journal_before_execution(isolation_bundle, monkeypatch):
    from types import SimpleNamespace

    plan, owner, capsule, _ = isolation_bundle
    expected = binding(plan, owner, capsule, describe_invocations(plan)[0])
    data = dict(binding=expected, command_key_id="host", observation_key_id="guest")
    enrolled = service._decode(
        json.dumps(data).encode(), b"h" * 32, b"g" * 32, expected["boot_id"], b"p" * 32
    )
    monkeypatch.setattr(service, "_load", lambda: enrolled)
    other = enrolled.assignment.binding.model_copy(update={"journal_id": "other"})
    monkeypatch.setattr(
        service, "receive_guest_command", lambda **kw: SimpleNamespace(binding=other)
    )
    monkeypatch.setattr(
        service,
        "execute_source_media_command",
        lambda *a, **kw: pytest.fail("cross-journal command reached media"),
    )
    with pytest.raises(DomainError):
        service.serve_once(
            None, executor=None, authority_check=lambda: None, binding_check=lambda b: None
        )


def test_service_revocation_prevents_publication(isolation_bundle, monkeypatch):
    from types import SimpleNamespace

    plan, owner, capsule, _ = isolation_bundle
    expected = binding(plan, owner, capsule, describe_invocations(plan)[0])
    data = dict(binding=expected, command_key_id="host", observation_key_id="guest")
    enrolled = service._decode(
        json.dumps(data).encode(), b"h" * 32, b"g" * 32, expected["boot_id"], b"p" * 32
    )
    monkeypatch.setattr(service, "_load", lambda: enrolled)
    result = SimpleNamespace(binding=enrolled.assignment.binding, key_id="guest")
    monkeypatch.setattr(service, "receive_guest_command", lambda **kw: result)
    calls = []

    def execute(*args, **kw):
        calls.append("executed")
        return result

    def guard():
        if calls:
            raise PermissionError

    monkeypatch.setattr(service, "execute_source_media_command", execute)
    monkeypatch.setattr(
        service,
        "publish_guest_observation",
        lambda *a, **kw: pytest.fail("revoked result published"),
    )
    with pytest.raises(PermissionError):
        service.serve_once(None, executor=None, authority_check=guard, binding_check=lambda b: None)
    assert calls == ["executed"]


@pytest.mark.parametrize(
    "fault", ["none", "platform", "user", "owner", "writable", "mount", "file_mode", "file_owner"]
)
def test_protected_credential_boundaries(isolation_bundle, monkeypatch, fault):
    from contextlib import nullcontext
    from types import SimpleNamespace

    plan, owner, capsule, _ = isolation_bundle
    expected = binding(plan, owner, capsule, describe_invocations(plan)[0])
    data = dict(binding=expected, command_key_id="host", observation_key_id="guest")
    files = {
        "assignment.json": json.dumps(data).encode(),
        "boot.key": b"p" * 32,
        "command.key": b"h" * 32,
        "observation.key": b"g" * 32,
    }
    opened = []

    def directory(stack, path, **kw):
        opened.append(path)
        return SimpleNamespace(fd=1)

    def info(fd):
        if fd == 1:
            return SimpleNamespace(
                st_uid=int(fault == "owner"), st_mode=0o777 if fault == "writable" else 0o755
            )
        return SimpleNamespace(
            st_uid=int(fault == "file_owner"), st_mode=0o644 if fault == "file_mode" else 0o400
        )

    monkeypatch.setattr(
        service, "sys", SimpleNamespace(platform="win32" if fault == "platform" else "linux")
    )
    monkeypatch.setattr(
        service,
        "os",
        SimpleNamespace(
            geteuid=lambda: int(fault == "user"),
            ST_RDONLY=1,
            O_RDONLY=0,
            fstat=info,
            fstatvfs=lambda fd: SimpleNamespace(f_flag=int(fault != "mount")),
        ),
    )
    monkeypatch.setattr(service, "open_directory", directory)
    monkeypatch.setattr(service, "open_file", lambda parent, name, *a, **kw: nullcontext(name))
    monkeypatch.setattr(service, "read_bytes", lambda fd, maximum: files[fd])
    monkeypatch.setattr(
        service, "Path", lambda path: SimpleNamespace(read_text=lambda **kw: expected["boot_id"])
    )
    if fault == "none":
        assert service._load().assignment.binding.enrollment_id == expected["enrollment_id"]
        assert opened == [*reversed(service._CREDENTIALS.parents), service._CREDENTIALS]
    else:
        with pytest.raises(DomainError):
            service._load()


def test_preboot_binding_and_challenge_are_single_assignment(isolation_bundle):
    from types import SimpleNamespace
    from uuid import uuid4

    from app.validation_runner import guest_boot_proof as proof

    plan, owner, capsule, _ = isolation_bundle
    expected = binding(plan, owner, capsule, describe_invocations(plan)[0])
    boot = expected.pop("boot_id")
    payload = dict(
        preboot_binding=expected,
        command_key_id="host",
        observation_key_id="guest",
        image_digest="a" * 64,
        image_byte_count=65536,
    )
    secret = b"p" * 32

    def load(key):
        return service._decode(json.dumps(payload).encode(), b"h" * 32, b"g" * 32, boot, key)

    original = load(secret).assignment.binding
    assert str(original.boot_id) == boot
    for bad in (bytes(32), b"h" * 32, b"g" * 32, b"x" * 31):
        with pytest.raises(DomainError):
            load(bad)
    expected["boot_id"] = boot
    with pytest.raises(DomainError):
        load(secret)
    claim = SimpleNamespace(
        **{
            k: getattr(original, k)
            for k in (
                "vm_id",
                "enrollment_id",
                "journal_id",
                "started_digest",
                "capsule_digest",
                "command_run_id",
            )
        },
        plan_hash=original.execution_plan_hash,
    )
    request = proof._challenge(secret, claim.vm_id)
    answer = proof._answer(request, secret, original)
    assert proof._verify(answer, secret, request, claim) == original
    with pytest.raises(DomainError):
        proof._answer(proof._challenge(secret, uuid4()), secret, original)
    with pytest.raises(DomainError):
        proof._verify(answer, secret, proof._challenge(secret, claim.vm_id), claim)
    with pytest.raises(DomainError):
        proof._verify(answer, b"q" * 32, request, claim)
    changed = original.model_copy(update={"boot_id": uuid4()})
    with pytest.raises(DomainError):
        proof._verify(answer.model_copy(update={"binding": changed}), secret, request, claim)
    claim.command_run_id = "other"
    with pytest.raises(DomainError):
        proof._verify(answer, secret, request, claim)


@pytest.mark.parametrize(
    "fault", ["none", "digest", "short", "long", "write", "identity", "revoked", "legacy"]
)
def test_cold_boot_reads_only_enrolled_optical_bytes(isolation_bundle, monkeypatch, fault):
    import hashlib
    import stat
    import sys
    from types import SimpleNamespace as NS

    from app.validation_runner import media

    plan, owner, capsule, _ = isolation_bundle
    expected = binding(plan, owner, capsule, describe_invocations(plan)[0])
    boot = expected.pop("boot_id")
    raw = b"unparsed ISO"
    record = dict(
        preboot_binding=expected,
        command_key_id="host",
        observation_key_id="guest",
        image_digest=hashlib.sha256(raw).hexdigest(),
        image_byte_count=len(raw),
    )
    if fault == "legacy":
        record = dict(
            binding=dict(expected, boot_id=boot), command_key_id="host", observation_key_id="guest"
        )
    enrolled = service._decode(json.dumps(record).encode(), b"h" * 32, b"r" * 32, boot, b"p" * 32)
    monkeypatch.setattr(service, "_load", lambda: enrolled)
    events = []
    data = iter(
        [{"digest": b"x" * len(raw), "short": raw[:-1], "long": raw + b"x"}.get(fault, raw), b""]
    )

    def ioctl(fd, request, out, mutate):
        assert fd == 12 and request == 0x125E and mutate
        out[:] = int(fault != "write").to_bytes(4, sys.byteorder)

    def opened(name, flags, dir_fd):
        assert name == "sr0" and flags == 7 and dir_fd == 11
        events.append("open")
        return 12

    def guard():
        if events and fault == "revoked":
            raise PermissionError

    monkeypatch.setattr(media, "sys", NS(platform="linux"))
    monkeypatch.setitem(sys.modules, "fcntl", NS(ioctl=ioctl))
    monkeypatch.setattr(media, "open_directory", lambda *a, **kw: NS(fd=11))
    monkeypatch.setattr(
        media,
        "os",
        NS(
            O_RDONLY=1,
            O_NOFOLLOW=2,
            O_NONBLOCK=4,
            geteuid=lambda: 0,
            open=opened,
            fstat=lambda fd: NS(
                st_uid=0, st_mode=stat.S_IFBLK | 0o600, st_rdev=23 if fault == "identity" else 22
            ),
            read=lambda fd, n: next(data),
            close=lambda fd: events.append("close"),
        ),
    )

    def receive(**kw):
        assert events == ["open", "close"]
        events.append("receive")
        raise EOFError

    monkeypatch.setattr(service, "receive_guest_command", receive)
    with pytest.raises({"none": EOFError, "revoked": PermissionError}.get(fault, DomainError)):
        service.serve_optical_once(
            device_number=22, executor=None, authority_check=guard, binding_check=lambda b: None
        )
    assert events == (
        [] if fault == "legacy" else ["open", "close"] + (["receive"] if fault == "none" else [])
    )


@pytest.mark.parametrize(
    "name",
    [
        "backend_ruff",
        "backend_tests",
        "migrations",
        "frontend_typecheck",
        "frontend_lint",
        "frontend_tests",
        "frontend_build",
    ],
)
def test_protected_backend_profile_rechecks_exact_unit(isolation_bundle, name, monkeypatch):
    from pathlib import PurePosixPath as Path

    from app.development_validation.evidence import build_execution_plan
    from app.development_validation.planner import digest
    from app.models.guest_observation import GuestCommandBinding
    from app.models.validation_isolation import CapsuleFile
    from app.validation_runner import guest_backend as backend
    from app.validation_runner.guest_systemd import invocation_unit, unit_arguments
    from app.validation_runner.isolation import build_capsule

    plan, owner, old, _ = isolation_bundle
    plan = build_execution_plan(plan.code_state, boundary="publication")
    frontend = name.startswith("frontend_")
    files = list(old.files)
    if frontend:
        files += [
            CapsuleFile(
                path="apps/web/" + path, mode="100644", content_digest=pin * 64, byte_count=12
            )
            for path, pin in (("package.json", "1"), ("pnpm-lock.yaml", "2"))
        ]
    capsule = build_capsule(
        plan,
        owner=owner,
        journal_digest=old.journal_digest,
        native_inventory_digest=digest([f.model_dump(mode="json") for f in files]),
        files=files,
        include_execution_plan=True,
    )
    selected = next(i for i in describe_invocations(plan) if i.gate == name)
    expected = GuestCommandBinding.model_validate(binding(plan, owner, capsule, selected))
    profile = backend.BackendProfile(
        provisioning=dict(
            backend="hyper_v_vm",
            image_digest="a" * 64,
            dependency_digest="b" * 64,
            collector_identity="fixture",
            existing_image_license_confirmed=True,
            limits=dict(
                memory_bytes=2147483648,
                cpu_count=1,
                disk_bytes=1073741824,
                process_count=16,
                wall_seconds=60,
                output_bytes=1024,
            ),
        ),
        systemd_run_sha256="c" * 64,
        systemctl_sha256="d" * 64,
        python_sha256="e" * 64,
        optical_device_number=2816,
    )
    cleaned = []
    stopped = False

    def guard():
        if stopped:
            raise PermissionError

    from app.validation_runner import guest_systemd

    monkeypatch.setattr(guest_systemd, "Path", Path)
    monkeypatch.setattr(backend, "Path", Path)

    def cleanup(b, u):
        cleaned.append((b, u))

    if frontend or name == "migrations":
        with pytest.raises(DomainError):
            backend._BackendGate(profile, expected, guard, cleanup)
        profile = backend.PublicationProfile(
            **profile.model_dump(),
            pnpm_sha256="f" * 64,
            package_sha256="1" * 64,
            lockfile_sha256="2" * 64,
        )
        with pytest.raises(DomainError):
            backend.serve_backend_once(
                profile, authority_check=guard, binding_check=guard, cleanup_authority_check=cleanup
            )
    if frontend:
        wrong = profile.model_copy(update={"package_sha256": "3" * 64})
        with pytest.raises(DomainError):
            backend._BackendGate(wrong, expected, guard, cleanup).source(
                Path(backend.SOURCE), capsule, plan
            )
    if name == "frontend_build":
        shadow = [
            *files,
            CapsuleFile(
                path="apps/web/public/assets/office/extra.txt",
                mode="100644",
                content_digest="4" * 64,
                byte_count=1,
            ),
        ]
        masked = build_capsule(
            plan,
            owner=owner,
            journal_digest=old.journal_digest,
            native_inventory_digest=digest([f.model_dump(mode="json") for f in shadow]),
            files=shadow,
            include_execution_plan=True,
        )
        bound = GuestCommandBinding.model_validate(binding(plan, owner, masked, selected))
        with pytest.raises(DomainError):
            backend._BackendGate(profile, bound, guard, cleanup).source(
                Path(backend.SOURCE), masked, plan
            )
    gate = backend._BackendGate(profile, expected, guard, cleanup)
    executor = gate.executor()
    expected_program = backend.PNPM if frontend else backend.PYTHON
    assert executor.programs == (
        {"pnpm": (backend.PNPM, "f" * 64)} if frontend else {"python": (backend.PYTHON, "e" * 64)}
    )
    deps = backend.MODULES if frontend else ()
    if name == "frontend_build":
        deps += (("/srv/jarvis/office", "/workspace/apps/web/public/assets/office"),)
    assert executor.dependencies == deps
    assert executor.output_paths == {
        "frontend_typecheck": ("apps/web/node_modules/.tmp",),
        "frontend_build": (
            "apps/web/node_modules/.tmp",
            "apps/web/node_modules/.vite-temp",
            "apps/web/dist",
        ),
        "frontend_tests": ("apps/web/node_modules/.vite-temp", "apps/web/node_modules/.vite"),
        "migrations": (".local",),
    }.get(name, ())
    with pytest.raises(DomainError):
        executor.claim(owner, expected.command_run_id, selected)
    executor.source_check(Path(backend.SOURCE), capsule, plan)
    executor.claim(owner, expected.command_run_id, selected)
    with pytest.raises(DomainError):
        executor.claim(owner, expected.command_run_id, selected)
    for index, inv in enumerate(selected.invocations):
        unit = invocation_unit(owner, expected.command_run_id, selected, index)
        args = tuple(
            unit_arguments(
                unit,
                inv,
                executable=expected_program,
                output_paths=executor.output_paths,
                dependencies=executor.dependencies,
                rootfs=backend.ROOT,
                source=backend.SOURCE,
                stdout=f"{backend.SPOOL}/{unit}/stdout",
                stderr=f"{backend.SPOOL}/{unit}/stderr",
                memory_bytes=min(selected.command.memory_limit_bytes, 1073741824),
                process_count=16,
                cpu_count=1,
                timeout_seconds=9,
                disk_bytes=1073741824,
            )
        )
        executor.control.command_guard(args)
        if name == "frontend_build":
            assert any(
                "/srv/jarvis/office:/workspace/apps/web/public/assets/office" in a for a in args
            )
            with pytest.raises(DomainError):
                executor.control.command_guard(
                    tuple(a.replace("/srv/jarvis/office", "/etc") for a in args)
                )
        for bad in (
            args + ("--extra",),
            tuple(a.replace("PrivateNetwork=yes", "PrivateNetwork=no") for a in args),
            tuple(a.replace("RuntimeMaxSec=9", "RuntimeMaxSec=61") for a in args),
            tuple(a.replace(expected_program, "/bin/sh") for a in args),
        ):
            with pytest.raises(DomainError):
                executor.control.command_guard(bad)
    stopped = True
    with pytest.raises(PermissionError):
        executor.control.command_guard(args)
    with pytest.raises(DomainError):
        executor.control.cleanup_guard("unowned.service")
    executor.control.cleanup_guard(unit)
    assert cleaned == [(expected, unit)]


@pytest.mark.parametrize("lost_frame", [True, False])
def test_cold_boot_only_retries_prechallenge_connect(isolation_bundle, monkeypatch, lost_frame):
    from datetime import UTC, datetime, timedelta
    from types import SimpleNamespace

    from app.models.guest_observation import GuestCommandBinding
    from app.validation_runner import guest_boot_proof as proof

    plan, owner, capsule, _ = isolation_bundle
    assignment = GuestCommandBinding.model_validate(
        binding(plan, owner, capsule, describe_invocations(plan)[0])
    )
    claim = SimpleNamespace(
        vm_id=assignment.vm_id,
        enrollment_id=assignment.enrollment_id,
        journal_id=assignment.journal_id,
        started_digest=assignment.started_digest,
        capsule_digest=assignment.capsule_digest,
        command_run_id=assignment.command_run_id,
        plan_hash=assignment.execution_plan_hash,
        deadline=datetime.now(UTC) + timedelta(seconds=60),
    )
    secret = b"h" * 32
    attempts = []
    writes = []

    class Socket:
        def __init__(self, *args):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def settimeout(self, seconds):
            assert 0 < seconds <= 5

        def connect(self, target):
            assert target == (str(claim.vm_id), proof.SERVICE_ID)
            attempts.append(target)
            if len(attempts) == 1:
                raise TimeoutError
            if len(attempts) == 2:
                raise ConnectionRefusedError
            assert len(attempts) == 3

        def getpeername(self):
            return attempts[-1]

    def read(*_):
        if lost_frame:
            raise TimeoutError
        return proof._answer(writes[0], secret, assignment).model_dump(mode="json")

    monkeypatch.setattr(proof, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(
        proof,
        "socket",
        SimpleNamespace(socket=Socket, AF_HYPERV=34, HV_PROTOCOL_RAW=1, SOCK_STREAM=1),
    )
    monkeypatch.setattr(proof, "_send", lambda _, frame, *args: writes.append(frame))
    monkeypatch.setattr(proof, "_receive", read)
    monkeypatch.setattr(proof, "sleep", lambda _: None)
    if lost_frame:
        with pytest.raises(TimeoutError):
            proof.authenticate_boot(secret, claim, lambda: None)
    else:
        assert proof.authenticate_boot(secret, claim, lambda: None) == assignment
    assert len(attempts) == 3 and len(writes) == 1
