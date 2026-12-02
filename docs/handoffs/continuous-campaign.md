# Continuous campaign — authoritative recovery checkpoint

## Current implementation and exact Git state

Current worktree C:/Users/DDistefano/.codex/worktrees/jarvis-inference-metrics/jarvis-agent-ecosystem.
Branch codex/shared-inference-capacity-20261202, based on published #176
4ea5e77ca3dcbcfd1499c8a9e9b580ae11707871 (also current HEAD before commit).
Origin/main f22aed15213c73f4b1e74b4ced06d17bdbc93214. No merge in progress.
All new shared-inference source/tests/docs below are uncommitted; no user changes
were stashed or discarded. Original dirty root feature/improvement-candidates577458f
remains untouched, with pre-existing staged/untracked work. Other feature heads stay
published; source-capsule checkout remains on #177 with ledger-only recovery update.

LATEST USER AGENTS supersedes historical merge guidance: standard public GitHub
Actions is authorized, prior billing quarantine withdrawn. Preserve every gate;
skipped/cancelled is not green. Do NOT merge automatically. Prepare exact validated
PRs for independent operator approval; production promotion/deployment/authority
changes also retain operator approval. Existing campaign push/PR authorization
permitted new #177 publication without renewed confirmation. Do not ask again for
ordinary already-authorized pushes unless actual automatic review rejects one.
Cloud stays disabled without separate owner activation/free_only/current account
and model evidence. No paid/credit fallback, account rotation or catalog authority.

## Current functional slice — shared native inference slots

Existing ModelRouter/factory and local/verified development child routes now share
InferenceCapacity using existing IdempotencyRecordRow SQLite transaction reservations.
No new table/service/scheduler. Settings default one independent inference slot,
configurable1..4; >4 rejected pending operator authorization. Generic reservation
algorithm supports larger ceilings without a replacement architecture. This does
not raise development admission, worker count, testing or outstanding PR limits.
Fresh existing CPU/RAM/storage sampling can pause new physical calls; unknown fails
closed. Capacity wait precedes native request checkpoints and provider quota use,
never grants activation or fallback. Hard timeout matches request then provider
bound. Success releases the original token; ended failure/cancel quarantines until
its deadline+5. Expired live started PID/creationtime cannot be replaced merely
because wall time elapsed; dead expired owners recover without replay. Cancelled or
timed-out acquisition retains its thread result and releases late unused claims.
Existing SystemStatus/AppStore dashboard shows configured/held inference slots.

Relevant source: model_providers/inference_capacity.py, router.py, factory.py;
models/inference_capacity.py and domain.py; core/config.py; development_agent/
config.py, hosted.py, dispatch.py policy binding; main.py status service composition;
web System.tsx and shared contracts.ts. New test_inference_capacity.py, extended
API, System and actual native local-development tests. CI shard file includes new
tests exactly once. No migration, dependency, model activation or generated code.

## Validation — distinguish new runs from retained evidence

All runs below used current source based on4ea5e77 plus this working-tree delta;
source remained stable during approved real native fixtures. Do not treat older
parent checks as proof of this new head.
- TDD missing module/API wiring/UI heading failed before implementation.
- Independent review found explicit request-timeout mismatch and leaked late
  acquisition after cancellation. Both timeout directions and Event-paused native
  acquisition regressions failed before fixes and now pass. Review of repairs:
  no remaining actionable findings.
- Final router/capacity/provider/hosted regressions90 passed (97587), including
  one/four simultaneous physical fixture calls, independent DB connections,
  actual child-process exit recovery, live-owner non-replacement, resource/stop
  refusal, cancellation, lower ceiling, exact callback ordering, no fallback,
  unchanged real compatible-provider persistent quota, router inheritance.
- Final autonomous worker/API92 passed (31017), including original fake-router
  compatibility repair and actual HTTP/initial WebSocket inference slot state.
- Actual disposable native Git→loopback HTTP proposal→exact source approval→replay
  cases2 passed (23939,90.95s), now exercising shared app gate and release. No live
  model or candidate code executed. Final backend source validated184 tests total.
- Frontend typecheck, ESLint,278 Vitest/build pass (53798). Retained unchanged
  frontend source from that run; no subsequent frontend edits.
- Final Ruff617 and diff checks pass; full collection4272 tests (7.19s). Collection
  belongs to this #176-based stack, not the distinct #177 stack's4327 collection.
- Earlier broad worker/adapter/free-capacity/config run230 passed/1 failure due new
  System status accessing a FakeRouter without capacity. Fixed with safe unavailable
  fallback; failed case and complete worker/API set pass in final92 above. Do not
  claim that pre-repair combined run was fully green.

## Published queue / dependencies / last CI observation

All managed worktrees share C:/Users/DDistefano/.codex/worktrees/ plus repository
suffix /jarvis-agent-ecosystem. Original branches retained, never merge child into
feature base. After approved parent integration retarget main and assess whether
any tested source actually changes before generating reconciliation commits.

| PR | Branch codex/ | Exact published head | Base / CI |
| --- | --- | --- | --- |
|169|improvement-development-evidence-20261202|19e9651b505b25cf40e3022c277e533362569e6a|main /46931817809,9 success/system running|
|170|development-concurrency-20261202|60a50580288c9f9bd5e96d7ebafdbd1806dea303|169 /46932800807,last system pending|
|171|queued-development-worker-20261202|39b0f80d9981918ca995a796e91b7faec56a1531|170 /46933508059,last system pending|
|172|validation-guest-evidence-20261202|3e13f1e85f9b4507bf6443b9d43c79c908da2493|171 /46934076964,last system pending|
|173|native-integrity-evidence-20261202|7d25a6aff138f3e4a33c06e68d67d1240c9de4aa|172 /46934211679,last system pending|
|174|host-resource-telemetry-20261202|b4144cd81c180cec73918cb81c8d8ae34c58ea60|main /46932107279,9 success/system running|
|175|native-source-capsule-20261202|56db0750a97a758a40439f1aed219f3c3cc9dd0a|173 /46934468546,last system pending|
|176|native-inference-metrics-20261202|4ea5e77ca3dcbcfd1499c8a9e9b580ae11707871|174 /46932809478,last system pending|
|177|guest-observation-channel-20261202|972b51238d90d11e737a2e0ef19ed084f8bbdbca|175 /46935527519,retry system running|

