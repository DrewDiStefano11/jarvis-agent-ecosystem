"""Read-only protected Hyper-V activation preflight diagnostics.

The protected boot path deliberately collapses preflight failures into a
small set of fail-closed codes (``GUEST_BOOT_UNAVAILABLE``,
``HYPERV_ACTIVATION_UNAVAILABLE``, ...). That opacity is correct for the
boot decision itself, but it leaves the local operator with no way to tell
*which* prerequisite failed before the next authorized host session.

This module is that operator diagnostic. It evaluates the same protected
records the boot path checks, in the established boot order, and reports a
distinguishable outcome per prerequisite:

1. platform / authority availability
2. missing configuration (pins, registry root, activation or profile record)
3. invalid enrollment (digest, parsing, identity or binding mismatch)
4. activation record digest / field / service-disk / storage mismatch
5. storage registration digest / binding / journal mismatch
6. controller artifact integrity (pinned start and control scripts)
7. maintenance profile presence, pin and bound digests
8. VM inspection (identity-bound state, generation and pinned configuration)
9. watchdog availability (Windows, isolated interpreter, spawn context)
10. approval availability (missing, expired or revoked stop approval)
11. source integrity (caller-verified immutable source digest/size)
12. guest attestation and detachment (post-boot checks, evaluated only
    when the caller supplies probes for the current gate)

Read-only contract: this module never starts, stops or reconfigures a VM,
attaches or detaches media, writes a file, or creates a claim. Record
checks open ordinary files read-only and compare SHA-256 pins; the live
VM, approval, source, attestation and detachment checks run only through
caller-supplied probes. A passing report means *preflight-ready for the
next authorized controller invocation*; it never establishes that a guest
validation succeeded, and simulated or fixture probes never establish
physical host readiness. The boot path (``verify_protected_start``,
``preflight_protected_maintenance`` and the pinned PowerShell scripts)
remains authoritative and must still pass before any boot claim is issued.
"""

import json
import os
import re
import stat
import sys
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from app.core.errors import DomainError
from app.models.hyper_v_control import HyperVBinding
from app.models.validation_cleanup import RegisteredValidationVm
from app.validation_runner.guest_registry import (
    _ACTIVATION,
    _REGISTRY,
    _check_activation,
    _decode,
)

MAX_RECORD_BYTES = 65536
MAX_SCRIPT_BYTES = 4 * 1024 * 1024

PASS = "pass"
FAIL = "fail"
NOT_SUPPLIED = "not_supplied"

READY_CODE = "READY_FOR_ACTIVATION"
# Absent inputs/records block activation without alleging tampering; every
# digest, identity or state mismatch below is a hard failure (exit 1).
_BLOCKED_CODES = frozenset(
    {
        "PLATFORM_UNAVAILABLE",
        "MISSING_CONFIGURATION",
        "ENROLLMENT_RECORD_MISSING",
        "ACTIVATION_RECORD_MISSING",
        "STORAGE_RECORD_MISSING",
        "START_SCRIPT_MISSING",
        "CONTROL_SCRIPT_MISSING",
        "MAINTENANCE_PROFILE_MISSING",
    }
)
_DIGEST = re.compile(r"[a-f0-9]{64}")
_PROFILE_KEYS = frozenset(
    {
        "database",
        "database_owner",
        "operator_id",
        "repositories",
        "git_executable",
        "git_sha256",
        "collector_id",
        "receipt_key_id",
        "system_root",
        "registration_id",
        "enrollment_id",
        "storage_digest",
        "enrollment_digest",
        "activation_digest",
        "powershell_digest",
    }
)
_VM_STATES = frozenset({"off", "running", "paused", "saved", "other"})


@dataclass(frozen=True)
class PreflightCheck:
    """One prerequisite outcome. ``detail`` is categorical, never record content."""

    name: str
    category: str
    status: str
    code: str
    detail: str = ""
    blocking: bool = True

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "category": self.category,
            "status": self.status,
            "code": self.code,
            "detail": self.detail,
            "blocking": self.blocking,
        }


