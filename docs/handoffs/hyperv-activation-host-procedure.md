# Minimal protected Hyper-V activation procedure (permanent host)

Exact next-session procedure for upgrading the permanent host from baseline
`9036fdaba12f8a272979461f463c2566d25f26c7` to
`d27cbcce8f1438d26a45e0eb48df7a9109ff8de2` and executing one protected guest
gate. It aligns the read-only preflight from
[hyperv-activation-preflight](../hyperv-activation-preflight.md) with the
[permanent-host activation checklist](USER_ACTION_QUEUE.md) without repeating
completed setup. All digest pins, IDs and paths below come from the original
protected host operator records — never estimate, regenerate or edit a record
to make a pin match. Spending ceiling remains $0; every step that creates,
approves or boots anything keeps its existing independent operator approval.

Already completed — do **not** repeat without fresh evidence: database/schema
and outbox reachable after restart, baseline VM enrollment
(`controller-enrollment-v1.json`) and collector credential
(`Jarvis.ValidationCollector.v1`) staged under protected custody, Hyper-V
services running, and all seven pinned host/offline scripts unchanged. Preserve
all of it, including the `9036fdaba12f8a272979461f463c2566d25f26c7` staging
receipts and rollback artifacts.

## Execution contexts and elevation boundaries

Never mix standard-user supervisor operations with elevated protected
controller operations:

1. **Standard interactive service-user PowerShell (non-elevated, working directory `<deployed-checkout>`):**
   - Run all `.\scripts\jarvis.ps1 ...` commands, `git` checkout updates,
     `pnpm --dir apps/web build`, `scripts\permanent-host-acceptance.py`, and
     loopback dashboard / Windows DPAPI provider checks here.
   - This preserves `%LOCALAPPDATA%\Jarvis\Supervisor\<install-hash>`,
     current-user Task Scheduler ownership, and user-bound DPAPI provider keys.
2. **Elevated protected Administrator PowerShell (`BUILTIN\Administrators`, SID `S-1-5-32-544`, working directory `<deployed-checkout>`):**
   - Run `scripts\probe-validation-isolation.ps1`,
     `.\apps\api\.venv\Scripts\python.exe -I scripts\hyperv-activation-preflight.py`,
     `stage_protected_gate_source`, `seal_assigned_guest_partition`, and
     `run_configured_protected_gate` here.
   - Always invoke `.\apps\api\.venv\Scripts\python.exe -I` (never bare
     `python`): `.venv` supplies `app`/`pydantic` packages while `-I` enforces
     `sys.flags.isolated == True` required by `_configured_profile`,
     `_open_protected_journal`, `seal_assigned_guest_partition`, and the
     watchdog check.
   - When calling `open_protected_controller` entry points
     (`run_configured_protected_gate`, `advance_configured_settled_gate`,
     `stage_configured_successor_gate`), export
     `$env:JARVIS_PROTECTED_ENROLLMENT_ROOT = '<protected-registry-root>'` and
     `$env:JARVIS_PROTECTED_MAINTENANCE_SHA256 = '<maintenance-profile-pin>'`
     in that isolated process context.

## Step 0 — Safe supervisor backup, upgrade to `d27cbcce8f14`, and worker heartbeat recovery

Run from `<deployed-checkout>` as the **existing standard service user**
(note: `scripts\hyperv-activation-preflight.py` and supervisor worker-liveness
auto-recovery exist only after checking out `d27cbcce8f1438d26a45e0eb48df7a9109ff8de2`):

```powershell
Set-Location <deployed-checkout>
git rev-parse HEAD
.\scripts\jarvis.ps1 status --json
.\scripts\jarvis.ps1 doctor --json
.\scripts\jarvis.ps1 runtime-doctor --json
.\scripts\jarvis.ps1 backup --json
.\scripts\jarvis.ps1 verify-backup --json
.\scripts\jarvis.ps1 stop --json

git fetch origin
git checkout --detach d27cbcce8f1438d26a45e0eb48df7a9109ff8de2
pnpm --dir apps/web build

.\scripts\jarvis.ps1 doctor --json
.\scripts\jarvis.ps1 start --json
.\scripts\jarvis.ps1 status --json
.\scripts\jarvis.ps1 runtime-doctor --json
```

**Command ordering & exit-code rules (`app.runtime_supervisor.cli`):**

