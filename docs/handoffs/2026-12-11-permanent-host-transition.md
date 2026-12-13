# Permanent-host transition

The [campaign ledger](continuous-campaign.md) tracks the integration branch,
required PR order, exact tested revisions, and remaining software work. The
[December 3 checkpoint](2026-12-03-publication-checkpoint.md) records retained
evidence for native development, protected validation, publication and recovery.
Use the [Windows setup](../windows-host-setup.md) for installation commands and
the [acceptance matrix](../permanent-host-acceptance.md) for host verdicts.

The integration starts with [PR #185](https://github.com/DrewDiStefano11/jarvis-agent-ecosystem/pull/185)
at reviewed head `cdb06a8100d3fada0e86452b8362069d84ca5a9b`. Its
[required run](https://github.com/DrewDiStefano11/jarvis-agent-ecosystem/actions/runs/48797378947)
passed all eleven jobs. Independent review reproduced stale authority during
local planner and critic dispatch and found a missing research checkpoint guard.
The separately approved repair is `6aff23231504af4211c2cb72ee3a7cff8633272d`.
Its combined local suite passed 149 tests. Require the
[fresh hosted run](https://github.com/DrewDiStefano11/jarvis-agent-ecosystem/actions/runs/48813571496)
and owner approval before merge. Dependent
[draft #186](https://github.com/DrewDiStefano11/jarvis-agent-ecosystem/pull/186)
is reconciled at `7eaf9181d5a8dd885436c415d2e5e3817cc4ec3a` against the
reviewed #185 head, with the SQLite outbox contention repair included.
GitHub confirmed `MERGEABLE` after reconciliation. Review its
[current run](https://github.com/DrewDiStefano11/jarvis-agent-ecosystem/actions/runs/48816112991),
then retarget and reconcile it after the owner merges #185. The installed
source must be the approved merged revision. This file records preparation.

The reviewed stack continues through [#187](https://github.com/DrewDiStefano11/jarvis-agent-ecosystem/pull/187)
and [#188](https://github.com/DrewDiStefano11/jarvis-agent-ecosystem/pull/188)
in that order. Preserve their [runtime run](https://github.com/DrewDiStefano11/jarvis-agent-ecosystem/actions/runs/48814260436)
and [operational run](https://github.com/DrewDiStefano11/jarvis-agent-ecosystem/actions/runs/48814556649)
as historical exact-head evidence before reconciling each draft.

The final correction and acquisition draft follows #188. Merge and retarget
one PR at a time. For each candidate, confirm that its source and base revisions
are the ones reviewed, that all required jobs passed on the current candidate,
and that the owner accepted the independent review. Reconcile the next draft
against the new main before relying on its previous CI.

## Outstanding readiness gates

- The fixture verdict covers twelve deterministic controls. The physical
  acceptance matrix still has six untested criteria. There is no sustained
  permanent-host operation, live model, external GitHub or protected guest run
  in the acceptance evidence.
- The correction flow reaches a protected native admission. A complete run
  still needs actual isolated failed-before and passed-after results,
  independent result review and an authorized update to the original PR.
- Retained external evidence supports a bounded acquisition bundle. Full
  cloning, automatic extraction and downstream use in a protected validation
  run remain open.
- Separate limits govern worker admission, inference, checkout creation,
  publication and CI observation. Guest capacity release still needs proof
  tied to the original boot and stopped command. Independent Git integrity,
  commit, review and maintenance throughput still need host measurement.

## Select the revision and preserve data

1. Confirm the approved merge sequence against current remote main and verify
   required CI and independent review on each exact candidate head. Record the
   resulting full installation SHA and its expected Alembic head. Install from
   that SHA in a separate local directory using Git, Python 3.12, Node 22 and
   pnpm 11. Install the API environment, install locked frontend dependencies,
   and build the web bundle using the Windows setup procedure.
2. For an existing installation, preserve the deployed SHA, effective safe
   configuration and a verified SQLite backup before updates. Restore the backup
   into a disposable database, check integrity and Alembic compatibility, and
   rehearse the migration there before touching the active database. Stop the
   supervisor before migrating the active database. Store credentials separately
   and re-enter Windows user-bound provider credentials on the permanent host.
3. Start with the defaults from `.env.example`. Keep API, UI and any model
   endpoint loopback-only. Keep worker, tool, research, publication, cloud,
   remote access and startup activation disabled until their gates below pass.
   Run `jarvis.ps1 doctor`, check `alembic current` against `alembic heads`, then
   run `jarvis.ps1 start` and `jarvis.ps1 status`. Confirm health and database
   persistence across a clean stop/start before proceeding.

## Activate in stages

| Gate | Required action and evidence |
| --- | --- |
| Offline controls | Run the installation revision's backend/frontend checks as needed and `scripts/permanent-host-acceptance.py` with no options, then `--fixture-controls`. Preserve each run's evidence. Record fixture outcomes separately from physical acceptance. |
| Local model | On the permanent host, install or start owner-managed Ollama and run acceptance with `--discover --runtime-diagnostics`. Select the exact installed model, configure `local_only` per the [worker guide](../autonomous-worker.md), and run acceptance with `--local-model --provider ollama --model EXACT_INSTALLED_MODEL`. Use [offline benchmark comparison](../autonomy-acceptance.md#compare-existing-benchmark-artifacts-offline) to compare compatible saved runs. Record separately measured tokens and unavailable measurements explicitly. |
| Ordinary work | After owner approval, enable the worker with an existing scoped actor and stable instance ID. Start with explicitly queued, bounded planning goals. Check independent review, result provenance, retry bounds, zero idle inference, cancellation and the durable emergency stop. Revoke the worker's authority mid-task and verify the attempt cannot commit a result. Restart the API/worker with work in progress and compare original task, run, lease, checkpoint and effect IDs. |
| Optional verified cloud | Enable separately only after current account/model-specific nonbillable evidence and exact bootstrap approval under [provider configuration](../provider-configuration.md). Exercise budget refusal and quota exhaustion through the guarded path. Keep the paid ceiling at zero. |
| Protected validation | Complete the protected execution checklist below with an independently approved disposable workload. Require failed-before and passed-after evidence from distinct exact source snapshots and trusted receipts. |
| Development and publication | In an approved disposable repository and tightly scoped workspace, choose a one-file deterministic defect with a focused regression. Observe the failure in the protected guest, approve the exact correction plan, and independently review the measured correction and native commit. Use the [publication procedure](../production-publication.md) to verify an actual authorized feature ref and draft PR. Interrupt acknowledgement and verify that recovery inspects the same branch/PR and does not duplicate the effect. Bound the review and subsequent GitHub observation under current independent authority. |
| CI observation and corrections | Observe checks on the actual published commit and compare current PR head, required check identity, conclusion and observation time. Keep a failed run and its focused reproducer as evidence. Proceed with a correction only when the reviewed source revision supports the applicable linkage and the operator approves its exact source and scope. Require fresh regression evidence, independent review and exact-head CI after an authorized update. Record automatic diagnosis, advance-head correction and background monitoring separately wherever unresolved. |
| Research and improvement | Use individually approved, pinned GitHub metadata and source-reference reads. Review provenance, license, maintenance and dependency cost in the existing evaluation/Library path. Keep external content untrusted. Begin the [scheduler](../guarded-improvement-scheduler.md) with `auto_admit=false` and a scoped actor. Compare a measured baseline with a reviewed, validated result before recording improvement. Test a repeated capture, policy revocation and restart. Enable one bounded advisory admission only after that observation passes. |
| Extended operation | Run the workload and recovery checks below before raising concurrency or claiming sustained availability. Separately approve and test current-user logon startup. For remote operation, use the dedicated [browser setup](../remote-browser-operation.md) and test separately from a second authorized device on a private network. |

After a disposable PR reaches the approved delivery transition, test one
watch target through the [watch contract](../api-contracts.md#independent-native-pr-delivery-review).
The stock runtime can also load a
[read-only observation profile](../production-publication.md#read-only-profile-for-the-stock-supervisor)
with a repository-restricted Windows credential. Use it for observation without
giving that credential any publication authority.
Bind it to the exact delivered digest, current independent operator and an
explicit expiry. Start with a single watched PR and the default five-minute
interval. Check an observed pending run, an exact-head failed run and its
correction evidence. Temporarily stop the API after a durable claim, then
confirm the same watch interval starts no second request. Preserve the
post-delivery receipt and the provider run's exact head. Use
[`backend_ci.py diagnose`](../backend-ci.md#slow-tests-and-hang-policy) on
authenticated, locally stored shard artifacts to distinguish test phases and
confirmed runner inactivity. Choose fixture, product or infrastructure
remediation only after inspecting the evidence.

## Exercise the CI correction and acquisition path

Use the [CI correction workflow](../development-publication-corrections.md) on
an approved disposable PR. Start from a confirmed failure of an exact-head
required check. Record the investigation and approve its digest while the
observation is fresh. Create the linked correction task and a clean, separately
approved checkout at the delivered commit. Stage the exact native admission
plan, then submit its separate operator approval. Verify that the audit log
links the protected delivery, investigation, stage and native admission.

Exercise source execution, isolated validation and publication separately
using their current approvals. Confirm a focused failed-before result, the
applied correction, an independent review and the exact-head passed-after
result. The CI admission route does not send an update to the original PR.
Confirm that a stale head, unconfirmed check, repeated approval or missing
authorization cannot start a duplicate repair. Import verified offline shard
evidence with the [improvement CLI](../self-improvement.md) and compare the
saved baseline before considering scheduler admission.

For external reuse, approve a [pinned source bundle](../research-retrieval.md#import-a-selected-source-bundle)
and verify the downloaded SHA-256 before inspecting the files and original
license in a disposable workspace. Subsequent adaptation uses the protected
source-plan workflow. Full Git cloning and automatic extraction need separate
implementation and live acceptance.

## Protected execution on the permanent host

- Begin with the read-only Hyper-V probe in the Windows setup procedure. Require
  supported Windows/Hyper-V and Python socket support, correct host and VM
  identity, and an independently approved marked storage root. Owner approval
  governs Windows feature, firmware, service, permission and reboot changes.
- Prepare and hash an approved offline Linux image with pinned dependency and
  systemd binaries, a restricted test account and a root-protected service. Keep
  guest networking disconnected, host mounts and device redirection absent, and
  CPU, memory, disk, process and output caps fixed for the acceptance workload.
- Follow [guest evidence](../guest-validation-evidence.md), the [signed original
  command protocol](../protected-guest-command.md), [native source capsules](../native-source-capsules.md),
  and [isolated delivery](../native-isolated-delivery.md). Compose the original
  approval/lease, authenticated source capsule and immutable image, protected
  claim and fixed command delivery, and the fixed guest observation channel.
  Independently verify exact source, VM, enrollment, boot, invocation and receipt
  bindings in the journal. Include the separate host-native repository integrity
  gate. Complete trusted service and host watchdog composition before activation.
- Provision distinct protected host-command, guest-observation and host-receipt
  keys for their respective service identities and stores. The documented host
  receipt credential target is `Jarvis.ValidationCollector.v1`. Keep keys and
  ownership data out of candidate environments, version control and chat. The
  publication broker uses an approved repository-restricted credential under the
  configured publisher user identity and an independent authorized reviewer.
- Verify stale/malformed/foreign evidence refusal, cancellation and disconnection,
  emergency stop, original-claim reconciliation and owned guest cleanup. Recheck
  actual containment, secret exclusion, denied network access and CPU/memory/disk
  limits. An ambiguous guest command or remote write requires native reconciliation
  from its original intent before any further effect.

## Capacity, stability and recovery

- Begin with `JARVIS_AUTONOMOUS_WORKER_MAX_CONCURRENCY=1`,
  `JARVIS_MODEL_INFERENCE_MAX_CONCURRENCY=1`,
  `JARVIS_GITHUB_OBSERVATION_MAX_CONCURRENCY=1`,
  `JARVIS_GITHUB_PUBLICATION_MAX_CONCURRENCY=1`,
  `JARVIS_SELF_BUILD_GIT_CREATION_MAX_CONCURRENCY=1`,
  `JARVIS_DEVELOPMENT_MAX_ACTIVE_TASKS=1`, and scheduler `maximum_active_tasks=1`.
  Admit one approved disposable goal and at most one protected allocation at a
  time during initial acceptance. This operating procedure establishes only the
  initial measurement workload. Consult the reviewed code and runbook for the
  stage-specific limits that exist at the approved revision.
- Capture CPU, available memory, storage headroom, queue depth/wait, admission
  deferrals, measured provider requests/tokens/latency, guest build/test time,
  validation and publication occupancy, and backup/log growth. Take idle,
  single-goal and sustained-workload readings on the permanent host. Record
  transient pressure and minimum headroom. Increase one supported limit at a
  time only after measuring repeatable improvement and safe resource margins.
- Run an initial bounded 24-hour soak. Record task outcomes, quota/refusal and
  emergency-stop behavior, released slots and any duplicate effects. Demonstrate
  worker and supervisor interruption, orderly restart and, once approved, real
  logon after reboot. Record sleep/power behavior. Extend the observation window
  before declaring the installation suitable for unattended use.
- On an operational failure, use `jarvis.ps1 status --json`, `doctor --json`,
  and supervisor logs. Keep emergency stop active while investigating uncertain
  effects and reconcile via the existing native journal using original IDs and
  current authorization. Verify backup hashes with `verify-backup`, then test a
  disposable restore. Before any rollback, stop the runtime and preserve the
  current database and sidecars. The operator chooses an approved source and
  backup pair with compatible migrations. See [supervisor recovery](../runtime-supervisor.md)
  and [backup verification](../backup-verification.md).

Diagnosis, offline tests, scripted model cases, backup creation and read-only
backup verification are repeatable through existing scripts. Host enrollment,
keys, authority, promotion, live validation and destructive recovery require the
operator. Preserve the exact source/configuration/safety identities, timestamps,
original task and effect IDs, commands, exit results and evidence hashes. Record
each live gate as PASS, FAIL, BLOCKED or NOT TESTED in the acceptance matrix.
