# Routine integration and service-owner jobs

The two entry points in `app.routine_host` each perform one reconciliation pass. Provision them in separate, trusted installed processes. Neither job belongs in the API, the worker, a PR workflow or a candidate checkout. This module does not provision identities, install a launcher or schedule itself.

Use the protected deployment composition to open the enrolled runtime and configure `app.github_publication.deployment.configure` with the exact approved target, publisher IDs, independent validation service, live boundary guard and authorized CI cost guard. Leave the publication credential target unset. The service must have no publisher broker. The installation guard checks live installation, identity and enrolled profile authority. Task-policy revocation is checked separately in forward effects so that a revoked release can be safely recovered. Guards raise on uncertainty.

- The independent integration identity calls `integrate_once(app, scope, installation_guard=guard)`. A pass scans at most 32 recent draft receipts and advances at most one eligible paused handoff. Without an automatic profile, it validates the exact native history, review and CI, can mark the draft ready, and returns `awaiting_protected_merge` for the enrolled integrator's ordinary protected merge. The [one-time App setup](#one-time-github-app-setup) describes the separately gated unattended path.
- The limited registered service owner calls `rollout_once(app, scope, config, pins, installation_guard=guard, settlement_guard=settled)`. Use its separately enrolled read-only release credential. The independent settlement guard checks durable delivery, containment, watchdog, stop and cleanup records across event sessions and raises on missing or uncertain evidence. A new cutover requires enrolled compatible application recovery. An open maintenance window takes precedence. The window records the release, original service instance and recovery scope before stopping anything. Recovery can settle that window after forward revocation. Closed windows with the original registered service healthy at the prior base can reopen before a backup receipt. Post-stop recovery requires the enrolled recovery permission and exact previous application. Uncertain effects or ownership keep admission closed. Revoked releases with no open window are skipped.

A return value of `None` means no eligible work was selected. Keep the existing protected measurement job separate. Leave the service owner responsible for Windows task control. An error preserves claims and admission state for the owning recovery path. A changed approved base requires a matching protected scope before additional development.

GitHub's branch read must show classic protection disabled. In the default counted mode every applicable `main` ruleset must have an explicitly empty exemption list. The unattended mode obtains the full list from its individually enrolled independent verifier, checks it against the live public rules and fails closed when the evidence is missing. The ordinary protected PR workflow remains available under repository governance.

## Independent review withdrawal

The protected reviewer host records the exact prospective-merge subject, signed
review identifier and Check Run identifier when publishing a success. Reconcile
that record with `reconcile_independent_review_check` under the reviewer
installation guard when the review or pull request changes. Recheck current
evidence at the write boundary and withdraw only checks bound to the recorded
App review and prospective merge, including exact duplicates returned in the
check history. A recorded Check Run prevents sequential publication for the
same signed review.

