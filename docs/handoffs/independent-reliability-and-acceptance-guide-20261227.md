# Reliability and seven-day operational acceptance

Gemini research from 2026-12-27, checked against main `c48c9e14`, the [supervisor acceptance candidate](https://github.com/DrewDiStefano11/jarvis-agent-ecosystem/pull/277) and [operational views](https://github.com/DrewDiStefano11/jarvis-agent-ecosystem/pull/274) on December 29. These are acceptance criteria and evidence sources. The checklist does not attest that a live host passed.

## Establish a defensible start

Use the existing [release acceptance sequence](../operating-release-acceptance.md) and [permanent host procedure](../permanent-host-acceptance.md). Keep the existing healthy installation in place until the exact release, backup, isolated migration, trust measurements, authority and maintenance window are approved. The operating sequence requires genuine development, a draft, scheduler continuation and an authorized recovery drill before starting the timer. Record any remaining blockers separately.

Record the actual start in UTC with an explicit offset, installed main and tree, startup and policy digests, supervisor runtime home, baseline ledger, enabled routes and valid authority windows. Keep identifiers and time ranges in a protected record. Exclude raw prompts, credentials and unredacted local logs. Preserve the original start independently of the ledger.

The rolling view counts UTC dates with evidence. Seven dates can pass in much less than 168 hours. On an installation that includes #277, use the actual start receipt to assess elapsed time. The following PowerShell assumes the measured Python executable, verified runtime home and recorded start are already available in those variables.

```powershell
& $python scripts/permanent-host-acceptance.py --reliability-runtime-home $runtimeHome --campaign-start $recordedStart
```

Inspect the new run's `acceptance.json` and `acceptance.md` under `.local/permanent-host-acceptance`. Require the reliability check to pass in `elapsed_campaign` mode with `minimumElapsed` true, at least 604800 elapsed seconds and coverage of **every** touched UTC date. At exactly 168 hours the interval touches eight dates. A later report may touch more. Do not approximate the original interval with a rolling eight-day count. If the installed version lacks the option, retain the ledger and report the check as pending.

Compare heartbeat days, activity, backups, gaps, process starts, startup failures, exits and recoveries with timestamped logs. A backup is insufficient heartbeat evidence. Partial first and last dates can include activity outside the interval. Reconcile it before sign-off. Missing coverage, a reset ledger, unexplained time jumps or ambiguous incidents require investigation. A day with one heartbeat does not prove continuous uptime.

## Daily observation

Read the existing System, Evolution and Home views. Record the observation time, whether the data loaded, which worker is actually active, and the latest queue, capacity and blocker evidence. Distinguish an installed or configured model from a qualified, approved and currently dispatchable route. Do not infer a zero from unavailable data, a complete inventory from a page of records, or a completed task from a review request.

Follow one real work item by durable IDs through analysis, proposal, selected task, run, child, source, validation, commit, draft, review, merge, rollout and resulting observation. Mark absent stages as absent. Retain exact policy and source revisions. Record direct user work independently of scheduled improvement. Count manual interventions, their reasons and which grants they affected. Administrative repair work, sample data and intercepted tests do not count as autonomous output.

## Failure and recovery checks

Exercise faults only in an authorized disposable setup or an approved maintenance window. The signals below are the checks to perform. For implementation details see [worker operation](../autonomous-worker.md), [protected execution](../protected-worker-launch.md), [validation](../development-validation.md) and [integration](../routine-operation.md).

| Condition | Evidence to retain and safe response |
| --- | --- |
| Provider quota exhaustion | Read the applicable account, request and token windows. Preserve a rate limit and the retry boundary. Refuse any fallback lacking its own authority and capacity. |
| Provider outage or lost response | Compare reservation, dispatch and settlement. Hold an ambiguous send. Reconcile it before any separately permitted retry. |
| Qualification expiry | Verify the exact account, profile, model, suite, role and expiry again. An installed model or past pass alone cannot continue work. |
| Invalid output | Retain a redacted rejection and the attempt count. No partial response may become an approved edit, success or fresh qualification. |
| Worker termination | Check child ownership, registration and recovery time. Confirm the original task identity, lease disposition and absence of duplicate effects. |
| Planning interruption | Compare the persisted run and checkpoint with the billing ledger. Establish whether any request was sent before resuming. |
| Coding interruption | Identify the proposal, approved paths, source hash and cursor. Stop if current source or intent differs. |
| Lost lease | Verify denial of further effects. A later task lease cannot extend an older runtime grant or frozen guest deadline. |
| Interrupted validation | Require authenticated receipts, independent stop, cleanup and media readback. Journal preparation alone is insufficient. |
| Publication failure | Reconcile the exact branch, commit and PR number against the durable operation. Preserve uncertainty after a lost push, creation or revision reply. |
| Review withdrawal | Check the most recent approval, author, scope, signature and freshness at each effect. Stop on revocation even if a check is still green. |
| Failed integration | Record expected head and destination, protection, exact check sources and request result. Re-read refs and merge parents before deciding whether anything landed. |
| Application restart | Verify supervisor and child continuity, stale ownership cleanup, original request IDs, one effect and bounded recovery. Count the interruption. |
| Windows reboot | Obtain a maintenance window. Verify service ownership and pre-sign-in availability separately from user logon. Do not reboot unattended during an active session. |
| Changed policy | Compare the enrolled policy, executable, profile and source digests. Reject stale authority. Preserve history and enroll a replacement only when authorized. |

## Validation feasibility

The [publication plan](../../apps/api/app/development_validation/planner.py) requires backend Ruff, full backend tests, frontend typecheck, lint, tests and build, repository integrity and migrations. Browser acceptance can also apply. A targeted iteration test cannot replace these gates. The [guest image](../guest-validation-evidence.md) must support the exact commands and their inputs. A backend-only guest cannot carry the full publication plan.

Compare each command and startup time with the shortest applicable bound, including the source lease, runtime grant, native admission, independent stop and settlement reserves. A catalog timeout limits each command. The original grant can expire sooner. A later renewal does not retroactively extend a boot deadline. If the full gate cannot finish, hold admission and resolve the execution design. Do not claim a pass from an inert image, a deferred journal, an intercepted provider or the hosted CI matrix.

## Evidence required at close

| Claim | Minimum independent evidence |
| --- | --- |
| Service availability | Elapsed-window report, logs for all gaps, actual startup ownership, recovery times and backup restore evidence |
| Conversation and user work | One genuine supported request, correct route disclosure and durable output verified against the request |
| Discovery | Current baseline, complete applicable inputs and a genuine eligible proposal |
| Qualified planning | Approved role and account, useful bounded recommendations, settlement and actionable review |
| Autonomous implementation | Independently reviewed child, isolated source, substantive model-generated change and no manual substitution |
| Protected validation | All exact required gate receipts, effective expiry checks, independent cleanup and commit evidence |
| Independent review | Separate planning decision, code review and current attributed PR review with exact scope |
| Automated integration | Publisher identity and draft, exact CI, governance, accepted protection and verified final merge parents and tree. Track a manual merge separately. |
| Continuation | Released capacity and a later distinct selection after the earlier outcome, with no replay |
| Recovery | Authorized failure and recovery evidence, including reboot or pre-sign-in proof where required |
| Financial limit | Account billing state and capacity before and after, complete usage and discrepancy resolution with zero additional spend |
| Owner involvement | List each manual intervention and separate routine steps from one-time enrollment, account authentication and high-risk acceptance |

Report each claim separately. A passing reliability window alone establishes neither independent development nor a release.
