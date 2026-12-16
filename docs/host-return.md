# Permanent-host return checklist

Use this order for the first supervised cycle. The existing [installation steps](windows-host-setup.md), [acceptance reference](permanent-host-acceptance.md) and [guest protocol](guest-validation-evidence.md) supply the details. Stop at the first unmet prerequisite for each stage. Keep unattended startup, remote access, cloud inference and scheduled work disabled.

## What changed

Audit baseline `d7e1fe1928d301bc29b5b184b0c4d14efe19cb08` includes #185 and the #186–189 stack integrated through #195. #191–194 cover guest identity, FakeRouter/SQLite and publication timing repairs, historical reads and the protected controller. #196 adds the publication profile, #197 ruleset observation and #198 pinned reviewer App verification. Earlier instructions to wait for these branches are obsolete. #199 is independent UI work.

This revision rechecks queued worker authority and budget inside the lease write, stops live acceptance after failed requested checks, and exercises a submitted goal through local proposal routing, native commit and simulated GitHub review. The changed implementation affects policy fingerprints. Reconcile old work under its original reviewed revision before upgrading. Never reuse approval hashes across revisions.

| Subsystem | Remote classification | Evidence or remaining gate |
|---|---|---|
| Goal intake, scoped admission, queued proposals | Implemented but incompletely integrated | Submission creates a draft and task. A separate authorized runtime, workspace and exact admission are required. Home planning alone cannot authorize development. |
| Task leases, persistence, worker recovery | Complete and verified for fixture scenarios | Repeated SQLite restarts, lost acknowledgements, cancellation, review pause and idle polls. Live interruption remains untested. |
| Local routing, limits and provider recovery | Implemented but incompletely integrated | One selected loopback model, bounded requests and no automatic fallback. Fixture responses cannot verify installed model quality. No cloud quota assumed. |
| Protected boot, guest, measurement and stop | Implemented but incompletely integrated | Single-gate library entry points, separate maintenance and signed receipts. No default service wiring. |
| Validation, correction and publication | Partially implemented end to end | Native journals and scoped corrections exist. Failed validation requires a new reviewed correction. The simulation substitutes signed fixture receipts and intercepted GitHub interactions. |
| Installed protected service composition | Missing from the default application | A trusted deployment must supply maintenance reopening, authority callbacks, image pins, credentials, collector, validation consumer and publisher. Verify any existing site installation before provisioning. |
| Disk, key custody, containment, logon and soak | HOST-DEPENDENT | Historical laptop setup, enrollment, containment tests and Ollama installation require fresh evidence on the selected revision. |

## 1. Verify and start manually

**HOST-DEPENDENT · standard Windows user.** Use the configured installation root. Record the reviewed SHA, configuration fingerprints and backup identity privately. For an existing deployment, stop intake, settle active effects and verify a backup before changing source or schema. For a fresh installation follow [Windows setup](windows-host-setup.md) through dependency installation and migration. Never overwrite an existing environment or database. Compare each result before continuing.

```powershell
git rev-parse HEAD
$python = (Resolve-Path .\apps\api\.venv\Scripts\python.exe).Path
Push-Location apps/api
& $python -m alembic current
& $python -m alembic heads
Pop-Location
pnpm --dir apps/web build
& ./scripts/jarvis.ps1 doctor
& ./scripts/jarvis.ps1 start
& ./scripts/jarvis.ps1 status
```

Require the reviewed SHA, matching migration heads, successful build and healthy doctor. Verify loopback dashboard and API health using the URLs from status. Confirm zero idle inference and no unexpected worker. Use the existing [supervisor](runtime-supervisor.md) for logs and restart limits.

## 2. Prove one local planning cycle

**HOST-DEPENDENT · owner approval.** Start the independently installed Ollama service under the owner's normal procedure. Configure only the approved loopback provider per [worker setup](autonomous-worker.md). From the same PowerShell session run discovery first.

```powershell
& $python scripts/permanent-host-acceptance.py --discover --runtime-diagnostics
```