- `status --json` **always exits `0`** (even when stopped or degraded); inspect
  `supervisorState`, `gitSha`, `runtimeHome`, `processes`, and `apiHealth` in
  the JSON output rather than relying on `$LASTEXITCODE`.
- `backup --json` and `verify-backup --json` must exit `0` (`valid: true`)
  before `stop`. Exit `1` (`valid: false`) or `2` (disk/SQLite error) blocks
  maintenance.
- `stop --json` must exit `0` with `result: "stopped"` (or `"already_stopped"`
  when not running) and `terminationFailed: false` on every managed child before
  changing Git `HEAD`.
  Exit `1` (`stop_pending` or `refused`) means a child or descendant has not
  confirmed exit — stop and inspect `<runtimeHome>\logs\supervisor.log` and
  process ownership rather than switching branches underneath live handles.
- `pnpm --dir apps/web build` is **mandatory** before `start` so
  `apps/web/dist/runtime-supervisor.json` matches configured `.env` endpoints
  (`start` exits `2` on stale/missing build metadata). No Alembic migration is
  needed between `9036fdaba12f` and `d27cbcce8f14` (`0` schema revisions added).

### Partial-upgrade recovery & rollback to `9036fdaba12f8a272979461f463c2566d25f26c7`

The Step 0 upgrade preserves the SQLite database (and WAL/SHM sidecars), `.env`,
the non-elevated Windows service user SID, Windows DPAPI provider keys (Groq,
Gemini, OpenRouter), `controller-enrollment-v1.json`, `Jarvis.ValidationCollector.v1`,
`<runtimeHome>\reliability.json`, and all `9036fdaba12f` staging receipts. If an
upgrade step fails mid-flight or operator rollback is authorized:

1. Activate **Emergency Stop** if any runtime or task is active, and revoke any
   newly created operating policies.
2. If a gate attachment or boot claim exists, settle it first through the
   original watchdog / maintenance `reconcile` under separate maintenance
   authority and confirm enrolled VM `State == Off` with DVD media detached.
3. As the standard service user in `<deployed-checkout>`, run
   `.\scripts\jarvis.ps1 stop --json` and confirm `result: "stopped"` and
   `terminationFailed: false`.
4. Checkout rollback baseline `git checkout --detach 9036fdaba12f8a272979461f463c2566d25f26c7`
   and run `pnpm --dir apps/web build` (required so `dist/runtime-supervisor.json`
   matches the rolled-back web bundle). Repoint protected maintenance/controller
   references to the preserved `9036fdaba12f` release pins.
5. Keep the active SQLite database intact (`0` schema migrations differ between
   `9036fdaba12f` and `d27cbcce8f14`). Restoring a `.sqlite3` backup over the
   live database discards post-backup append-only audit rows — rehearse any
   restore into a disposable path first and never overwrite the active database
   without separate explicit operator approval.
6. Run `.\scripts\jarvis.ps1 doctor --json`, `.\scripts\jarvis.ps1 start --json`,
   and `.\scripts\jarvis.ps1 status --json`, then re-verify DPAPI
   credential-present flags for Groq, Gemini, and OpenRouter in Resources & AI
   Providers.

### Bounded worker heartbeat diagnosis & recovery decision tree

Inspect `GET /api/system/status` (`autonomousWorker`), `.\scripts\jarvis.ps1 status --json`
(`processes.autonomous_worker`), `.\scripts\jarvis.ps1 doctor --json`, and
`.\scripts\jarvis.ps1 runtime-doctor --json` before admitting any task:

| Observed `autonomousWorker` state / reasonCode | Meaning | Safe recovery action |
|---|---|---|
| `status: "healthy"`, `reasonCode: null`, fresh `lastWorkerHeartbeat` | Worker registered and heartbeating within `JARVIS_AUTONOMOUS_WORKER_LEASE_SECONDS` (default 60s) | Ready. Verify live Ollama reachability separately via `doctor --json` / `runtime-doctor --json` (`providerReady: true` in `/api/system/status` checks router registration only, not live Ollama HTTP or installed model presence). |
| `status: "disabled"` (`enabled: false`) | `JARVIS_AUTONOMOUS_WORKER_ENABLED=false` | Expected until opt-in worker flags (`JARVIS_AUTONOMOUS_WORKER_ENABLED=true`, `JARVIS_MODEL_EXECUTION_MODE=local_only`, `JARVIS_AUTONOMOUS_WORKER_ACTOR_ID`, `JARVIS_AUTONOMOUS_WORKER_INSTANCE_ID`) are configured in `.env`, followed by one `.\scripts\jarvis.ps1 restart --json`. |
| `reasonCode: "model_execution_disabled"` | Worker enabled, but `JARVIS_MODEL_EXECUTION_MODE` is not `local_only` (or `free_only`) | Supervisor will **not** restart the worker. Set `JARVIS_MODEL_EXECUTION_MODE=local_only` in `.env` and run one `.\scripts\jarvis.ps1 restart --json`. |
| `reasonCode: "no_local_provider_available"` | No local provider registered (`JARVIS_MODEL_OLLAMA_ENABLED=false`), or `doctor`/`runtime-doctor` reports Ollama unreachable / model missing | Start owner-managed local Ollama (`OLLAMA_NO_CLOUD=1`) and confirm `JARVIS_MODEL_OLLAMA_MODEL` is installed (`ollama list`). Supervisor monitors but never starts Ollama and never restarts the worker on this code. |
| `reasonCode: "autonomous_worker_unavailable"` | Worker enabled and local provider registered, but no live heartbeat inside lease window | Check `processes.autonomous_worker` (`processState`, `healthState`, `livenessFailures`, `restartCount`, `nextRestartInSeconds`, `terminationFailed`) and `<runtimeHome>\logs\autonomous_worker.log`. On `d27cbcce8f14`, the supervisor auto-restarts an unresponsive worker after 3 consecutive monitor checks (`workerLivenessFailureLimit=3`). Run **at most one** `.\scripts\jarvis.ps1 restart --json` if the supervisor was stale or `.env` changed; if no heartbeat registers within 60s, **STOP** and inspect actor/identity errors in `autonomous_worker.log` — never restart in a loop. |
| `execution_lease_lost`, `model_execution_outbox_exhausted`, `model_result_corrupt`, `autonomous_runtime_state_corrupt`, `autonomous_worker_status_unavailable`, `schema_unavailable`, or `terminationFailed: true` | Active lease lost, outbox exhausted, ledger integrity fault, DB query fault, or unconfirmed child termination | **HARD STOP.** Do **not** restart services repeatedly and do not delete the database. Activate Emergency Stop if work is active, preserve `<runtimeHome>\logs\*` and SQLite sidecars, and follow `docs/recovery.md`. |

## Step 1 — Matched `d27cbcce8f14` artifact rebuild, preservation, and baseline isolation probe

**Operator approval required for staging.** Upgrading from `9036fdaba12f` to
`d27cbcce8f14` changes 11 of 44 validation policy files in
`app.development_validation.evidence.build_execution_plan`
(`policy_fingerprint` changes from
`de4ac5dc48f8ef256bd0115a01a67c97c68ab06369aa619bec3aa6f46e4b6dba` to
`2b2e7976e0d4b01fb90e0d691baebfde2a55719717201677af76002b25e8304c`;
`implementation` changes to
`4456d265c153cf1514c1ff2e8f18b0596484eb19e026ad6d7a0eafd0080e5b53`). Both the
Windows controller package and the offline inert Linux guest template must carry
that identical fingerprint before any gate is staged or booted:

1. **Preserve rollback artifacts untouched:** Do **not** overwrite or delete the
   existing `9036fdaba12f` release folder under `<protected-registry-root>`,
   its `C:\Program Files\JarvisValidation-20261212\controller-runtime-*`
   package, its inert guest template, `controller-enrollment-v1.json`, or
   original staging receipts.
2. **Rebuild matched controller & inert guest template (host-custody installer):**
   Using the permanent host's existing protected staging account and host-local
   builder (stored in protected operator custody outside Git), stage a **new**
   sibling release directory matching `^release-[a-f0-9]{7,40}$` (for example
   `<protected-registry-root>\release-d27cbcce8f1438d26a45e0eb48df7a9109ff8de2`,
   ACL restricted to `BUILTIN\Administrators` `S-1-5-32-544`, holding the three
   distinct 32-byte `boot.key`, `command.key`, and `observation.key` files),
   the matching `controller-runtime-<release>` package, and the rebuilt offline
   inert Linux ext4 guest template from `d27cbcce8f1438d26a45e0eb48df7a9109ff8de2`.
