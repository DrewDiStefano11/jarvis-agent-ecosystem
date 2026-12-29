# Backend CI scalability

Backend CI runs four **serial pytest processes on independent Windows runners**.
Ruff/collection, blank-database migrations, and each shard run as separate jobs.
The existing required `backend` check aggregates their outcomes and verifies
that the exact union of collected node IDs equals full-suite collection once.
The fixed four-shard matrix uses `fail-fast: false`. Automatic updates to the
same PR cancel its superseded automatic run. Re-running an older revision
uses a separate concurrency group and leaves current PR validation in place.
Pushes to `main` and tags and manually dispatched runs keep independent
evidence. For a feature branch without a PR, use the workflow's manual
dispatch when hosted validation is needed.

## Reproduce locally

Native Git fixtures resolve the real executable behind Windows launchers for
UCRT64, MINGW64, MINGW32 and ARM64 installations. Git for Windows 2.56 moved
the x64 native image to `ucrt64/bin/git.exe`; fixture discovery must not assume
`mingw64` exists. Tests still hash and pin the selected image and exercise owned
process execution; the launcher is never substituted for native-image validation.
The production path admission recognizes those same four native families while
retaining operator configuration, content hashing, immutable image execution and
wrapper rejection. A discovered test image alone never grants execution authority.

Install the Python 3.12 backend dev dependencies, then run from the repository root:

```powershell
python -m pip install -e './apps/api[dev]'
python -m ruff format apps/api scripts --check
python -m ruff check apps/api scripts
python scripts/backend_ci.py check
python scripts/backend_ci.py migrations
python scripts/backend_ci.py runtime
python scripts/backend_ci.py autonomy
python scripts/backend_ci.py models
python scripts/backend_ci.py system
```

`--artifacts PATH` selects an evidence directory; the default is the ignored
`.local/backend-ci/COMMAND`. Every pytest/migration invocation uses a fresh
temporary directory. No database, migration state, or application state is cached
or uploaded. `setup-python` caches only pip data keyed by `apps/api/pyproject.toml`.
Ordinary `python -m pytest` remains available without the CI watchdog policy.

## Coverage and rebalancing

`scripts/backend_ci_shards.json` lists every backend test file exactly once.
All commands reject unassigned, duplicate, stale, or empty assignments. The
`check` command collects the whole API tree using pytest's actual configuration
and rejects files absent from the manifest. Each shard verifies its actual
collected files, and the aggregate compares the complete node-ID sets (including
parametrized cases) from uploaded `collected.json` artifacts.

To reproduce aggregate validation, put the full-collection evidence in
`backend-collection/` and the four shard evidence directories in
`backend-runtime/`, `backend-autonomy/`, `backend-models/`, `backend-system/`,
then run `python scripts/backend_ci.py verify --artifacts PARENT`.

The labels identify stable entry points, not exclusive domain categories.
Assignments used longest-file-first balancing of measured setup/call/teardown
time, with large files spread across runners. Keep all files enabled; add new
files explicitly to a shard, and use `timings.json` to rebalance as the suite grows.
The guard fails if a newly added file has no assignment.

## Slow tests and hang policy