GitHub evaluates an ordinary merge independently of reviewer reconciliation.
Keep at least one GitHub-counted approval on the protected branch. An App check alone never permits a zero-approval ruleset. The
[separate actor gate](#layered-actor-gate) is for isolated evaluation pending live evidence.
The protected integrator also rechecks the live signed review at its merge boundary.

## One-time GitHub App setup

1. **Register and install identities.** In GitHub Developer settings, the owner registers a private integration App and installs it on selected repositories. Begin with a fresh, disposable repository for synthetic fixtures. Add the production repository only after the live tests below. Grant repository Contents write, Pull requests write, Actions read, Checks read, Commit statuses read and the implicit Metadata read. The readiness reader collects both Checks and commit statuses. The final merge token requests only Contents write. Give the integration App no Administration, Rulesets write, Checks write, Workflows write or bypass privileges. Give the separately controlled governance App Checks write, Actions read, Contents read, Pull requests read and implicit Metadata read. The independent reviewer App remains separate from the integrator. Keep every signing key in its respective protected process and outside source workspaces, GitHub comments, and the runtime API.
2. **Prepare both rulesets in the disposable repository.** On literal `refs/heads/main`, enable an active ruleset with an empty bypass list, a pull request requirement, one or more eligible independent approvals, stale-review dismissal, resolved conversations, strict base freshness, the eleven existing GitHub Actions contexts, and `jarvis/integration-authority` tied to the governance App. Preserve deletion and non-fast-forward protection. Configure ordinary merge commits and leave native auto-merge and branch auto-deletion off. Create a second active branch ruleset with ref inclusion `~ALL`, exact exclusion `refs/heads/main`, and the `update` rule with `update_allows_fetch_and_merge: false`. Limit bypass on this second ruleset to the exact repository owner as a User actor and explicitly enrolled publisher Apps that need branch updates. The integration App must be absent. Owner edits to either ruleset require pausing credential issuance and revoking outstanding installations before the edit.
3. **Install the separate evidence producers.** The governance App uses `ProtectedIntegration.governance_check(ref, independent_reader)` for an exact low-risk native handoff and `prepare_owner_check` for an independently signed, unrevoked owner acceptance of a high-risk candidate. Both produce an exact prospective-merge check payload. Only the governance App publishes it with `GitHubReader.publish_integration_check`. Keep protected check identities and acceptance revocations in that host's durable audit and use `invalidate_integration_check` to turn a revoked success into a failure. An unattended merge can consume only a low-risk success. High-risk acceptance permits only the ordinary owner-controlled path. Independently verify that GitHub evaluates the governance check on the prospective merge commit and all eleven CI jobs on the accepted candidate. The repository settings verifier must have authoritative visibility into every effective bypass list and uses `seal_ruleset_readback` with its separate Ed25519 key. If GitHub hides any list, keep the protected handoff. Give the merge App no access to settings-verifier credentials.
4. **Run the disposable-repository acceptance below using the actual integration App.** The owner reviews the raw GitHub evidence, records the `GitHubCanary` and pins its canonical digest. The independent verifier runs `certify_github_canary` with its authenticated disposable-repository reader. It re-reads the successful App merge, exact parents, both final refs, and the destination denial from GitHub rule-suite insights. REST omission of `update_allows_fetch_and_merge` is unobserved, not `false`. GraphQL `false` is not a distinguishable configured value. Canary certification requires [independent attribution](#destination-evidence) for an omitted REST destination flag together with a numeric GitHub rule-suite denial of the integrator App's update on the exact alternate destination, and only when that denial's `after_sha` parents, head and tree match the recorded retarget attempt. Production `seal_ruleset_readback` still requires an explicit REST `update_allows_fetch_and_merge: false` unless a fresh owner-signed production destination proof is supplied, and `RoutineIntegrator.strict()` must re-obtain that same proof on every pass. Omitted production parameters stay fail-closed otherwise. The result is the signed canary passed to `seal_ruleset_readback`. Keep GitHub request and rule-evaluation IDs and observed refs with the record. The retarget denial reference must be the numeric rule-suite ID. Keep repository-scoped test tokens out of the audit record.
5. **Repeat the verified settings on the production repository.** Use literal `main` and source-bound checks on the production rulesets, including all eleven contexts from `CI_JOBS`. Enroll `MergeAppPins` in `IntegrationScope.automatic` and include the new scope in the existing protected installation fingerprint. Set the integrator ID to its App bot ID. Supply `MergeAdapters` to `integrate_once` only from the protected launcher. Set `MergeAdapters.signing_key` to an installed `AppAssertionProvider`. The role signs locally and returns only a short-lived JWT in a `SecretStr`. Its private key stays in the protected issuer. The readback callback fetches the independent, freshly signed ruleset observation. The launcher must be able to stop minting on revocation. JARVIS mints a repository-scoped readiness token per pass and a narrower Contents-write token only for the claimed merge, revoking both on scope exit. The observer and rollout retain their own read-only credentials.

### Destination evidence

Keep automatic enrollment off. A denied ref update can produce the same GitHub
[rule suite](https://docs.github.com/en/rest/repos/rule-suites) as the intended
merge attempt, including identical parents and tree. No production witness has
been demonstrated. Use a separately controlled observer only if it can authenticate
both the actual GitHub PR merge request and response and their connection to the
specific suite. A matching timestamp, operator assertion, pasted response, or local
reconstruction cannot establish that connection. If unavailable, stop here.

For every denied canary PR merge, including with explicitly visible update
parameters, the independent observer must sign
`signature_message(b"jarvis-denied-merge-v1", exchange)` with the Ed25519 key
pinned by `denial_witness_key`. Keep this key outside the owner, verifier,
integrator, publisher and review processes. The `DeniedMerge` exchange binds the
literal repository PR merge PUT path, PR number, merge method, head, tree, HTTP
denial status, GitHub request ID, SHA-256 of the response body, suite ID and
canonical `digest` of the entire authenticated suite. Retain the sanitized source
evidence in the protected audit. Never retain authorization headers. The verifier
checks the signature and re-reads the suite. Only a verified non-fork with no
upstream metadata qualifies. Record distinct `WitnessedDenial` values under
`destination_witness`, `check_witness` and `review_witness`. The layered actor
proof also needs `non_integrator_witness`. Each must identify the same PR,
head and merge tree and a different GitHub request and suite. For a production
probe, `destination_witness` binds the separate production exchange.

For production, sign the exact witness digest in
`ProductionDestinationAcceptance.witness_sha256`. The proof must still pass
the one-hour owner window, revocation, separate verifier signature, 60-second
GitHub denial freshness, live probe PR and ref, and exact ruleset revision checks
on each pass. Missing version IDs block this path. Do not equate history and
detail timestamps or substitute a canary probe. This short proof window cannot
sustain unattended integration on its own. Prefer verified explicit REST false.
Regenerate canary and readback signatures under the v3 domains bound to all
`MergeAppPins` after authorized installation, even for unchanged counted scopes.

#### Authenticated revision readback

`ProtectedRuleObserver` runs through an installed, constrained read channel.
Configure the exact repository name, numeric ID and explicit sets of allowed
rule and suite IDs. Supply it to the verifier's `GitHubReader` and the
integrator's `MergeAdapters.rule_observer`. The separate collector must check
its own allowlist and deny every other operation. Its callable accepts only
`read(repository_id, operation, identifier, version)`. For `detail` it reads
the named [repository rule](https://docs.github.com/en/rest/repos/rules#get-a-repository-ruleset)
including bypass actors. For `history` it reads the
[latest history entry](https://docs.github.com/en/rest/repos/rules#get-repository-ruleset-history)
with `per_page=1`. For `version` it reads that numeric version of this rule.
For `suite` it reads the exact [rule suite](https://docs.github.com/en/rest/repos/rule-suites).
Only `version` takes a non-null final argument. The collector returns parsed
objects over the protected channel. Never give an operational App the
Administration write scope required for rule history.

An installation can see a public rule without the bypass list or version.
Compare the full settings, sources, conditions, rules and bypass actors to
the latest historical state. Require unchanged authenticated detail and
history on a second read. The current rule time and the version time are
distinct. A null historical state time conveys no current timestamp. Keep
the exact version ID and both timestamps, each earlier than the denial.
A history entry by itself does not prove the effective revision. These
checks supply neither an omitted update parameter nor a merge witness.

#### Supplemental destination test

With separate authorization, the disposable repository can also test
`destination_method="rebase"` on both the canary record and protected pins.
The repository must allow only merge commits. Keep the non-main update
fence and add a PR requirement on those same refs with rebase as its sole
permitted method and no unrelated review requirements. GitHub
[documents how conflicting merge settings block a merge](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/available-rules-for-rulesets#require-a-pull-request-before-merging).
Require the ordinary merge PUT, both active failures in its exact suite
(update and pull request), an unchanged candidate and refs, and independent
witnessing. A refusal without this evidence is inconclusive. Recheck live
repository settings at decision boundaries. This option adds a check. It
cannot replace an omitted parameter, production denial or owner acceptance.
Changing repository merge methods also affects other pull requests. Never
make this change in production under a disposable test authorization.

### Layered actor gate

Evaluate only in a separately authorized disposable repository. Keep counted
production settings and automatic enrollment unchanged. The optional
`MergeAppPins.main_actor_ruleset_id` pins the production actor rule, while
`GitHubCanary.main_actor_ruleset_id` identifies its disposable counterpart.
Each must target only literal main with one active update rule. Allow exactly
the integrator App in pull-request-only mode. No owner bypass is supported.
Require a separate publisher identity. The existing user broker verifies
`GET /user`, so an installation token is unsuitable for that broker.

Keep the policy ruleset bypass list empty. Require merge commits only, strict
CI from Actions, both App checks, resolved threads, stale dismissal, no deletion
or force-push, and the independently signed approval. Only this combination
can accept a GitHub count of zero. Leave the separate non-main update fence
in place. Before certification capture an ordinary PR merge denial by the owner
with all other gates green. Record `non_integrator_witness` using the same
independent observation process. The sole active failure must be the actor rule.
Prove the integrator can merge this exact candidate, and separately prove that
other credentials, direct updates, stale reviews, retargeting and revoked
authority cannot merge. Pause issuance and revoke outstanding grants before
any change to these rules. Revert the disposable settings on an unexpected
result and retain the evidence. Require new exact owner acceptance before any
production change. No branch protection changes are made by the verifier.

### Independent App review check

The counted approval path remains the default. For a separately accepted App-based
review installation, pin `MergeAppPins.review_app_id` to the already enrolled
primary `ReviewerApp`. Give the reviewer installation Pull requests write, Checks
write, Contents read, Commit statuses read and implicit Metadata read. Keep its credentials distinct
from the publisher, integrator and governance App. Give it no Contents write or
ruleset bypass. The reviewer still submits a signed App approval for the exact PR
and head, with the approval evidence checked against the current base.

The independent reviewer service publishes `jarvis/independent-review` using
`prepare_independent_review_check(reader, scope, number)` and
`GitHubReader.publish_independent_review_check`. The check identifies the exact
repository, PR, destination, base, head, prospective merge, tree and signed review
record. Use `reconcile_independent_review_check` on withdrawal. The governance App
independently verifies the successful check and review before issuing
`jarvis/integration-authority` for routine work. High-risk and other non-routine
work still needs signed exact owner acceptance for its governance check. The
integrator only consumes low-risk governance outcomes.

After retrieving check history, the reviewer selects the latest decisive
review again and compares the reviewer, PR author, branch and candidate.
A dismissal, replacement or retarget during either preparation prevents
the success check from being sent.

Order decisive reviews by timezone-aware submission time. Reject ties,
duplicate IDs and incomplete or shifting check totals across pages. The
integrator retains the signed rule and review times across the claim,
then re-reads the exact candidate, CI and applicable App checks and
reviews after waiting for the writer. A final local guard checks for
withdrawal, expiry and stop without holding a writer across GitHub reads.
Readiness by GraphQL node ID has no compare-and-swap on the destination.
Remote reads cannot make the subsequent effect atomic. Keep the server
rules and verify the effect response before recording confirmation.

The 60-second installation proof must still be current when the producer
returns success. Retain its signed issuance time across paginated reads,
the final candidate and workflow checks, and any owner revocation lookup.
The publishing transport prepares the decision again after resolving its
credential. After the last blocking issuer lookup the producer rechecks any
owner revocation, native policy, task, validation and isolation requirements.
It then verifies the original and final clocks, approval binding and token.
Conflicting or unbound requirements for either enrolled check name prevent
draft readiness, even when another rule supplies the expected source.
The integrator checks freshness on both sides of its durable
claim, at delivery, and after reading the merged push suite for release.
On expiry, reacquire fresh independent evidence. Reconcile an existing
claim by reading GitHub before considering any further action.

Require both App-sourced checks and all eleven Actions checks on the literal
`main` ruleset. Keep stale-review dismissal, resolved conversations, strict base
freshness, deletion and force-push restrictions and the empty `main` exemption
list. Keep the counted approval minimum at one or more. Before enabling the
additional check, prove that the installed reviewer handles dismissal and
revocation durably, refuses republication of a withdrawn review, and confirms
the exact check fails on GitHub. Exercise withdrawal on the same candidate
through both GitHub and the protected integrator.

For App review mode, the canary certificate and signed ruleset readback bind
the reviewer App ID. The recorded `required_review_denied` value is the numeric
GitHub rule-suite ID showing the integration App denied by the independent
review check on the canary's exact base, head and tree. Prove that a changed
candidate or wrong-source review check remains ineligible and that the
destination fence still applies to the integration App. The independent
verifier must certify the new review mode.

Read the [GitHub rule-suite evaluation](https://docs.github.com/en/rest/repos/rule-suites)
for each denial. A failed pull-request rule can also mean unresolved
conversations. For counted approval, require the exact single-approval
denial and a source with that count. For a missing check, require the
single named expected-check message and its precise context and App
in the enforcing ruleset. Historical disposable suites 6052146118 and
6052210300 showed the two message formats. The latter named governance,
so it cannot certify missing CI or review. A summary count, unknown
wording or a different policy source leaves the gate unproved.
These examples establish response shape only. Obtain fresh suites on
the actual authorized candidate under the pinned rules.

### Scoped check issuance

Keep the last installation, issuer and owner withdrawal checks local,
synchronous and bounded. The protected host must provide a current
revocation source keyed by the exact signed grant digest, reject an
unavailable source and prevent a withdrawn grant from becoming live again.
A revocation callback returns literal False only while authorization holds.
Do not perform a network lookup or wait for an approval inside that final
callback. After remote evidence and native claim reads, the producer
rechecks withdrawal and expiry before sending a check or invalidation.
The integrator repeats those checks on any owner-backed destination proof
before marking ready or merging. These are local preconditions. GitHub
enforces the enrolled server rules when processing the request. There is
no atomic transaction between local revocation and GitHub's response.
Hold an uncertain write for readback before taking further action.

The protected reviewer and governance launchers each supply their own
`CheckAppPins`, `AppAssertionProvider` and live installation guard to
`installation_credential(target, pins, provider, guard=guard)`.
Pass the yielded broker directly to the producer's `GitHubReader`. The check
token requests Pull requests read even when the reviewer's separate approval
operation needs write. Installation selection must be restricted to selected
repositories. Each issued token is limited to the one pinned repository.
The issuer checks installation, exact role permissions, App slug, bot ID,
suspension and live authorization. The prepared decision carries its producer
and repository outside the JSON body. A generic bearer or a token from a
different producer cannot publish it.

Keep each key with its own principal. An installed `AppAssertionProvider`
pins the App ID and corresponding RSA public PEM. The role's no-argument
`issue` callback returns only a Pydantic `SecretStr` with a fresh RS256 JWT.
Sign only `iss` (decimal App ID as a string), `iat` and `exp` (integer UTC
seconds). Use 30 seconds of backdating and 150 seconds to expiry. Never
send a private key, assertion or token across roles. The issuer checks
the assertion before both installation lookup and mint, and checks token
freshness after blocking guards before identity lookup, handoff and use.

The separate `begin_issue(installation_id, repository_id, purpose)` callback
must durably acquire the exclusive role hold before issuance. Return a
one-shot closure accepting `unsent` only before any request or `revoked`
only after confirmed DELETE 204. Both callbacks enforce the protected
caller's allowlist. The closure returns None. Hold through crash, lost
response, malformed token or unconfirmed revocation until independent
reconciliation. The only nested issue is a single merge under live readiness.
The integrator gets separate readiness and merge tokens. The reviewer gets
a review token (Pull requests write, Checks read) and a distinct
independent-review token (Pull requests read, Checks write). Governance
is limited to its own check. Never use an enrollment observation as an
operational grant.

First authenticate the registration, exclusive repository selection, owner,
bot identity and exact role permissions independently. Use
`observe_app_installation(target, registration, provider, guard=guard)` to
test only the pinned repository with Contents read. Supply an `AppRegistration`
with the role, numeric App, installation, bot, owner and repository IDs
and the App slug. A successful return records the observed main SHA and
confirmed revocation. A one-repository token cannot prove that no other
repository is selected on the installation.

### Delivering an independent review

Keep the read-only reviewer, App delivery process and worker separate. A
qualified model, CI pass, approval emoji or successful local task supplies
no signing authority. Enroll four distinct Apps for this repository and
verify the single-owner eligibility and the reviewer's independence from
author, implementer and publisher. Provide an independently protected
Ed25519 decision key and pin its public half in `ReviewEnrollment`.
The review process sees only the complete candidate and its evidence.
It cannot call the App issuer, write the checkout, resolve threads or merge.

Use `app.github_publication.review_delivery.deliver_review` only in the
installed reviewer process after the exact ready transition. The independent
reviewer must record findings, functional and security coverage, validation
and remaining gaps. This bridge accepts only a clean, complete, low-risk
data review whose limitations fit its fixed public text. Hold all other
reports for ordinary review. Retain the full signed record privately.
Sign `signature_message(DOMAIN, report)` for an `IndependentReview`
bound to the enrollment digest, exact subject including preview commit,
branch, code, CI run and attempt, native validation and retained report.
Limit the lifetime to an hour. Renewal requires a fresh independent signature
over the same substantive decision. A revised head needs a fresh review.

Pass a separate read-only Actions observer, the pinned integration scope,
enrollment and signed record. The installed `guard(report)` must verify
current native validation, publication, isolation, standing authority
and revocation, including the retained report's digest and eligibility.
Return None on success or raise. Supply the reviewer App assertion provider
and a separate operation-specific `sign_review(ReviewProofRequest)`.
The latter must verify current protected readbacks and consume its own
single-use authorization. Sign only the parsed request's canonical
`message()` with RSA PKCS#1 v1.5 and SHA-256. Return the raw signature.
Use the installation creation time rounded up to whole UTC seconds.
No raw key, generic signing operation or App token belongs in the model,
evidence directory, runtime settings or worker.

Pre-create a protected `review-claims` directory next to the proof file.
Only the delivery identity may modify this directory or proof. Give the
other consumers read access to the proof only. Preserve the directory
through upgrades and restart. A durable exclusive claim precedes submission.
A lost reply permits reconciliation against exactly one matching approval
on GitHub. An absent approval after a claim, different ID, changed body,
dismissal or torn record requires independent reconciliation. Never remove
a marker to force a retry. Revoke the review token before signing and
recheck the PR, CI, threads and approval before atomically publishing the
short-lived proof. Run withdrawal reconciliation for any now-ineligible
review check. Neither this proof nor a successful local rehearsal establishes
that GitHub counted an approval or enforced a protected merge.

### Disposable repository acceptance

The initial fixture requires its own finite owner-authorized window.
Use a fresh native low-risk publication, exact CI on the head, fresh
protected validation and the separate trusted integrator for the one-time
ready transition. The App checks can be prepared only for a non-draft and
belong to the prospective merge commit. The ordinary counted handoff checks
the head and refuses an unsatisfied context. It cannot bootstrap these
checks. Do not preinstall automatic production pins, forge head results
or send the transition from the publisher. If the protected fixture
operator has no separate permission for this action, stop before readiness.
The signed canary check authorization permits only its check producers.
It grants no readiness or merge operation.

Create a synthetic low-risk PR into `main` and an alternate branch, including a slash in its name, at the same base commit. The following one-time checks use ordinary GitHub PR merges and real GitHub reads. Do not run them against production.

| Evidence key | What to record |
| --- | --- |
| `retarget_denied_with_both_refs_unchanged` | Record the reviewed head and both branch SHAs. Change the PR's base to the alternate branch through the fixture owner. Attempt the ordinary head-pinned merge using the integration App. Capture GitHub's update-rule denial and re-read both refs and the PR's unchanged head. The alternate destination should have no unrelated rule that could explain the denial. |
| `protected_main_merge` | Return the same head to `main`, obtain fresh review and CI evidence if GitHub invalidated it, and confirm that GitHub merges it through the protected path using the integration App. Verify its exact parents, tree, App actor and the resulting `main` SHA. |
| `missing_protection_evidence_denied` | Withhold the independent rules readback while the live rules remain installed. Confirm the deployed integration composition sends no merge request. Capture the denied decision and unchanged GitHub refs. |
| `required_check_denied` | Require an isolated GitHub denial naming exactly one missing Actions context from the pinned source. Record the authorized integrator attempt and unchanged `main`. |
| `required_review_denied` | Require an isolated denial for the selected review mode. Counted approval requires the exact single-approval message. Attributed review requires the precise missing-check message for `jarvis/independent-review` from the pinned reviewer. Record the authorized integrator attempt and unchanged `main`. |
| `high_risk_without_owner_acceptance_denied` | Use a harmless fixture outside the low-risk inventory. Pass the normal checks and independent review while withholding exact owner acceptance. Confirm JARVIS declines it and the required governance check holds the ordinary GitHub merge. Capture unchanged `main`. |

Test pending and failed CI, missing approval, dismissal, local proof expiry
and withdrawal separately. None of these conditions alone supplies a
certificate. The verifier needs the exact single-gate rule evaluation above,
its own witnessed request and the same base, head, tree and rules revision.
Governance itself requires green CI and the applicable independent review.
Withholding a prerequisite can therefore withhold governance too. A
reconciled failure is still a reported check. If GitHub cannot supply an
isolated qualifying denial, keep automatic integration disabled. Preserve
the observation and use the protected ordinary PR handoff. Never force a
green result, change the rules for a probe, or infer an isolated denial
from a combined failure.

The two evidence references `missing_protection_evidence_denied` and
`high_risk_without_owner_acceptance_denied` are owner-attested local audit
references. The verifier checks their presence and the owner-pinned record
digest. It cannot infer the absence of a request or an independent risk
decision from GitHub. Inspect both underlying records and the actual refs
before pinning a certificate. Missing audit material blocks enrollment.

If GitHub does not enforce every case, its check semantics differ for these identities, or the repository settings cannot be verified authoritatively, leave `IntegrationScope.automatic` unset. JARVIS continues the existing protected handoff. The ordinary low-risk cycle needs no recurring owner acceptance once the validated installation is enrolled.

### Registered service startup

Enroll `ServicePins.python_home` and `startup_sha256` from `startup_digest(config, python_home, owner_sid)` on the exact protected installation. The digest covers the full checkout including ignored files, the Python installation and any enrolled venv, Node, its application dependencies, and resolved child commands. The source release check separately verifies the three routine data files omitted from startup measurement. Keep the database, mutable runtime locations and coordination state outside these trees. Stage real local files with protected ACLs owned by the limited service SID, with System and Administrators as the only other permitted principals. Protect the installation ancestors against replacement and use copied dependencies without reparse points, hardlinks, or Python path-configuration files.

The registered task must run as the enrolled limited owner with the checkout as its working directory and its sole action bound to the pinned wrapper executable, or to the pinned PowerShell invoking the wrapper with `-NoProfile -NonInteractive -File`. The verified wrapper supplies the same protected configuration used for rollout, sets `JARVIS_SUPERVISOR_IMMUTABLE_STARTUP=1`, `PYTHONNOUSERSITE=1` and `PYTHONDONTWRITEBYTECODE=1`, and omits `PYTHONPATH`, `PYTHONHOME`, `NODE_PATH` and `NODE_OPTIONS`. Enroll a Node version that supports the native TypeScript Vite config loader. Re-measure after a separately approved interpreter, dependency or launch configuration update. Application-only rollback retains the same startup measurement.

## Standing worker startup

For standing local development follow the [protected Windows worker procedure](protected-worker-launch.md). The measured supervisor selects a fixed isolated entry point for installed controller trust. The worker uses a verification-only client and live guard. Keep the collector key and all signing credentials in the protected contexts. Ordinary worker startup still refuses standing trust without its installed bindings.

Confirm the selected coding role before starting a reviewed child. Leave the child queued if its model, profile or signed role is unavailable. After protected validation, a worker without draft authority must pause for independent review and release its lease. Check the recorded journal and commit before accepting any result. A recovered pause requires no new model request.

Draft publication requires its own separately verified launcher. An [App publisher](github-push-authentication.md) requires a dedicated factory and a fresh session for each pass. PR and CI observation must use a separately configured read-only profile. The protected verification-only launcher cannot publish.

For the legacy user credential deployment only, supply an `InstalledWorker` to `app.autonomous_worker.__main__.run(installation=...)` with a verification-only receipt client, live installation guard, trusted RepositoryTarget, exact publisher IDs and hosted CI cost guard. Enroll the limited draft credential under `Jarvis/GitHub/standing-draft` only. The measured publisher digest must match the standing draft scope. Use one slot and recheck the boundary on each poll and at validation consumption. The supervisor's verification-only launcher rejects draft scope. No HTTP, environment or model input can choose an arbitrary adapter.

### Which processes can act

A shared database and public verifier trust do not let the API act as the installed worker. Only a process with a live in-process installation guard can issue a standing challenge, renew a standing grant or exercise its native approvals. The protected maintenance process uses its existing context guard and drops that binding on exit. Ordinary operator revocation remains available. Run the trusted worker entry point for standing operations. Leave the ordinary HTTP service without worker credentials or execution adapters.
