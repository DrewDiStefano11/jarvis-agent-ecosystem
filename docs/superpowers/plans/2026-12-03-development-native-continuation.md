# Development native continuation

Extend the existing executor and journals, with no new stage database/orchestrator.

- Typed independent operator queue selectors persist exact native command,
  approval, plan, dispatch, source and original run/attempt references through
  existing append-only audit/outbox and acknowledged runtime checkpoints.
- Original lease reconstruction stays server-side. Every effect rechecks worker,
  original queued root/budget, selector, live native approvals and stop controls.
- Genuine B-journal-backed consumer verifies exact acknowledged finalized evidence,
  independent approval, current signed receipts and approved source. Default None;
  trusted host must supply real protected verifier/boundary authority.
- Each native.execute call rebuilds full current source/metadata proof. Its private
  per-call gate rechecks exact B/native authority and receipt freshness within the
  native runner's own existing source/metadata effect fences. No recursive metadata
  reopening during Windows owned writes; no cross-call proof cache.
- Native effect journals own lost-ack/restart recovery, including actual Git ref
  movement and fixture GitHub feature push/draft PR. Absent/unfinished B evidence
  does not consume the bounded three-attempt effect/recovery budget.
- Exact native PR receipt checkpoint precedes atomic runtime/task review request;
  existing task review mutation/audit/outbox is reused. It releases only task lease,
  retains admitted-development capacity pending review, and grants no merge/result
  acceptance or VM/validation capacity authority.

Verification in progress: actual isolated disposable-repository case includes one
provider call, source approval/mutation, exact native preparation/commit approval,
real B journal approval/checkpoints and signed protected-boundary fixture receipts,
actual native Git commit, fixture GitHub push/draft PR and lost acknowledgements
plus application restarts. No protected guest execution, real external publication
or permanent-host acceptance is claimed. Full final evidence is pending.

Frontend tree remains feb503b760645b1494d29657409f8b4cff9a52d5; retain parent
280 Vitest/typecheck/ESLint/build evidence rather than claim new frontend runs.

Post-PR limitation: existing hosted-CI observation still requires live native
execution authority. After review pause releases the original task lease, fresh
operator recovery authority is required for further native observation or release;
this change supplies neither stale-lease bypass nor automatic admission release.
The task exposes its exact native `publication:` reference and the checkpoint
retains the exact PR number/publication digest. A bounded recovery confirms an
already requested native review pause without minting a lease or effect authority.


Child verification evidence (before parent integration):

- The short-lease regression reproduced `TASK_LEASE_LOST` without monitoring
  (42.90s). The three native boundary cases now cover original lease renewal,
  worker revocation and cancellation with actual thread settlement. Renewal
  passed separately in 45.79s after correcting the SQLite timestamp assertion;
  revocation/cancellation passed in the preceding focused run.
- Both actual runtime/SQLite review boundary cases passed: direct native
  RequestPause/ConfirmPause and lost RequestPause acknowledgement followed by
  application restart, no lease minting, one review audit/outbox event and retained
  original admission. These are explicit C receipt protocol fixtures, not Git,
  protected guest or real external publication authority.
- 72 companion development HTTP/default-disabled, task-lease, B receipt and
  publication-consumer tests passed in 43.06s; five native API/orchestrator tests
  passed in 173.41s. No new physical/outbound execution is claimed.
- The real disposable-repository combined case reached native Git commit,
  injected native acknowledgement loss and restart recovery, signed B evidence,
  fixture feature push/draft PR acknowledgement loss/reconciliation, and exact
  native-review checkpoint. Its 590.82s run failed before RequestPause because
  the new constructors omitted required timestamps. All new runtime constructors
  now supply timestamps and the cheap actual pause/restart cases passed. This
  is **not a passing final combined end-to-end claim**.
- The parent will run one final mixed-source case with timeout 900s after merge,
  including the guarded native lease monitor and current source fingerprints.
  Its actual Git stage starts with a short original lease and configured bounded
  renewals; the later synchronous unavailable-guest receipt fixture restores its
  long fixture lease outside native execution. No production authority is relaxed.

Native monitoring reuses the existing executor monitor. It renews only the
original lease near expiry, under an in-transaction exact selector/operator/native
approval guard, for at most remaining original root budget. A per-call revocation
Event reaches every queued effect guard; cancellation/monitor failure waits for
actual native thread settlement. A proven atomic review pause stops renewal while
its original thread finishes confirmation; lost acknowledgements still propagate.


Upfront publication composition follow-up: `ConfiguredNativeConsumer` now forwards
an available `execution_gate` factory with profile checks before/after factory
creation and every returned gate call. Without a factory it retains the existing
full-proof wrapper; invalid/async factory results fail closed. This prevents an
upfront C configuration from hiding the per-call B gate and recursively reopening
Windows native write metadata. Eight missing-method regressions failed before the
fix; all 15 existing/new deployment wrapper tests passed in 0.65s. No additional
Git/guest/external effect or combined end-to-end run is claimed for this follow-up.
