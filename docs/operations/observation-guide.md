# Permanent-host observation guide

Use this after Codex disconnects. It tells the owner how to watch the already
installed JARVIS runtime. It does not start models, grant authority, merge pull
requests, or replace the [permanent-host acceptance](../permanent-host-acceptance.md)
and [runtime doctor](../runtime-doctor.md) procedures.

Keep autonomous execution, cloud inference, publication credentials and
`IntegrationScope.automatic` in their current owner-approved state. Observation
never converts missing evidence into success.

## First checks

From the deployed checkout, as the existing Windows service user:

```powershell
.\scripts\jarvis.ps1 status --json
.\scripts\jarvis.ps1 doctor --json
.\scripts\jarvis.ps1 runtime-doctor --json
```

`status --json` always exits `0`. Read the JSON. `runtime-doctor` exit `0` is
healthy, `1` is degraded, `2` is blocked, and `3` means the doctor itself failed.

Run the diagnostics with the same deployed configuration as the supervisor.
Open `webEndpoint` from the runtime doctor JSON. This is the configured
dashboard address. Check the report's `frontend` result for reachability. If
configuration prevents the doctor from reporting an endpoint, look up
`JARVIS_SUPERVISOR_WEB_URL` in the service launch configuration. Its default
comes from `JARVIS_SUPERVISOR_WEB_HOST` and `JARVIS_SUPERVISOR_WEB_PORT`
(`http://127.0.0.1:5173` with default settings).

| Page | What to read |
| --- | --- |
| System | API/database health, leases, outbox, worker, provider **Configured** vs live availability |
| Tasks | Recorded status. Queued, paused, blocked and demonstration records are not successful execution |
| Approvals | Pending, expired and uncertain decisions |
| Planning | Explicitly queued local work |
| Evolution | Saved platform task records, not verified autonomous results |
| Activity | Append-only audit, including Demonstration tags |
| Memory | Searchable view of workspace records. If goal history or accepted artifacts fail to load, the page shows a warning. Reopen Memory to retry. |
| Resources & AI Providers | Credentials, quotas and qualification evidence |

Loopback API, with `X-Jarvis-Actor-Id` where the route requires it:

| Endpoint | Use |
| --- | --- |
| `GET /api/health` | Aggregate healthy/degraded, database, leases, worker, recovery, outbox |
| `GET /api/system/status` | Full snapshot, including `autonomousWorker`, capacities and emergency stop |
| `GET /api/tasks/{task_id}` | One task's recorded status, message, error and result |
| `GET /api/model-executions?taskId={task_id}` | Durable model-execution trail |
| `GET /api/audit-events` | Append-only audit |
| `GET /api/self-improvement/schedule` | Scheduler projection when the schedule is enabled and readable |

## Healthy looks like

- `supervisorState` and `ownership` are `running`.
- `gitSha` matches the deployed release.
- `processes.api`, `processes.web` and, when enabled, `processes.autonomous_worker` report `processState: "running"` and `terminationFailed: false`.
- `GET /api/health` `status` is `healthy`, `databaseReachable` and `schemaCurrent` are true, `recoveryRequired` is false, `outboxExhaustedCount` is `0`, `expiredLeaseCount` is `0`, `staleWorkerCount` is `0`.
- If the worker is enabled: `autonomousWorker.status` is `healthy`, `reasonCode` is null, and `lastWorkerHeartbeat` is inside `JARVIS_AUTONOMOUS_WORKER_LEASE_SECONDS` (default 60s).
- For local inference, find the `model_provider` check in `runtime-doctor --json`.
  A healthy result checks reachability and the configured model's presence.
  The supervisor `doctor` checks prerequisites, including the Ollama URL.
  `providerReady: true` reports router registration. For cloud inference,
  check explicit activation, current account and role qualification evidence,
  and the provider's capacity diagnostics.
- Emergency stop is inactive during authorized work.
- A newly created user task stays `queued` until planning is explicitly prepared. Home conversation replies do not create tasks.
- Scheduler, development and publication remain default-off until their existing owner gates are enabled.

## Failure states

