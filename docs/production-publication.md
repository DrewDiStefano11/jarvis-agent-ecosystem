# Production publication orchestration

Effect admission rechecks the configured publication profile after validation
and hosted-CI callbacks. A synchronous profile replacement in either callback
revokes the captured target, broker and publisher policy before the next remote
request can be authorized. Callback success cannot preserve an obsolete profile.

Correction triage authenticates failed check providers against the protected
required-check context and its explicit GitHub App ID. Publisher GitHub user IDs
are a separate identity namespace and cannot establish check-app authority.
Unbound requirements or mismatched app/context evidence remain blocked; trusted
failed checks request investigation without authorizing source changes or retries.

Campaign C composes native exact commits, guarded authenticated HTTPS push, draft
PR reconciliation, protected publication checkpoints and exact-head observation.
The default application initializes native commit services and exposes typed
contracts but installs no validation consumer, credential target or publication
profile. Unconfigured publication APIs return `GITHUB_PUBLICATION_UNCONFIGURED`.
Native execution separately refuses a missing trusted commit-validation consumer.

## Trusted host configuration

`github_publication.deployment.configure` accepts a fixed approved repository/base,
known publisher identities, optional Windows credential target, Campaign B's
protected validation service and verified-boundary guard, a hosted-CI cost guard
and a native commit continuation consumer. These are trusted host adapters, not
model inputs or enrollment APIs. Configuration installs no key, runner or VM and
does not enable GitHub workflows. Missing evidence or guards fail closed.

Replacing the trusted profile revokes captured publication/native consumer
references. Current profile identity is checked before and after validation and
at publication authority/approval boundaries. Omitted native consumers are cleared;
they are not inherited from an earlier profile. Invalid replacement inputs leave
the prior profile intact. An already attempted remote effect is reconciled through
the protected journal by the current authorized profile, never blindly repeated.

Publication requires the unassigned `self_build.github.publish` task permission,
an independent authenticated operator's exact-plan approval, current runtime
attempt/worker/lease, workspace ownership and emergency-stop clearance. The plan
binds protected native/source identities, repository/base/branch, committed SHA,
validation journal/plan/state digests, task metadata, publisher identities and the
complete producer implementation digest. A changed implementation invalidates
the approved policy. Approval expires; recovery cannot grant authority itself.

The optional `source_base_sha` identifies the source-validation/native parent
separately from `approved_base_sha`, the approved GitHub PR base. Preview derives
the source base from protected native history; a supplied value must match the
native parent and is included in the plan hash. Legacy plans omit the field and
retain their original serialized shape/hash. B assessment and the source-link
reader compare source evidence to the effective source base. This does not enable
advanced-head correction publication: protected original branch/PR lineage and
A's independent admission/approval remain required integration work.

`correction_link.read_correction_link` now resolves a protected historical direct-
child reference: original source/publication link, child native history and final
checkpoint, same task/actor/repository, complete source selection, and unchanged
original observation. It preserves the original remote branch/PR while identifying
the child's distinct local branch and source base. Siblings rooted at the original
main base are rejected. `publication_authority` and `lineage_admission_verified`
remain false; the reader does not dispatch, approve or publish a correction.

## Durable phases

`JARVIS_GITHUB_PUBLICATION_MAX_CONCURRENCY` caps active branch and draft PR
work independently from inference and post-delivery GitHub metadata reads.
The default is one, with a configurable range of one to sixteen. One
active advancement owns a process-bound reservation for its repository and
branch, including lost-acknowledgement reconciliation. Other authorized
branches can progress when a separate slot is available.

Saturation returns `GITHUB_PUBLICATION_CAPACITY_BUSY` before a queued
publication spends a native attempt or persists a new effect intent. No
credential or transport call occurs while waiting. The worker can defer a
busy selection and poll other work under its original lease and deadline.
The publication slot stays owned until I/O and local settlement finish.
An expired timer cannot reclaim a slot while that exact process remains
alive. After the owner has settled, any transient release failure is
reconciled on the next acquisition. Acknowledged draft replay, historical
reads and post-delivery observation do not consume publication capacity.

The operator-facing state contract provides `preparing`, `committing`, `pushing`,
`pr_created`, `validation_pending`, `review_pending`, `blocked` and `completed`.
Native status establishes the actual commit position. Publication snapshots are
historical receipts; the status endpoint rechecks native position, observation age
and genuine B evidence before reporting current manual-merge readiness.

The append-only publication ledger uses existing audit records, transactional
outbox events and actual runtime checkpoints. Stable operation identities bind
task/workspace/command. Contiguous digest-linked entries seal push and PR request
digests before their network effects. Acknowledgement validates checkpoint run,
attempt, digest, cursor, state reference and metadata. An audit row alone is not
an acknowledged effect. Original source/metadata pins remain held during effects.

The first prepared entry binds an approval to the task's command in the same
write transaction as its audit and outbox records. Recovery uses that command,
including after approval renewal. Another command cannot spend the same
approval or restart the same task's repository, branch and commit. A changed
commit still needs its own exact plan and authority.

