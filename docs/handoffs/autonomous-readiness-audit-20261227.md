# Final autonomous readiness and integration audit

Inspection baseline: `main` at `7b9a8e773b811c71e96caa8a4418f9beaf2a85f4`.
This record covers repository-side evidence only. It does not operate the
permanent Windows host, use credentials, activate cloud inference, change
repository protections, or merge any pull request.

No independent code repair is published from this audit. The remaining
lifecycle blockers on `main` are already owned by open drafts, and the
remaining GitHub-integration work depends on live canary evidence.

## Inspected heads

| Ref | SHA | Role |
| --- | --- | --- |
| `main` | `7b9a8e773b811c71e96caa8a4418f9beaf2a85f4` | Current default branch |
| PR #258 `codex/routine-app-review-check-1224` | `6d704a03603408970db75043420f596979e17a1e` | Independent App review check |
| PR #264 `codex/app-review-canary-handoff-1226` | `56c6e4011c7643a51780660018d23a51599214f5` | Stacked canary handoff on #258 |
| PR #265 `codex/qualified-cloud-pipeline-1226` | `17a5252d10adde00f19786aabdd62895f6e50eb8` | Local planner/coder in verified free mode |
| PR #266 `cursor/qualified-cloud-intelligence-7e8b` | `0e7ad2aba86a3073356ee7071bbbf727ffeb2c02` | Default-off qualified cloud planning/coding, stacked on #265 |
| PR #267 `codex/protected-worker-1227` | `92126860c395d2543b04041346c7da7b62b0302f` | Protected Windows worker; Codex-owned |

`git merge-tree --write-tree` produced clean trees for `#258` onto current
`main`, `#264` onto current `main`, `#265` with `#267`, and `#266` with `#267`.
Textual cleanliness is not semantic acceptance. Combined trees still need
fresh tests, hosted CI and independent review.

## Priority 1 — Autonomous GitHub integration

PR #258 adds an opt-in App-review check beside the existing governance check
and hosted CI. Counted-review installations keep their previous policy
encoding. The current head binds certified canaries to review mode and the
pinned reviewer App, and it reconciles withdrawn checks. Codex review of
`6d704a03` reported no major issues. The remaining open review thread stays
open pending a successful App-mode merge and fresh certification.

PR #264 records the disposable canary and extends fail-closed tests. The
handoff at `docs/handoffs/app-review-canary-20261226.md` on that head is the
current commissioning record. Keep `IntegrationScope.automatic` unset.

Live dependencies that this audit does not re-investigate:

- Destination ruleset `30348018` omitted `update_allows_fetch_and_merge` on
  both inspected API versions, including after an explicit `false` write.
  The verifier still requires the explicit `false` value
  (`routine_merge_authority._destination`). Absence of the field cannot
  certify the destination fence.
- Rule-suite queries returned no numeric denial records for the required
  App-review or destination probes.
- Canary PR #7 has no current App checks. The withdrawn App check remains
  failed on the prior prospective merge.
- Production `main` rules observed from GitHub still lack the strict Actions
  and App-check rules required for this installation.
- A successful two-App merge, withdrawal lifecycle, destination denial and
  signed `certify_github_canary` / `seal_ruleset_readback` receipts remain
  host-owned.

No repository-side verifier weakening is justified. Remaining work is live
canary evidence, owner acceptance, and independent review of the exact heads.

Hosted CI snapshot, not a merge claim:

- PR #258 head: the eleven Actions jobs succeeded on the latest completed
  run inspected here. `Workers Builds: jarvis-agent-ecosystem` failed, matching
  the previously documented missing Wrangler preview configuration.
- PR #264 head: `backend-tests-system` failed
  `tests/test_inference_capacity.py::test_two_routers_share_physical_call_slots[4]`
  with `Native inference capacity wait exceeded its bound`. That test is
  outside #264's two-file diff. Treat it as a hosted flake unless a later
  exact-head rerun reproduces it. Do not treat the failed aggregate `backend`
  job as passing evidence.

