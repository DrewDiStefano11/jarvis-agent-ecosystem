# Permanent-host acceptance and operator runbook

Use the [consolidated activation sequence](handoffs/remote-readiness-20261228.md) for release gates and the optional `--campaign-start` check. The default rolling count of UTC dates does not establish 168 elapsed hours.

Use the existing Python 3.12 API environment and locked frontend dependencies. Start a new installation with the [Windows host procedure](windows-host-setup.md). No script here installs/starts Ollama, downloads a model, enables cloud inference, provisions identities, changes permissions or promotes software. Do not run live-model options on the development computer.

Use the [permanent-host return checklist](host-return.md) for the activation sequence.
After Codex disconnects, use the [observation guide](operations/observation-guide.md)
for daily monitoring. That guide does not start models or grant authority.
When combined in one invocation, a failed or blocked discovery, runtime diagnostic
or fixture control blocks both local evaluation and the authorized production task.

## Start and operate

From the configured installation, build the frontend once with `pnpm --dir apps/web build`. Run `scripts\jarvis.ps1 doctor`, then `scripts\jarvis.ps1 start` and `scripts\jarvis.ps1 status`. Open the loopback dashboard shown by status. Use Planning for explicitly admitted goals and review exact workspace actions before approving them. Use `scripts\jarvis.ps1 backup` before approved maintenance and `scripts\jarvis.ps1 stop` for graceful shutdown. Follow [supervisor configuration](runtime-supervisor.md) for the existing opt-in worker.

The supervisor's optional autostart is **current-user logon**, not a boot service. Ollama is installed and operated separately by the owner. No production application data is changed by the offline acceptance command.

Runtime Doctor also samples the configured database/data volume using the existing
native CPU, memory and storage probe. Missing measurements, low memory or low storage
block readiness; transient CPU pressure is degraded. Readings grant no execution or
concurrency authority, and admission takes a fresh independent sample. Doctor creates
no storage paths and performs no cleanup or resource-limit changes.

## Automated acceptance entry point

Run from repository root with the API environment's Python:

```powershell
# Offline preparation only: no subprocess or provider requests.
python scripts/permanent-host-acceptance.py

# Development-safe labelled deterministic controls: real isolated native ledger,
# scripted inference; these do not prove live model quality.
python scripts/permanent-host-acceptance.py --fixture-controls

# PERMANENT HOST ONLY: read-only installed-model inventory and runtime checks.
python scripts/permanent-host-acceptance.py --discover --runtime-diagnostics

# PERMANENT HOST ONLY: actual inference through existing configured local router.
python scripts/permanent-host-acceptance.py --local-model --provider ollama --model EXACT_INSTALLED_MODEL

# PERMANENT HOST ONLY: continue an existing explicitly queued authorized goal.
python scripts/permanent-host-acceptance.py --local-model --provider ollama --model EXACT_INSTALLED_MODEL --task-id EXISTING_TASK_ID --worker-id AUTHORIZED_WORKER_ID

# PERMANENT HOST ONLY: evaluate the supervisor's durable seven-day reliability ledger.
python scripts/permanent-host-acceptance.py --reliability-runtime-home "C:\Users\OWNER\AppData\Local\Jarvis\Supervisor\INSTALL_HASH"
```

Configure local-only provider settings and worker authority using the existing [worker setup](autonomous-worker.md) before live checks. The runner never sets those trusted flags itself. Model preflight checks health and exact model availability. Evaluation covers classification, decomposition, assignment, planning, specialist output, review, correction, synthesis and trust/structured-output cases. This is a bounded model case suite; it does not by itself prove production coordination. The optional task uses the production harness and durable checkpoints; it requires existing context/team/decomposition and refuses missing authority. It is skipped if model evaluation is not passing. A pending/backoff production result is nonpassing; resume the same task after eligibility rather than create duplicate tasks.

Each invocation creates a fresh run directory under ignored `.local/permanent-host-acceptance`, containing `acceptance.json`, `acceptance.md`, per-check logs and nested model/autonomy evidence. Stale files cannot supply a passing new run. Live evidence requires installed-local provider/model identity and the exact complete case set, with no duplicates or failed cases. Logs may contain authorized task/report information; keep evidence under operator control.

