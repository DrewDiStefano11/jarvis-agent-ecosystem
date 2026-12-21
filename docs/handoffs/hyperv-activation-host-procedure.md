# Minimal protected Hyper-V activation procedure (permanent host)

Exact next-session procedure for one protected guest gate. It inserts the
read-only preflight from [hyperv-activation-preflight](../hyperv-activation-preflight.md)
into the existing [permanent-host activation checklist](USER_ACTION_QUEUE.md)
without repeating completed setup. All digest pins, IDs and paths below come
from the original protected host operator records — never estimate,
regenerate or edit a record to make a pin match. Spending ceiling remains
$0; every step that creates, approves or boots anything keeps its existing
independent operator approval.

Already completed — do **not** repeat without fresh evidence: database/schema
and outbox reachable after restart, controller package and collector
credential staged under protected custody, inert guest image with matching
readback, Hyper-V services running. Preserve all of it.

## Step 0 — Confirm the live host still matches those records

```powershell
cd <deployed-checkout>
.\scripts\jarvis.ps1 status
.\scripts\jarvis.ps1 doctor
```

Expected: API healthy; record supervisor child state, worker reason code,
last heartbeat and lease state. For `autonomous_worker_unavailable`, follow
checklist step 1 (managed worker child/backoff/logs, approved supervisor
restart, fresh registered heartbeat) **before** admitting any work.
`autonomous_worker_status_unavailable` is a different fault — investigate
the runtime status query/state instead.

## Step 1 — Read-only activation preflight (new, no approval to run)

Run from the deployed checkout as the existing protected service identity,
with every pin copied from the original protected records:

```powershell
python -I scripts\hyperv-activation-preflight.py --json `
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

Expected output: one JSON report. Record checks must read
`ENROLLMENT_PINNED`, `ACTIVATION_PINNED`, `STORAGE_PINNED`,
`START_SCRIPT_PINNED`, `CONTROL_SCRIPT_PINNED`,
`MAINTENANCE_PROFILE_PINNED` and, with the read-only inspect config,
`VM_OFF_PINNED_CONFIGURATION`. With `-I` (isolated interpreter) the watchdog
check must read `WATCHDOG_AVAILABLE`. Exit `2` with overall
`APPROVAL_NOT_SUPPLIED` or `SOURCE_NOT_SUPPLIED` is **expected** in this
mode: those two prerequisites are journal-bound and are verified by the
protected controller in Step 3, not by this standalone tool. Preserve the
`--out` JSON as gate evidence.

**Approval checkpoint:** none required — this step changes nothing.

If any blocking check fails, stop and use the recovery table below. Do not
proceed to Step 2 on a failed preflight.

## Step 2 — Stage this gate's source (existing approval)

Follow checklist step 4 unchanged: acknowledge the started journal
checkpoint, stage via
`validation_journal.maintenance_entry.stage_protected_gate_source`, verify
capsule/storage/ISO digest and size, retain the acknowledged attachment
intent. If staging was interrupted after the storage record was pinned,
pass that digest as `resume_registration_digest`; a missing or mismatched
pin means protected reconciliation, not re-staging over it. Then prepare
the preboot bundle, seal the assigned partition offline/protected as
described there, and independently read back the sealed disk chain.

## Step 3 — Independent stop approval, then one boot (existing approvals)

1. **Operator approval:** approve and checkpoint the exact stop intent
   under the separate maintenance identity and a current maintenance lease
   (checklist step 5). Historical cancelled runs and expired approvals stay
   closed — create a fresh approval for this gate; never reuse one.
2. Launch exactly one boot through
   `validation_journal.guest_launcher.run_configured_protected_gate` with
   the original attachment and stop-approval IDs, from the isolated
   protected controller process. The controller itself re-runs the
   boot-path preflight (maintenance profile, storage pin, enrollment,
   activation, start script), issues the one-shot boot claim, spawns the
   independent watchdog, and only then starts the VM.
3. Accept the gate only with all of: authenticated guest challenge,
   verified signed measurement, acknowledged independent stop, fresh
   matched Off observation, acknowledged detachment. Set
   `advance_after_settlement=True` only when the controller should advance
   the ordered journal after settlement passes.

## Step 4 — Evidence for acceptance

Preserve together, named by gate: the Step 1 preflight JSON; host probe
output (`scripts\probe-validation-isolation.ps1 -DeploymentRole production`);
stage/seal readbacks (capsule, storage pin, ISO digest/size, sealed disk
digest); stop-approval ID and checkpoint; watchdog settlement; signed guest
measurement; fresh Off observation; detachment acknowledgement; journal
snapshot after advancement. Browser/UI or fixture evidence never substitutes
for these hardware-bound artifacts.

## Recovery table (from preflight overall code)

| Overall code | Meaning | Action |
|---|---|---|
| `PLATFORM_UNAVAILABLE` | Not running on the Windows host / wrong interpreter | Re-run on the permanent host with `python -I`; do not debug records |
| `MISSING_CONFIGURATION` | Pin/root/profile digest missing or malformed in the *invocation* | Copy pins again from the original protected records; check the registry-root path. Never invent a pin |
| `ACTIVATION_RECORD_MISSING` | No versioned or legacy activation record for this pin | Stop. Activation issuance is a separate protected deployment step for the exact storage registration (checklist step 5 successor flow); do not hand-write a record |
| `ENROLLMENT_*` / `ACTIVATION_*` / `STORAGE_*` / `*_SCRIPT_*` / `MAINTENANCE_PROFILE_*` mismatch | A pinned record or artifact changed, or the wrong VM/files are bound | Stop and reconcile against the original protected records and installer. A changed ACL, identity or digest is never fixed by editing the record to match |
| `VM_STATE_NOT_OFF` / `VM_GENERATION_MISMATCH` / `VM_CONFIGURATION_MISMATCH` | Enrolled VM is running/paused/saved, wrong generation, or configuration drifted from enrollment | Do not start. Use only the original authorized inspect/stop reconciliation under separate maintenance authority; verify against enrollment CPU/memory and disconnected networking before any new approval |
| `WATCHDOG_*` | Independent watchdog cannot be spawned (not isolated, wrong platform) | Re-run the controller/preflight under the isolated protected interpreter; never claim a boot without a live watchdog |
| `APPROVAL_MISSING` / `APPROVAL_EXPIRED` / `APPROVAL_REVOKED` | No current checkpointed stop approval for this gate | Obtain a fresh stop approval under the separate maintenance identity/lease (Step 3.1). Expired approvals are never refreshed in place |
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