PR #258 is based on `91952613be0e829038b593ee4a9df5c0248daa48`, behind current
`main`. The only overlapping path with later `main` is
`apps/web/tests/app.test.tsx`. Rebase or merge-from-main remains owner work
before acceptance.

## Priority 2 — End-to-end development lifecycle

Traced path on `main`:

1. Improvement discovery: `ImprovementScheduler.tick` → `ImprovementService.analyze`
2. Backlog selection: `ImprovementBacklogService.select` / `ordered_candidates`
3. Planning: `queue_scheduled_planning` → `AutonomousWorkerService.run_once`
4. Development admission: result-review child → `accept_review` → `start_reviewed_child` → `admit_owned`
5. Model routing: pinned installed planner/coder profiles and `verify_*_dispatch`
6. Code implementation: `DevelopmentExecutor` proposal, then independently approved mutation
7. Protected validation: standing worker validation journal
8. Independent review: native queue pauses at `development_pull_request_review_required`
9. PR publication: standing draft publication after finalized validation
10. Integration: separate `routine_host.integrate_once`
11. Subsequent discovery: scheduler refill after capacity is released

Intentional default-off or host-enrollment gates, not defects:

- Scheduler, `auto_admit`, `queue_planning`, development worker and router
- Detached reviewer signature through host-only `accept_review`
- Separate integrator and rollout jobs
- Counted GitHub review, App canary, and high-risk owner acceptance
- SQLite backlog admission

Concrete blockers for a first successful autonomous cycle on current `main`:

| ID | Blocker | Owner |
| --- | --- | --- |
| L1 | `scheduled_planning._require_worker` and `standing_start._eligible` require `model_execution_mode == "local_only"`. Verified `free_only` activation disables the documented local scheduled planner and standing child start. | PR #265 |
| L2 | Stock supervisor launches `python -m app.autonomous_worker`. Standing trust then requires `InstalledWorker`. `_install_worker` denies `STANDING_WORKER_INSTALLATION_REQUIRED`. | PR #267 |
| L3 | Standing sponsor checks call `OperatingAuthorization.operator()`, which requires `remote_control_service`. The supervisor strips remote-control credentials from the worker. | PR #267 |
| L4 | Production code never calls `accept_review`. Reviewed children cannot start until the protected host delivers the detached signature. | Host composition, not a missing HTTP route |
| L5 | Unattended merge stays at `awaiting_protected_merge` until the App canary and `IntegrationScope.automatic` enrollment succeed. | PRs #258/#264 plus live evidence |

Local development routing on `main` already copies an eligible loopback Ollama
adapter into a `local_only` development router. The first-cycle break is the
application-mode check in planning and standing start, not a missing local
coding adapter.

This audit did not duplicate #265, #266 or #267.

## Priority 3 — Cross-PR compatibility

Inspected in isolated detached worktrees. No branch owned by another agent
was modified.

### File overlap

| Pair | Overlapping paths |
| --- | --- |
| #265 ∩ #267 | `apps/api/app/development_agent/standing_start.py` |
| #266 ∩ #267 | `dispatch.py`, `standing_start.py`, `operating_development.py`, `operating_standing.py` |
| #258 ∩ #267 | `docs/routine-operation.md` |
| #258 ∩ #265/#266 | none of the App-review implementation files |

### Semantic reconciliation

`standing_start._eligible` currently diverges:

- `main` and #267 still require `model_execution_mode == "local_only"` and
  `worker.settings.provider == "local"`.
- #265 replaces the mode check with `installed_execution_allowed(settings)`.
- #266 keeps that helper and also admits `provider == "verified"` when
  `remote_coding_bindings` and verified cloud execution are present.
- #267 replaces `auth.operator(sponsor)` with `auth.standing_sponsor(sponsor)`.
- #265 and #266 still call `auth.operator(sponsor)`.