| Observation | Meaning | Safe action |
| --- | --- | --- |
| `terminationFailed: true` or reliability `process.terminationFailure` | A child process did not confirm exit | Hard stop. Preserve logs and the database. Do not kill unproven PIDs. |
| `supervisorState: "failed"` | Supervisor recorded an unclean failure | Inspect `<runtimeHome>\logs\supervisor.log`. Do not restart in a loop. |
| `autonomous_worker_unavailable` | Enabled worker has no heartbeat inside the lease | Check worker process state and `autonomous_worker.log`. At most one supervised restart if the supervisor is stale. |
| `no_local_provider_available` | The worker cannot select a configured local provider | Check `model_provider` for registration, service reachability and model presence. If the service is down, start owner-managed Ollama with `OLLAMA_NO_CLOUD=1`. |
| `free_capacity_unavailable` | The worker has no selectable free route. Configuration, activation, expired evidence or exhausted quota can cause this. | Check provider registration, owner-approved activation, current account and role qualification evidence, then the quota ledger or provider capacity diagnostics. Wait for a reset only when the diagnostics confirm exhaustion. |
| `model_execution_disabled` | Worker enabled, but execution mode is neither `local_only` nor `free_only` | Restore the owner-approved mode. Do not enable paid inference. |
| `execution_lease_lost`, expired leases, stale workers | Ownership expired or a worker disappeared | API recovery requeues remaining retry budget. Inspect `task.lease.expired` audit. A successor gets a new fencing token. |
| `model_result_corrupt`, `autonomous_runtime_state_corrupt`, `model_execution_outbox_exhausted`, `schema_unavailable` | Durable runtime evidence failed | Hard stop. Follow [recovery](../recovery.md). Do not delete the database. |
| `recoveryRequired: true` | A workflow was interrupted while running | Inspect System. Resume only through the existing recovery action. |
| Task `queued` / `paused` / `waiting_for_approval` / `under_review` | Work is waiting, blocked or awaiting review | Read `statusMessage`, approvals and runtime evidence. This is not completion. |
| Task `failed` | Execution or a required check failed | Read `error.code`. Do not treat a later queued retry as success. |
| Qualification expired or missing | Planner/coder dispatch refuses stale profiles | Re-run the existing qualification procedure. Do not reuse expired receipts. |
| Publication unconfigured | Draft publication service is absent | Standing development cannot publish. PR #267 owns the protected-worker handoff; do not invent a publisher. |
| `awaiting_protected_merge` | Integration is waiting for enrolled protected merge | Expected until App canary and owner acceptance. Ordinary merge is not a substitute. |

Hard-stop codes: preserve `<runtimeHome>\logs\*`, SQLite sidecars and journals. Activate Emergency Stop if work is still active. Do not restore a backup unless the owner separately approves that restore.

## Daily observation after disconnect

Record one timestamped snapshot in the operator evidence directory:

1. `status --json` supervisor, process and reliability summary.
2. `GET /api/health` and `GET /api/system/status`.
3. Runtime doctor overall status and blocked checks.
4. Open tasks, pending approvals, and any `under_review` development results.
5. Worker heartbeat, lease counts, and last successful execution time.
6. Provider registration versus live `runtime-doctor` model availability.
7. Groq/free quota observations and the `$0.00` ceiling. Any non-zero charge is a failure.
8. Every manual intervention: time, reason, command, and outcome.

The seven-day ledger is `<runtimeHome>\reliability.json`, also summarized in `status --json`. After the window:

```powershell
$status = .\scripts\jarvis.ps1 status --json | ConvertFrom-Json
& .\apps\api\.venv\Scripts\python.exe scripts\permanent-host-acceptance.py --reliability-runtime-home $status.runtimeHome
```

`PASS` requires a supervisor heartbeat on each UTC day, at least one supervisor start, and zero `supervisor.failed` / `process.terminationFailure`. Days 0–6 are expected to remain `blocked` with `windowComplete: false`. That gate measures runtime availability only. Task throughput, development results, validation, integration, financial usage and manual-intervention frequency still come from SQLite, audit, API snapshots and the daily operator log. `worker.livenessRecovery` is recorded when a restart is triggered, not when recovery later succeeds.

## What this guide does not authorize

Do not enable default-off scheduler, worker, cloud, publication or automatic integration flags from observation. Do not reuse expired approvals, cancelled attempts or old policy hashes. Do not treat dashboard **Completed** counts, Evolution completed records, simulator completion, or `providerReady` as proof of live autonomous execution.