3. **Independent readback & pin verification:** Run the host's pinned
   read-only artifact reader (`Action: "IndependentInstalledArtifactReadback"`)
   under an independent Windows identity and record the new
   `Release`, `EnrollmentSha256` (unchanged), `ControllerManifestSha256`,
   `ControllerFilesVerified`, `InertGuestTemplateSha256`, and
   `InertGuestTemplateBytes`, confirming 84 guest Python source files and
   `policy_fingerprint == 2b2e7976e0d4b01fb90e0d691baebfde2a55719717201677af76002b25e8304c`.
   If the host-custody builder is unavailable or any digest/ACL/fingerprint
   mismatches, **stop immediately** — do not stage a gate or modify
   `9036fdaba12f` records.
4. **Pre-staging host isolation probe (elevated read-only check):** Before
   staging Gate 1's source, run:
   ```powershell
   .\scripts\probe-validation-isolation.ps1 -DeploymentRole production
   ```
   Confirm Hyper-V (`vmms`), Python `AF_HYPERV` socket support, host
   `MachineGuid`, and enrolled VM `Off` state match baseline records.

### Why `controller-activation-v1.json` is absent before gate sealing (expected vs. failure)

- **Expected absence before Step 2 finishes:** Baseline enrollment
  (`scripts\provision-validation-vm.ps1` + `controller-enrollment-v1.json`)
  leaves `executionEnabled: false` and creates only the diagnostic child disk
  (`guest.vhdx`, `enrolled.childSha256`). Both `guest_registry.py` and
  `scripts\start-enrolled-guest.ps1` **refuse** to boot when
  `serviceDiskSha256 == enrolled.childSha256`. No valid activation record can
  exist until a specific gate's source ISO is staged, its credential partition
  is sealed, and its per-gate differencing overlay
  `service-<storage-sha256>.vhdx` is created and hashed.
- **Versioned per-gate records replace `controller-activation-v1.json`:** Each
  prepared gate installs `controller-activation-<activation-sha256>.json`
  binding `enrollmentId`, `enrollmentSha256`, `storageSha256`,
  `serviceDiskName: "service-<storage-sha256>.vhdx"`, `serviceDiskSha256`,
  `role: "protected-validation"`, `executionEnabled: true`, and
  `additionalSpendingCents: 0` (`controller-activation-v1.json` is a legacy
  fallback filename only).
- **Decision rule for Codex:** Absence of `controller-activation-*.json` (and
  `controller-activation-v1.json`) **before** Step 2's VHDX overlay and
  protected activation issuance is **expected** — do not run
  `hyperv-activation-preflight.py` yet and **never** hand-write an activation
  JSON. `ACTIVATION_RECORD_MISSING` or `ACTIVATION_*` mismatch **after** Step 2
  activation issuance is a **genuine exit-`1` failure** requiring protected
  installer reconciliation.

## Step 2 — Stage this gate's source, seal partition, overlay VHDX, and issue gate activation (existing approvals)

Follow checklist steps 4–5 in order for the started journal gate:

1. **Stage immutable source ISO:** Acknowledge the started journal checkpoint
   and invoke `app.validation_journal.maintenance_entry.stage_protected_gate_source`
   under `.\apps\api\.venv\Scripts\python.exe -I` in the elevated protected
   process. Verify the returned `SourceCapsule`, `controller-storage-<storage-pin>.json`
   digest (`<storage-pin>`), `registration_id`, ISO digest/size, and
   acknowledged `attachment_id`. (If interrupted after the storage record was
   pinned, pass `resume_registration_digest='<storage-pin>'`; a missing or
   mismatched pin requires protected reconciliation.)
2. **Generate preboot bundle & offline reservation partition:** Build the
   secret-free `preboot_bundle` via `NativeDeliveryJournal.preboot_bundle` and
   pass it to the pinned offline Linux reservation builder (positional
   arguments; requires `/usr/sbin/debugfs` and `/usr/sbin/e2fsck`):
   ```bash
   python3 scripts/prepare-guest-key-reservations.py \
     <inert-guest-template.ext4> <inert-template-sha256> \
     <prepared-partition.ext4> <layout.json> \
     --bundle <preboot-bundle.json> --bundle-sha256 <bundle-sha256>
   ```
   Record the printed `Image SHA-256` and `Layout SHA-256` (`<layout-pin>`).
