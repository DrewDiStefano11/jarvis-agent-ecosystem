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


@pytest.mark.parametrize(
    ("has_vm", "has_storage", "state"),
    [
        (False, False, "prerequisites_verified"),
        (True, True, "vm_present"),
        (True, False, "vm_present"),
        (False, True, "storage_only"),
    ],
)
def test_provisioning_inspection_is_read_only(tmp_path, monkeypatch, has_vm, has_storage, state):
    import json
    import shutil
    import subprocess
    import sys
    from hashlib import sha256
    from pathlib import Path

    powershell = shutil.which("powershell.exe") if sys.platform == "win32" else None
    if powershell is None:
        pytest.skip("Windows PowerShell is required for the simulated Hyper-V cmdlets")

    host = "fixture-host"
    vm_name = "jarvis-validation-" + "a" * 32
    (tmp_path / ".jarvis-runner-root.json").write_text(
        json.dumps({"hostMachineGuid": host}), encoding="utf-8"
    )
    if has_storage:
        (tmp_path / vm_name).mkdir()
    image = tmp_path / "image.vhdx"
    image.write_bytes(b"fixture")
    plan_path = tmp_path / "plan.json"
    plan = {
        "schemaVersion": "1.0",
        "hostMachineGuid": host,
        "storageRoot": str(tmp_path),
        "imagePath": str(image),
        "imageSha256": sha256(image.read_bytes()).hexdigest(),
        "vmName": vm_name,
        "ownershipDigest": "b" * 64,
        "memoryBytes": 2147483648,
        "cpuCount": 1,
        "diskBytes": 1073741824,
        "existingImageLicenseConfirmed": True,
        "additionalSpendingCents": 0,
    }
    plan_path.write_text(json.dumps(plan), encoding="utf-8")
    script = Path(__file__).resolve().parents[3] / "scripts" / "provision-validation-vm.ps1"
    monkeypatch.setenv("JARVIS_TEST_SCRIPT_PATH", str(script))
    monkeypatch.setenv("JARVIS_TEST_PLAN_PATH", str(plan_path))
    monkeypatch.setenv("JARVIS_TEST_PLAN_SHA256", sha256(plan_path.read_bytes()).hexdigest())
    monkeypatch.setenv("JARVIS_TEST_VM_NAME", vm_name if has_vm else "")
    command = """
        function Get-ItemProperty($LiteralPath) { @{ MachineGuid = 'fixture-host' } }
        function Import-Module { [CmdletBinding()] param($Name) }
        function Get-Service($Name) { @{ Status = 'Running' } }
        function Get-VM {
            [CmdletBinding()] param()
            if ($env:JARVIS_TEST_VM_NAME) {
                @{ Name = $env:JARVIS_TEST_VM_NAME; State = 'Running' }
            }
        }
        function Get-CimInstance($Name) {
            @{ FreePhysicalMemory = 8388608; NumberOfLogicalProcessors = 4 }
        }
        function Get-VHD($Path) { @{ Size = 1073741824; ParentPath = $null } }
        function New-Item { throw 'unexpected storage write' }
        function New-VHD { throw 'unexpected disk write' }
        function New-VM { throw 'unexpected VM creation' }
        & $env:JARVIS_TEST_SCRIPT_PATH -PlanPath $env:JARVIS_TEST_PLAN_PATH `
            -ExpectedPlanSha256 $env:JARVIS_TEST_PLAN_SHA256 -Inspect
    """
    command = " ".join(line.strip().rstrip("`") for line in command.splitlines())
    for _ in range(2):
        result = subprocess.run(
            [powershell, "-NoProfile", "-NonInteractive", "-Command", command],
            capture_output=True,
            text=True,
            timeout=20,
        )
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout) == {
            "state": state,
            "vmState": "Running" if has_vm else None,
            "storagePresent": has_storage,
            "reconciliationRequired": has_vm or has_storage,
            "executionEnabled": None if has_vm or has_storage else False,
        }
        assert (tmp_path / vm_name).exists() is has_storage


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
        "protected_root",
        "isolated_disk",
        "unversioned_isolated_disk",
        "unversioned_root",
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
    if case in {"protected_root", "unversioned_root"}:
        record["serviceDiskLocation"] = "protected-root-v1"
    if case in {"isolated_disk", "unversioned_isolated_disk"}:
        record["serviceDiskLocation"] = "isolated-disk-v1"
    if case in {"versioned", "protected_root", "isolated_disk"}:
        record["serviceDiskName"] = "service-" + "6" * 64 + ".vhdx"
    if case == "wrong_disk_name":
        record["serviceDiskName"] = "service-" + "7" * 64 + ".vhdx"
    raw = json.dumps(record).encode()
    digest = "5" * 64 if case == "digest" else sha256(raw).hexdigest()
    versioned = case in {"versioned", "wrong_disk_name", "protected_root", "isolated_disk"}
    if case in {"ok", "versioned", "protected_root", "isolated_disk"}:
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