Hosted pytest runner receipts include the repository/run/attempt identifiers,
event revision, actual clean checkout revision and checkout tree digest when
those measurements are available. Pull request workflows also record the
candidate head separately from the merge checkout. The final runner receipt
records the SHA-256 of the flushed progress file. Offline diagnosis verifies
that digest before combining hosted source provenance with pytest evidence.
Verify the resulting provenance against the
authenticated workflow record before reusing a hosted result. Source evidence
is omitted when the checkout evidence differs between start and finish, the
working tree is dirty, or metadata is unavailable.
[GitHub pull request workflow revisions](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#pull_request)

Each shard prints verbose test IDs and the slowest 50 pytest phases. Evidence
includes `pytest.log`, `progress.jsonl` (flushed before setup/call/teardown and
after each phase), `timings.json` (file totals and slowest complete tests),
`collected.json`, command outcome JSON, and JUnit XML. On failure inspect the last
phase record and the stack dump in `pytest.log`. A `sessionfinish` record followed
by a command timeout distinguishes interpreter/process shutdown from an active
test. Successful runs report setup + call + teardown totals per file.

### Diagnose saved shard evidence

```powershell
python scripts/backend_ci.py diagnose --artifacts PATH_TO_ONE_SHARD
```

Use artifacts from the same invocation. The command reads only `pytest.json` and
`progress.jsonl` and emits one JSON object. It counts reported failures and lists
up to 32 failing setup, call, or teardown phases with their test IDs. It labels
runner inactivity only when the command outcome explicitly records it, and indicates
when inactivity occurred after `sessionfinish`. A hard pytest exit without a
session record leaves incomplete evidence. The report does not infer an individual
test timeout, a fixture defect, or a product defect from the available phase data.

Per-test pass, skip, and fail counts require a consistent completed test execution.
The plugin records xfail outcomes as skips. Collection reports no executed tests,
and incomplete, inconsistent, or abnormal results carry no passing counts. The
command exits with 0 only for a complete passing execution and with 1 for other
diagnoses. It does not run tests, inspect raw logs, or modify the artifacts.

CI uses `pytest-timeout`'s portable thread method with a conservative **300-second
whole-test bound**, including fixtures. It dumps all thread stacks and exits the
pytest process when exceeded. It does not interrupt a SQLite transaction and then
continue testing against that state. Hard exit can prevent teardown and JUnit
completion; partial progress/log files survive. The parent command tracks its own
descendants and terminates tracked survivors on exit, and discards temporary
databases. Regression tests exercise setup, call, teardown, command deadlines,
child cleanup, and durable partial evidence on Windows.

A legitimately slower integration test may use `@pytest.mark.timeout(600)` with
an adjacent explanation and measured evidence. Do not disable timeouts or add
exceptions to conceal hangs. No existing test needed an exception. The command
deadline is 25 minutes (also covers collection and interpreter shutdown), with a
30-minute shard job limit allowing setup and evidence upload. Static and migration
jobs have 10-minute limits; the aggregate has a 2-minute limit.

The migration command preserves upgrade head, current, history, downgrade
`20260729_04`, and re-upgrade head. Each phase has a separate log, measured duration,
and 120-second subprocess deadline. The first nonzero exit stops the gate. The
absolute SQLite path is validated through SQLAlchemy before execution.

See [pytest-timeout's termination contract](https://github.com/pytest-dev/pytest-timeout)
for why a hard timeout can leave JUnit incomplete.

## Evidence from October 6, 2026

The initial fetched base was `9d5eab1`; the implementation refreshed to
`1ee7a3c` after replanning and research-policy merges. The initial suite collected
1,527 cases in 4.41s and completed locally on Windows/Python 3.12 in **837.22s**:
1,525 passed, 2 existing environment skips (unconfigured local model and unavailable
file symlink privileges; junction coverage still ran). A separate profile of the
four newly merged files passed 107 cases in 50.57s. The initial PR collection includes
**1,661 cases**, including 27 new CI-tool regression cases.

The previous hosted [successful backend job](https://github.com/DrewDiStefano11/jarvis-agent-ecosystem/actions/runs/37056517399/job/111002448819)
took 42m21s overall, with pytest running 41m27s (1,296 passed, 1 skipped in the
test summary). An available older failing job spent 45m41s in pytest and reported
ordinary assertion/path failures, not a watchdog stack trace. Recent failing-job
log endpoints returned 404, so no claim of a diagnosed historical hang is made.
The [confirmed timeout job](https://github.com/DrewDiStefano11/jarvis-agent-ecosystem/actions/runs/37460259639/job/112257886993)
ran for 60m13s; GitHub annotated that it exceeded the 1h limit. Its log shows
pytest from 12:01:58 to 13:01:18 UTC, with continuing dot progress toward roughly
93% and no reported assertion failure. The blank migration phase had completed
before pytest started. This is evidence of accumulated suite cost, not a proven
individual hung test. All eight active jobs inspected had completed migrations
in 5–9s and were in pytest.

Before restructuring, the unchanged migration path took 4.61s locally
(upgrade 1.41s, current 0.86s, history 0.38s, downgrade 0.94s, re-upgrade 1.03s).
No pathological migration, lock, or unbounded transform was reproduced; migration
code and downgrade safety remain unchanged. The separate gate now makes a future
slow phase immediately visible and bounded.

Measured local validation of the initial shard selection (four independent processes,
each with fresh temp paths on the same Windows machine):

| Check | Collected cases | Measured execution |
| --- | ---: | ---: |
| Ruff | — | 0.22s |
| Full collection and coverage | 1661 | 4.19s |
| Migrations, sum of five subprocesses | — | 5.13s |
| runtime | 503 | 270.00s |
| autonomy | 387 | 266.02s |
| models | 467 | 257.62s |
| system | 304 | 249.97s |

Local concurrent timings include contention on one machine; they are not hosted
runner measurements or an overall hosted gating claim. The PR records actual
hosted per-job and gating timings once exact-head CI finishes.

The largest baseline files were diagnostics (131.21s), coordination (116.54s),
independent verification (69.89s), autonomous worker (61.51s), identity/RBAC
(56.66s), diagnostics reports (55.04s), and persistence (48.77s). The slowest call
was diagnostics CLI/report at 21.49s, followed by the fake-provider live probe at
15.69s. Review of sleeps/polling found bounded synchronization, fake-provider
timeout exercises, process cleanup, and repeated isolated migration/application
setup. No test assertions, recovery windows, production transactions, migrations,
or provider behavior were weakened for speed; no xdist was introduced.

The first hosted PR run exposed a Windows cleanup failure after successful test
sessions: waiting on recorded, exited descendant PIDs could encounter a recycled
protected process. Cleanup now checks process creation identity and waits only
for descendants it terminated. Six additional regression cases cover retired
PIDs, cleanup deadlines, and preservation of real permission failures. Updated
collection includes 1,667 cases and 33 CI-tool regression cases.

The first hosted run measured pytest session times of 657.67s (runtime),
986.16s (autonomy), 620.69s (models), and 1252.03s (system). Only system's
job passed: runtime/models failed in cleanup after passing tests, and autonomy
reported three failures in the new watchdog regression harness. The harness now
uses an explicit temporary pytest config/root to handle C: temp files with a D:
checkout. Application assertions remain unchanged. The final assignments use
these hosted file totals, spreading office, identity/RBAC, persistence, and
correction costs across independent runners. Local and exact-head hosted
validation are repeated after this rebalance; PR evidence records final timings.


## Hosted timing reconciliation after Mission Control rebases

Run [37498110186](https://github.com/DrewDiStefano11/jarvis-agent-ecosystem/actions/runs/37498110186) on exact feature head `3f1a84980f113a3c20f6fe8726bcc4cfab932537` exposed two distinct issues in the inherited sharded checks:

- Runtime stopped at the 300-second per-test watchdog in `test_operator_control_blocks_correction_dispatch[stop]`. That async test directly awaited the simulator from the pytest loop while TestClient's lifespan dispatcher owned its event loop. The test now invokes the real emergency-stop HTTP route through TestClient and verifies HTTP 200 before retaining its worker refusal and no-extra-dispatch assertions. Production code and stop authority are unchanged. The standalone old test passed locally; the hosted cross-loop timeout is the failure evidence.
- Models reached the 1,500-second process watchdog with passing progress at 54%. Flushed phase records show all 32 admission tests took 481.96 seconds and the first 75 of 84 independent-verification tests took 411.28 seconds. Autonomy completed in about 808 test seconds and system in about 675. Admission now belongs to autonomy and independent verification to system. This balances measured file costs while keeping serial execution, exact collected-test union, all tests, and both timeout limits intact.

Fresh exact-head hosted checks are required to establish merge readiness. These estimates do not guarantee runner timing: admission puts autonomy near 1,290 seconds, so inspect the next completed timings at a natural checkpoint. Old monolithic backend runs are not authoritative for reconciled feature heads.

## Doctor test socket isolation

The scripted `test_supervisor_not_running_is_degraded_not_blocked` scenario now
uses an explicit offline TCP probe, like the adjacent diagnostic scenarios. A
live unrelated listener on port 5173 previously made its overall readiness result
blocked even though the test's HTTP provider was deliberately a fixture. This was
reproduced on current main and the workspace-reservation branch. All supervisor
and overall-status assertions remain unchanged; production socket/readiness
behavior is unchanged. No real listener is stopped to satisfy a unit test.


## Inactivity supervision of healthy serial progress

PR #89 workflow `37529237604`, autonomy job `112496470237`, reached 97% with
passing tests when the helper's accumulated 1,500-second command deadline killed
it. Logs show continued pass output through the final seconds and no assertion
failure. This is a CI watchdog infrastructure defect, not a product regression.

The command guard now measures time since the last received process log output.
The existing 1,500-second shard limit and 120-second migration limits are inactivity
windows, not overall runtime budgets. Continuing output resets the window; a
silent/stalled command or interpreter shutdown still fails with 124 and cleans only
its tracked identity-checked descendants. `timed_out` remains compatible; diagnostic
JSON adds `timeout_kind`, `inactivity_timeout_seconds` and `last_output_elapsed`.
Per-test 300-second thread guards, isolated databases, serial execution, test
assertions and exact collected-case coverage remain intact. Output activity cannot
bypass the independent per-test guard.

Backend shard jobs use GitHub's 360-minute platform execution ceiling rather than
a separate 30-minute overall job budget. It is not the hang detector: native
inactivity and per-test supervision govern that. GitHub still imposes its finite
hosted execution limit ([official limits](https://docs.github.com/en/actions/reference/limits)).
A workload exceeding that platform limit requires further decomposition rather than
an unlimited timeout or a silent CI waiver.

Final output drained after process exit also updates the measured output timestamp;
short-lived commands cannot report no output activity when their log contains data.


Backend matrix checkout and artifact upload each have a five-minute step budget;
Python setup has ten minutes and dependency installation fifteen minutes. These
steps do not run the helper watchdog. The serial pytest step retains output
inactivity and per-test supervision, with no extra accumulated-runtime deadline.
GitHub's platform job ceiling remains the outer limit.

## December 29, 2026 throughput baseline

The following medians are from five successful `main` pushes and seven
successful PR runs. Wall time runs from workflow creation to its final update.
Time to first job start is a lower bound on queue delay. Individual jobs can
start later, and the backend aggregate waits for its dependencies. Runner time
is the sum of job durations without platform billing multipliers or rounding.

| Metric | Main median | PR median |
| --- | ---: | ---: |
| Workflow wall time | 70m 23s | 77m 55s |
| Time to first job start | 3s | 20s |
| Slowest Windows backend shard | 69m 49s | 68m 22s |
| Python and pnpm dependency installs, sum across jobs | 2m 58s | 2m 57s |
| Frontend validation | 2m 59s | 2m 40s |
| Runtime and browser validation | 2m 52s | 3m 08s |
| Runner minutes per successful workflow | 206.7 | 213.9 |

The backend aggregate completed last. In the sampled [PR run 52527138930](https://github.com/DrewDiStefano11/jarvis-agent-ecosystem/actions/runs/52527138930),
the first job started after 7m 38s and the slowest shard started after
15m 07s. The slowest shard spent 62m 29s in pytest. The Linux browser job
took 4m 22s, including 1m 48s installing Chromium and its dependencies and
14s building the UI. The Windows frontend build took 22s. The available
job logs show pip and pnpm cache hits on their respective runner platforms.
Cache misses and runner CPU or memory saturation could not be quantified
across the sample. Keep the existing caches, frozen pnpm install, frontend
checks and browser build on their existing platforms.

The timing reports identify real native Git workflows as the largest file
costs. The sampled PR's `test_development_execution.py` publication case alone
took about 16 minutes. The two largest runtime files in
[main run 52438308564](https://github.com/DrewDiStefano11/jarvis-agent-ecosystem/actions/runs/52438308564)
were workspace creation and standing native workflows. Their costs varied
across runs, so the manifest moves three whole files using reported pytest
setup, call and teardown totals across five runs. All four shards still run
serially on Windows. The separate Linux native-Git selections and full
collection and exact-once gates still run.

| Historical run | Observed slowest shard | Projected with new assignments | Projected saving |
| --- | ---: | ---: | ---: |
| PR `52527138930` | 63m 09s | 49m 57s | 13m 12s (20.9%) |
| Main `52438308564` | 70m 07s | 63m 37s | 6m 30s (9.3%) |
| PR `52523463641` | 61m 21s | 51m 47s | 9m 34s (15.6%) |
| PR `52523443182` | 78m 08s | 63m 30s | 14m 38s (18.7%) |
| Main `52428165905` | 71m 22s | 65m 14s | 6m 08s (8.6%) |

These projections transfer only the observed file durations between jobs.
Replaying the observed start times and backend aggregate delay projects
1m 35s to 15m 25s shorter workflow wall time, with a median of 6m 30s.
Sharding alone has essentially the same aggregate runner demand. Real
queue conditions, file timing and Windows runner contention vary, so use
the optimization PR's exact-head hosted run to measure the candidate.

In a snapshot of 70 recent workflow runs, 30 feature-branch push runs had
a matching PR run for the same head and branch. All 30 push runs were
canceled, but 56 jobs reached a step, accumulating about 619 runner minutes.
Four longer runs account for almost all of that time. PR open/update now
provides the validation entry point for feature branches. The workflow
continues to use the default PR events without a target-branch filter and
keeps all existing job and aggregate check names. GitHub's protected-branch
listing identified `main` as the protected branch at the time of the audit.
Preserve push coverage for any future protected branch when configuring it.
Existing feature refs carrying the old trigger may still enqueue push runs
until they incorporate the new workflow.