3. **Seal partition on Windows & install VHDX service disk:** In the elevated
   isolated Windows process (`.\apps\api\.venv\Scripts\python.exe -I`), call
   `app.validation_runner.guest_partition.seal_assigned_guest_partition` with
   `release='release-d27cbcce8f1438d26a45e0eb48df7a9109ff8de2'`, creating
   `<protected-registry-root>\<release>\assigned-root-<layout-pin>.ext4`.
   Independently read back its SHA-256 and byte count, install it into the
   approved differencing overlay
   `<protected-registry-root>\<vmName>\service-<storage-pin>.vhdx` parented on
   `noble.vhdx`, and hash `service-<storage-pin>.vhdx`.
4. **Issue gate activation & maintenance profile records (protected installer):**
   Using the host's protected operator deployment tool, install
   `controller-activation-<activation-pin>.json` (binding `<storage-pin>` and
   `service-<storage-pin>.vhdx`) and
   `controller-maintenance-<maintenance-profile-pin>.json` (binding
   `registration_id`, `enrollment_id`, `<storage-pin>`, `<enrollment-pin>`,
   `<activation-pin>`, and `powershell_digest`).

## Step 3 — Read-only pre-boot activation preflight (mandatory before boot claim, no approval to run)

Now that `<storage-pin>`, `<activation-pin>`, and `<maintenance-profile-pin>`
exist for this gate — and **before** any one-shot boot claim or VM start — run
from `<deployed-checkout>` in the elevated protected shell:

```powershell
.\apps\api\.venv\Scripts\python.exe -I scripts\hyperv-activation-preflight.py --json `
  --registry-root <protected-registry-root> `
  --enrollment-sha256 <enrollment-pin> `
  --activation-sha256 <activation-pin> `
  --enrollment-id <enrollment-id> `
  --start-script-sha256 <start-script-pin> `
  --storage-sha256 <storage-pin> `
  --maintenance-profile-sha256 <maintenance-profile-pin> `
  --expected-registration-id <registration-id> `
  --expected-journal-id <journal-id> `
  --binding-json <protected-binding.json> `
  --readonly-acceptance-config <protected-readonly-inspect-config.json> `
  --out <operator-evidence-dir>\preflight-<gate>.json
```

Expected output: one JSON report (14 checks in standalone CLI mode, since the
conditional `authority` failure row is omitted when `authority_check=None`).
Checks 1–10 must report `status: "pass"`: `PLATFORM_WINDOWS`,
`CONFIGURATION_PRESENT`, `ENROLLMENT_PINNED`, `ACTIVATION_PINNED`,
`STORAGE_PINNED`, `START_SCRIPT_PINNED`, `CONTROL_SCRIPT_PINNED`,
`MAINTENANCE_PROFILE_PINNED`, `VM_OFF_PINNED_CONFIGURATION`, and (with `-I`)
`WATCHDOG_AVAILABLE`.

### Preflight input availability & result interpretation

- **Inputs available before Step 2 (baseline host records):** `--registry-root`,
  `--enrollment-sha256`, `--enrollment-id`, `--start-script-sha256`
  (`<start-script-pin>` from the protected staging receipt for
  `<protected-registry-root>\start-enrolled-guest.ps1`; note LF `a51a0b66...` vs.
  Windows `core.autocrlf` CRLF `bb6373d2...` — always pass the staged record pin),
  `--binding-json`, and `--readonly-acceptance-config`.
- **Inputs available only after Step 2 completes (per-gate artifacts):**
  `--storage-sha256` (`controller-storage-<pin>.json`),
  `--expected-registration-id`, `--expected-journal-id`,
  `--activation-sha256` (`controller-activation-<pin>.json`), and
  `--maintenance-profile-sha256` (`controller-maintenance-<pin>.json`).