# --- Protected Hyper-V activation preflight (read-only operator diagnostic) ---
#
# These fixtures are synthetic protected records. Passing them proves the
# diagnostic distinguishes failure stages; it never proves host readiness.


def _activation_preflight_fixture(tmp_path, disk_location=None):
    import json
    from hashlib import sha256

    from app.models.hyper_v_control import HyperVBinding
    from app.models.validation_cleanup import RegisteredValidationVm, StorageRegistration
    from app.models.validation_journal import JournalOwner
    from app.validation_runner.guest_registry import _RECORDS

    binding = HyperVBinding(
        host_identity="test-host",
        host_machine_guid="aaaaaaaa-1234-1234-1234-123456789abc",
        vm_id="12345678-1234-1234-1234-123456789abc",
        ownership_digest="a" * 64,
        provisioning_digest="b" * 64,
        capsule_digest="c" * 64,
    )
    root = tmp_path / "registry"
    root.mkdir()
    enrollment_id = "guest-" + "1" * 32
    child_digest = "3" * 64
    (root / "hyper-v-validation-control.ps1").write_bytes(b"synthetic control script\n")
    (root / "start-enrolled-guest.ps1").write_bytes(b"synthetic start script\n")
    records = {name: sha256(f"record:{name}".encode()).hexdigest() for name in sorted(_RECORDS)}
    records["hyper-v-validation-control.ps1"] = sha256(
        (root / "hyper-v-validation-control.ps1").read_bytes()
    ).hexdigest()
    enrollment = {
        "schemaVersion": "1.0",
        "enrollmentId": enrollment_id,
        "role": "offline-validation",
        "hostMachineGuid": str(binding.host_machine_guid),
        "vmId": str(binding.vm_id),
        "vmName": "jarvis-validation-" + "2" * 32,
        "ownershipDigest": binding.ownership_digest,
        "parentSha256": "4" * 64,
        "childSha256": child_digest,
        "cpuCount": 2,
        "memoryBytes": 4294967296,
        "diskBytes": 8589934592,
        "records": records,
        "registeredUtc": "2026-12-01T00:00:00+00:00",
        "executionEnabled": False,
        "automaticStartEnabled": False,
        "productionKeysEnrolled": False,
        "additionalSpendingCents": 0,
    }
    enrollment_raw = json.dumps(enrollment).encode()
    enrollment_digest = sha256(enrollment_raw).hexdigest()
    (root / "controller-enrollment-v1.json").write_bytes(enrollment_raw)

    owner = JournalOwner(
        workspace_id="workspace",
        task_id="task",
        runtime_run_id="run",
        attempt_id="attempt",
        worker_id="worker",
        approval_id="approval",
        lease_fingerprint="d" * 64,
    )
    registration = StorageRegistration(
        binding=binding,
        owner=owner,
        journal_digest="e" * 64,
        dedicated_root_identity={"volume_id": 1, "file_id": 1},
        allocation_identity={"volume_id": 1, "file_id": 2},
        allocation_name="jarvis-validation-" + "2" * 32,
        service_sid="S-1-5-32-544",
        entries=(),
    )
    storage_raw = (
        RegisteredValidationVm(registration=registration, journal_id="journal-1")
        .model_dump_json()
        .encode()
    )
    storage_digest = sha256(storage_raw).hexdigest()
    (root / f"controller-storage-{storage_digest}.json").write_bytes(storage_raw)

    activation = {
        "enrollmentSha256": enrollment_digest,
        "enrollmentId": enrollment_id,
        "role": "protected-validation",
        "executionEnabled": True,
        "additionalSpendingCents": 0,
        "serviceDiskSha256": "6" * 64,
        "storageSha256": storage_digest,
        "serviceDiskName": f"service-{storage_digest}.vhdx",
    }
    if disk_location is not None:
        activation["serviceDiskLocation"] = disk_location
    activation_raw = json.dumps(activation).encode()
    activation_digest = sha256(activation_raw).hexdigest()
    (root / f"controller-activation-{activation_digest}.json").write_bytes(activation_raw)

    profile = {
        "database": str(tmp_path / "runtime.sqlite"),
        "database_owner": "S-1-5-32-544",
        "operator_id": "operator",
        "repositories": {
            "fixture": {
                "repository_identity": "github.com/fixture/repo",
                "primary_root": str(tmp_path / "repo"),
                "worktree_root": str(tmp_path / "worktrees"),
            }
        },
        "git_executable": str(tmp_path / "git.exe"),
        "git_sha256": "f" * 64,
        "collector_id": "collector",
        "receipt_key_id": "receipt",
        "system_root": str(tmp_path / "Windows"),
        "registration_id": "registration-1",
        "enrollment_id": enrollment_id,
        "storage_digest": storage_digest,
        "enrollment_digest": enrollment_digest,
        "activation_digest": activation_digest,
        "powershell_digest": "7" * 64,
    }
    profile_raw = json.dumps(profile).encode()
    profile_digest = sha256(profile_raw).hexdigest()
    (root / f"controller-maintenance-{profile_digest}.json").write_bytes(profile_raw)

    return {
        "root": root,
        "binding": binding,
        "enrollment_id": enrollment_id,
        "enrollment_digest": enrollment_digest,
        "activation_digest": activation_digest,
        "activation": activation,
        "child_digest": child_digest,
        "storage_digest": storage_digest,
        "profile_digest": profile_digest,
        "start_script_digest": sha256(b"synthetic start script\n").hexdigest(),
    }


