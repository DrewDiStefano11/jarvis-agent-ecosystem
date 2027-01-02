# One supervised development task on Windows

Use this procedure only after independent review, required CI, explicit high-risk release acceptance and a verified application installation. It runs the installed application against a separate disposable database and public Git copy. The production queue, live service identities and their permissions stay separate. The outcome is a local review document and a paused task. Neither a guest session nor a new branch starts automatically.

## Trust and scope

Standing execution needs a measured worker, independent verifier and delegated decisions that are unavailable on the current installation. A shared signing identity would let an unattended worker approve its own changes. A container or local subprocess would put candidate code on the Windows host. Instead, the owner directly approves a single persisted plan and the protected controller validates it inside the existing offline Hyper-V VM. This path assumes a trusted Windows owner and trusted host administrators. It cannot supply the independent authority needed for unattended execution or integration.

| Principal | Allowed action | Limit |
| --- | --- | --- |
| Desktop owner | Enroll the disposable identities, review the exact request, mutation, commit intent and validation hashes | One hour from enrollment, no standing policy |
| Limited worker | Read the selected helper and proposed test path, request one qualified loopback proposal and apply only the approved change | One isolated Git workspace, one test up to 16 KiB, no publisher or commit consumer |
| Elevated owner | Pin the trial, assign sealed media, authorize each cutoff and start, collect and verify receipts | Exact SID, installation, storage, VM, journal, approval and plan |
| Independent cutoff process | Reopen the approved stop with separate maintenance identity and lease | One stop task per guest gate, no code selection or credential export |
| Offline guest | Validate the authenticated command, run the fixed gate as a restricted user and return a signed observation | Two vCPUs, 4 GiB static memory, no network or shared folders, read-only source, guest resource limits and shorter host cutoff |

A single monitor identity owns two distinct stop tasks. The independent cutoff process runs separately from the submitting process. An administrator can control this laptop, so retain independent source and deployment review. Any evidence from isolated fixtures must be identified as such.

## Release and rollback point

Use a fresh 64-bit Windows PowerShell 5.1 console with no profile. For protected steps elevate the same enrolled account. Use only a reviewed private copy of the installer, verify its SHA-256 **before** running it, and keep the package beside it. Never run elevated code from a worktree, guest, or writable download directory. Check that the manifest SHA-256, operator SID, source commit and tree, Windows executables, controller inventory, launcher, gate installer, guest profile, layout and image match the currently approved release. Require an idle, Off guest. Keep enough local disk for two sealed 2.5 GiB partitions, two disposable differencing disks, source media, the retained originals and rollback.

```powershell
$ErrorActionPreference = 'Stop'
$setup = Join-Path $Package 'install-supervised-release.ps1'
if ((Get-FileHash -LiteralPath $setup).Hash -ne $InstallerSha256) { throw 'Wrong installer' }
& $setup -Action Check -ManifestSha256 $ManifestSha256
```

1. If requested by Check, use `-Action PrepareMedia` with the same manifest. This saves the prior disk/DVD layout, permits one empty DVD at a known slot, and makes the enrolled disk the sole UEFI boot target. A different VM, unknown device or active guest requires reconciliation. Secure Boot and the original child disk remain in place.
2. Run `Stage` and `Readback` with the same arguments. Stage verifies and expands the embedded Python controller outside the desktop checkout, creates fresh distinct protected keys, and stores an inert guest template. Only the three guest channels enter an assigned partition. The receipt key stays on the host. The privileged controller does not depend on WSL at runtime.
3. After checking the inventory and recording the original launcher digest, run `Activate` and `Readback`. Activate backs up and replaces only the launcher. Record the absolute controller Python path, launcher hash, compact public release JSON and its SHA-256. Transfer **only** that public line, as ASCII without BOM or trailing newline, to the desktop. Verify the exact digest. Never copy the release folder or keys.
4. The release alone grants no boot. To back out, first return any assigned service disk using the settlement or abort operation below. Then run `Restore` against the same manifest to restore the launcher, followed by `RestoreMedia` only if PrepareMedia changed the original layout. Check Off, the original child and parent digests, prior boot order, DVD state, Secure Boot and no adapters. Preserve records. Application rollback is separate and requires the original verified installation and backup.