| Preflight invocation mode | Exit code & `overall_code` | Required checks state | Codex decision |
|---|---|---|---|
| Inspect-enabled CLI (`--readonly-acceptance-config` supplied, `-I` flag used) | **Exit `2`** (`BLOCKED`), `overall_code: "APPROVAL_NOT_SUPPLIED"` (or `"SOURCE_NOT_SUPPLIED"`) | Checks 1–10 all `status: "pass"` (`VM_OFF_PINNED_CONFIGURATION` & `WATCHDOG_AVAILABLE` included); checks 11–12 `status: "not_supplied"` (`blocking: true`, `*_NOT_SUPPLIED`); checks 13–14 `status: "not_supplied"` (`blocking: false`) | **EXPECTED CLI PASS — PROCEED TO STEP 4.** Do **not** misinterpret this exit `2` as a failure: journal-bound approval and staged-source custody are verified inside `run_configured_protected_gate`. Preserve `--out` JSON. |
| Records-only CLI (`--binding-json` only, `--readonly-acceptance-config` omitted) | **Exit `2`** (`BLOCKED`), `overall_code: "VM_INSPECTION_NOT_SUPPLIED"` | Checks 1–8 and 10 `status: "pass"`, check 9 `status: "not_supplied"` | **INCOMPLETE.** Confirms record digests only; re-run with `--readonly-acceptance-config` so live VM `Off`/Generation-2/network-disconnected state is verified before Step 4. |
| In-controller boot preflight (inside `run_configured_protected_gate`) | Internal pass (`0` equivalent) | All blocking prerequisites verified against live protected SQLite sessions | Controller proceeds to one-shot boot claim and watchdog spawn. |
| Missing/malformed CLI pin or non-Windows interpreter | **Exit `2`** (`BLOCKED`), `overall_code: "MISSING_CONFIGURATION"` or `"PLATFORM_UNAVAILABLE"` | Configuration or platform check failed | **HARD STOP.** Re-copy exact pins from protected host records and invoke `.\apps\api\.venv\Scripts\python.exe -I`. |
| Any integrity, VM state, or watchdog failure (e.g. `-I` omitted → `WATCHDOG_NOT_ISOLATED`) | **Exit `1`** (`FAIL`), any check `status: "fail"` | One or more prerequisite checks failed | **HARD STOP.** Do **not** proceed to Step 4; use the recovery table below. |

## Step 4 — Independent stop approval, watchdog readiness, and one boot (existing approvals)

1. **Operator approval & lease window (`validation.maintenance_stop`):**
   Approve and checkpoint the exact stop intent under a **separate maintenance
   actor, task, run, worker, and current live maintenance lease** (source
   execution actors and maintenance workers cannot self-approve). The stop-plan
   deadline is capped at **5 minutes** from maintenance lease acquisition, and
   the boot claim reserves **155 seconds** of that stop window — acquire the
   maintenance lease and approve the stop intent immediately before Step 4.2 so
   at least 155 seconds remain. Historical cancelled runs and expired or revoked
   approvals stay permanently closed — create a fresh stop approval for each
   gate; never refresh or reuse an old approval ID.
2. **Confirm watchdog environment & launch one boot:** In the elevated isolated
   protected process (`.\apps\api\.venv\Scripts\python.exe -I` with
   `$env:JARVIS_PROTECTED_ENROLLMENT_ROOT` and
   `$env:JARVIS_PROTECTED_MAINTENANCE_SHA256` exported), launch exactly one boot
   via `validation_journal.guest_launcher.run_configured_protected_gate` with
   the original `attachment_id` and `stop_approval_id`. The controller re-runs
   boot-path preflight, creates `<protected-registry-root>\start-<ClaimDigest>.claim`,
   spawns the independent watchdog process over a private two-end Windows
   message pipe, waits for a fresh watchdog response before calling
   `scripts\start-enrolled-guest.ps1`, and rechecks watchdog liveness throughout
   guest I/O.
3. **Settlement acceptance:** Accept the gate only with all of: authenticated
   guest challenge on Hyper-V port `19033`, verified signed measurement on
   `AF_HYPERV` / `AF_VSOCK` port `19030`, acknowledged independent watchdog
   stop, a fresh inspect-only `Off` observation, and acknowledged DVD
   detachment. Set `advance_after_settlement=True` only when the controller
   should advance the ordered journal after settlement passes.
4. **Ambiguous `.claim` marker & human-intervention rule:** If startup is
   interrupted after creating `start-<ClaimDigest>.claim` (leaving a `0x00` byte
   before `running:<ClaimDigest>`), or if watchdog/transport communication fails
   even after a measurement was committed, an `Off` VM observation **cannot**
   settle the claim or release quarantined capacity. Codex must **stop
   immediately**, activate **Emergency Stop**, preserve the `.claim` file,
   SQLite database, and journals untouched, and request operator-authorized
   protected maintenance `reconcile` (`OwnedVmContainmentService`). Never delete
   a `.claim` file, kill the watchdog on a join timeout, or retry a claimed
   start/stop/detach.