def _preflight_kwargs(fixture):
    return {
        "registry_root": fixture["root"],
        "enrollment_digest": fixture["enrollment_digest"],
        "activation_digest": fixture["activation_digest"],
        "enrollment_id": fixture["enrollment_id"],
        "binding": fixture["binding"],
        "start_script_digest": fixture["start_script_digest"],
        "storage_digest": fixture["storage_digest"],
        "maintenance_profile_digest": fixture["profile_digest"],
        "expected_registration_id": "registration-1",
        "expected_journal_id": "journal-1",
        "platform": "nt",
        "isolated": True,
        "vm_inspect": lambda: {
            "binding": fixture["binding"],
            "state": "off",
            "generation": 2,
            "cpu_count": 2,
            "memory_startup_bytes": 4294967296,
            "connected_network_adapters": 0,
            "checkpoint_count": 0,
            "dynamic_memory": False,
            "automatic_start": "nothing",
        },
        "approval_probe": lambda: "current",
        "source_probe": lambda: True,
        "watchdog_probe": lambda: True,
    }


def _checks_by_name(report):
    return {check.name: check for check in report.checks}


@pytest.mark.parametrize("disk_location", [None, "protected-root-v1", "isolated-disk-v1"])
def test_activation_preflight_ready_when_all_prerequisites_pass(tmp_path, disk_location):
    from app.validation_runner.activation_preflight import evaluate_activation_preflight

    fixture = _activation_preflight_fixture(tmp_path, disk_location=disk_location)
    report = evaluate_activation_preflight(**_preflight_kwargs(fixture))
    assert report.ready
    assert report.overall.code == "READY_FOR_ACTIVATION"
    assert report.exit_code() == 0
    # Post-boot checks are reported as not supplied and never block preflight.
    checks = _checks_by_name(report)
    assert checks["guest_attestation"].status == "not_supplied"
    assert checks["guest_attestation"].blocking is False
    assert checks["detachment"].blocking is False


def test_activation_preflight_missing_activation_record_blocks_before_enrollment_claims(tmp_path):
    from app.validation_runner.activation_preflight import evaluate_activation_preflight

    fixture = _activation_preflight_fixture(tmp_path)
    (fixture["root"] / f"controller-activation-{fixture['activation_digest']}.json").unlink()
    report = evaluate_activation_preflight(**_preflight_kwargs(fixture))
    checks = _checks_by_name(report)
    assert checks["enrollment_record"].status == "pass"
    # Partial settlement after the storage pin still distinguishes the missing stage.
    assert checks["storage_registration"].status == "pass"
    assert report.overall.code == "ACTIVATION_RECORD_MISSING"
    assert report.overall.category == "configuration"
    assert report.exit_code() == 2


