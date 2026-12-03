# CI evidence checkpoint

## December 3 follow-up — hosted result and deterministic fixture repair

Exact CI184 head02b3f1e, run47134315676, passed all11jobs. Measured pytest seconds:
runtime3856/autonomy1558/models2124/system3032; longest31.6% below recorded5638-second
baseline, subject to runner/fixture variance. PR184 body now carries actual results.

Integration185 head0023fdc run47143460304 passed9 independent jobs; system and its
aggregate failed. Only failed case: inference-capacity preflight timeout variant.
Log shows preflight-entry event never reached; test used50ms acquisition wait.
Unmodified2cases pass locally1.03s. Forced100ms SQLite/thread acquisition reproduces
the same entry failure in both variants. Test-specific5-second acquisition window
now retains forced delay, actual20ms provider timeout/cancellation, quarantine and
bounded cleanup. Full22inference-capacity tests pass5.46s. No production deadline,
coverage, retry or quarantine policy changed. Hosted follow-up evidence still pending.

## December 3, 2026 — measured backend shard rebalance

The successful [baseline run 46946150430](https://github.com/DrewDiStefano11/jarvis-agent-ecosystem/actions/runs/46946150430)
recorded serial pytest step durations of 334 seconds (runtime), 446 seconds
(autonomy), 401 seconds (models), and 5,638 seconds (system). The system step was
the dominant completed-job bottleneck; these are hosted step measurements, not
whole-workflow durations. Current #178/#179 snapshots had nine successful jobs
and their system shard still running, with no completed failures.

On base main `765a49750d6eb4c8fe57e163bda9294ed30d4978`, move complete existing
files from system to the three lighter shards:

- Runtime: `test_workspace_creation_service.py`.
- Autonomy: `test_git_applied_source.py`, `test_git_commit_authorization.py`,
  `test_git_commit_runner.py`.
- Models: `test_development_dispatch.py`, `test_git_commit_execution.py`,
  `test_development_execution.py`, `test_development_agent.py`.

Summing the baseline file timings after these moves gives projected test-time
loads of 2,147.85, 1,542.92, 1,488.79 and 1,512.50 seconds, respectively. These
are balancing estimates, not measured post-change job times or a demonstrated
speedup. File-level sums omit setup, collection, teardown and runner variation;
newer source and interactions between fixture/process workloads can change timing.
Record actual complete hosted runs after publication before claiming improvement.

All four existing shard names, serial per-shard execution, exact full-collection
union verification, per-test and inactivity guards, Windows/Linux checks, browser
acceptance and security/integrity gates remain. Unaffected file order is retained;
no test, gate or required check is removed. Linux backend Git and runtime-browser
jobs gain the same pyproject-keyed pip download cache already used by Windows
backend jobs; editable installation still runs on every job. Cache benefit is
unmeasured. Triggers, cancellation, runner sizes, billing and activation stay unchanged.

Fresh local validation on base `765a497` plus these three-file edits: 37 CI regression
tests passed in 12.15 seconds; `scripts/backend_ci.py check` collected all 4,275
tests in 10.78 seconds (command exit 0); backend/scripts Ruff lint and format checks
passed (615 files). Semantic workflow comparison confirmed only the two cache
settings changed; exact assignment comparison confirmed the same test-file union
and unaffected order. This is collection coverage, not a fresh full-suite pass.
Artifacts: `%TEMP%/jarvis-dec3-ci-shards.xml` and
`%TEMP%/jarvis-dec3-ci-collection`. Independent actual-diff review found no actionable
findings and verified the eight file moves and unchanged gates. Frontend source tree
`3c31418c11cafc1cb1025b90c1ea990411308ceb` exactly matches this morning's #171
validation: retain its typecheck, ESLint, 277 Vitest and build evidence; no new
frontend run is claimed for this CI-only change. The separate capacity branch's
278-test result belongs to a different frontend tree. Hosted post-change validation
remains required; the baseline is retained historical evidence.

October 6 sharded-CI reconciliation: main
`05d7628b15b7665927584a7349ac3c1af9cf247c` includes merged #82 and #73.
The merge is conflict-free; added CI-adapter tests are explicitly assigned to the
models shard. Complete collection coverage passes for 1,686 cases, and blank
SQLite upgrade/downgrade/re-upgrade passes. Focused CI/self-improvement/correction
recovery passes 107 tests (45.90s). API/scripts Ruff and frontend typecheck/ESLint/
104 tests/build pass. Old monolithic backend runs are superseded. Require fresh
exact-head sharded CI and review; current user instruction prohibits automatic
merging. Root CLI documentation repairs and evidence bounds remain intact.

PR #72 is reconciled with merged #69/main
`9d5eab1c5e169f7c99f3cf1e9e2ecafa3a725fdf`. Combined evidence/verifier/worker/
migration integration passes 210 tests (124.49 seconds), plus all 19 CI-adapter
regressions (2.26 seconds), with Ruff clean. Frontend typecheck/ESLint/104 tests
and production build pass. The
original `c3ba136` exact-head review was clean and frontend/browser/integrity passed.
Its backend job exceeded the one-hour limit while continuing through roughly 93%
of the suite; logs show progress without an assertion failure. No timeout or retry
budget has been raised. Fresh exact-head CI/review follow reconciliation; the
earlier full backend checkpoint of 1,460 passed/two existing skips remains history.

Independent branch `codex/ci-evidence` starts at freshly inspected main
`ee0dd09bf1825ab635e7a61d8fe2ae192f6e0444`. Other sessions' branches are untouched.
PR #69's review repairs are pushed at `47ce8d4`; remote PR #70's next review repairs
are in progress. Durable improvement backlog PR #71 is pushed at `808bc03` with a
clean exact-head review. Its backend job did not acquire a runner and was rerun.

## Implemented vertical slice

An operator-exported bounded GitHub Actions run can enter native Improvement Lab
analysis through existing CLI `--evidence ci_run:alias:path`. Native DTOs discard
step/command/URL text. Recorded successful, failed, timed-out and startup-failed
jobs become numeric observations. Cancelled/skipped/neutral/action-required/stale
or pending jobs remain unmeasured; absence of jobs cannot claim success. CI heads
must match the requested baseline SHA. Job identity/clock/status and scan bounds
are validated. No external integration or GitHub mutation runs inside Jarvis.

CI outcomes lack frozen historical test suite/policy/configuration definitions, so
provenance remains incomplete and proposals remain evidence gathering. Native
deterministic proposals explicitly request cause/suite evidence rather than guessing
startup fixes or claiming a regression. The evaluator digest covers both the adapter
and its native input contract. No execution approval, migration or dependency.

## Validation and next action

October 6 review repairs: the CI example uses the repository-root wrapper
`python scripts/jarvis_self_improve.py`; the canonical artifact inventory includes
`ci_run`. The wrapper's `analyze --help` succeeds from the repository root.
All 19 adapter regressions, API/scripts Ruff and frontend typecheck/ESLint/104
tests/build pass. These repairs change documentation only; prior backend
integration evidence remains applicable. Request fresh exact-head review and CI.

- Full backend: 1,460 passed, two existing skips. Windows runner wall-clock timing
  includes a long session interruption; it is not a runtime performance measure.
- Ninety focused CI/native self-improvement tests pass, including real temporary
  SQLite migrations and CLI persistence. An actual bounded GH export validates.
- API/scripts Ruff, frontend typecheck/ESLint/104 Vitest tests/build and diff
  integrity pass. Single migration head remains `20260907_11`.
- Publish a coherent commit and PR, then record exact-head CI/review in PR comments.
  No root cause, regression attribution or software repair is inferred from job
  status alone. Continue priority review repairs while external gates run.

Preserve the original adaptive preparation; merged
coordinator now exists, but independent node verification/correction/replanning
still needs a complete real execution vertical slice.

## 2026-10-06 reconciliation after backlog and Mission Control merges

Main `91085847c19a6b96de43231c2102353732961149` includes merged #71.
Resolve the API-contract documentation conflict by retaining both bounded CI
provenance/import contracts and native backlog selection/read contracts. Keep
main's backlog models-shard registration and this PR's CI-evidence registration;
complete test collection verifies every test file is assigned exactly once.
Preserve imported Mission Control shell, approvals and runtime-history behavior.
Fresh validation and independent exact-head review are recorded in PR comments.
Stop during hosted CI; do not merge automatically. #71 and #73 are already merged.

Validation for this reconciliation: 152 focused backend tests passed; complete
1,717-test collection, Ruff and formatting pass. Frontend typecheck, ESLint,
144 Vitest tests and production build pass. No schema or migration change.