## Step 5 — Evidence for acceptance

Preserve together, named by gate: Step 1 artifact readback & host probe output
(`scripts\probe-validation-isolation.ps1 -DeploymentRole production`); Step 2
stage/seal readbacks (capsule, storage pin, ISO digest/size, layout digest,
sealed partition digest, `service-<storage-pin>.vhdx` digest, activation pin);
Step 3 preflight JSON; Step 4 stop-approval ID and checkpoint, watchdog
settlement, signed guest measurement, fresh Off observation, detachment
acknowledgement, and journal snapshot after advancement. Browser/UI or fixture
evidence never substitutes for these hardware-bound artifacts.

## Recovery table (from preflight overall code)

| Overall code | Meaning | Action |
|---|---|---|
| `PLATFORM_UNAVAILABLE` | Not running on the Windows host / wrong interpreter | Re-run on the permanent host with `python -I`; do not debug records |
| `MISSING_CONFIGURATION` | Pin/root/profile digest missing or malformed in the *invocation* | Copy pins again from the original protected records; check the registry-root path. Never invent a pin |
| `ACTIVATION_RECORD_MISSING` | No versioned or legacy activation record for this pin | Stop. Activation issuance is a separate protected deployment step for the exact storage registration (checklist step 5 successor flow); do not hand-write a record |
| `ENROLLMENT_*` / `ACTIVATION_*` / `STORAGE_*` / `*_SCRIPT_*` / `MAINTENANCE_PROFILE_*` mismatch | A pinned record or artifact changed, or the wrong VM/files are bound | Stop and reconcile against the original protected records and installer. A changed ACL, identity or digest is never fixed by editing the record to match |
| `VM_STATE_NOT_OFF` / `VM_GENERATION_MISMATCH` / `VM_CONFIGURATION_MISMATCH` | Enrolled VM is running/paused/saved, wrong generation, or configuration drifted from enrollment | Do not start. Use only the original authorized inspect/stop reconciliation under separate maintenance authority; verify against enrollment CPU/memory and disconnected networking before any new approval |
| `WATCHDOG_*` | Independent watchdog cannot be spawned (not isolated, wrong platform) | Re-run the controller/preflight under the isolated protected interpreter; never claim a boot without a live watchdog |
| `APPROVAL_MISSING` / `APPROVAL_EXPIRED` / `APPROVAL_REVOKED` | No current checkpointed stop approval for this gate | Obtain a fresh stop approval under the separate maintenance identity/lease (Step 4.1). Expired approvals are never refreshed in place |
| `SOURCE_INTEGRITY_MISMATCH` | Staged source does not match the acknowledged intent | Quarantine the allocation; re-stage only through the original source approval and storage pin resume path |
| `GUEST_ATTESTATION_FAILED` | Guest measurement did not authenticate for this gate | Treat the gate as failed/uncertain; follow checklist step 7 reconciliation. Never re-dispatch the same command |
| `SHUTDOWN_INCOMPLETE` | Stop or detachment not acknowledged | Keep capacity quarantined; resume only via `advance_configured_settled_gate(..., recover_detachment=True)` with the original IDs, or protected reconciliation. Never delete the claim and never release quarantined capacity on an Off sample alone |

For an interruption after the attachment claim but before any boot claim,
resume the protected controller with the original attachment/approval IDs
and `recover_attachment=True`. For interruption after signed measurement
and stop, use `advance_configured_settled_gate` (with
`recover_detachment=True` when only detachment is pending). Full recovery
wording remains checklist step 7; this table only maps the new diagnostic
codes onto those existing procedures.

## Remaining host-only prerequisites (unchanged by this procedure)

Live worker heartbeat recovery if Step 0 shows it missing; Windows seal /
VHDX overlay / activation issuance for this gate's exact storage
registration; physical boot, watchdog stop and detachment acceptance;
native commit and draft-publication acceptance; protected credential
readback for the 15 providers not yet entered; the seven-day reliability
observation. None of these is established by a passing preflight.