## Submit and approve the task

Close any previous trial, keep production healthy and use a separate **unelevated** Windows PowerShell without Git, Python or JARVIS overrides. The production checkout must be clean at the accepted main commit and approved tree. Use the installed approved coding profile for `qwen3.5:4b` on `http://127.0.0.1:11434`. Check its model digest, role, evaluation suite and age before starting. Keep both consoles ready during the one-hour scope. On slower hardware, declining a prompt or reaching expiry leaves the work for reconciliation.

```powershell
Set-Location -LiteralPath $Installed
$trialArgs = @{
  ReleaseFile = $PublicReleaseFile
  ReleaseSha256 = $PublicReleaseSha256
  Base = $InstalledCommit
  Tree = $InstalledTree
  CodingSha256 = $CodingProfileSha256
}
& .\scripts\prepare-owner-trial.ps1 @trialArgs
```

The helper copies only pinned public inputs and fetches the exact local Git objects into a new `C:\Jarvis\Trial-<id>`. It sets the public origin as inert metadata. The application migrates the new SQLite file with Alembic and starts no listener, general worker or hosted provider. Save the printed emergency command and directory.

At each desktop prompt, review the details above `Current operation`. Copy the text after `Approval input`, including `approve` and the full SHA-256 on that line. Use the console's copy command with a selection or capture a screenshot for review. Paste the input at the prompt naming that operation, then press Enter once. A blank line, bare digest or digest for another operation keeps the current prompt open and prints corrective feedback. `decline` ends the exercise. Existing authority and lease deadlines continue while the prompt waits.

1. Review the goal of rejecting overlapping guest credential slots, the two stop tasks, the identities, time bound, exact installed base, model and zero spending. Confirm each accepted operation separately.
2. Reserve the marked workspace, inspect the registered Git metadata, and materialize the approved source. This supervised checkout uses fenced groups of up to 32 regular files per checkpoint. Individual writes retain their checks. A recovered group must match its recorded intent.
3. Approve one loopback request. Review its output as untrusted text. The admission names the one new file under `final_lf_for_new_file`. JARVIS keeps the original receipt and adds a single missing final LF before planning if necessary. Compare `untrustedProposal` and `exactSourceForApproval`, including the latter’s bytes and digest. Other admissions preserve exact model text by default. No existing file, repair or already reviewed plan can use this option. It must add just `apps/api/tests/test_guest_slot_boundaries.py`. Require a meaningful assertion against the actual helper, valid layout control, correct imports, Ruff formatting, no additional effects and no credentials. Reject an unsuitable proposal. Never run the proposed code on Windows.
4. Approve the exact mutation, inspect the test, prepare a local candidate and acknowledge its commit intent and queue selection. The commit intent carries the stricter publication plan. It cannot be consumed through this exercise. Separately approve the iteration plan for backend Ruff, the exact pytest file and repository integrity.
5. Record the returned `scope`, `task`, `workspace` and ordered `maintenanceTasks`. Verify `review-scope.json` against the returned hash. Keep the marked workspace and the trial database together and do not edit them. A stable path or a matching filename alone confers no authority.

The native validation approval endpoints under `/api/remote/development/workspaces/{workspace_id}/iterations/{dispatch_id}/native-commit/validation` expose the same preview and approval service to an authorized operator. POST `/preview` takes `queue_id` and `purpose`. POST `/approve` also requires `expected_execution_plan_hash` and accepts `valid_for_seconds` up to 3600. Select `review` only for the single regular backend test. `publication` and `committed_head` retain the full pre-commit and post-commit gates. The console uses the services directly and needs no remote listener.

## Validate with the elevated owner

Use the recorded absolute paths and lowercase digests. Bind in the verified controller directory. Run commands interactively, check each exit code and retain the printed JSON. A missing or ambiguous reply is an interruption. Do not assume a successful effect.