#177 push run's system job was cancelled18:17 UTC; its aggregate correctly failed.
No application assertion failure was observed in downloaded log. No other run for
that head found in bounded branch/head queries. Rerun-failed-jobs accepted under
latest explicit Actions authorization; current handle46935527519 again has9 retained
successes/system running. Do not count cancellation as pass or restart it again
while live. No job/security gate changed. No PR newly eligible at last checkpoint.

New shared-inference slice is implementation complete locally, ready for final
staging/commit/push and reviewable PR stacked176. No PR for it exists yet.
Next executable action: inspect final diff/static results, commit exact tested
source, push under existing campaign authorization, open PR with actual local
revision/evidence and explicit remaining gaps, then check exact-head CI once.

## Next independent work and host blockers

1. Complete publication of this tested slice; keep CI management nonblocking.
2. Dependency-aware durable improvement refill/admission and separate development,
   inference, protected-test and outstanding-PR capacity coordination. Source/subsystem
   conflict arbitration already exists in #170. Preserve scheduler1 until full
   coordination and isolation safeguards are complete. Resource/model/provider quota/
   validation/success measurements must govern future scaling; no demand-only increase.
3. Authenticated original command delivery, native lifecycle/channel/service/image/key
   composition using existing Hyper-V delivery/media/source/root executor/journals.
   #177 provides one-way signed result transport only. It is not full control channel.
4. Candidate→independent review→protected validation→draft PR composition and complete
   disposable parallel-cycle acceptance: conflicts, resource/provider exhaustion,
   failures, concurrent CI and restart recovery. These remain unfinished.

Physical host remains unavailable: actual identity/capacity/Hyper-V features,
protected guest service/image/key enrollment, real routing/containment/network/secret
exclusion, exhaustion/cancel/stop/restart/owned cleanup acceptance and live-model
qualification require it. Exact procedures in docs/guest-validation-evidence.md and
windows-host-setup.md. No production activation or automatic merging occurred.
Free-LLM provider expansion and permanent OSS discovery/reuse remain deferred unless
a pinned/license/dependency/security-reviewed integration resolves a deployment blocker.

Retained ledger-only stashes: queued b3e654151cea4bb7c19f54fa1a60bdc2e12f11c8;
resource b2620df673faacfd250b0152d591a56fb905e250;
source capsule7d55b0c83de2df9919c6043bf240807cabcb4df4. Never blindly apply old
ledgers over this combined record. Continuous goal remains active/incomplete.

## Integrated and validated work

#166 exact915cb6a merged after11 gates; #160 closed superseded by161, branches retained.
#168 exact681b847 merged after11 gates/run46905374371 and independent review,
producing mainf22aed1. Durable follow-up goals carry at most8 prior original requests,
fresh bounded consent, immutable parent goals and frozen frontend retries. Additive
20261202_followups migration is current in both API and System contract; populated
unsafe downgrade refused. Real API/worker/Home/Inbox/Library/restart fixture verified.
This is bounded follow-up context, not full conversational intelligence.

Reconciled local checks and independent integration review (no actionable findings):
- #169:92 API/goals/backlog +2 real native improvement HTTP/source-approval/replay/
  tamper tests; frontend274/typecheck/ESLint/build; Ruff612.
- #170:8 persisted scope/subsystem/corruption/independent admission tests;
  frontend274/allgates; Ruff613. Existing task write fence repeats conflict checks.
- #171:50 worker/local tests including queued improvement, late disable, replay,
  restart and expired oldest task progress; frontend274/allgates; Ruff613.
- #172:300 full runner/evidence/journal passed,1 existing skip (session45229);
  frontend274/allgates (11411); Ruff617. Exact native invocation provenance binds
  receipts; recovery reauthenticates and retains original receipt, never reexecutes.
- #173:50 reader/evidence/actual native Git integrity tests (78839);
  frontend274/allgates (87193); Ruff617. Exact owner/source/fresh metadata remain
  pinned through signing/post-key guard. Fixed repository_integrity gate only.
- #174:105 API/goals/scheduler; frontend276/allgates; Ruff614. Native CPU/RAM/disk
  status cache and fresh admission sample; initial WebSocket snapshot ordering fixed.
- #175 CURRENT MERGE:52 reader/evidence/actual native Git capsule→journal→bytes→media
  and progressed-journal original-intent-binding tests pass (70517,141.71s);
  frontend274/typecheck/ESLint/build pass (39858); Ruff617 and diff checks pass.
  Independent review no findings. Complete protected inventory, original intent
  digest and current acknowledged authority preserved. No external transfer enabled.
- #176:126 worker/API/scheduler; frontend277/allgates; Ruff614. Durable 24-hour
  planning/review request/known usage/latency/failure rates. Not development PR
  throughput or provider quota evidence; unknown usage remains null/explicit.

Python is reused from original apps/api/.venv/Scripts/python.exe. Run pytest from
worktree/apps/api; child-process scheduler tests depend on that cwd. Node modules
are ignored junctions to original frontend dependencies. No runtime DB/builds tracked.
Do not format policy-hashed source during a fixture's already-approved native plan.