A clean `git merge-tree` of #266 with #267 produced a tree that kept both
`installed_execution_allowed` and `standing_sponsor`. That automatic merge is
necessary and still incomplete: #266's remote standing path must use
`standing_sponsor` after #267 lands, and #267's `local_only` gate must not
overwrite #265/#266's verified-free local path.

Policy source digests also diverge:

- `main` and #266 list `operating_development.py`, `operating_standing.py`,
  `autonomous_worker/__main__.py`, `development_agent/native_queue.py` and
  `development_agent/standing_start.py` directly.
- #267 moves those identities into `WORKER_VERIFICATION_SOURCES` and adds
  protected-worker sources.
- #266 adds `provider_configuration/standing.py` and
  `provider_configuration/native_qualification.py`.
- The automatic #266+#267 tree kept both the worker-verification sources and
  the new standing qualification sources.

Any accepted combination changes development and scheduler policy digests.
Reconcile in-flight work under the original policy. Do not rewrite saved
bindings.

`docs/routine-operation.md` needs a manual reading after #258 and #267:
#258 documents App-review withdrawal; #267 documents the protected worker
launcher and keeps draft publication on a separate `InstalledWorker` path.
#267's `standing_sponsor` currently refuses enrolled `draft_publication`.

### Recommended integration order

1. Finish independent review of #265. It is the smallest local-mode repair
   and is the base of #266.
2. Repair and independently review #266 on top of the accepted #265 head.
   Current #266 CI is failing; see below.
3. Finish Codex's #267 review findings, hosted CI and owner acceptance.
   Do not combine #267 with #265/#266 until those heads are accepted.
4. Reconcile the accepted cloud tree with the accepted protected-worker tree
   in a dedicated integration branch. Recheck `standing_start.py`,
   `dispatch.py`, `operating_development.py`, `operating_standing.py`,
   policy source digests, and `docs/routine-operation.md`. Repeat tests, CI
   and independent review on the combined tree.
5. Keep #258/#264 independent of the cloud/worker stack except for the
   `routine-operation.md` reading. Rebase #258 onto the accepted `main`
   before App-mode enrollment.

Do not merge #267 into the cloud branches, or the reverse, without Codex
coordination.

### Hosted CI snapshot for the overlapping drafts

- PR #265 at `17a5252d`: all eleven Actions jobs succeeded. Codex review of
  that head reported no major issues. Independent owner acceptance is still
  required. `Workers Builds` failed.
- PR #266 at `0e7ad2ab`: `backend-tests-system` failed
  `test_revocation_during_provider_health_prevents_inference_post[worker_authority]`
  because a `SimpleNamespace` limits fixture lacks `coding_qualification_sha256`.
  `backend-tests-models` failed
  `test_production_executor_refuses_even_an_enabled_injected_router` because
  the probe settings lack `provider`. Parallel CI repair owns these failures.
- PR #267 at `92126860`: `backend-tests-autonomy` failed
  `test_signed_receipt_round_trip_over_windows_message_pipe[scheduled_development]`
  with `OSError: Protected verification channel unavailable`. Other jobs were
  still running or already successful at inspection. Codex owns this PR.
  Independent review of this head still lists open P1/P2 findings.

## Priority 4 — Unattended intelligence reliability

On `main`, the inspected failure paths fail closed, keep the paid ceiling at
zero, and persist durable pause or refusal codes.