@dataclass(frozen=True)
class PreflightReport:
    """Ordered check outcomes; checks are stored in prerequisite order."""

    checks: tuple[PreflightCheck, ...]

    @property
    def overall(self) -> PreflightCheck:
        """First failure, else first blocking unsupplied check, else ready."""
        for check in self.checks:
            if check.status == FAIL:
                return check
        for check in self.checks:
            if check.status == NOT_SUPPLIED and check.blocking:
                return check
        return PreflightCheck("overall", "ready", PASS, READY_CODE)

    @property
    def ready(self) -> bool:
        return self.overall.code == READY_CODE

    def exit_code(self) -> int:
        """0 ready; 2 blocked (platform/missing input); 1 integrity/state failure."""
        if self.ready:
            return 0
        overall = self.overall
        if overall.status == NOT_SUPPLIED or overall.code in _BLOCKED_CODES:
            return 2
        return 1

    def to_dict(self) -> dict:
        overall = self.overall
        return {
            "overall_code": overall.code,
            "overall_category": overall.category,
            "overall_detail": overall.detail,
            "ready_for_activation": self.ready,
            "checks": [check.to_dict() for check in self.checks],
        }


def _pass(name, category, code):
    return PreflightCheck(name, category, PASS, code)


def _fail(name, category, code, detail=""):
    return PreflightCheck(name, category, FAIL, code, detail)


def _not_supplied(name, category, code, detail="", *, blocking=True):
    return PreflightCheck(name, category, NOT_SUPPLIED, code, detail, blocking)


def _read_pinned(root: Path, name: str, expected: str, limit: int):
    """Read one bounded regular file and verify its SHA-256 pin.

    Returns ``(raw, status, detail)`` where ``raw`` is set only on ``ok``.
    Symlinks, non-regular files and oversize inputs are rejected without
    following them. Diagnostic reads only; the boot path re-verifies every
    record through its own handle-based protected reads.
    """
    path = root / name
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None, "missing", ""
    except OSError:
        return None, "unreadable", ""
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
        return None, "unreadable", "not_regular_file"
    if info.st_size > limit:
        return None, "unreadable", "oversize"
    digest = sha256()
    chunks = []
    total = 0
    try:
        with path.open("rb") as stream:
            while True:
                chunk = stream.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > limit:
                    return None, "unreadable", "oversize"
                digest.update(chunk)
                chunks.append(chunk)
    except OSError:
        return None, "unreadable", ""
    if digest.hexdigest() != expected:
        return None, "digest_mismatch", ""
    return b"".join(chunks), "ok", ""


def _valid_digest(value) -> bool:
    return isinstance(value, str) and _DIGEST.fullmatch(value) is not None


def _guard(authority_check) -> bool:
    if authority_check is None:
        return True
    try:
        authority_check()
    except Exception:  # A revoked guard must stop every later check.
        return False
    return True


def _default_watchdog_check(name, platform, isolated):
    if platform != "nt":
        return _fail(name, "watchdog", "WATCHDOG_PLATFORM_UNAVAILABLE", "platform_not_windows")
    if not isolated:
        return _fail(name, "watchdog", "WATCHDOG_NOT_ISOLATED", "interpreter_not_isolated")
    try:
        import multiprocessing

        multiprocessing.get_context("spawn")
    except Exception:
        return _fail(name, "watchdog", "WATCHDOG_SPAWN_UNAVAILABLE", "spawn_context_unavailable")
    return _pass(name, "watchdog", "WATCHDOG_AVAILABLE")


def _probe_bool(probe) -> tuple[bool, str]:
    """Normalize a boolean probe; failures stay categorical."""
    try:
        result = probe()
    except DomainError as error:
        return False, f"domain_error:{error.code}"
    except Exception:
        return False, "probe_error"
    if isinstance(result, tuple) and len(result) == 2:
        ok, detail = result
        return bool(ok), str(detail)
    return bool(result), ""