Statuses are `PASS`, `FAIL`, `BLOCKED`, and `NOT TESTED`. Exit 1 means an executed check failed. Exit 2 means acceptance remains incomplete or blocked. Individual green controls cannot produce full readiness; all six operational criteria retain `NOT TESTED` until their complete host evidence is evaluated independently. This initial runner does not aggregate external attestations or substitute assertions for actual host security evidence.

The explicit Criterion A option --reliability-runtime-home reads the supervisor's
reliability.json, dated write-gap flags and reliability-write-gaps.log in the
verified runtime home. The reliability-window check defaults to seven UTC
dates. Use --reliability-window-days to select 1–60 dates.
The check is `PASS` only when the supervisor recorded a heartbeat on each distinct UTC day
in the window and a supervisor start, with no supervisor failure or unconfirmed process
termination. It is `BLOCKED` when any required heartbeat or start is missing and `FAIL` when a
failure or termination failure is recorded. A `FAIL` produces exit 1.
Rolling dates alone leave Criterion A blocked even if the ledger check passes.
For campaign acceptance, supply the recorded start using `--campaign-start`.
Use an ISO date and time with `Z` or a signed `HH:MM` UTC offset. The
wrapper checks numeric offset fields before time conversion. It reports
heartbeat coverage separately from dates with any activity and lists
process startup timeouts separately from exits. A backup alone cannot
establish a heartbeat.
The check must cover every UTC date touched and at least 168 elapsed hours.
Use the actual start receipt and retain the offset. For example, if the recorded
start was midnight UTC on December 1, run the following read-only command.

```powershell
python scripts/permanent-host-acceptance.py --reliability-runtime-home "C:\Users\OWNER\AppData\Local\Jarvis\Supervisor\INSTALL_HASH" --campaign-start "2026-12-01T00:00:00Z"
```

Both window selectors require a runtime home. Do not combine them. Acceptance
uses one snapshot of the bounded version 1 ledger and checks the retained event
tail against its counters. Invalid or unreadable evidence blocks preflight and
leaves the summary and recovery counts unavailable. A confirmed supervisor or
process termination failure still fails the check. The diagnostic dashboard
can tolerate an incomplete snapshot and does not grant acceptance. Partial
counts cover only recorded observations. Corroborate the supplied start, any
interruptions and service recovery with independent timestamped records.
The observer records UTC time after it reads the ledger. A concurrent Windows
reader can briefly block replacement of that file. The supervisor retries
the same update up to four times for destination sharing or access errors,
with 150 ms of combined delay. It records a daily heartbeat in memory only
after persistence. Check supervisor logs for any remaining write failures
and treat those intervals as evidence gaps. The writer validates the same
bounded snapshot and counters as the observer before appending. If the file
is unreadable, ambiguous or inconsistent, the supervisor keeps its bytes
intact and reports the write failure. Preserve the file and logs for operator
recovery. A replacement history cannot prove coverage of the lost interval.

The supervisor locks the runtime home as well as the coordination directory
when they differ. An unsuccessful event write creates an empty
`reliability-gap-YYYY-MM-DD.flag` in the runtime home for the affected UTC
date. A covered gap blocks acceptance even after restart or a later successful
write. Preserve those markers and use a new, independently corroborated
window that excludes affected dates. Stop legacy supervisors before upgrades.
The additional runtime lock prevents simultaneous writers using separate
coordination directories.

The supervisor opens an independent date log under both locks and verified
ownership. It stores only affected UTC dates, including missed records during
temporary loss of the ownership marker. It retries creation of the dated flags
after ownership returns. A malformed, oversized or inaccessible date log
blocks a positive assessment. An older installation may have no date log.
Retain all files with the release evidence. When storage loses both the record
and the separate signals, no local file can prove completeness. Inspect
independent timestamped observations and service logs for any such interruption.
A clean shutdown is counted only after cleanup, Job Object closure and
successful persistence of the stopped state. The stopped state file contains
the snapshot just before that final ledger event.
The report separately counts supervisor starts, unclean shutdowns, process failures
and worker recovery attempts. Verify actual restoration with the timestamped evidence.
A `PASS` here attests only to the
ledger's bounded runtime-recovery history and does not establish production readiness or replace the
remaining Criterion A evidence below (real logon/reboot, workload, restore rehearsal, and power
behavior). The runtime home path is the supervisor's actual runtime home (`status --json` reports
`runtimeHome`); run the command on the permanent host after the ledger has accumulated the full
window.