def test_activation_preflight_wrong_vm_identity_is_enrollment_mismatch(tmp_path):
    from uuid import UUID

    from app.validation_runner.activation_preflight import evaluate_activation_preflight

    fixture = _activation_preflight_fixture(tmp_path)
    kwargs = _preflight_kwargs(fixture)
    kwargs["binding"] = fixture["binding"].model_copy(
        update={"vm_id": UUID("bbbbbbbb-1234-1234-1234-123456789abc")}
    )
    report = evaluate_activation_preflight(**kwargs)
    assert report.overall.code == "ENROLLMENT_BINDING_MISMATCH"
    assert report.overall.detail == "vm_identity_mismatch"
    assert report.exit_code() == 1

    kwargs = _preflight_kwargs(fixture)
    kwargs["enrollment_id"] = "guest-" + "9" * 32
    report = evaluate_activation_preflight(**kwargs)
    assert _checks_by_name(report)["enrollment_record"].code == "ENROLLMENT_ID_MISMATCH"


@pytest.mark.parametrize(
    "mutation,detail",
    [
        ({"serviceDiskSha256": "3" * 64}, "service_disk_mismatch"),
        ({"serviceDiskLocation": "../other"}, "service_disk_location_mismatch"),
        ({"serviceDiskName": "service-" + "7" * 64 + ".vhdx"}, "service_disk_name_mismatch"),
    ],
)
def test_activation_preflight_wrong_disk_attachment_is_distinguished(tmp_path, mutation, detail):
    import json
    from hashlib import sha256

    from app.validation_runner.activation_preflight import evaluate_activation_preflight

    fixture = _activation_preflight_fixture(tmp_path)
    activation = {**fixture["activation"], **mutation}
    raw = json.dumps(activation).encode()
    digest = sha256(raw).hexdigest()
    (fixture["root"] / f"controller-activation-{digest}.json").write_bytes(raw)
    kwargs = _preflight_kwargs(fixture)
    kwargs["activation_digest"] = digest
    report = evaluate_activation_preflight(**kwargs)
    check = _checks_by_name(report)["activation_record"]
    assert check.status == "fail"
    assert check.code == "ACTIVATION_SERVICE_DISK_INVALID"
    assert check.detail == detail
    assert check.category == "disk"


def test_activation_preflight_invalid_hashes_are_distinguished(tmp_path):
    from app.validation_runner.activation_preflight import evaluate_activation_preflight

    fixture = _activation_preflight_fixture(tmp_path)
    kwargs = _preflight_kwargs(fixture)
    kwargs["enrollment_digest"] = "0" * 64
    report = evaluate_activation_preflight(**kwargs)
    assert report.overall.code == "ENROLLMENT_DIGEST_MISMATCH"

    kwargs = _preflight_kwargs(fixture)
    kwargs["start_script_digest"] = "0" * 64
    report = evaluate_activation_preflight(**kwargs)
    assert _checks_by_name(report)["start_script"].code == "START_SCRIPT_DIGEST_MISMATCH"
    assert report.exit_code() == 1


def test_activation_preflight_missing_watchdog_distinguished_from_platform(tmp_path):
    from app.validation_runner.activation_preflight import evaluate_activation_preflight

    fixture = _activation_preflight_fixture(tmp_path)
    kwargs = _preflight_kwargs(fixture)
    kwargs["watchdog_probe"] = lambda: False
    report = evaluate_activation_preflight(**kwargs)
    assert report.overall.code == "WATCHDOG_UNAVAILABLE"

    kwargs = _preflight_kwargs(fixture)
    kwargs["watchdog_probe"] = None
    kwargs["isolated"] = False
    report = evaluate_activation_preflight(**kwargs)
    assert report.overall.code == "WATCHDOG_NOT_ISOLATED"


@pytest.mark.parametrize(
    "result,code",
    [
        ("missing", "APPROVAL_MISSING"),
        ("expired", "APPROVAL_EXPIRED"),
        ("revoked", "APPROVAL_REVOKED"),
    ],
)
def test_activation_preflight_approval_failures_distinguished(tmp_path, result, code):
    from app.validation_runner.activation_preflight import evaluate_activation_preflight

    fixture = _activation_preflight_fixture(tmp_path)
    kwargs = _preflight_kwargs(fixture)
    kwargs["approval_probe"] = lambda: result
    report = evaluate_activation_preflight(**kwargs)
    assert report.overall.code == code
    assert report.exit_code() == 1