| Scenario | Observed behavior | Charge risk |
| --- | --- | --- |
| Cloud quota exhausted | Hard 402/429 becomes `QuotaExhaustedError`; worker pauses `FREE_CAPACITY_UNAVAILABLE`; development records a durable provider failure | No paid fallback; `paid_fallback` is rejected at settings validation |
| Provider temporarily unavailable | Bounded retry only when `retryable`; Groq post-reserve errors are non-retryable | Extra free-tier calls stay inside request budgets |
| Qualification expired | Planner/coder dispatch refuses stale 30-day profiles or expired allowances before I/O | No dispatch |
| Inference timeout | Worker `MODEL_EXECUTION_TIMEOUT`; development `DEVELOPMENT_PROVIDER_TIMEOUT`; cost-capped ambiguous attempts do not retry or fall back | Fail closed after an ambiguous attempt |
| Invalid structured output | Router does not fall back on malformed responses; scheduled planning allows zero repair calls; other worker paths allow one bounded repair | At most one extra local/free call when repair is enabled |
| Worker restart | Persisted results finalize without recall; uncertain development dispatch refuses replay; correction-policy worker dispatch is not repeated | Local pre-result replay without `correction_policy` is existing tested behavior |
| No eligible model | Scheduler defers `SCHEDULED_PLANNING_UNAVAILABLE`; worker pauses with zero requests | No HTTP when no route is eligible |

No demonstrated paid-path, silent fallback, or missing fail-closed recovery
was found on `main`. This audit did not change routing or qualification code.

## Priority 5 — Unattended operating authority

Already supported, narrowly, after one-time enrollment:

- Standing policy issue, grant issuance/renewal, and reviewed-child lineage
- Installed controller `attest_pending` readback
- Separate `integrate_once` / `rollout_once` jobs
- Low-risk routine merge only after `IntegrationScope.automatic` enrollment

Intentional recurring or high-risk owner/host interactions:

- Standing enrollment and revocation
- Detached reviewer signature for each eligible child
- Installation attestation
- Moderate-risk hold and high-risk owner acceptance
- GitHub App canary and production ruleset enrollment
- Hyper-V maintenance and settlement guards
- Emergency stop, expiry and base change

Implementation defects on `main` that prevent legitimate unattended standing
development are L2 and L3. PR #267 is the owned repair. It does not grant
publication, merge, signing or VM authority. Its current head still refuses
draft publication on the supervisor launcher, which matches the documented
separation of publication custody.

This audit does not widen standing authority, add HTTP signing, or bypass
review, revocation, containment or credential separation.

## Priority 6 — Reliability campaign readiness

The existing seven-day machinery is sufficient for the documented campaign
model. Do not build a replacement monitor.

Automated gate:

- Supervisor ledger `reliability.json`
- `scripts/permanent-host-acceptance.py --reliability-runtime-home`
- PASS requires a heartbeat on each UTC day of the window, at least one
  supervisor start, and zero `supervisor.failed` / `process.terminationFailure`

That gate meaningfully measures runtime availability and unconfirmed
termination. It does not by itself score task throughput, development
results, validation/integration outcomes, financial usage or manual
intervention frequency. Those remain durable SQLite/API/audit/CI/host
receipts plus the daily operator snapshots already required by
`docs/handoffs/permanent-host-activation-20261223.md`.

Observations that are procedure or naming, not campaign blockers:

- `worker.livenessRecovery` is recorded when a restart is triggered, not when
  recovery succeeds.
- `--reliability-runtime-home` PASS is Criterion A runtime evidence only.
- The seven-day timer starts only after physical boot, recovery, a genuine
  autonomous draft, and scheduler continuation.

## Remaining blockers

Repository-side, owned elsewhere:

- Accept or repair #265, then #266, without weakening zero-cost or local
  qualification gates.
- Codex completes #267 review findings and the failed autonomy shard.
- After those heads are accepted, reconcile the overlapping standing,
  dispatch, digest and routine-operation paths.

Live host, owner or external evidence:

- Permanent-host activation, installed-worker launch, `accept_review`
  producer, integrator/rollout jobs
- App-review canary: destination parameter readback, numeric rule-suite
  denials, successful two-App merge, withdrawal lifecycle, signed canary
- Production ruleset enrollment and owner acceptance
- Independent Codex review of exact heads
- Seven-day campaign only after the first accepted autonomous cycle

Stop condition: remaining work depends on those owned PRs, live host
activation, owner authorization, external review, or unavailable canary
evidence.
