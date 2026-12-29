# Authenticated GitHub PR observation

This milestone supplies private observation services; it does not register a model
tool or publication HTTP route. Callers must resolve task/runtime authority before
instantiating the configured repository reader. The collector is not a credential
exporter, test runner, coding engine or authorization importer.

## Configured repository and credentials

`RepositoryTarget` binds a stable numeric repository ID, owner/name, approved base
branch and `codex/` feature namespace. Repository transfer or mismatch refuses.
Malformed repository IDs or non-string names also refuse through the sanitized
`GITHUB_REPOSITORY_IDENTITY_CHANGED` / 409 envelope before any PR observation.
The feature ref must stay inside that namespace and cannot equal the base. The
operator policy additionally requires at least one independent current-head
approval and configured mandatory checks. Defaults retain `backend`, `frontend`,
`repository-integrity` and `runtime-browser` from the existing Actions workflow.

`WindowsCredentialBroker` resolves a pre-provisioned generic Credential Manager
entry named `Jarvis/GitHub/<operator-selected-name>`. Its native blob is UTF-16LE
and never a repository file. The service does not provision or export credentials.
A trusted broker for repository-restricted GitHub App installation tokens can
implement `CredentialBroker`; token refresh remains inside that boundary.

Tokens are resolved anew for every API call. Authentication expiry/revocation
returns `GITHUB_AUTHENTICATION_REQUIRED`; a missing credential returns
`GITHUB_CREDENTIAL_UNAVAILABLE`. Provider payloads and credential-bearing HTTP
exceptions are excluded from domain error diagnostics. Native credential buffers
are cleared before returning them to Windows. No candidate/test subprocess is
given a broker or token.

`collect` requires an explicit nonempty, unique tuple of positive numeric
`publisher_ids` (at most 256), resolved from the complete persisted publication
authority by its trusted caller. Omitting or weakening that input refuses before
provider access; the collector cannot infer completeness from review payloads.
The PR author and every supplied publisher remain excluded from independent review.
Headerless HTTP 403 secondary rate limits are recognized from the bounded JSON
error message and produce a 60-second durable retry request. Ordinary access denial
remains an access error, and provider prose never enters returned diagnostics.

PR #126 review follow-up: 87 collector/transport/readiness tests passed, including
mandatory publisher authority, a distinct publisher's approval, headerless limits,
ordinary access errors, bounded bodies and credential-safe errors. Ruff, the isolated
migration roundtrip, frontend typecheck/ESLint, 234 Vitest tests and build passed.
CI collection covers 2,702 cases after these additions. The prior full-suite CI
baseline is `b480beb`; current-head hosted CI must rerun after publication.

The private transport uses only `https://api.github.com`, disables redirects,
environment proxy/netrc credentials and reused cookies, limits response size and
pagination, and validates the configured repository identity independently.
Server retry instructions are represented as `GitHubRetry.retry_after_seconds`.
This service does not sleep or replay mutations; a durable scheduler must persist
retry position and re-resolve authority before another call.

## Evidence and readiness

The collector binds REST check runs and commit statuses to the current remote PR
head. It retains only the latest attempt for each provider/context. Required App
identity is preserved. Duplicate or ambiguous evidence, missing checks, cancelled,
skipped, stale, unknown and failed results cannot satisfy a required check.

Reviews and GraphQL review threads retain original source association. PR-author
and configured publisher identities cannot count as independent approvals. The
collector independently checks current repository write/admin/maintain permission
for each human reviewer. Bots require the separate App proof described below. Old
approvals never count for new source. An unresolved old finding or outstanding
change request remains visible. A later comment cannot erase a change request.

REST PR metadata is read again after collection. The collector also resolves the
live base branch directly: `PR.base.sha` can be older than the actual branch tip.
Remote-head drift or a base differing from the approved base blocks readiness.
The observation is a point-in-time result; a later consumer must collect fresh
evidence rather than reusing an old readiness result as mutation authority.

Legacy protection and active branch rules are combined with the operator's
mandatory policy. Inaccessible protection is unknown and blocks readiness. A 404
alone proves nothing; authenticated live branch metadata must positively report
an unprotected branch before absence can be accepted. Active rules and operator
checks and review still apply. Unsupported deployment, code-owner, last-push approval, signature or
other rules produce explicit blockers. The service never reports success by
ignoring a requirement it cannot verify.

`PullRequestReadiness` identifies the repository, PR and exact SHA, reports
blockers and stale evidence references, and always sets
`automatic_merge_allowed=false`. A PR must be open, non-draft and positively
mergeable before it can be reported ready for manual merge. GitHub's merge-policy
state must also be `clean`; conflict-free source alone cannot override blocked,
behind, unstable or unknown provider policy state.

