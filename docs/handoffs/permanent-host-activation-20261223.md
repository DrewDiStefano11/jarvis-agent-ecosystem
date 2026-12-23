# Permanent-host activation handoff

GitHub main at inspection was `672ff1b16f7f75c40375ed5e842ecda13a39e118`, the merge of governance PR #252. Preserve `9036fdaba12f8a272979461f463c2566d25f26c7` and its matched artifacts as the previously documented rollback point. Confirm the actual installed revision and physical host identity before using either SHA. Advance the release pin only after a separately accepted candidate merges.

## Release gates

- [PR #253](https://github.com/DrewDiStefano11/jarvis-agent-ecosystem/pull/253) is the standing-development and routine-release bootstrap. The candidate with the verifier installation check is `d560ee5804b9500c5a55a2d11f740d05dc12467e`, tree `c3fb4a16705c35c2ab21b997220ddcf55d5777f3`. It needs exact-head hosted CI, fresh independent general and security reviews, and Drew's recorded acceptance of the exact head, candidate tree, findings and residual risk. Review the base and candidate again if either changes.
- [PR #254](https://github.com/DrewDiStefano11/jarvis-agent-ecosystem/pull/254) carries this handoff and the daily-heartbeat validation. [PR #255](https://github.com/DrewDiStefano11/jarvis-agent-ecosystem/pull/255) adds read-only Hyper-V provisioning inspection at `0cc3dac572b453c5c05497dfb685011decd98a82`. Both are independent PRs based on main.
- At inspection, main enforced PRs and thread resolution. The active GitHub rules did not require a current base, the eleven Actions checks or an approving review. Drew must enable strict required status checks against main, select GitHub Actions as the expected source for each check, require at least one approving review, dismiss stale approvals on new commits, and retain required thread resolution, no force pushes and no deletion. Keep ordinary merge commits enabled because rollout checks the actual two-parent merge. The integrator needs permission to read the effective rules and must have no bypass. Enroll workflow ID `316827591` for `.github/workflows/ci.yml` and require these job names:

  `backend-static`, `backend-migrations`, `backend-git-linux`, `backend-tests-runtime`, `backend-tests-autonomy`, `backend-tests-models`, `backend-tests-system`, `backend`, `frontend`, `repository-integrity`, `runtime-browser`.
- The [Cloudflare build log](https://dash.cloudflare.com/09bed9c4891fb6131d6c04d98674c249/workers/services/view/jarvis-agent-ecosystem/production/builds/e6a400ee-59ba-43a8-9203-611127ab4b4f) for the prior head shows the account invoking `npx wrangler preview` at the repository root with no build command. Wrangler stopped on a missing `previews` block. The repository has no tracked Wrangler configuration or defined Workers deployment for this release. Drew needs to decide whether this project should publish a public preview and, if so, approve its target and settings. Windows release validation and GitHub Actions are separate from this check. See [Cloudflare preview configuration](https://developers.cloudflare.com/workers/previews/configuration/#wrangler-configuration-file).
- The checked-in worker, reviewer, integration and rollout interfaces require independently enrolled callers. The stock supervisor has no installed-worker adapters. Obtain the host-custody deployment package and verify the exact launchers, reader, service registrations and identities against the release before enabling standing trust. The repository exposes no default enrollment or signing service for these roles.

## Installed components to verify

| Role | Repository entry point | Host evidence required |
| --- | --- | --- |
| Hyper-V staging | `provision-validation-vm.ps1`, registry verifier, gate staging and recovery | Locate the existing protected builder and original enrollment. Verify its release pins and independent readback before configuring a new gate. Inspection does not attest ownership or repair partial storage. |
| Worker | `app.autonomous_worker.__main__.run(installation=...)` | Verify the launcher actually supplies `InstalledWorker`, a live boundary guard and a verification-only receipt client. The worker cannot hold the collector key. |
| Reviewer | `operating_standing.review_message` and `accept_review`; `ReviewerApp.confirms` for GitHub proofs | Verify two distinct paths: detached review acceptance for the scheduled child and GitHub App approval/proof for the exact PR. These are verification and consumption entry points. Verify both producers and their separate custody before enabling unattended transitions. |
| Installation verifier | `python -I -m app.operating_installation` | Verify the pinned routine or Hyper-V profile, protected `readback-installed.ps1`, and matching signing key. Run with `--check-installation` on a candidate that includes this option before registering the regular receipt job. |
| Integrator and rollout | `app.routine_host.integrate_once` and `rollout_once` | Verify the two installed one-pass callers and their registrations. Confirm the integrator's scoped write credential, the rollout owner's read-only credential, and the enrolled installation/settlement guards. Keep both separate from the worker and from the candidate checkout. |

An existing artifact located outside Git is host work only after its exact script, entry point and service identity are verified. If a role has no installed artifact or an artifact lacks any required adapter, that role still needs implementation. Leave it disabled and retain the named gap.

## Host sequence

1. Use Windows 11 Pro, local NTFS, Git, Python 3.12, Node 22 and pnpm 11. Run the read-only production isolation probe from an administrator PowerShell. Compare the existing VM ID, storage, controller profile, installed tree, Windows service identities and scheduler registrations to the protected records. If the installation is new, follow the dependency installation and initial migration in [Windows host setup](../windows-host-setup.md).

   ```powershell
   git rev-parse HEAD
   .\scripts\probe-validation-isolation.ps1 -DeploymentRole production
   .\scripts\jarvis.ps1 status --json
   .\scripts\jarvis.ps1 doctor --json
   .\scripts\jarvis.ps1 runtime-doctor --json
   ```

2. For an existing installation, close admission under the existing protected controls and settle every leased attempt and outstanding claimed effect. Verify a backup before switching an approved release. Validate the exact migration head against a disposable copy, preserve the live database and identity stores, and build the dashboard from the approved revision. Use the protected registered Windows service procedure for Session-0 acceptance. The stock `autostart` command installs current-user logon startup.

   ```powershell
   .\scripts\jarvis.ps1 backup
   .\scripts\jarvis.ps1 verify-backup
   pnpm --dir apps/web install --frozen-lockfile
   pnpm --dir apps/web build
   ```

3. Under Drew's separate approval, compare the matched controller and inert guest artifacts against independent readback. Use the original enrollment and private protected installer to stage the release and original gate. Follow the exact [Hyper-V activation procedure](hyperv-activation-host-procedure.md) for the preflight command, storage and activation pins, independently approved stop, first boot, signed guest measurement and Off/detachment readback. On interrupted provisioning preserve the VM, VHDX and claims and reconcile by original IDs. After a boot claim, recovery belongs to the original stop and settlement records. A failed integrity or containment check keeps admission closed.
4. Start the owner-operated local Ollama under its normal host procedure. Confirm its exact model and runtime diagnostics. Run the existing installed-local evaluation and check the distinct coding and planning role profiles before enabling a standing worker. Missing or stale qualification keeps that route unavailable. OpenRouter, Groq and Gemini readiness evidence for bounded text workloads is separate from coding qualification. Cloud activation requires independent current zero-cost evidence and explicit approval. See the [provider evidence](../remote-model-campaign-20261219.md).

   ```powershell
   $python = (Resolve-Path .\apps\api\.venv\Scripts\python.exe).Path
   & $python scripts/permanent-host-acceptance.py --discover --runtime-diagnostics
   $model = Read-Host 'Exact installed Ollama model'
   & $python scripts/permanent-host-acceptance.py --local-model --provider ollama --model $model
   ```

   Inspect each timestamped acceptance report. Exit 2 can accompany a passing individual check while overall host acceptance is incomplete.
5. After #253 is accepted and deployed, follow the [operating release acceptance](../operating-release-acceptance.md) and [trusted caller setup](../routine-operation.md). Enroll independent reviewer, verifier, worker, integrator and limited Windows service owner under separate custody. Install the pinned verification client and signed review ingress, enroll finite standing scope, and activate the existing scheduler for one safe disposable task. Verify the worker consumes the independently reviewed child and original lease. Track its admission, selected model, durable effect checkpoints, actual test outcome, commit and draft. Require the scheduler to admit a subsequent eligible task. Record the IDs in the protected ledger.
6. With separately authorized scoped integration and service-owner processes, verify draft readiness, independent review, hosted CI and the protected merge result. Verify the rollout against the exact two-parent merged release and installed parent, fresh controller measurement, verified backup, exclusive ownership and healthy API, dashboard and worker. Use the [release acceptance recovery procedure](../operating-release-acceptance.md) for an interrupted cutover. Preserve the active database throughout. Any actual database restore needs separate approval.
7. Run the approved restart drill with disposable work. Verify service health before sign-in, the same persisted task/run, lease recovery without a second effect, and independent settlement of every outstanding host or remote operation. Record failure disposition, release fingerprints and the first subsequent completion. Start the seven-day test only once these steps pass.

## Seven-day operation

Record start UTC, approved release/tree, enrollment and policy fingerprints, worker and service identities, expected tasks, quota policy and backup ID. Collect one timestamped evidence snapshot daily in the operator-controlled evidence directory. Keep audit IDs and receipts for scheduler admissions, worker leases, completions, failures, reviews, integrations, deployments and the next task. Track pending versus abandoned tasks, fallback or provider blocks, retry counts and recovery outcomes. Snapshot provider usage and billing counters, supervisor restarts, worker heartbeat, CPU, memory, disk and backup status. Log every operator intervention with its reason and outcome.

At or after 168 elapsed hours, run the following with the runtime home reported by `status --json`. Include a separately documented controlled restart in the measured window.

```powershell
$status = .\scripts\jarvis.ps1 status --json | ConvertFrom-Json
& $python scripts/permanent-host-acceptance.py --reliability-runtime-home $status.runtimeHome
```

Require daily supervisor heartbeats, healthy recovery from the controlled restart, durable scheduler continuation and at least one authorized useful development task completed through reviewed integration and deployment. Require zero duplicate or unauthorized effects, zero unapproved spending, zero unresolved security denials or uncertain claims, and no routine operator actions supplying missing authority. Treat an absent durable task trail, missing daily evidence or missing review as incomplete. Treat unconfirmed termination, lost task state, unauthorized effects, failed unrecovered rollout or unexplained charges as failure. Dashboard health and the supervisor ledger establish runtime observations only. Use corresponding task, PR, release and host receipts for the rest of acceptance.

Drew owns the one-time approval of the exact high-risk bootstrap and initial host enrollment, and the repository protections needed before delegated integration. Host administrators operate privileged setup and the controlled maintenance drill under those approvals. Repeat approvals for changed trust boundaries, privileged media and sensitive releases as required by the installed policy.