Each advancement is bounded. Before a push, remote API and Git advertisement
must agree on the approved previous ref. Only one exact generated feature ref is
sent, without force. A remote ref already at the exact commit is adopted only
when protected acknowledged write intent proves this operation attempted it.
Fresh remote state confirms publication after the response.

Draft creation binds the exact base, head, metadata, allowed authors and a
stable task/workspace/repository/branch marker. The publisher rejects multiple
matches, forks, unexpected authors, changed refs, non-drafts and closed PRs.
It re-reads both live refs before writing. A metadata update also re-reads the
exact PR and binds its number and author before changing only title and body.
GitHub's [create](https://docs.github.com/en/rest/pulls/pulls#create-a-pull-request)
and [update](https://docs.github.com/en/rest/pulls/pulls#update-a-pull-request)
requests have no expected-head SHA condition. A ref can still change between
the checks and GitHub applying the request. Keep other writers off the generated
branch and inspect any conflicting draft before permitting further effects.

A journaled PR write allows only readback on retry. A returned creation number
and author bind a provisional identity even when the reported refs conflict.
A known number with no verifiable author stays blocked. If the entire reply
was lost, recovery requires a single owned match for the original intent.
Only an independent fresh read of the same destination, exact metadata and
refs, followed by successful credential revocation and current authority
checks, can record draft completion. Older incompatible intents stay held.

Rate-limit failures persist bounded retry deadlines. No retry occurs before the
deadline, and there is no internal polling loop. Authentication, stale base,
foreign state, authority changes and incomplete validation produce truthful
blocked/pending results. No new source plan is inferred from a changed remote.

## Observation and evidence

### Read-only profile for the stock supervisor

Leave `JARVIS_GITHUB_OBSERVATION_PROFILE_JSON` empty unless the owner approves
post-delivery GitHub reads for the permanent host. Configure the existing
independent [remote HTTPS operator](remote-operation.md) first. The read-only
profile takes the numeric repository ID, owner and name, approved base, allowed
feature branch prefix, exact ordered publisher user IDs, and a Windows generic
credential target under `Jarvis/GitHub/`. The base and prefix must satisfy the
existing repository scope rules. For example, this fictional setting describes
one repository and one publisher.

```dotenv
JARVIS_GITHUB_OBSERVATION_PROFILE_JSON='{"repository_id":123,"owner":"example","name":"repository","base_branch":"main","branch_prefix":"codex/","publisher_ids":[42],"credential_target":"Jarvis/GitHub/observation"}'
```

Store the GitHub credential in Windows Credential Manager under that target
for the user running the supervisor. Limit its permissions to the reads the
collector requires. Application settings contain the target name only. The
broker resolves the credential when the authenticated, current task scope
authorizes a metadata request. Composing the profile does not request the
credential or contact GitHub. The post-delivery watch checks its own opt-in,
operator and target grants before polling. See the [API contracts](api-contracts.md)
for manual observation and watch receipt routes.

The setting composes a separate observer. The publication APIs still require
their trusted publication configuration and protected validation. The observer
installs no approval, validation, push, PR modification, or hosted-CI authority.

### Optional isolated status reader

The stock profile above uses an enrolled credential target. Deployments that
need a separate App can use `configure_status_observation(app, client)` with
a trusted `StatusClient` instead. Keep one observation source per service.
Use the optional `status_client` on `rollout_once` for a separately authorized
release reader. The system does not infer either adapter from App IDs,
request fields or environment credentials.

Install a distinct observer with read-only Metadata, Contents, Pull requests,
Checks, Commit statuses and Actions on the selected repository. Enrollment
observation asks only for Contents read. For a draft, `publication-readback`
omits Actions and checks the approved branch, owner, publisher, PR and head.
For a main or release read, `release-readback` omits Commit statuses.
The separate `review-readback` pass also omits Commit statuses. It
checks the signed decision, current pull request or exact completed
merge, recorded review and applicable CI. The observer has no signing
key for the reviewer. Preserve the independently authenticated rules
observer for private owner settings.

The host authenticates each caller outside the JSON frame. Only the
following pairs are accepted.

| Measured caller | Subject | Purpose |
| --- | --- | --- |
| `publication-monitor` | `DraftRead` | `publication-readback` |
| `release-controller` | `MainRead` or `ReleaseRead` | `release-readback` |
| `review-delivery` | `ReviewRead` | `review-readback` |

An independent verdict on a draft and every release receipt carry a proof
identity with the issuance time and exact digest. Other observations omit
the evidence by setting `proof` to null. After confirmed token deletion
the reader verifies the exact bytes again. The receiving process separately
reopens its enrolled path, repeats its authority checks and tests the
original proof age. Replace a proof only through the protected reviewer
procedure. A new proof cannot extend an in-flight decision.

Before closing a maintenance window the deployment controller binds the
exact release, CI attempt, merge receipt and signed proof. It verifies the
binding after fetch, after local health and within the transaction that
records closure. A failed attempt consumes that pass. A new forward
attempt must repeat verification. An already closed window follows its
separate recovery contract. See the [protected reviewer procedure](github-pr-observation.md#optional-protected-github-app-reviewer).

The host supplies a dedicated authenticated local exchange. Establish
caller and reader identities, launch measurements and the permitted subject
before the 30-second client budget starts. Use one canonical `request_wire`
and `reply_wire` per exchange, with `parse_request` and `parse_reply` at the
receiving ends. The encoded limits are 1 MiB for requests and 8 MiB for
responses, excluding any host framing. Reject extra bytes, stale or reused
bindings, a wrong operation, caller exit, identity changes and expired
deadlines. Recheck both peers and the independently authorized subject while
the request is in flight. A nonce alone cannot authenticate a channel.

The caller passes no URL, SQL, path, key or token. The reader accepts only
the caller's fixed draft, main, release or review query. Only the authorized database owner
records local evidence. A failed or uncertain exchange cannot authorize an
effect or a resend. Keep the enrollment probe separate from ongoing status
readback and from privileged settings observation. Verify the actual OS
identities, live endpoint permissions and revocation on an approved fixture
before relying on this mode.

### Publication evidence

One explicit observation request uses the existing bounded read-only collector
for actual checks, protection rules, reviews and findings. It verifies the head
before and after collection and preserves evidence identity. Queued, running,
failed, cancelled, skipped and stale checks cannot satisfy required checks.
Missing independent reviews and active findings prevent readiness. Passing CI
cannot replace Campaign B's independently protected committed-head receipts.

`completed` describes publication policy readiness for human review/merge, not a
merge operation. Current status rejects observations older than five minutes,
future timestamps, changed native HEAD and invalidated validation. Current manual-merge
readiness also requires a new bounded provider collection under retained native
source/metadata pins, current profile/task authority and acknowledged journal
identity. A changed remote head, newly failed check or new review request clears
readiness even while an older passing observation remains recent. Provider retry
deadlines and credential/profile errors are reported without sleeping or polling.
The status read performs no audit mutation, workflow rerun, source dispatch or
merge. Fresh genuine B validation is checked again after collection. Automatic merge
is always false. The system neither pushes main nor requests billable workflows.

## API and integration boundaries

Workspace APIs expose publication preview, advancement, historical receipt,
single observation and current status. Remote-operator APIs approve exact plans.
OpenAPI is authoritative. Routes delegate to services with explicit transactions;
there is no route SQL or separate frontend domain state.

Campaign A retains correction capture/rehydration and source editing ownership.
The protected source-link reader resolves an acknowledged observation and native
final checkpoint internally. It returns the immutable parent CodeState/hash,
applied-source mutation/proof identities, exact parent/tree/commit, checkpoint
references and observation digest. A must match its separately captured precommit
baseline; the link is historical and grants no current-source, mutation or
validation authority. Changed observations or missing checkpoints refuse.
Correction dispatch awaits A's supported development contract; no competing
editing engine or automatic correction authority is introduced here.
The protected correction-triage GET classifies the linked observation into
waiting checks, investigation, current review correction, no actionable evidence
or blocked. Unknown check failures are not fabricated product defects or retries.
Old unresolved reviews, ambiguous evidence, stale observations and unverified
publishers remain explicit blockers. More than 32 references blocks the candidate
and preserves the original full observation, rather than silently truncating it.
The result binds task/head/link/observation hashes and grants no dispatch or
mutation authority. A must separately enforce original task scope, budget,
independent workspace/lineage approval and new exact source plans.
Campaign B retains isolation, protected collection and post-commit continuation ownership.
No mocked evidence, ordinary subprocess test execution or state-reader assertion
can activate production publication.

## Verification and remaining acceptance

Developer tests use actual native Git and isolated runtime/SQLite checkpoints
with explicitly fixture-only remote and validation interfaces. They demonstrate
lost PR acknowledgement recovery without a second push or PR POST. Deterministic
failure tests cover transport authentication/revocation/rate limits, remote CAS,
PR reconciliation, ledger/checkpoint failures, stale-head CI, absent guards and
current status. These fixtures never constitute real authenticated acceptance.

Real acceptance requires Campaign B's independently verified runner and receipts,
supported native continuation, configured credentials and verified hosted-CI cost
policy. It also requires real exact-head CI and independent review. Source
dependency baseline test failures are documented in the native milestone; they
now pass after A's exact published fixture repair, without runtime changes or a
duplicate long full-suite run. No main push or automatic merge is allowed.

## Ruleset-only base branches

A classic protection 404 is insufficient evidence of absence. If GitHub marks
the exact approved base as protected and returns active branch rules, the
observer can confirm the absence of classic rules through a bounded GraphQL
read. It requires the same repository ID, branch and revision, an administrative
viewer, a null matching rule and a complete empty classic rule inventory.
This check needs read access only. Denials, partial responses, mismatches and
missing evidence block readiness. Active rules, operator checks and independent
review remain mandatory. No merge permission is granted by the observer.