## Validation scope

Unit tests cover stale heads, failed checks, attempt ordering, provider mismatch,
identity/branch escapes, collection bounds, partial GraphQL errors, unresolved
findings, credential redaction, rate limits and live versus cached base identity.
A read-only authenticated observation was also run against real PR #119, finding
12 check/status records, one review and two threads. After resolving the live base
and positively unprotected branch, readiness still refused: the mandatory
`backend` aggregate was unconfirmed and an independent current-head review was
missing. Stale review and thread evidence remained identified explicitly.

This is not the required real commit/push/draft-PR acceptance test. Native commit
execution, durable publication, approved validation admission and correction
orchestration remain subsequent milestones.

Protocol references: [checks](https://docs.github.com/en/rest/checks/runs),
[effective branch rules](https://docs.github.com/en/rest/repos/rules#get-rules-for-a-branch),
[protection](https://docs.github.com/en/rest/branches/branch-protection), and
[rate limits](https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api).

Renewed review hardening: malformed top-level or nested protection objects are
rejected as `GITHUB_OBSERVATION_INVALID` (502), including empty lists that must
not silently remove requirements. Attribute errors from malformed observation
shapes receive the same sanitized envelope. Reset-derived retry delays share the
one-day maximum with `Retry-After`; oversized numeric resets cannot indefinitely
postpone a durable observation. All 99 focused collector/transport/readiness
tests and backend Ruff checks passed for these changes.

## Optional protected GitHub App reviewer

Only native host composition can supply a frozen ReviewerApp on RepositoryTarget
or pass it to configure_observation. Leave it unset until an administrator has
independently pinned the App, installation, owner, bot numeric ID, slug, RSA
public modulus and local proof file. Keep that file in an administrator-owned,
non-reparse directory with read-only access for the observer. No API request,
model output, review body, user-editable proof key or repository file can
configure this trust. Rotate the public pin when rotating the App key.

For the protected App path, first verify the registered App, installation,
single selected repository, owner, bot identity, scope and suspension state.
The reviewer installation has read access to Contents, Metadata and Commit
statuses and write access to Checks and Pull requests. Do not grant Actions
or Contents write to the reviewer. Use narrower tokens for each purpose,
with implicit Metadata read.

| Reviewer purpose | Read | Write |
| --- | --- | --- |
| `review` | Checks, Contents, Commit statuses | Pull requests |
| `independent-review` | Contents, Pull requests, Commit statuses | Checks |
| `review-proof` | Contents | None |

Use the distinct [status reader](production-publication.md#optional-isolated-status-reader)
for the independent Actions and approval readback. The enrollment probe
alone confers no permission to approve work. Preserve the separate
decision authority, restricted signing identity and Windows role guards.
The key must remain outside the publisher, API, model, workspace and guest.

For an open candidate, `deliver_review` requires a current signed decision
covering the exact low-risk data diff, native validation and CI attempt.
The controller independently verifies that decision and current authority.
Keep the reviewer-only `review-claims` directory durable. Reserve the
candidate before sending the single approval. Match the observed approval
ID and submission time to the claim before signing, and require confirmed
token deletion. Hold an ambiguous POST. An exact existing approval can be
reconciled against the original claim. Never issue a second approval to
recover a lost response.

After merge, `refresh_merged_review` accepts only a controller-derived
`ReleaseRead` and the same recorded decision, claim and observed approval.
Require protected main, the exact merge, current CI and a live
`guard(report, release)` on each pass. This operation cannot recreate a
claim, missing receipt or missing approval. Supply only the typed
`ReviewProofRequest` to the role-specific signer. Recheck authorization
and observation before replacing the proof. The protected proof directory
must permit atomic replacement by the reviewer, with read-only access
limited to separately authorized consumers. Check the new file's owner
and permissions on every reopen. An unreadable file or uncertain
withdrawal requires a fresh authorized attempt.

The proof file is ASCII issued:installed:signature with Unix seconds and standard
base64 RSA PKCS1v15 SHA256 signature over the colon-delimited ASCII fields
jarvis-review-v1, app ID, installation ID, owner ID, bot ID, slug, repository ID,
owner/name, base ref, PR number, base SHA, head SHA, review ID, issued, installed.
It expires after 60 seconds. Regenerate before a fresh observation. Fail closed
on clock skew, absent proof, key mismatch, prior-installation approval, or changed
scope. A proof only confirms eligibility for one GitHub approval. The existing
review order, independent author and publisher exclusions, exact head, live
base, unresolved findings, checks, GitHub merge policy and native authorization
still apply. It cannot create an approval, authorize execution or perform a merge.