@pytest.mark.parametrize(
    "observed,code",
    [
        ({"state": "running"}, "VM_STATE_NOT_OFF"),
        ({"state": "paused"}, "VM_STATE_NOT_OFF"),
        ({"generation": 1}, "VM_GENERATION_MISMATCH"),
    ],
)
def test_activation_preflight_interrupted_boot_preparation_detected(tmp_path, observed, code):
    from app.validation_runner.activation_preflight import evaluate_activation_preflight

    fixture = _activation_preflight_fixture(tmp_path)
    base = _preflight_kwargs(fixture)["vm_inspect"]()

    def inspect():
        return {**base, **observed}

    kwargs = _preflight_kwargs(fixture)
    kwargs["vm_inspect"] = inspect
    report = evaluate_activation_preflight(**kwargs)
    assert report.overall.code == code


@pytest.mark.parametrize(
    "field", ["binding", "cpu_count", "connected_network_adapters", "dynamic_memory"]
)
def test_activation_preflight_requires_complete_vm_observation(tmp_path, field):
    from app.validation_runner.activation_preflight import evaluate_activation_preflight

    kwargs = _preflight_kwargs(_activation_preflight_fixture(tmp_path))
    observed = kwargs["vm_inspect"]()
    del observed[field]
    kwargs["vm_inspect"] = lambda: observed
    report = evaluate_activation_preflight(**kwargs)
    assert report.overall.code == "VM_OBSERVATION_INVALID"
    assert report.overall.detail == f"field:{field}"


def test_activation_preflight_refuses_vm_observation_for_another_binding(tmp_path):
    from uuid import uuid4

    from app.validation_runner.activation_preflight import evaluate_activation_preflight

    fixture = _activation_preflight_fixture(tmp_path)
    kwargs = _preflight_kwargs(fixture)
    observed = kwargs["vm_inspect"]()
    observed["binding"] = fixture["binding"].model_copy(update={"vm_id": uuid4()})
    kwargs["vm_inspect"] = lambda: observed
    assert evaluate_activation_preflight(**kwargs).overall.code == "VM_BINDING_MISMATCH"


def test_activation_preflight_failed_guest_validation_is_attestation_failure(tmp_path):
    from app.validation_runner.activation_preflight import evaluate_activation_preflight

    fixture = _activation_preflight_fixture(tmp_path)
    kwargs = _preflight_kwargs(fixture)
    kwargs["attestation_probe"] = lambda: False
    report = evaluate_activation_preflight(**kwargs)
    assert not report.ready
    assert report.overall.code == "GUEST_ATTESTATION_FAILED"


def test_activation_preflight_interrupted_shutdown_is_detachment_failure(tmp_path):
    from app.validation_runner.activation_preflight import evaluate_activation_preflight

    fixture = _activation_preflight_fixture(tmp_path)
    kwargs = _preflight_kwargs(fixture)
    kwargs["detachment_probe"] = lambda: False
    report = evaluate_activation_preflight(**kwargs)
    assert not report.ready
    assert report.overall.code == "SHUTDOWN_INCOMPLETE"


def test_activation_preflight_missing_storage_record_after_activation_distinguished(tmp_path):
    from app.validation_runner.activation_preflight import evaluate_activation_preflight

    fixture = _activation_preflight_fixture(tmp_path)
    (fixture["root"] / f"controller-storage-{fixture['storage_digest']}.json").unlink()
    report = evaluate_activation_preflight(**_preflight_kwargs(fixture))
    checks = _checks_by_name(report)
    assert checks["activation_record"].status == "pass"
    assert checks["storage_registration"].code == "STORAGE_RECORD_MISSING"
    assert report.overall.code == "STORAGE_RECORD_MISSING"


