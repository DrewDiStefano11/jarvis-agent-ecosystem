# Independent GitHub App review canary — host handoff

Keep `IntegrationScope.automatic` unset. Counted approvals remain required.
This successor replaces the live sequence in
[the 26 December canary record](app-review-canary-20261226.md). The protected
Codex host session owns credential custody, canary writes and live probes.
Do not change production rulesets from this handoff. Do not repeat the
ruleset REST or GraphQL readback experiments for
`update_allows_fetch_and_merge`. Those experiments are conclusively
unsuccessful.

**Subsequent verification requirement.** Follow the
[endpoint attribution and layered canary requirements](../routine-operation.md#destination-evidence)
before relying on any denial below. A rule suite by itself cannot identify the
merge API request. The observer and exact revision evidence remain unproven.
Regenerate v3 canary and ruleset readback signatures only after the new requirements pass.

## Current repository candidate

Use the exact reviewed implementation, owner-accepted policy and startup
fingerprint. Keep production automatic integration off until independently
verified canary enforcement and separate production proof both pass. The
production destination requires explicit REST `false` or the fresh,
owner-signed production evidence described below. A successful canary
cannot establish production behavior.

## Identities and fixture

| Role | App | App ID |
| --- | --- | --- |
| Governance | `jarvis-canary-governance-253` | `6366293` |
| Integrator | `jarvis-routine-integrator-253` | `6366235` |
| Independent reviewer | `jarvis-independent-reviewer-dd11` | `6200342` |

Canary repository: `DrewDiStefano11/jarvis-merge-canary-253`.

Known rulesets, unchanged by this handoff:

- Destination fence `30348018`: active, `~ALL` except literal `main`, update rule.
- Protected `main` `30348022`: counted approval, stale dismissal, thread
  resolution, strict base, eleven Actions contexts from App `15368`,
  `jarvis/independent-review` from App `6200342`, and
  `jarvis/integration-authority` from App `6366293`.

Secure custody of governance App `6366293` and integrator App `6366235`
remains unresolved. Confirm installed permission scopes on the host without
exporting keys or tokens. This session does not retrieve, recreate or
expose those credentials.

## Ruleset verification finding

Public and authenticated REST reads of ruleset `30348018` still return
`{"type":"update"}` with no `parameters` object on API versions `2022-11-28`
and `2026-03-10`. The same omission appears on
`GET /repos/.../rules/branches/canary/alternate`. GraphQL without an inline
fragment returns `"parameters": {}`. GraphQL with
`... on UpdateParameters { updateAllowsFetchAndMerge }` returned `false` for
`30348018` and the disabled probe `30348323`.

On 27 December 2026, 04:02–04:03 UTC, the owner-authorized host created
temporary canary ruleset `30604568` for nonexistent ref
`refs/heads/canary/setting-269-6ff14d4f7515`, sent explicit
`update_allows_fetch_and_merge: true` and then `false` with REST `2026-03-10`,
and deleted only that temporary ruleset. REST write responses, ruleset GET
and branch-rules GET omitted parameters for both writes. GraphQL returned
`false` for both writes. The original four rulesets, destination rule and
all 22 refs matched before and after. Request IDs for those configuration
reads are recorded on [PR #269](https://github.com/DrewDiStefano11/jarvis-agent-ecosystem/pull/269#issuecomment-8111435820)
and are not denial rule-suite IDs.

Do not repeat that experiment. REST omission is not `false`. GraphQL
`false` is not a distinguishable configured value. Unobserved enforcement
is not valid configuration evidence.

## Certification design

Canary certification (`certify_github_canary`) requires:

- destination ruleset shape: active branch target, `~ALL` except literal
  `main`, integrator absent from bypass, exactly one `update` rule
- if REST returns `parameters`, `update_allows_fetch_and_merge` must be
  explicit `false`; explicit `true`, empty parameters, or a missing update
  rule fail closed
- every destination, required-check and required-review denial must carry
  GitHub's `after_sha`, and that SHA's parents, head and tree must match
  the witnessed ordinary merge PUT for the exact reviewed PR
- each of those denials must postdate the live ruleset `updated_at`, and
  every later readback or `strict()` recheck must re-read the same
  ruleset id, `updated_at`, and `version_id` when GitHub returns it
- if REST omits `parameters`, certification still requires that bound
  destination denial; actor, ref and `before_sha` alone are not enough
- independent reviewer App identity, exact base/head/tree binding, review
  withdrawal, stale-candidate rejection, required CI, governance check,
  counted approval, and credential separation remain required

Production `seal_ruleset_readback` still requires an explicit REST
`update_allows_fetch_and_merge: false` unless a separately signed,
fresh production destination proof is supplied. Omitted production
parameters fail closed by default. Canary behavioral evidence is not
reused as production configuration proof.

## Production enrollment path

GitHub's official ruleset docs describe the `update` rule as restricting
who may update matching refs. The REST schema lists
`update_allows_fetch_and_merge` as a required parameter described as
upstream fetch-and-merge. Official docs do not say that an omitted
parameter means `false`. GraphQL `false` remains indistinguishable.
Unofficial client notes that treat omission as a default are not
certification evidence.

Rejected paths:

- treating REST omission or GraphQL `false` as configured `false`
- reusing a certified canary denial as production proof
- inferring production enforcement from matching ruleset shape alone

Chosen default-off path: a production-destination behavioral proof on the
production repository itself. Codex on the host must capture a
deliberately denied integrator `PUT /repos/{owner}/{repo}/pulls/{pr}/merge`
on the exact production destination with unchanged refs. Bind it to the exact candidate
`after_sha` parents/head/tree, recorded as a numeric rule-suite ID. The
independent verifier re-reads that denial with
`certify_production_destination`. Freshness is taken from GitHub's
rule-suite `pushed_at`, re-read on every verification, and expires after
60 seconds. Future-dated or out-of-window suites fail closed. The live
destination ruleset `updated_at` must be no later than that denial and
must match the certified revision on every recheck. The production denial
fallback requires a verified `version_id`. When the current detail omits
it, the protected observer must join the stable current configuration,
including authenticated bypass actors, to the latest history and full
version state. Keep the current and history timestamps separate. An
omitted or null state timestamp cannot establish the revision on its
own. Any uncertainty holds enrollment. Owner
acceptance must be an Ed25519 signature over the exact repository,
destination, candidate and suite, using the same owner-authority pattern
as `owner_acceptance_check`. A digest-shaped string is not acceptance.
The installed `MergeAdapters` must re-supply that signed proof, owner
key and revocation check on every `RoutineIntegrator.strict()` and
pre-send recheck. Sealing alone is not enough. `verify_rules` accepts
omitted production REST parameters only when that fresh signed proof is
supplied. Without it, enrollment stays fail-closed.
`IntegrationScope.automatic` stays unset until the owner accepts this
exact head, the live canary evidence, and a separately authorized
production proof window.

This session does not run the production or canary probes.

## First canary bootstrap

`integrate_once` under automatic pins needs a certified canary on a
different repository before it can mark a production PR ready or merge
it. That distinct-repository guard stays in force. The first canary
cannot be produced by standing production integration.

The supported bootstrap is a separately owner-authorized disposable
window on `DrewDiStefano11/jarvis-merge-canary-253` only:

1. The owner authorizes the canary window. This session does not mint,
   retrieve or handle App keys or tokens.
2. The host confirms installed scopes for Apps `6366293`, `6366235` and
   `6200342` without exporting credentials.
3. Create a fresh native canary publication under isolated canary pins.
   Do not reuse historical canary PR `#7`. The candidate must be a
   counted-review publication on a `codex/jarvis-` branch, limited to a
   routine path, with a distinct counted reviewer.
4. Run the ordinary denial and merge probes in the live sequence below
   with the disposable integrator App. Those probes are GitHub reads and
   owner-authorized canary writes. They are not production
   `integrate_once` and they do not enroll `IntegrationScope.automatic`.
5. After owner acceptance of the live canary evidence,
   `certify_github_canary` may sign the disposable record. Production
   enrollment still requires either an explicit production REST `false`
   or a separately authorized production destination proof.

No production probe or settings change is authorized by this handoff.

## Bootstrap for a live candidate

The repository retains no canary-native publication, workspace journal or
acknowledged draft for `DrewDiStefano11/jarvis-merge-canary-253`. Treat
[canary PR #7](https://github.com/DrewDiStefano11/jarvis-merge-canary-253/pull/7)
as historical. Its current head is owner-authored, has no App checks on the
prospective merge, and has no matching native publication on the permanent
host. A GitHub-only synthetic PR cannot produce a genuine
`ProtectedIntegration.governance_check` success.

The existing host entry points are:

- Native publication and handoff: standing draft publication, then
  `ProtectedIntegration._publication`. Governance success requires that
  acknowledged native history.
- Before either check is prepared, authenticate `CanaryCheckAcceptance`
  against the installed owner's public key and a live revocation source.
  Sign the canonical record without `signature` using
  `jarvis-owner-canary-checks-v1\0` followed by the ASCII digest. Bind the
  exact `GovernanceSubject` from GitHub, the separate production repository
  ID, the integrator bot and App IDs, both check App IDs, and a window of
  at most one hour. Use an enrolled canary scope with `automatic` unset.
- Reviewer check via `prepare_canary_independent_review_check` and
  `GitHubReader.publish_independent_review_check`, using the protected
  reviewer installation. Use `reconcile_canary_independent_review_check`
  for withdrawal during the authorized window.
- Governance check via `ProtectedIntegration.canary_governance_check`
  after the acknowledged native handoff. It reuses the native candidate,
  counted review, CI and routine path checks.
- Run the live merge and denial probes from the owner-authorized canary
  window. The production integrator still needs a certified canary.
- Certification: `certify_github_canary` and `seal_ruleset_readback`.

A fresh eligible canary candidate must be a native publication under
isolated, owner-accepted canary pins, authored by an enrolled publisher,
on a `codex/jarvis-` branch, limited to a routine path such as
`docs/premium-ui-shell.md`, with a distinct counted reviewer. Do not
synthesize a publication, signed review, settings readback, canary digest
or check success to start the sequence.

## Exact live canary evidence procedure

Codex on the permanent host runs this sequence. This repository session
does not run it. Capture only non-secret artifacts. Post the completed
record as a comment on [PR #269](https://github.com/DrewDiStefano11/jarvis-agent-ecosystem/pull/269).
Do not place keys, tokens or secret paths in that comment.

For every step, record: UTC time, actor login and ID, repository ID,
ruleset or check IDs, request IDs, numeric rule-suite IDs, ref names, and
before/after SHAs. Missing evidence is a certification blocker.

1. **Pause and snapshot.** Pause conflicting canary credential issuance.
   Record ruleset versions for `30348018` and `30348022`, installation IDs
   for Apps `6366293`, `6366235` and `6200342`, effective bypass lists, and
   `main` plus alternate SHAs. Confirm installed App permission scopes
   without exporting keys or tokens. Put the snapshot in the PR #269
   comment under heading `1. Snapshot`.
2. **Native publication.** Create a fresh native canary publication under
   isolated, owner-accepted canary pins. Record repository, PR number,
   branch, base, head, prospective merge and tree. Refresh the eleven
   hosted checks and resolve threads. Do not reuse canary PR `#7`. Put the
   publication receipt, native journal acknowledgement and SHAs in the
   PR #269 comment under heading `2. Native publication`.
   The certificate needs separate isolated CI and review denials for
   this same candidate. Each must predate the successful merge and follow
   the active ruleset revision. For CI the single failing active rule
   must say `Required status check "<context>" is expected.` for one
   required Actions context. For attributed review it must name
   `jarvis/independent-review` with the same exact wording. Verify each
   ruleset source, App binding, witnessed attempt and unchanged refs.
   Stop certification on changed or ambiguous wording.
3. **Reviewer-gate denial.** Test missing review and pending or failed CI
   independently through separately authorized disposable fixture operations.
   Record actual responses for integrator App `6366235`, rule-suite IDs
   when emitted, actor, ref and unchanged SHAs under heading
   `3. Reviewer denial`. Governance requires both green CI and a current
   review. If withholding a prerequisite also prevents governance success,
   preserve the combined denial as a diagnostic. It cannot qualify as
   either isolated denial. Never fabricate a success or modify the gates.
4. **Withdrawal, expiry and stale evidence.** Revoke the local proof and
   confirm the protected integrator holds before minting a merge token.
   Local revocation alone does not dismiss a GitHub review. Separately,
   with authorized GitHub dismissal or replacement, run
   `reconcile_canary_independent_review_check` and confirm the bound
   check reports failure. Test enforcement only under the separate
   disposable fixture permission. A reported failure does not establish
   that a check was missing. Preserve the hold if the precise certificate
   evidence cannot be obtained. On sacrificial fixtures, exercise proof
   expiry, governance revocation, wrong-source checks, and a changed head
   or base. Put each denial or hold, with rule-suite ID when GitHub emits
   one, in the PR #269 comment under heading `4. Withdrawal and expiry`.
5. **Destination denial and successful merge.** After a fresh independent
   review, publish `prepare_canary_independent_review_check` and
   `ProtectedIntegration.canary_governance_check` using the exact
   unrevoked `CanaryCheckAcceptance`. Keep `automatic` unset. Confirm GitHub evaluates both
   App checks on the recorded test merge. Create a disposable alternate
   branch at the exact same base if needed; leave the historical
   `canary/alternate` ref intact. Retarget the PR, attempt the integrator
   merge, and record the update-rule denial with both refs unchanged.
   Capture the denial `after_sha` and confirm its parents are the
   alternate base plus the reviewed head, and that its tree matches the
   successful merge tree. Restore `main` and refresh evidence. On any
   prospective merge, base or head drift obtain a newly signed
   `CanaryCheckAcceptance` and reissue both checks against the new
   subject before continuing. Complete
   one owner-authorized App merge. Read back actor, parents, tree and
   final refs. Put the destination rule-suite ID, `after_sha`, merge SHA,
   parents, tree and actor in the PR #269 comment under heading
   `5. Destination denial and merge`.
6. **Seal only after owner acceptance.** After architecture proof,
   independent review of the exact #269 head, and owner acceptance, seal
   `GitHubCanary` with `certify_github_canary`. `required_review_denied`,
   `required_check_denied` and
   `retarget_denied_with_both_refs_unchanged` must be numeric rule-suite
   IDs whose `after_sha` binds the exact candidate. Issue
   `seal_ruleset_readback` only if the production destination REST read
   returns explicit `update_allows_fetch_and_merge: false`, or after a
   separately owner-accepted production destination proof is captured and
   certified. If that field is still omitted and no fresh production
   proof exists, stop. Do not treat omission, GraphQL `false`, or the
   canary denial as production certification. Restore the pre-test
   ruleset if certification does not complete. Put the signed non-secret
   receipt digests, not keys, in the PR #269 comment under heading
   `6. Certification`.

Leave `IntegrationScope.automatic` unset until step 6 succeeds and the
owner accepts production enrollment.

## Owner actions

- Keep production protections unchanged until a separately accepted
  installation.
- Authorize only the disposable canary window above.
- If production REST still omits the update flag, separately authorize a
  production destination proof window. That window is not implied by
  canary success.
- Accept or reject this verifier change against the exact head, tree
  and live evidence.
- Leave App private keys and tokens in their installed services.

## Credential custody

Set `MergeAdapters.signing_key` to the protected `AppAssertionProvider`.
Pin the role's RSA public key and supply the durable issuance hold and
the fixed JWT issuer returning a `SecretStr`. The private key stays
inside that role. Use `MergeAdapters.ruleset_readback` to fetch the
fresh observation signed by the separately authorized verifier.
Do not place key material, tokens or credential paths that reveal secrets
in GitHub comments or this record.
