# GitHub integration and standing authority

Gemini research from 2026-12-27, reconciled with main `c48c9e14` and the December 29 candidates for [#269](https://github.com/DrewDiStefano11/jarvis-agent-ecosystem/pull/269) and [#278](https://github.com/DrewDiStefano11/jarvis-agent-ecosystem/pull/278). The status and signed review services below are separate follow-up work. This document records findings and proposed acceptance criteria. It grants no permission to change settings, exercise credentials, merge or install.

## What can proceed

Use the protected ordinary pull request process under [CONTRIBUTING](../../CONTRIBUTING.md). On December 29 the production main policy required a pull request, strict checks and resolved conversations, with a GitHub approval count of **zero**. The disposable main policy required **one**. A zero count does not waive repository review, independent assessment or owner acceptance. Leave both policies unchanged. The production policy does not establish autonomous integration authority.

Two observations limit what the current installation can prove.

- The disposable reviewer App submitted an approval but did not satisfy the counted collaborator gate. The observed collaborator permission was `none`. GitHub describes [required reviews by users with write access](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/available-rules-for-rulesets#require-a-pull-request-before-merging). Treat the actual requirement, attribution and resulting rule evaluation as separate evidence. Do not grant review software source write access to make a count change.
- The disposable non-main update rule was returned as `{"type":"update"}`. In a previous experiment REST omitted the parameter after writes of either value. A GraphQL result that stayed false across those writes cannot resolve that ambiguity. GitHub describes [restricting updates](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/available-rules-for-rulesets#restrict-updates) and [repository rule data](https://docs.github.com/en/rest/repos/rules). Neither a missing field nor the fact that the repository is not a fork proves enforcement. Do not invent a query parameter or generalize these observations to every repository.

A merge queue would still need the approval, actor and destination protections. A shared owner account loses attribution. A workflow environment gate leaves ordinary Git ref updates outside that workflow. No paid review service or new owner-equivalent account is needed for this proposal.

## Separate the callers

The following table describes the maximum candidate installation scopes for one explicitly selected disposable repository. Every row includes Metadata read. Require distinct App, installation, slug, bot, signer and protected caller identities. Refuse suspended installations, unexpected selections, extra permissions, stale enrollment and ambiguous custody. Re-read the actual account before deciding whether an existing registration is usable. [GitHub documents permissions by endpoint](https://docs.github.com/en/rest/authentication/permissions-required-for-github-apps).

| Actor | Read | Write | Narrow each operation |
| --- | --- | --- | --- |
| Draft publisher | Metadata | Contents, pull requests | One exact source branch and draft operation under current native approval. No settings access. |
| Independent reviewer | Contents, commit statuses | Pull requests, checks | Review delivery gets pull requests write and checks read. Publishing its check gets checks write and pull requests read. Keep those passes separate. |
| Governance verifier | Contents, pull requests, Actions | Checks | Only the enrolled governance context on the tested merge candidate. |
| Integrator | Actions, checks, commit statuses | Contents, pull requests | Readiness gets contents read and pull requests write. A later merge grant requests only contents write. |
| Status observer | Contents, pull requests, checks, commit statuses, Actions | None | Use statuses for draft readback and Actions for release readback. Keep the unused permission out of each grant. |

The worker receives no App key, installation token or generic signing channel. A separate protected reader verifies current settings, bypass lists and history. A status token cannot stand in for that reader. Enrollment observation asks only for Contents read. Confirm the selected repository, installation and bot, then require a confirmed token deletion. Preserve a durable hold across restart on uncertain issuance or deletion. A successful observation proves neither a write nor an operational launch.

A short-lived Contents write token is technically capable of more than one intended operation. Logical role names and narrower token lifetimes cannot enforce the destination. Prove the server controls below before trusting the split.

## Layered three-ruleset design with attributed production destination denial (L3R-APD)

Use a separately authorized disposable test first. Follow [GitHub's rule layering model](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/about-rulesets#about-rule-layering) and examine every effective source, including inherited rules.

1. **Main policy** applies strict, source-pinned Actions jobs, both independent App contexts, stale review dismissal, thread resolution, merge commits only, deletion and force-push protection. No actor bypasses it. Bind the candidate to repository, PR, base, head, preview commit, exact tree and workflow attempt. Recheck the [test merge and head status requirements](https://docs.github.com/en/pull-requests/how-tos/merge-and-close-pull-requests/troubleshooting-required-status-checks).
2. **Main actor restriction** targets only `refs/heads/main` with a single update rule. Its sole exception is the pinned integrator App in [pull-request-only mode](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/creating-rulesets-for-a-repository#granting-bypass-permissions-for-your-branch-or-tag-ruleset). Refuse an owner exception, broad bypass or extra rule. The #269 collector accepts this update rule only for the explicitly pinned source. Ordinary callers still refuse an unconfirmed additional rule.
3. **Other destinations** cover all branches except literal `refs/heads/main`. Keep the integrator, reviewer and governance App out of bypass lists. Do not install a publisher bypass by default. Separately test branch creation, revision, ordinary maintenance and the absence of a path to merge into an alternate destination. If revisions are blocked, report the conflict and preserve protection.

The #269 verifier requires a counted review by default. Its alternative for a count of zero requires both the review App and main actor gate, merge-only methods and the exact update source alongside the other checks. The verifier still requires an independent, current signed approval. This alternative is disabled until certified and accepted. A green GitHub check can remain visible after a local withdrawal.

## What would constitute proof

1. Capture protected settings and matching public readback before and after the operation. Pin repository and actor IDs, all effective sources, conditions, parameters, bypasses, current revision and latest history ID. Match history to its full detail. Keep the current update time and history creation time separate. A null timestamp in the nested historical state supplies neither. Omission of private bypass data on an anonymous read is inconclusive.
2. Require signed evidence from a reviewer independent of development and publication. Match its approval ID, submission, installation, author, source, scope and exact head. Validate every page and newest state. Withdraw invalid checks and refuse missing, dismissed, replaced or expired proofs. Recheck the original 60-second review and rules evidence, underlying validation deadlines and any owner decision after blocking reads, immediately before issuance and again before sending. Do not extend an earlier decision with a later proof.
3. Use a fresh authorized fixture. Prove missing CI, missing required review, wrong source, wrong head, revised head, pending checks, expired review, withdrawal, high risk and revoked operation each prevent progress. For the actor test, the pinned owner must attempt an ordinary PR merge into main and be denied by the actor rule alone with all other requirements satisfied. The pinned integrator is the caller for each isolated missing-CI, missing-review and alternate-destination denial. Obtain an independent signed witness for each of the four denials on the same PR, approved head and tree. Require distinct request IDs and distinct rule-suite IDs. Record the [actual rule suite](https://docs.github.com/en/rest/repos/rule-suites#get-a-repository-rule-suite), offending rule ID, precise failure, actor and ref. A generic rejection or combined failures cannot establish this result.
4. Separately witness a real PR merge request against a non-main destination. Bind the exact method and endpoint, response, authenticated actor, PR, requested head, before and after refs, two-parent candidate, base, tree, suite and ruleset version. Require unchanged refs and the exact update denial. A direct ref update, even of that same commit, cannot prove which operation was attempted. Preserve the old canary evidence and branches.
5. The optional disposable-only method check requires merge commits at repository level, no squash, rebase, auto-merge or branch deletion, and a rebase-only PR rule on the alternate destinations in addition to the update fence. The ordinary merge request must show both relevant failures. This supplemental experiment cannot establish an isolated actor denial or replace the destination proof. Changing repository methods affects other PRs.
6. Prove the integrator alone can merge the exact eligible candidate under intact controls. Verify the final two parents, tree, merger, destination and successful push workflow. A lost response requires readback before any further action. Record branch movement separately from release approval.
7. For production, require the production repository's own signed, current settings and independently attributed denial plus exact owner acceptance. The implementation distinguishes an explicit false from a missing field under this separate proof path. A canary certificate cannot substitute for production evidence. Hold if any evidence cannot be obtained or verified.

## Recurring decisions

Only Drew can grant or withdraw delegation. The approved base policy and protected host configuration still constrain every delegated action.

| Boundary | Scope Drew may delegate | When to stop |
| --- | --- | --- |
| Provider and model | A time-bounded grant for a current approved profile, role, context and capacity | Credential, account, suite, digest, data scope, cost or policy changes |
| Scheduled planning | Admission of eligible work under an enabled current schedule and scoped task rights | Missing authority, occupied slot, stale source, denied task or duplicate selection |
| Reviewed child | Exact independently reviewed proposal, allowed risk and current repository base | Missing reviewer, high priority, prohibited paths or stale parent evidence |
| Native execution | Installed worker, separate sponsor, finite grant renewals and independent containment | Lost lease, expired grant, changed source, emergency stop or unsupported validation |
| Publication | A separately approved, verified journal and isolated publisher | The supervisor's verification-only worker refuses draft scope. No issuer is installed by these PRs. |
| Review and integration | Proven routine policy and independently verified actors | Higher-risk changes require the applicable exact decision. Ordinary protected PR handoff remains available. |
| Release | A qualified rollout with its own approval, exact artifact and rollback evidence | Merge alone cannot install software or change trust. |

See [routine operation](../routine-operation.md), [worker launch](../protected-worker-launch.md) and [operating acceptance](../operating-release-acceptance.md). Setting up roles once does not remove time limits, cancellation, independent evidence or future approval for authority changes.