def test_activation_preflight_platform_and_configuration_blockers(tmp_path):
    from app.validation_runner.activation_preflight import evaluate_activation_preflight

    fixture = _activation_preflight_fixture(tmp_path)
    kwargs = _preflight_kwargs(fixture)
    kwargs["platform"] = "posix"
    report = evaluate_activation_preflight(**kwargs)
    assert report.overall.code == "PLATFORM_UNAVAILABLE"
    assert report.exit_code() == 2
    # Record checks still ran and passed; platform does not masquerade as enrollment damage.
    assert _checks_by_name(report)["enrollment_record"].status == "pass"

    kwargs = _preflight_kwargs(fixture)
    kwargs["registry_root"] = tmp_path / "missing-root"
    report = evaluate_activation_preflight(**kwargs)
    assert _checks_by_name(report)["configuration"].code == "MISSING_CONFIGURATION"

    kwargs = _preflight_kwargs(fixture)
    kwargs["enrollment_digest"] = "not-a-digest"
    report = evaluate_activation_preflight(**kwargs)
    check = _checks_by_name(report)["configuration"]
    assert check.code == "MISSING_CONFIGURATION"
    assert check.detail == "pin_or_root:enrollment_digest"


def test_activation_preflight_revoked_authority_never_calls_probes(tmp_path):
    from app.validation_runner.activation_preflight import evaluate_activation_preflight

    fixture = _activation_preflight_fixture(tmp_path)
    called = []

    def authority():
        raise PermissionError

    kwargs = _preflight_kwargs(fixture)
    for name in (
        "vm_inspect",
        "watchdog_probe",
        "approval_probe",
        "source_probe",
        "attestation_probe",
        "detachment_probe",
    ):
        kwargs[name] = lambda: called.append(True)
    kwargs["authority_check"] = authority
    report = evaluate_activation_preflight(**kwargs)
    assert report.overall.code == "AUTHORITY_UNAVAILABLE"
    assert called == []


def test_activation_preflight_is_read_only(tmp_path):
    import json
    from hashlib import sha256

    from app.validation_runner.activation_preflight import evaluate_activation_preflight

    fixture = _activation_preflight_fixture(tmp_path)

    def snapshot(root):
        return {
            str(path.relative_to(root)): (
                sha256(path.read_bytes()).hexdigest(),
                path.stat().st_mtime_ns,
            )
            for path in sorted(root.rglob("*"))
            if path.is_file()
        }

    before = snapshot(fixture["root"])
    report = evaluate_activation_preflight(**_preflight_kwargs(fixture))
    assert report.ready
    assert snapshot(fixture["root"]) == before
    json.dumps(report.to_dict())


@pytest.mark.parametrize("mismatched_binding", [False, True])
def test_activation_preflight_cli_records_only_never_claims_ready(tmp_path, mismatched_binding):
    import json
    import subprocess
    import sys
    from pathlib import Path
    from uuid import uuid4

    fixture = _activation_preflight_fixture(tmp_path)
    binding_path = tmp_path / "binding.json"
    binding_path.write_text(fixture["binding"].model_dump_json(), encoding="utf-8")
    script = Path(__file__).resolve().parents[3] / "scripts" / "hyperv-activation-preflight.py"
    inspect_args = []
    if mismatched_binding:
        other = fixture["binding"].model_copy(update={"vm_id": uuid4()})
        inspect_path = tmp_path / "inspect.json"
        inspect_path.write_text(
            json.dumps({"binding": other.model_dump(mode="json")}), encoding="utf-8"
        )
        inspect_args = ["--readonly-acceptance-config", str(inspect_path)]
    result = subprocess.run(
        [
            sys.executable,
            "-I",
            str(script),
            "--json",
            "--registry-root",
            str(fixture["root"]),
            "--enrollment-sha256",
            fixture["enrollment_digest"],
            "--activation-sha256",
            fixture["activation_digest"],
            "--enrollment-id",
            fixture["enrollment_id"],
            "--start-script-sha256",
            fixture["start_script_digest"],
            "--storage-sha256",
            fixture["storage_digest"],
            "--maintenance-profile-sha256",
            fixture["profile_digest"],
            "--binding-json",
            str(binding_path),
            *inspect_args,
        ],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 2, result.stderr
    report = json.loads(result.stdout)
    assert report["ready_for_activation"] is False
    if mismatched_binding:
        assert report["overall_detail"] == "binding_source_mismatch"
        return
    checks = {check["name"]: check for check in report["checks"]}
    assert checks["enrollment_record"]["status"] == "pass"
    assert checks["activation_record"]["status"] == "pass"
    assert checks["vm_inspection"]["status"] == "not_supplied"
