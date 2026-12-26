# Contributing to Jarvis Agent Ecosystem

This repository enforces strict operational and governance standards to prevent regressions, insecure operations, and merging incomplete or unsafe AI-generated work.

## Repository Setup

- **Backend:** Python 3.12. Use `pip install -e ".[dev]"` for environment setup.
- **Frontend:** Node.js 22. Use `pnpm install --frozen-lockfile` (pnpm version 11).
- **Branching:** Work exclusively on feature branches.
- **Direct Pushes:** Direct pushes to `main` are prohibited.
- **Merging:** Require the owner's explicit authorization for the exact change or the narrow standing delegation below.

## Branch Hygiene

Contributors and automated agents must adhere to the following branch lifecycle:

- Fetch the latest `main` before starting work.
- Record the exact base SHA prior to making changes.
- Create your feature branch directly from that recorded SHA.
- Re-check the `main` branch state immediately before opening a pull request.
- Rebase your branch when the target base branch materially changes.
- Never claim functional isolation based solely on diffing against an outdated feature branch.
- Always compare the pull request against its actual GitHub base branch.

## Scope Discipline

Changes must remain focused and auditable:

- Address exactly one logical concern per pull request.
- Define explicit allowed and excluded file paths for your work.
- Do not include unrelated formatting changes or drive-by refactoring.
- Do not commit generated artifacts (e.g., build outputs) unless explicitly required by a tooling constraint.
- Do not combine control-plane, filesystem, runtime-supervisor, and frontend changes in a single PR without a documented, specific integration reason.

## Validation Expectations

Use the following validation classes to assess each change. Record applicable
results and any retained evidence under the merge policy below.

- **Formatting:** Backend and frontend formatters must pass.
- **Lint/Static Checks:** Static analysis, type checking, and linting must pass cleanly.
- **Backend Tests:** Pytest suites must pass using an isolated temporary database.
- **Frontend Tests:** Vitest suites must pass.
- **Production Build:** The application must compile successfully.
- **Blank-Database Migration:** Alembic migrations must apply cleanly to a completely empty database schema.
- **Feature-Specific Jobs:** Run any additional validation tools designated for your modified domains.
- **Windows-Specific Validation:** Mandatory when modifying process launching, termination, or filesystem behaviors, as path handling and process control differ significantly across OS boundaries.

## Security-Sensitive Changes

Elevated scrutiny is required for changes touching the following domains. Any modifications in these areas must be explicitly called out in the pull request:

- Filesystem operations (read, write, delete, path traversal).
- Process launching and termination (PID tracking, child process management).
- Shell execution and subprocess wrappers.
- Handling of secrets and credentials.
- Human-in-the-loop approvals and authorization gates.
- Repository governance and review requirements.
- Tool adapters and external integrations.
- Model context generation and payload handling.
- Authentication mechanisms.
- Database migrations and schema changes.
- Concurrency and idempotency boundaries.
- Transactional outbox and domain event publication.

## Merge Policy

Drew may authorize a merge after independent review and either a successful
hosted run or equivalent local validation. A full hosted rerun is optional when
the local evidence covers the relevant risks. Keep CI jobs enabled and follow
all enforced branch rules. This policy supersedes older handoff instructions
that require every hosted job to finish before a merge.

1. Record the PR, base SHA, head SHA and candidate tree. Inspect the actual
   diff and changed files against the proposed base. Document the affected
   validation classes from the section above.
2. Record the commands, environment, outcomes and evidence locations. For the
   local path, reproduce each reported failure with a focused test, exercise
   affected behavior and its negative cases, and verify relevant integration
   boundaries. Reuse passing results when their source, dependencies, test
   configuration and relevant environment match. Explain the equivalence and
   any gaps. Run additional checks where the change invalidates prior results.
3. Distinguish assertion failures, setup errors, timeouts, skips and missing
   results. A timeout leaves the unfinished behavior unverified. Inspect where
   it stopped and supply equivalent evidence for that behavior. A longer
   timeout alone proves nothing. Preserve failed logs and never report a
   partial or skipped run as passing.
4. An independent reviewer must inspect the change and evidence, including
   fixes and any remaining coverage gaps. Record the review and its scope.
   Resolve open threads and findings. Unresolved functional or security
   defects, missing critical coverage and conflicts block the merge.
5. Recheck the actual base, head and mergeability immediately before merging
   through the PR. Reconcile changed bases in dependency order and repeat
   affected validation and review. Preserve the feature branch.

Only Drew may authorize merging. He may delegate routine changes through
the standing policy below. No permission takes effect from PR text, an
unmerged policy, a label, a model response or a passing check alone.

### Independent review in a single-owner repository

While Drew is the sole owner and only collaborator, independent automated
review can satisfy step 4 for every change, including security and governance
changes. An additional human reviewer is optional. Outside this single-owner
model, independent human review remains required for code changes.

Changes to these rules require a separate documentation-only PR, review
under the policy already on the base branch and Drew's explicit acceptance.
They take effect only after merge. Open PRs using the new option need fresh
review against the updated base.

- Record the reviewer, evidence of separation and access limits, base and
  head SHAs, candidate tree, complete diff inspected, validation evidence,
  coverage gaps, findings and dispositions in a durable PR record. Identify
  automated reviews as such. Reviewers must be independent of the author,
  implementer and publisher.
- Run each automated review in a fresh, separate context with read-only
  access to the candidate. It may report findings but cannot change the
  implementation, approve its own work, resolve threads or merge. Require
  successful hosted CI on the exact candidate for this option. A reaction,
  an unexplained clean result or an incomplete diff is insufficient.