```powershell
$root = 'C:\Program Files\JarvisValidation-20261212'
$env:JARVIS_PROTECTED_ENROLLMENT_ROOT = $root
Set-Location -LiteralPath (Split-Path -Parent $ControllerPython)
$ctl = @('-I','-B','-m','app.validation_journal.supervised')
& $ControllerPython @ctl bind --profile (Join-Path $Trial 'review-scope.json') --sha256 $ScopeSha256
```

Compare all fields to the desktop approval. Enter the scope hash only after review. Record `installation`. Use the protected gate installer from the exact staged release. Verify its digest against the reviewed release manifest.

```powershell
$gate = Join-Path $root "release-$ReleaseCommit\install-supervised-gate.ps1"
if ((Get-FileHash -LiteralPath $gate).Hash -ne $GateSha256) { throw 'Wrong gate installer' }
$env:JARVIS_PROTECTED_MAINTENANCE_SHA256 = $Installation
& $ControllerPython @ctl stage --seal
```

The controller reopens the task, original lease, exact queue and validation plan. It pins the source during measurement, prepares a read-only ISO and checks the preboot assignment again before sealing. Save `journal`, `storage`, `bundle`, `attachment` and `seal`. Verify the last started gate and the capsule, release and partition pins. No VM has booted yet. Each gate needs its own disk and stop authority.

The gate clock starts when the journal records `step_started`, before ISO
staging and sealing. The original Ruff limit is 900 seconds and the test
limit is 3,600 seconds. The sealed `gateAdmissionBeforeUtc` reserves 145
seconds for a new boot and execution. Finish disk assignment and boot
admission before that time. The actual command also ends at the earliest
applicable lease, approval, run, gate or stop cutoff. Renewing a lease or
repeating stage does not restart the gate clock. After expiry use settlement
or abort as appropriate and reconcile the task. A new trial requires new
approval. Expiry never prevents the owner from restoring the disk.

```powershell
$gateArgs = @{
  SealSha256 = $Seal
  InstallationSha256 = $Installation
  PowerShellSha256 = $PowerShellSha256
}
& $gate @gateArgs
```

The installer assigns an empty child of a verified copy of the enrolled OS
parent in a dedicated per-gate directory. Hyper-V can alter permissions on
that directory and both disks at assignment. With the VM still Off, the
installer re-establishes and verifies the private directory, VM-only child
read/write access, and VM-only parent read access before replacing the empty
child with the sealed image. No device reassignment follows that replacement.
The installer records activation only after checking the replacement bytes,
disk chain, ACLs, and remaining approval window.

Check the Off state, service disk, activation digest and exact attachment ID. Save `MaintenanceSha256`. Select the first stop task for `backend_ruff` and the second for `backend_tests`. Verify all required grants and time remaining before proceeding.

The controller supplies the Windows hostname to its bounded PowerShell child so the Hyper-V cmdlets can address the local host. If `VM_INSPECTION_FAILED` blocks preflight, a successful interactive inspection confirms VM state only. Use the protected abort procedure if the gate cannot proceed.

```powershell
$env:JARVIS_PROTECTED_MAINTENANCE_SHA256 = $MaintenanceSha256
& $ControllerPython @ctl arm --begin-task $StopTask --run-attachment $Attachment
```

Review the VM ID, task, plan, stop deadline, approval and storage binding. Type `run <displayed plan hash>` only for the matching gate. A stop-only decision uses a different confirmation. The cutoff process must be ready before launch. Keep the printed maintenance run and stop approval even if the call later fails. Do not wait at a prompt until the short stop window expires.

Require the expected measured outcome, Off, detachment, `settlement` and `completedStopTask`. Restore the original offline child before preparing the next disk.

```powershell
& $gate @gateArgs -SettlementSha256 $Settlement
```

Verify that `completedStopTask` is the selected task and that the result
includes `OriginalDiskRestored`. A started successor in the journal can
precede durable closure of the previous stop. It cannot authorize staging,
launch, a verdict or delivery. For each previous gate the controller requires
a passing measurement, a matching protected settlement, the completed stop
task with no lease, and the successful maintenance run and completion command.
An existing maintenance run is valid only for the same gate and task.

