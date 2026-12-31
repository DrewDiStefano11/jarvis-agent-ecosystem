# Protected Hyper-V activation preflight

Read-only operator diagnostic for the established protected activation
workflow. It answers, before any boot claim exists, *which* prerequisite
would stop the next authorized controller invocation — the boot path itself
intentionally reports only collapsed fail-closed codes
(`GUEST_BOOT_UNAVAILABLE`, `HYPERV_ACTIVATION_UNAVAILABLE`, ...).

Entry points:

- Module: `app.validation_runner.activation_preflight.evaluate_activation_preflight`
- CLI: `scripts/hyperv-activation-preflight.py`

## Read-only contract

The diagnostic never starts, stops or reconfigures a VM, attaches or
detaches media, writes a registry record, creates a credential, or issues a
boot claim. Record checks open ordinary files read-only, reject symlinks and
non-regular files, bound every read, and compare SHA-256 pins. Live checks
run only through caller-supplied probes; the CLI supplies a VM probe only
from an operator-protected read-only acceptance config whose authority guard
refuses every operation except `inspect` of the bound VM.

A passing report means **preflight-ready for the next authorized controller
invocation**. It is necessary, not sufficient: the protected boot path
(`verify_protected_start`, `preflight_protected_maintenance`, the pinned
PowerShell scripts and the independent watchdog) remains authoritative and
must still pass. Simulated or fixture probes never establish physical host
readiness.

## Checks, in prerequisite order

Identity-establishing records are evaluated before the records and live
state that depend on them, and every check precedes any boot claim. The
overall outcome is the first failure in this order, so a downstream symptom
never masks the prerequisite that actually blocks activation. The ten
activation outcomes this distinguishes are: missing configuration
(`MISSING_CONFIGURATION`, `ACTIVATION_RECORD_MISSING`, ...), invalid
enrollment (`ENROLLMENT_*`), missing or stale approval (`APPROVAL_*`),
disk attachment mismatch (`ACTIVATION_SERVICE_DISK_INVALID` and the
registration/inspect disk-binding checks), source integrity mismatch
(`SOURCE_INTEGRITY_MISMATCH` and pinned-record digest mismatches), watchdog
failure (`WATCHDOG_*`), VM boot failure (`VM_STATE_NOT_OFF`,
`VM_GENERATION_MISMATCH`, `VM_CONFIGURATION_MISMATCH`,
`VM_INSPECTION_FAILED`), guest attestation failure
(`GUEST_ATTESTATION_FAILED`), incomplete shutdown or detachment
(`SHUTDOWN_INCOMPLETE`), and successful readiness for protected validation
(`READY_FOR_ACTIVATION`, preflight only).

| # | Check | Pass code | Failure codes (examples) | Meaning |
|---|-------|-----------|--------------------------|---------|
| 1 | `platform` | `PLATFORM_WINDOWS` | `PLATFORM_UNAVAILABLE` | Host must be Windows for the native path |
| 2 | `configuration` | `CONFIGURATION_PRESENT` | `MISSING_CONFIGURATION` | Pins are well-formed digests; registry root is a local absolute directory |
| 3 | `authority` | — | `AUTHORITY_UNAVAILABLE` | Caller's guard refused; no probe runs afterwards |
| 4 | `enrollment_record` | `ENROLLMENT_PINNED` | `ENROLLMENT_RECORD_MISSING`, `ENROLLMENT_DIGEST_MISMATCH`, `ENROLLMENT_BINDING_MISMATCH`, `ENROLLMENT_ID_MISMATCH`, `ENROLLMENT_INVALID` | `controller-enrollment-v1.json` matches its pin and binds this host/VM/ownership |
| 5 | `activation_record` | `ACTIVATION_PINNED` | `ACTIVATION_RECORD_MISSING`, `ACTIVATION_DIGEST_MISMATCH`, `ACTIVATION_ENROLLMENT_MISMATCH`, `ACTIVATION_NOT_ENABLED`, `ACTIVATION_SERVICE_DISK_INVALID`, `ACTIVATION_STORAGE_MISMATCH` | Versioned (or legacy) activation record enables protected validation at zero spend for this enrollment, storage pin and service disk |
| 6 | `storage_registration` | `STORAGE_PINNED` | `STORAGE_RECORD_MISSING`, `STORAGE_DIGEST_MISMATCH`, `STORAGE_BINDING_MISMATCH`, `STORAGE_JOURNAL_MISMATCH`, `STORAGE_INVALID` | `controller-storage-<pin>.json` binds the same VM binding and journal |
| 7 | `start_script` | `START_SCRIPT_PINNED` | `START_SCRIPT_MISSING`, `START_SCRIPT_DIGEST_MISMATCH` | Pinned `start-enrolled-guest.ps1` controller artifact |
| 8 | `control_script` | `CONTROL_SCRIPT_PINNED` | `CONTROL_SCRIPT_MISSING`, `CONTROL_SCRIPT_DIGEST_MISMATCH` | Pinned `hyper-v-validation-control.ps1` named by the enrollment records |
| 9 | `maintenance_profile` | `MAINTENANCE_PROFILE_PINNED` | `MAINTENANCE_PROFILE_MISSING`, `MAINTENANCE_PROFILE_DIGEST_MISMATCH`, `MAINTENANCE_PROFILE_INVALID`, `PROFILE_*_MISMATCH` | `controller-maintenance-<pin>.json` binds the same registration, enrollment, activation, storage and PowerShell pins the watchdog opens |
| 10 | `vm_inspection` | `VM_OFF_PINNED_CONFIGURATION` | `VM_STATE_NOT_OFF`, `VM_GENERATION_MISMATCH`, `VM_CONFIGURATION_MISMATCH`, `VM_INSPECTION_FAILED` | Read-only inspect: enrolled VM Off, Generation 2 when surfaced, pinned CPU/memory, no checkpoints, network adapters, dynamic memory or autostart |
| 11 | `watchdog` | `WATCHDOG_AVAILABLE` | `WATCHDOG_PLATFORM_UNAVAILABLE`, `WATCHDOG_NOT_ISOLATED`, `WATCHDOG_SPAWN_UNAVAILABLE`, `WATCHDOG_UNAVAILABLE` | Independent stop watchdog can be spawned by an isolated Windows interpreter |
| 12 | `approval` | `APPROVAL_CURRENT` | `APPROVAL_MISSING`, `APPROVAL_EXPIRED`, `APPROVAL_REVOKED`, `APPROVAL_UNAVAILABLE` | Approved, checkpointed stop intent is current under its maintenance lease |
| 13 | `source_integrity` | `SOURCE_PINNED` | `SOURCE_INTEGRITY_MISMATCH`, `SOURCE_NOT_SUPPLIED` | Immutable staged source digest/size match the acknowledged intent |
| 14 | `guest_attestation` | `GUEST_ATTESTATION_RECORDED` | `GUEST_ATTESTATION_FAILED` | Post-boot only: authenticated guest measurement for this gate |
| 15 | `detachment` | `DETACHED_CONFIRMED` | `SHUTDOWN_INCOMPLETE` | Post-boot only: acknowledged independent stop and media detachment |