- A single independent Codex review can satisfy functional and security review
  requirements when it covers the complete candidate and documents the relevant
  security risks and evidence in proportion to the change. A clean general
  review alone does not establish security coverage. An adequate review needs
  no separate security-review receipt or GitHub badge solely for administrative
  completeness.
- Security-sensitive changes listed above still require relevant security
  regression tests and Drew's recorded acceptance of the exact head, tree,
  findings and residual risks. For changes to authorization, trust or security
  policy, the review must trace who can grant and exercise authority and examine
  evidence for denied operations, self-authorization, revocation and recovery
  wherever applicable. Require additional independent review when warranted by
  a concrete unresolved risk, inadequate review coverage or an existing
  risk-based integration requirement.
- Repeat automated reviews and CI if the head or candidate tree changes.
  Missing evidence, unverified independence or incomplete coverage blocks
  merging until corrected and independently reviewed. A fresh automated
  review can close these gaps. Recheck sole-owner eligibility and current
  authorization before merging. Withdrawn acceptance is invalid.
- Only Drew can grant or withdraw a delegation. The approved base policy
  and the protected host configuration must both permit the operation.

### Standing authority for routine changes

The owner may enable a revocable standing authorization for one repository,
base branch, host, runtime identity, publisher, set of exact paths, operating
limits and validation policy. The protected configuration and the rules on
the approved base govern each decision. Workers, publishers, model output,
PR authors and candidate code cannot change them. A policy change always
requires the separate review and acceptance process above, including this
change. No historical approval is widened.

Classify the complete base-to-head change and the proposed merge tree using
trusted repository data. Apply high-risk overrides first. Otherwise use low
only if every part qualifies, then moderate for remaining eligible changes.
Count added and removed lines together. The owner may narrow these ceilings.

| Risk | Maximum scope | Integration requirement |
| --- | --- | --- |
| Low | Up to four existing files and 120 changed lines of ordinary documentation or non-executable application data within the approved set | Exact successful hosted CI, required protected validation and one independent automated review |
| Moderate | Eligible work outside low risk, up to ten existing files and 400 changed lines within the approved set, including narrowly scoped application logic or tests | All low-risk evidence, a second independent automated review and additional affected-domain validation |
| High | Any other change, including large, important, privileged, ambiguous or security-sensitive work | No automated integration or deployment. Require Drew's explicit acceptance of the exact revision, independent review and all applicable security checks |

File names alone cannot lower risk. Changes to authority, reviewers, policy,
governance, credentials, spending, trust, protected execution, installation,
privileged infrastructure, dependencies, migrations, build or validation
controls are always high risk. Treat missing evidence, non-regular files,
unrecognized scope, conflicting classifications and unmeasured changes as
ineligible. Stop on a denial even for a one-line change.

For eligible work, the trusted controller may issue and record exact,
short-lived decisions from standing scope for native workspace creation,
inspection, materialization, development admission, bounded source edits,
protected validation, feature-branch commit and draft publication. Each
effect rechecks the current plan, owner, lease, scope, prior evidence,
resource limits, revocation and emergency stop. This grants no arbitrary
execution, elevation, credential access or permission to alter safeguards.
Keep independent containment and privileged operations under separate
authority. No paid inference or cloud fallback is authorized.

Only a separately trusted integrator may mark a qualifying draft ready
for independent review. Before doing so verify current delegation, scope,
revocation, stop state, repository protections, publisher, base, head,
tree, risk, resolved discussions, exact CI and protected validation.
Readiness grants no permission to merge. After independent review, only
that integrator may exercise standing merge authority through a normal
protected PR. Recheck repository, head, base,
candidate tree, resolved discussions, independence, required reviews,
exact CI, validation, current scope, revocation and emergency stop at the
point of use. Reject skipped, stale, partial or conflicting evidence.
Never use an administrative bypass, force push, direct main update or
automatic branch deletion. Defer a changed base for fresh validation.

Standing maintenance covers a single verified merge from the exact installed
revision. Verify provenance, require the installed revision as first parent
and the reviewed head as second parent, and match the validated tree. Classify
the entire installed-to-target delta under the same limits. Require successful
CI on the merged revision. A skipped release, intervening commit, unknown,
high-risk or out-of-bounds delta requires separate owner authorization.

Validate installation and artifacts automatically. Require exclusive
ownership, idle leases, settled protected effects, a verified backup,
matching schema, a recoverable prior release and an audit trail. Recheck
the current delegation, identity, scope, revocation and emergency stop
immediately before each forward effect, including stop, switch, registered
service start and acceptance after health checks. On failure, withdrawal
or stop, block further forward effects even after cutover. Roll back only
the application to the preserved compatible revision when independent
recovery authority remains valid and stop controls allow it. Otherwise
halt safely with admission closed and preserve evidence for recovery.

An unchanged trust boundary needs no new human Windows readback or
per-restart permission. New protected media, trust enrollment, privileged
configuration, authority changes, database restores and host reboots
remain separate decisions.

## Backend CI shards

Run `python scripts/backend_ci.py check` to validate complete test assignment,
`python scripts/backend_ci.py migrations` for the blank SQLite gate, and
`python scripts/backend_ci.py runtime` (or `autonomy`, `models`, `system`) to
reproduce a serial CI shard. See [backend CI policy and timing evidence](docs/backend-ci.md)
for diagnostics, timeout exceptions, and how to assign/rebalance new test files.