def evaluate_activation_preflight(
    *,
    registry_root,
    enrollment_digest,
    activation_digest,
    enrollment_id,
    binding,
    start_script_digest,
    storage_digest=None,
    maintenance_profile_digest=None,
    expected_registration_id=None,
    expected_journal_id=None,
    platform=None,
    isolated=None,
    vm_inspect=None,
    approval_probe=None,
    attestation_probe=None,
    detachment_probe=None,
    source_probe=None,
    watchdog_probe=None,
    authority_check=None,
) -> PreflightReport:
    """Evaluate every activation prerequisite without changing any state.

    Pins are operator-supplied values from the original protected records.
    ``binding`` is a :class:`HyperVBinding` (or a mapping validated as one).
    Probes are caller-owned read-only checks: ``vm_inspect`` returns a
    ``HyperVObservation`` or mapping, ``approval_probe`` returns ``"current"``
    / ``"missing"`` / ``"expired"`` / ``"revoked"`` (or a boolean), and the
    remaining probes return booleans. ``platform``/``isolated`` exist so the
    offline staging evaluation can be tested deterministically; the CLI
    always passes the real host values.
    """
    platform = os.name if platform is None else platform
    isolated = bool(getattr(sys.flags, "isolated", 0)) if isolated is None else bool(isolated)
    checks: list[PreflightCheck] = []

    # Platform and authority come first in the established boot order.
    if platform == "nt":
        checks.append(_pass("platform", "platform", "PLATFORM_WINDOWS"))
    else:
        checks.append(_fail("platform", "platform", "PLATFORM_UNAVAILABLE", "host_not_windows"))

    try:
        binding_source = (
            binding.model_dump(mode="json") if isinstance(binding, HyperVBinding) else binding
        )
        binding = HyperVBinding.model_validate(binding_source)
        binding_ok = True
    except Exception:
        binding_ok = False

    root = Path(registry_root) if registry_root is not None else Path("")
    pin_problems = []
    if not _valid_digest(enrollment_digest):
        pin_problems.append("enrollment_digest")
    if not _valid_digest(activation_digest):
        pin_problems.append("activation_digest")
    if not _valid_digest(start_script_digest):
        pin_problems.append("start_script_digest")
    if not isinstance(enrollment_id, str) or not enrollment_id:
        pin_problems.append("enrollment_id")
    if not binding_ok:
        pin_problems.append("binding")
    root_text = str(registry_root or "")
    if not root.is_absolute() or root_text.startswith("\\\\") or ".." in root.parts:
        pin_problems.append("registry_root")
    if pin_problems:
        checks.append(
            _fail(
                "configuration",
                "configuration",
                "MISSING_CONFIGURATION",
                f"pin_or_root:{pin_problems[0]}",
            )
        )
    elif not root.is_dir():
        checks.append(
            _fail(
                "configuration", "configuration", "MISSING_CONFIGURATION", "registry_root_missing"
            )
        )
    else:
        checks.append(_pass("configuration", "configuration", "CONFIGURATION_PRESENT"))

    authority_ok = _guard(authority_check)
    if not authority_ok:
        checks.append(_fail("authority", "authority", "AUTHORITY_UNAVAILABLE", "guard_refused"))

    def may_probe(name):
        nonlocal authority_ok
        authority_ok = authority_ok and _guard(authority_check)
        if not authority_ok:
            checks.append(_fail(name, "authority", "AUTHORITY_UNAVAILABLE", "guard_refused"))
        return authority_ok

    def blocked(name, category, code, detail="blocked_by_prior_check"):
        return _not_supplied(name, category, code, detail)

    enrollment = None
    # --- Enrollment record -------------------------------------------------
    if pin_problems or not root.is_dir():
        checks.append(blocked("enrollment_record", "enrollment", "ENROLLMENT_UNVERIFIED"))
    elif not authority_ok:
        checks.append(blocked("enrollment_record", "enrollment", "ENROLLMENT_UNVERIFIED"))
    else:
        raw, status, detail = _read_pinned(root, _REGISTRY, enrollment_digest, MAX_RECORD_BYTES)
        if status == "missing":
            checks.append(_fail("enrollment_record", "enrollment", "ENROLLMENT_RECORD_MISSING"))
        elif status == "digest_mismatch":
            checks.append(_fail("enrollment_record", "enrollment", "ENROLLMENT_DIGEST_MISMATCH"))
        elif status != "ok":
            checks.append(
                _fail("enrollment_record", "enrollment", "ENROLLMENT_RECORD_UNREADABLE", detail)
            )
        else:
            try:
                parsed = json.loads(raw.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                parsed = None
            if not isinstance(parsed, dict):
                checks.append(
                    _fail(
                        "enrollment_record",
                        "enrollment",
                        "ENROLLMENT_INVALID",
                        "parse_failed",
                    )
                )
            elif (
                parsed.get("hostMachineGuid") != str(binding.host_machine_guid)
                or parsed.get("vmId") != str(binding.vm_id)
                or parsed.get("ownershipDigest") != binding.ownership_digest
            ):
                checks.append(
                    _fail(
                        "enrollment_record",
                        "enrollment",
                        "ENROLLMENT_BINDING_MISMATCH",
                        "vm_identity_mismatch",
                    )
                )
            else:
                try:
                    enrollment = _decode(raw, enrollment_digest, binding)
                except DomainError:
                    checks.append(
                        _fail(
                            "enrollment_record",
                            "enrollment",
                            "ENROLLMENT_INVALID",
                            "validation_failed",
                        )
                    )
                except (ValueError, TypeError, KeyError, RecursionError):
                    checks.append(
                        _fail(
                            "enrollment_record",
                            "enrollment",
                            "ENROLLMENT_INVALID",
                            "parse_failed",
                        )
                    )
                else:
                    if enrollment.enrollmentId != enrollment_id:
                        enrollment = None
                        checks.append(
                            _fail(
                                "enrollment_record",
                                "enrollment",
                                "ENROLLMENT_ID_MISMATCH",
                                "unexpected_enrollment_id",
                            )
                        )
                    else:
                        checks.append(_pass("enrollment_record", "enrollment", "ENROLLMENT_PINNED"))

    # --- Activation record ---------------------------------------------------
    if enrollment is None:
        checks.append(blocked("activation_record", "activation", "ACTIVATION_UNVERIFIED"))
    elif not authority_ok:
        checks.append(blocked("activation_record", "activation", "ACTIVATION_UNVERIFIED"))
    else:
        versioned_name = f"controller-activation-{activation_digest}.json"
        raw, status, detail = _read_pinned(
            root, versioned_name, activation_digest, MAX_RECORD_BYTES
        )
        versioned = status != "missing"
        if status == "missing":
            raw, status, detail = _read_pinned(
                root, _ACTIVATION, activation_digest, MAX_RECORD_BYTES
            )
            versioned = False
        if status == "missing":
            checks.append(
                _fail(
                    "activation_record",
                    "configuration",
                    "ACTIVATION_RECORD_MISSING",
                    "no_activation_record",
                )
            )
        elif status == "digest_mismatch":
            checks.append(_fail("activation_record", "activation", "ACTIVATION_DIGEST_MISMATCH"))
        elif status != "ok":
            checks.append(
                _fail("activation_record", "activation", "ACTIVATION_RECORD_UNREADABLE", detail)
            )
        else:
            checks.append(
                _activation_check(
                    raw,
                    versioned,
                    enrollment_digest,
                    activation_digest,
                    enrollment,
                    storage_digest,
                )
            )

    # --- Storage registration --------------------------------------------------
    if storage_digest is None:
        checks.append(
            _not_supplied("storage_registration", "storage", "STORAGE_DIGEST_NOT_SUPPLIED")
        )
    elif not _valid_digest(storage_digest):
        checks.append(
            _fail(
                "storage_registration",
                "configuration",
                "MISSING_CONFIGURATION",
                "pin_or_root:storage_digest",
            )
        )
    elif not authority_ok or pin_problems or not root.is_dir():
        checks.append(blocked("storage_registration", "storage", "STORAGE_UNVERIFIED"))
    else:
        checks.append(_storage_check(root, storage_digest, binding, expected_journal_id))

    # --- Controller artifacts ----------------------------------------------------
    if pin_problems or not root.is_dir() or not authority_ok:
        checks.append(blocked("start_script", "controller", "START_SCRIPT_UNVERIFIED"))
    else:
        _, status, detail = _read_pinned(
            root, "start-enrolled-guest.ps1", start_script_digest, MAX_SCRIPT_BYTES
        )
        if status == "missing":
            checks.append(_fail("start_script", "controller", "START_SCRIPT_MISSING"))
        elif status == "digest_mismatch":
            checks.append(_fail("start_script", "controller", "START_SCRIPT_DIGEST_MISMATCH"))
        elif status != "ok":
            checks.append(_fail("start_script", "controller", "START_SCRIPT_UNREADABLE", detail))
        else:
            checks.append(_pass("start_script", "controller", "START_SCRIPT_PINNED"))

    if enrollment is None:
        checks.append(blocked("control_script", "controller", "CONTROL_SCRIPT_UNVERIFIED"))
    elif not authority_ok:
        checks.append(blocked("control_script", "controller", "CONTROL_SCRIPT_UNVERIFIED"))
    else:
        expected = enrollment.records["hyper-v-validation-control.ps1"]
        _, status, detail = _read_pinned(
            root, "hyper-v-validation-control.ps1", expected, MAX_SCRIPT_BYTES
        )
        if status == "missing":
            checks.append(_fail("control_script", "controller", "CONTROL_SCRIPT_MISSING"))
        elif status == "digest_mismatch":
            checks.append(_fail("control_script", "controller", "CONTROL_SCRIPT_DIGEST_MISMATCH"))
        elif status != "ok":
            checks.append(
                _fail("control_script", "controller", "CONTROL_SCRIPT_UNREADABLE", detail)
            )
        else:
            checks.append(_pass("control_script", "controller", "CONTROL_SCRIPT_PINNED"))

    # --- Maintenance profile -------------------------------------------------------
    if maintenance_profile_digest is None:
        checks.append(
            _not_supplied(
                "maintenance_profile", "configuration", "MAINTENANCE_PROFILE_NOT_SUPPLIED"
            )
        )
    elif not _valid_digest(maintenance_profile_digest):
        checks.append(
            _fail(
                "maintenance_profile",
                "configuration",
                "MISSING_CONFIGURATION",
                "pin_or_root:maintenance_profile_digest",
            )
        )
    elif pin_problems or not root.is_dir() or not authority_ok:
        checks.append(
            blocked("maintenance_profile", "configuration", "MAINTENANCE_PROFILE_UNVERIFIED")
        )
    else:
        checks.append(
            _profile_check(
                root,
                maintenance_profile_digest,
                enrollment_digest=enrollment_digest,
                activation_digest=activation_digest,
                enrollment_id=enrollment_id,
                storage_digest=storage_digest,
                expected_registration_id=expected_registration_id,
            )
        )

    # --- Live VM inspection ----------------------------------------------------------
    if vm_inspect is None:
        checks.append(_not_supplied("vm_inspection", "vm", "VM_INSPECTION_NOT_SUPPLIED"))
    elif binding_ok and may_probe("vm_inspection"):
        checks.append(_vm_check(vm_inspect, enrollment, binding))
    elif not binding_ok:
        checks.append(blocked("vm_inspection", "vm", "VM_INSPECTION_NOT_SUPPLIED"))

    # --- Watchdog ----------------------------------------------------------------------
    if may_probe("watchdog"):
        if watchdog_probe is None:
            checks.append(_default_watchdog_check("watchdog", platform, isolated))
        else:
            ok, detail = _probe_bool(watchdog_probe)
            checks.append(
                _pass("watchdog", "watchdog", "WATCHDOG_AVAILABLE")
                if ok
                else _fail("watchdog", "watchdog", "WATCHDOG_UNAVAILABLE", detail)
            )

    # --- Approval ----------------------------------------------------------------------
    if approval_probe is None:
        checks.append(_not_supplied("approval", "approval", "APPROVAL_NOT_SUPPLIED"))
    elif may_probe("approval"):
        checks.append(_approval_check(approval_probe))

    # --- Source integrity -----------------------------------------------------------------
    if source_probe is None:
        checks.append(_not_supplied("source_integrity", "source", "SOURCE_NOT_SUPPLIED"))
    elif may_probe("source_integrity"):
        ok, detail = _probe_bool(source_probe)
        checks.append(
            _pass("source_integrity", "source", "SOURCE_PINNED")
            if ok
            else _fail("source_integrity", "source", "SOURCE_INTEGRITY_MISMATCH", detail)
        )

    # --- Post-boot checks (evaluated only when supplied for the current gate) ----------------
    if attestation_probe is None:
        checks.append(
            _not_supplied(
                "guest_attestation",
                "attestation",
                "GUEST_ATTESTATION_NOT_SUPPLIED",
                "post_boot_check",
                blocking=False,
            )
        )
    elif may_probe("guest_attestation"):
        ok, detail = _probe_bool(attestation_probe)
        checks.append(
            _pass("guest_attestation", "attestation", "GUEST_ATTESTATION_RECORDED")
            if ok
            else _fail("guest_attestation", "attestation", "GUEST_ATTESTATION_FAILED", detail)
        )

    if detachment_probe is None:
        checks.append(
            _not_supplied(
                "detachment",
                "detachment",
                "DETACHMENT_NOT_SUPPLIED",
                "post_boot_check",
                blocking=False,
            )
        )
    elif may_probe("detachment"):
        ok, detail = _probe_bool(detachment_probe)
        checks.append(
            _pass("detachment", "detachment", "DETACHED_CONFIRMED")
            if ok
            else _fail("detachment", "detachment", "SHUTDOWN_INCOMPLETE", detail)
        )

    return PreflightReport(tuple(checks))


def _activation_check(
    raw, versioned, enrollment_digest, activation_digest, enrollment, storage_digest
):
    """Classify activation failures, then let the boot-path validator decide."""
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        parsed = None
    if not isinstance(parsed, dict):
        return _fail("activation_record", "activation", "ACTIVATION_INVALID", "parse_failed")
    service_digest = parsed.get("serviceDiskSha256")
    if (
        parsed.get("enrollmentSha256") != enrollment_digest
        or parsed.get("enrollmentId") != enrollment.enrollmentId
    ):
        return _fail(
            "activation_record",
            "enrollment",
            "ACTIVATION_ENROLLMENT_MISMATCH",
            "foreign_enrollment",
        )
    if parsed.get("role") != "protected-validation" or parsed.get("executionEnabled") is not True:
        return _fail(
            "activation_record", "activation", "ACTIVATION_NOT_ENABLED", "execution_not_enabled"
        )
    if (
        type(parsed.get("additionalSpendingCents")) is not int
        or parsed["additionalSpendingCents"] != 0
    ):
        return _fail(
            "activation_record", "activation", "ACTIVATION_NOT_ENABLED", "spending_not_zero"
        )
    if not _valid_digest(service_digest) or service_digest == enrollment.childSha256:
        return _fail(
            "activation_record", "disk", "ACTIVATION_SERVICE_DISK_INVALID", "service_disk_mismatch"
        )
    if storage_digest is not None and parsed.get("storageSha256") != storage_digest:
        return _fail(
            "activation_record", "storage", "ACTIVATION_STORAGE_MISMATCH", "storage_mismatch"
        )
    if "serviceDiskLocation" in parsed and (
        not versioned
        or parsed["serviceDiskLocation"] not in ("protected-root-v1", "isolated-disk-v1")
    ):
        return _fail(
            "activation_record",
            "disk",
            "ACTIVATION_SERVICE_DISK_INVALID",
            "service_disk_location_mismatch",
        )
    if versioned:
        registered_storage = parsed.get("storageSha256")
        if not _valid_digest(registered_storage) or parsed.get("serviceDiskName") != (
            f"service-{registered_storage}.vhdx"
        ):
            return _fail(
                "activation_record",
                "disk",
                "ACTIVATION_SERVICE_DISK_INVALID",
                "service_disk_name_mismatch",
            )
    try:
        _check_activation(
            raw,
            activation_digest,
            enrollment_digest,
            enrollment,
            storage_digest=storage_digest,
            versioned=versioned,
        )
    except DomainError:
        return _fail("activation_record", "activation", "ACTIVATION_INVALID", "validation_failed")
    except (ValueError, TypeError, KeyError, RecursionError):
        return _fail("activation_record", "activation", "ACTIVATION_INVALID", "parse_failed")
    return _pass("activation_record", "activation", "ACTIVATION_PINNED")


def _storage_check(root, storage_digest, binding, expected_journal_id):
    raw, status, detail = _read_pinned(
        root, f"controller-storage-{storage_digest}.json", storage_digest, MAX_RECORD_BYTES
    )
    if status == "missing":
        return _fail("storage_registration", "storage", "STORAGE_RECORD_MISSING")
    if status == "digest_mismatch":
        return _fail("storage_registration", "storage", "STORAGE_DIGEST_MISMATCH")
    if status != "ok":
        return _fail("storage_registration", "storage", "STORAGE_RECORD_UNREADABLE", detail)
    try:
        record = RegisteredValidationVm.model_validate(json.loads(raw.decode("utf-8")))
    except Exception:
        return _fail("storage_registration", "storage", "STORAGE_INVALID", "parse_failed")
    if record.registration.binding != binding:
        return _fail(
            "storage_registration", "storage", "STORAGE_BINDING_MISMATCH", "vm_identity_mismatch"
        )
    if expected_journal_id is not None and record.journal_id != expected_journal_id:
        return _fail(
            "storage_registration", "storage", "STORAGE_JOURNAL_MISMATCH", "foreign_journal"
        )
    return _pass("storage_registration", "storage", "STORAGE_PINNED")


def _profile_check(
    root,
    profile_digest,
    *,
    enrollment_digest,
    activation_digest,
    enrollment_id,
    storage_digest,
    expected_registration_id,
):
    raw, status, detail = _read_pinned(
        root,
        f"controller-maintenance-{profile_digest}.json",
        profile_digest,
        MAX_RECORD_BYTES,
    )
    if status == "missing":
        return _fail(
            "maintenance_profile",
            "configuration",
            "MAINTENANCE_PROFILE_MISSING",
            "no_profile_record",
        )
    if status == "digest_mismatch":
        return _fail("maintenance_profile", "configuration", "MAINTENANCE_PROFILE_DIGEST_MISMATCH")
    if status != "ok":
        return _fail(
            "maintenance_profile", "configuration", "MAINTENANCE_PROFILE_UNREADABLE", detail
        )
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        parsed = None
    if not isinstance(parsed, dict) or not _PROFILE_KEYS.issubset(parsed):
        return _fail(
            "maintenance_profile", "configuration", "MAINTENANCE_PROFILE_INVALID", "missing_fields"
        )
    comparisons = (
        ("enrollment_digest", enrollment_digest, "PROFILE_ENROLLMENT_MISMATCH"),
        ("activation_digest", activation_digest, "PROFILE_ACTIVATION_MISMATCH"),
        ("enrollment_id", enrollment_id, "PROFILE_ENROLLMENT_ID_MISMATCH"),
    )
    for field, expected, code in comparisons:
        if expected is not None and parsed.get(field) != expected:
            return _fail("maintenance_profile", "configuration", code, f"field:{field}")
    if storage_digest is not None and parsed.get("storage_digest") != storage_digest:
        return _fail(
            "maintenance_profile", "storage", "PROFILE_STORAGE_MISMATCH", "field:storage_digest"
        )
    if (
        expected_registration_id is not None
        and parsed.get("registration_id") != expected_registration_id
    ):
        return _fail(
            "maintenance_profile",
            "configuration",
            "PROFILE_REGISTRATION_MISMATCH",
            "field:registration_id",
        )
    return _pass("maintenance_profile", "configuration", "MAINTENANCE_PROFILE_PINNED")


def _vm_check(vm_inspect, enrollment, binding):
    try:
        observed = vm_inspect()
    except DomainError as error:
        return _fail("vm_inspection", "vm", "VM_INSPECTION_FAILED", f"domain_error:{error.code}")
    except Exception:
        return _fail("vm_inspection", "vm", "VM_INSPECTION_FAILED", "probe_error")
    if hasattr(observed, "model_dump"):
        values = observed.model_dump(mode="json")
    elif isinstance(observed, dict):
        values = observed
    else:
        return _fail("vm_inspection", "vm", "VM_OBSERVATION_INVALID", "unsupported_observation")
    try:
        observed_binding = HyperVBinding.model_validate(values.get("binding"))
    except ValueError:
        return _fail("vm_inspection", "vm", "VM_OBSERVATION_INVALID", "field:binding")
    if observed_binding != binding:
        return _fail("vm_inspection", "vm", "VM_BINDING_MISMATCH")
    state = values.get("state")
    if not isinstance(state, str) or state not in _VM_STATES:
        return _fail("vm_inspection", "vm", "VM_OBSERVATION_INVALID", "unknown_state")
    if state != "off":
        return _fail("vm_inspection", "vm", "VM_STATE_NOT_OFF", f"state={state}")
    generation = values.get("generation")
    if "generation" in values and (type(generation) is not int or generation != 2):
        return _fail("vm_inspection", "vm", "VM_GENERATION_MISMATCH", "field:generation")
    for field in (
        "cpu_count",
        "memory_startup_bytes",
        "connected_network_adapters",
        "checkpoint_count",
    ):
        minimum = 1 if field in ("cpu_count", "memory_startup_bytes") else 0
        value = values.get(field)
        if type(value) is not int or value < minimum:
            return _fail("vm_inspection", "vm", "VM_OBSERVATION_INVALID", f"field:{field}")
    if type(values.get("dynamic_memory")) is not bool:
        return _fail("vm_inspection", "vm", "VM_OBSERVATION_INVALID", "field:dynamic_memory")
    if enrollment is not None:
        if values["cpu_count"] != enrollment.cpuCount:
            return _fail("vm_inspection", "vm", "VM_CONFIGURATION_MISMATCH", "field:cpu_count")
        if values["memory_startup_bytes"] != enrollment.memoryBytes:
            return _fail(
                "vm_inspection", "vm", "VM_CONFIGURATION_MISMATCH", "field:memory_startup_bytes"
            )
    for field in ("connected_network_adapters", "checkpoint_count"):
        if values.get(field):
            return _fail("vm_inspection", "vm", "VM_CONFIGURATION_MISMATCH", f"field:{field}")
    if values.get("dynamic_memory"):
        return _fail("vm_inspection", "vm", "VM_CONFIGURATION_MISMATCH", "field:dynamic_memory")
    if values.get("automatic_start") != "nothing":
        return _fail("vm_inspection", "vm", "VM_CONFIGURATION_MISMATCH", "field:automatic_start")
    return _pass("vm_inspection", "vm", "VM_OFF_PINNED_CONFIGURATION")


def _approval_check(approval_probe):
    try:
        result = approval_probe()
    except DomainError as error:
        return _fail("approval", "approval", "APPROVAL_UNAVAILABLE", f"domain_error:{error.code}")
    except Exception:
        return _fail("approval", "approval", "APPROVAL_UNAVAILABLE", "probe_error")
    if result is True:
        result = "current"
    elif result is False:
        result = "missing"
    codes = {
        "current": ("approval", "APPROVAL_CURRENT"),
        "missing": ("approval", "APPROVAL_MISSING"),
        "expired": ("approval", "APPROVAL_EXPIRED"),
        "revoked": ("approval", "APPROVAL_REVOKED"),
    }
    if result not in codes:
        return _fail("approval", "approval", "APPROVAL_UNAVAILABLE", "unexpected_probe_result")
    category, code = codes[result]
    if result == "current":
        return _pass("approval", category, code)
    return _fail("approval", category, code, f"stop_approval_{result}")