Checks 14–15 are evaluated only when the caller supplies probes for the
current gate; unsupplied they are reported as non-blocking `not_supplied`
and never make the report ready or unready by themselves. Every other
unsupplied probe blocks readiness (`*_NOT_SUPPLIED`).

Generation is enforced by the pinned PowerShell control script during the
native `inspect` operation. When an observation also surfaces a generation
value, the diagnostic checks it explicitly (`VM_GENERATION_MISMATCH`).

## Exit codes (CLI)

| Code | Meaning |
|------|---------|
| 0 | Ready: every blocking prerequisite passed, including supplied probes |
| 1 | Failed: an integrity, identity, state, watchdog, approval, source, attestation or detachment prerequisite failed |
| 2 | Blocked: platform unavailable, missing configuration, or a required probe was not supplied (for example approval/source checks that only the protected controller context can supply) |

The CLI's records-only mode therefore normally exits `2` even when every
record passes. That is the honest result: journal-bound approval, staged
source custody and guest attestation are verified inside the protected
controller, not reconstructed by a standalone tool.

## CLI usage

All pins and IDs must be copied from the original protected host records.
This tool reconstructs none of them and must never be used to edit a record
so that it matches.

```text
python -I scripts/hyperv-activation-preflight.py --json \
  --registry-root <protected-registry-root> \
  --enrollment-sha256 <enrollment-pin> \
  --activation-sha256 <activation-pin> \
  --enrollment-id <enrollment-id> \
  --start-script-sha256 <start-script-pin> \
  --storage-sha256 <storage-pin> \
  --maintenance-profile-sha256 <maintenance-profile-pin> \
  --expected-registration-id <registration-id> \
  --expected-journal-id <journal-id> \
  --binding-json <protected-binding.json> \
  --readonly-acceptance-config <protected-readonly-inspect-config.json> \
  --out <operator-evidence.json>
```

Without `--json` the tool prints one line per check plus the overall code.
`--out` additionally writes the same JSON report to an operator-chosen
evidence file; without it, nothing is written anywhere.

When both binding inputs are supplied, their complete VM bindings must match.
The inspection must return that binding and complete power, CPU, memory,
network, checkpoint and automatic-start observations. A generation reading,
when present, must be Gen 2. The pinned boot path independently verifies the
VM before use. If an embedded operator guard refuses authority, the evaluator
skips the remaining probes during that invocation.

## What this diagnostic deliberately does not check

- Windows ACLs on protected files and the database. The boot path verifies
  them through its handle-based protected reads; the diagnostic runs in the
  operator's already-protected context and reports record readability only.
- Live journal approval/lease state and staged-source custody. These need
  the protected controller's own sessions (`approval_probe` /
  `source_probe` injection points exist for that composition).
- Guest challenge/attestation and detachment for a gate that has not booted.

## Dependency note

The collapsed boot-path error codes in `guest_launcher.py` and
`maintenance_entry.py` are intentionally left unchanged by this work: those
files are part of the active authorization integration stack (PR #246), and
changing boot-decision codes is a separate, security-reviewed change for
that stack's owner. This diagnostic fixes operator diagnosability without
creating an alternative activation pathway or weakening any boot check.