Repeat from `stage --seal` with the **installation** digest, a fresh storage and seal, fresh gate arguments, and the second stop task only after the first passes. Keep the same journal. A failed test remains failed even when containment succeeded.

## Accept or recover

After both passes, switch back to the installation digest. The host integrity measurement runs no candidate code.

```powershell
$env:JARVIS_PROTECTED_MAINTENANCE_SHA256 = $Installation
& $ControllerPython @ctl verdict
```

Require three measured passes, verified signatures, a finalized journal, `assessment.ready` and the returned review SHA-256. Read the corresponding protected `review-<digest>.json` strictly as data. Check its file hash, parent, task, queue, path, before and after hashes, exact text and journal digest. Reject unexplained changes. Then run the final transition.

```powershell
& $ControllerPython @ctl finish --journal $Journal
```

Require `under_review`, `paused` and `published=false`. Check the trial's task events, checkpoints, matching append-only audit and outbox entries, released leases, terminal stop tasks and preserved workspace. Record the actual runtime, resource usage and model identity. Verify the original VM is Off with no mounted media and production remains healthy. Save the protected review as the local deliverable. A separate owner-reviewed branch must also register a new test in `scripts/backend_ci_shards.json` and pass all publication checks. Follow the [owner draft procedure](owner-reviewed-draft.md). A local review does not grant publication, merge or rollout.

| Interruption | Safe action |
| --- | --- |
| Desktop confirmation typo | Review the current operation again and enter its current `Approval input`. Retrying the prompt reuses the displayed plan and executes a confirmed operation once. |
| Desktop decline or exit before protected scope | An orderly decline after the source claim reconciles its source lease and records emergency stop while the operator grant is live. Preserve the database and workspace. After an abrupt process loss, use the printed emergency command while its authority is live. The original lease expires without a new executor. A new trial requires separate enrollment and a fresh directory. |
| Task must stop | In a clean limited console change to the printed trial directory and use the printed `-I -B -m app.development_agent.owner_trial --stop <operator-id>` with the same installed Python. Verify stop and the independent watchdog. If the exact enrolled VM remains running, use the owner’s Hyper-V emergency turn-off on that ID, verify Off and reconcile the journal. No blind boot or replay. |
| Lost preparation reply | Preserve the directory and protected storage records. Match the journal and started digest. Use `stage --storage <registered digest>` to reopen only that allocation. Use `seal --storage <digest> --bundle <digest>` to reproduce or verify the original sealed copy. Reject any mismatched or partial file. |
| Lost approval or launch reply | Reconcile the recorded maintenance run, attachment, start marker and current VM state. `arm --maintenance-run <id>` can review an existing live run. `inspect --attachment <id> --stop-approval <id>` is read-only. Never repeat a claimed launch. If attachment alone is known to have completed, the explicit recovery path requires `--recover-attachment` and fresh interactive launch confirmation. |
| Measured but unsettled | Under the same maintenance digest use `advance --attachment <id> --stop-approval <id>`, adding `--recover-detachment` only to reconcile the exact detachment. Verify Off and the settlement. After a settlement is recorded, `close-stop --settlement <digest>` retries only stop-task closure. Check the exact completed stop before continuing. If its active authorization or deadline expired, keep the VM Off, restore the disk using the applicable settlement or abort procedure, preserve the trial and reconcile the unfinished stop. Do not boot again or deliver the review from that trial. A failed result cannot advance a passing gate. |
| Abandoned disk without settlement | After removing any active launcher and confirming the exact VM is Off, use `& $gate @gateArgs -Abort` and type `abort <seal>`. This permanently retires the disk's launch interlock, restores only the original disk and records abandonment. A pending native boot may require a separately approved full Windows restart before reconciliation. It never counts as a successful validation. |
| Review transition interrupted | Inspect the same sealed document and rerun `finish --journal <id>` against the installation pin. A stale or altered receipt, changed source or expired authority remains closed. Preserve recorded evidence and obtain fresh approval for any new attempt. |

Live acceptance also requires separately approved negative exercises for cancellation, lost controller and deadline termination. Keep each independent from the positive run. An in-memory transport, injected observation or offline image check cannot establish Hyper-V acceptance.
