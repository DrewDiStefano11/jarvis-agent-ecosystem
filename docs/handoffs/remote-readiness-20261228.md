# Permanent-host activation and evidence

**This procedure grants no deployment authority.**
The original inspection used main `4f51bb0208b3fc4ccbfaa1d1555f693aa9ab63ab`.
It contains #265, #266, #268 and #270–273. For the full path, require reviewed
worker #267, publication #278, integration #269 or equivalent successors,
and this reporting change on the selected release. The isolated #267 worker
stops at local review. Verify a separately authorized publisher handoff before
counting draft creation. Verify the supervised listener repair and the qualified
conversation path before relying on either. Check #274 and #276 before relying on the new
observations. #275 is design guidance. #258 and #264 are included in #269.
Never install a PR head on the strength of this list.

## Release and enrollment

Use the [installed component inventory and commands](permanent-host-activation-20261223.md)
with the current approved pins. Each row depends on the preceding applicable
rows. The evidence column is required on the host. No live check is claimed here.
Codex can run read-only diagnostics, builds and evidence comparisons. Drew owns
trust decisions. The named Windows owner authenticates privileged operations
locally. Keep credentials out of chat, commands, logs and checkout files.

| Gate and purpose | Action and owner | Evidence and failure response |
|---|---|---|
| 1. Establish release identity | Drew records accepted head, tree, review, risks and successful required CI for each sensitive candidate. Confirm the merged SHA, tree, parents and main CI. Pin that exact deployment in the protected record. | Verify with `git rev-parse HEAD`, `git rev-parse 'HEAD^{tree}'` and clean status. Stop on any drift. |
| 2. Protect existing work | Run `scripts/jarvis.ps1 status --json`, `doctor --json` and `runtime-doctor --json`. Close admission. Match leases, checkpoints, outbox, outstanding inference, Git effects and rollout claims to original IDs and remote receipts. | Preserve unknowns for their original recovery owner. Never repeat a send to learn its outcome. Collect supervisor, process exit, resource and API startup logs for availability incidents. |
| 3. Preserve recovery | Windows service owner runs `scripts/jarvis.ps1 backup` and `scripts/jarvis.ps1 verify-backup`. Validate Alembic head and upgrade on an isolated copy. Build the Python package with the approved environment and run `pnpm --dir apps/web install --frozen-lockfile` then `pnpm --dir apps/web build`. | Require readable verified backup, matching schema and artifact hashes. Preserve prior binaries and identity stores. Restore only under separate approval. |
| 4. Rebind protected policy | Recompute scheduler, dispatch, controller, worker, startup and guest measurements from the staged artifacts. Compare independently read installed hashes. Drew signs the exact finite scope and permitted paths. | Require matching fingerprints and fresh enrollment. Never update old grant history to fit new software. |
| 5. Establish independent services | Windows administrators install the pinned worker, controller, signer and watchdog under enrolled distinct identities. Check service registration, restricted IPC, independent sponsor and verification readback, then start protected services with admission closed. | Require fresh signed verification, heartbeat and denial for a wrong identity. A missing private installer, adapter or service registration blocks this gate. |
| 6. Prove containment | Under separate maintenance approval follow the [Hyper-V procedure](hyperv-activation-host-procedure.md) including the isolated release rehearsal. | Require signed validation, stop, VM Off and disk detachment. Preserve original claims and media on interruption. |
| 7. Choose qualified capacity | Verify installed Ollama manifests and distinct planning and coding profiles. For optional cloud use [provider configuration](../provider-configuration.md). Drew enrolls exact key, account, free-only evidence and limits. Renew screening while routing is inactive. Verify all six cases, qualification expiry, quota and role pins before authorizing that route. | Historical Groq results and a provider listing grant nothing. Keep rejected or throttled routes disabled. A smaller eligible pool suffices. Never use promotional capacity or send Home history under planning consent. |
| 8. Prove GitHub enforcement | Follow [routine operation](../routine-operation.md). Drew enrolls separate publisher, reviewer, verifier, governance, integrator and release identities. Verify real publisher token identity and renewal. Prove destination denial in the authorized canary and production against exact ruleset revisions. | Require attributed operation, actor, ref, candidate, fresh CI, independent review and negative tests for stale evidence, revocation and retargeting. No inference from omitted flags. Missing witness or unsupported broker keeps automation disabled. |
| 9. Enable bounded automation | Only after acceptance enroll the automatic profile, guarded integration and rollout callers. Verify stop and revocation. Enable one finite scheduler scope with qualified routing, measured capacity and explicit retry limits. | Check separate service custody and actual recurring invocation. Missing or stale authority stops effects. Code classified moderate or high still requires escalation. |

## Acceptance sequence

1. Submit a real user goal. Capture task, attempt, model, review and result IDs.
   Verify pause, cancellation and stop against a controlled task. A queue entry
   proves submission only.
2. Require a discovered opportunity, measured baseline, scheduled admission,
   authorized plan, isolated edit, real validation, exact commit and draft.
   Verify independent review, remediation, fresh CI, eligible merge, release
   health and next admission. Compare the same metric after rollout. Retain
   adverse outcomes, uncertain effects and intervention reasons. Follow
   [release recovery](../operating-release-acceptance.md) on failure.
3. With Windows maintenance approval reboot and verify pre-sign-in ownership,
   API, dashboard, worker heartbeat, restored checkpoints and no duplicate
   effects. A restart request alone cannot establish recovery.
4. On the private network use [direct TLS](../remote-operation.md) and the
   [browser procedure](../remote-browser-operation.md) from a second authorized
   device. Verify certificate, login, goal, conversation access boundaries,
   results, approvals, pause, cancel and emergency stop. Check expired and
   revoked sessions, wrong Host and origin. Disable access on any unexpected
   grant. Do not open a public listener.
5. After the above gates pass, record the UTC start in the protected ledger,
   including release, policy, model and account pins and initial counters.
   Preserve daily diagnostics, heartbeat, resource and quota samples, billing,
   failures, interventions and recovery evidence. Include a controlled restart
   under maintenance approval. Use the original recorded start when reporting.

```powershell
$status = .\scripts\jarvis.ps1 status --json | ConvertFrom-Json
$start = Read-Host 'Recorded ISO 8601 campaign start including UTC offset'
& .\apps\api\.venv\Scripts\python.exe scripts/permanent-host-acceptance.py --reliability-runtime-home $status.runtimeHome --campaign-start $start
```

The optional argument checks elapsed wall time and all UTC dates touched.
It cannot authenticate the supplied timestamp. Compare signed start and end
observations and boundary logs with the daily buckets. A failure on a boundary
day is retained for investigation. Missing coverage blocks sign-off. Exit 1
indicates failure and 2 indicates incomplete overall acceptance.

Report availability separately from productive completed work, measured
improvement and operational readiness. Require 168 actual hours, continued
useful cycles, verified review and rollout, recovery without duplicates, zero
charges and no unexplained authority changes. Fixtures and the reliability
report alone cannot approve production.