## Remaining host checklist

Record tested source SHA, configuration/safety fingerprints, timestamps, exact commands, artifact hashes, and actual outcomes for each item. Use FAIL for observed defects, BLOCKED for missing prerequisites, NOT TESTED for unexecuted checks. Never convert missing evidence to PASS.

| Criterion | Required host evidence |
|---|---|
| A Runtime | Supervised bounded soak with repeated goal cycles; API/worker simultaneous interruption; no duplicate effects; retained checkpoint recovery; logs/disk budgets; restore a verified backup into a disposable database and migrate/check integrity. Run the reliability-ledger window check above after seven continuous days. Test current-user autostart after real logon/reboot separately. Record sleep/power availability without changing host settings automatically. |
| B Autonomous work | Multiple ordinary goals through the actual dashboard and configured model; inspect selected skills, durable dependency ordering, agent outputs, independent review, retries and final artifacts. Seed a defect only in an approved disposable repository, independently approve exact source mutation/validation, compare before/after tests and prepare a reviewable change. Record sequential production specialist limitation. |
| C Remote | Follow [direct TLS remote setup](remote-operation.md) and [browser setup](remote-browser-operation.md) with owner-managed certificate/secret and private-network access. From a separate authorized device, verify submit/status/result, cancel/pause, revoked/expired authority, malformed inputs, wrong Host/origin, denied controls and emergency stop. Browser sessions and native controls have deterministic process/TLS coverage; separate-device host acceptance remains required. Do not expose the local listener or bypass Origin rejection. |
| D Self-debugging | Inject a known failure only in disposable data; record Doctor diagnosis, deduplicated evidence/proposal, independently approved correction workspace, reproducer, failed-before/passed-after tests and independent review. A textual diagnosis alone does not pass repair. |
| E Isolation | Run `scripts/probe-validation-isolation.ps1` and review actual host capability results. Provision only explicitly authorized containment using existing host-specific instructions; prove filesystem/process/network/resource limits, secret exclusion, stale/forged receipt refusal, source identity and interruption recovery. Ordinary subprocesses/worktrees do not establish sandbox isolation. |
| F Improvement | Evidence-backed regression proposal, measured independent candidate comparison, duplicate/failed experiment retention, emergency stop/revocation/cancellation/restart handling and bounded scheduled cycles. The [persistent advisory scheduler](guarded-improvement-scheduler.md) is implemented and default-off. It grants no model/code authority and does not establish an autonomous experiment loop; do not certify this criterion using the advisory CLI alone. |

Actual CPU/memory/model capacity, cancellation/timeouts against the installed model, sustained workload, separate-device remote transport and isolation must be measured on the host. No fixed concurrency recommendation is supplied without those measurements. Keep autonomous native execution, cloud activation, publication credentials, and production promotion disabled unless their separate owner approvals and security prerequisites are satisfied.

## Update and recovery

Use reviewable feature PRs and existing required CI. The owner merges and promotes a known reviewed source SHA. Preserve source/configuration revision, independent validation/review receipts, compatible migration path and a verified backup before maintenance. Stop the runtime before an approved update; build/start and check health afterward. On failure, stop and preserve evidence; use the verified source/backup recovery procedure with migration compatibility checks. Do not blindly downgrade populated append-only history or overwrite the active database. Automatic production promotion and rollback are not implemented by this runner.

The wrapper reads fresh typed production evidence to distinguish pending/backoff and operator-blocked tasks (BLOCKED) from actual failed execution or identity mismatch (FAIL). Missing/malformed/mismatched evidence cannot pass; process timeout/crash cannot be reclassified from a partial file.