Inspect the new run under `.local/permanent-host-acceptance`. Require both checks to pass, sufficient memory/storage and the exact installed local model in inventory. Exit 2 means overall acceptance remains incomplete even if individual controls pass. Stop for any failed or blocked prerequisite. After approving actual local inference run the following.

```powershell
$model = Read-Host 'Exact installed local model name'
& $python scripts/permanent-host-acceptance.py --local-model --provider ollama --model $model
```

Require a passing installed-local evaluation. Admit one disposable planning task with explicit task permissions, context, team and decomposition. Use one authorized worker and no competing poller. Only after approving that task run the following.

```powershell
$task = Read-Host 'Existing authorized task ID'
$worker = Read-Host 'Authorized worker ID'
& $python scripts/permanent-host-acceptance.py --local-model --provider ollama --model $model --task-id $task --worker-id $worker
```

Verify the same task, installed model, result and checkpoints. A pending result stays blocked. Resume the original identifiers only after eligibility. Keep private logs and hashes outside Git.

## 3. Gate the first coding cycle

**HOST-DEPENDENT · administrator and independent operator.** No public one-command activation exists. Verify the protected deployment against [guest enrollment and launch](guest-validation-evidence.md) before permitting any execution.

1. Verify Hyper-V, original host/VM IDs, registry digest and 15 pinned files, parent and child chain, approved service disk, firmware and image profile. Require Off, fixed resources, no network, checkpoints, enabled integration services or automatic startup. Reject the diagnostic child. Verify separate boot, command, observation and host receipt keys by protected identity without displaying values.
2. Verify the trusted Windows isolated-Python launcher and independent maintenance process, the Linux root service, read-only assignment and optical source, systemd restrictions and pinned dependencies. Use the matching backend or publication profile. Never invoke `start-enrolled-guest.ps1` or `hyper-v-validation-control.ps1` directly. If deployment callbacks, service registration or pins are absent, stop here. No fixture can supply them.
3. Use [local development proposals](local-development-proposals.md) with one disposable repository, actor, task, run, original lease and workspace. Independently approve inspection, creation, scope, model and exact plan. Inspect proposed bytes before approving mutation. Reject wrong hashes and revoked permissions. Preview commit and queue only the approved selection. Require a distinct approved stop intent before every protected gate.
4. On a disposable authorized gate verify fresh boot authentication, deadline enforcement, signed measurements, durable journal and independent Off verification. Repeat with controller loss and emergency stop. Quarantine uncertain starts or stops. Do not delete claims, replay commands or release capacity on a stale Off sample. Require a separately approved correction and fresh validation after failure. Unsupported gates, including browser acceptance on this image, block delivery.
5. Only with separate approval configure [publication](production-publication.md) for the exact repository/base, publisher, credentials, CI cost guard and verified validation boundary. Require validated source and commit, then approve the exact development branch and draft request. Verify one remote head, one draft, review checkpoint, paused runtime and task under review. Reconcile uncertain writes against original IDs. Leave merging to a human.

## 4. Recover and shut down

**HOST-DEPENDENT · supervised only.** On disposable work interrupt the worker and API, restart with the supervisor and compare task/run/attempt IDs, lease ownership, checkpoint, outbox and effect counts. Require no duplicate inference, commit, push or draft. Keep emergency stop active on uncertainty. Check the protected stop journal and current VM Off state independently before maintenance. With work settled run the following.

```powershell
& ./scripts/jarvis.ps1 backup
& ./scripts/jarvis.ps1 verify-backup
& ./scripts/jarvis.ps1 stop
& ./scripts/jarvis.ps1 status
```

Require verified backup and stopped managed processes. Test restore only to a disposable database. Separately approve a bounded 24-hour soak measuring queue delay, idle requests, CPU, memory, disk, logs, retries, released capacity and power behavior. Test actual reboot and current-user logon separately before considering unattended operation. Record the six [acceptance criteria](permanent-host-acceptance.md) with timestamps, hashes and outcomes.
