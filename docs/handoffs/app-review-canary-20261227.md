# Independent GitHub App review canary — host handoff

Keep `IntegrationScope.automatic` unset. Counted approvals remain required.
This successor replaces the live sequence in
[the 26 December canary record](app-review-canary-20261226.md). The protected
Codex host session owns credential custody, canary writes and live probes.
Do not change production rulesets from this handoff. Do not repeat the
ruleset REST or GraphQL readback experiments for
`update_allows_fetch_and_merge`. Those experiments are conclusively
unsuccessful.

## Current repository candidate

The combined App-review implementation, fail-closed regression coverage and
this handoff are published together against current `main` after PR #266.
Counted-review installations keep their previous policy encoding.

Certification design verdict: genuine GitHub-attributed behavioral evidence
can certify the disposable canary destination fence when REST omits the
update parameter. REST omission is never `false`. GraphQL `false` is never
a distinguishable configured value. Production enrollment still requires an
explicit REST `false` on the production destination ruleset. Canary denial
does not prove the production flag. `IntegrationScope.automatic` stays
unset until real evidence passes and the owner accepts the exact head.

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
- if REST omits `parameters`, certification succeeds only with a numeric
  GitHub rule-suite denial of the integrator App update on the exact
  alternate destination, with unchanged refs
- independent reviewer App identity, exact base/head/tree binding, review
  withdrawal, stale-candidate rejection, required CI, governance check,
  counted approval, and credential separation remain required

Production `seal_ruleset_readback` and `verify_rules` still require an
explicit REST `update_allows_fetch_and_merge: false`. Omitted production
parameters fail closed. Canary behavioral evidence is not reused as
production configuration proof.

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
- Reviewer check: `prepare_independent_review_check` and
  `GitHubReader.publish_independent_review_check` under isolated canary
  `IntegrationScope.automatic` pins. Production automatic scope stays unset.
- Governance check: `ProtectedIntegration.governance_check(ref, independent_reader)`
  after the native handoff. `prepare_routine_check` also requires those App
  pins, an enrolled publisher author, and branch `codex/jarvis-` plus 32 hex
  characters.
- Integrator pass: `app.routine_host.integrate_once`.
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
3. **Reviewer-gate denial.** Withhold reviewer success. Using integrator
   App `6366235`, capture GitHub denial, unchanged `main`, and the numeric
   rule-suite ID. Then isolate the reviewer gate: publish both legitimate
   App successes, withdraw reviewer success while governance success
   remains visible, retry the ordinary App merge, and capture the new
   denial. Never mint a synthetic success. Put both rule-suite IDs,
   actor, ref and unchanged SHAs in the PR #269 comment under heading
   `3. Reviewer denial`.
4. **Withdrawal, expiry and stale evidence.** Dismiss or revoke the signed
   review. Confirm the protected integrator holds before minting a merge
   token. Reconcile with `reconcile_independent_review_check`, confirm the
   bound checks fail, and retry the ordinary App merge. Require GitHub
   denial and unchanged refs. On sacrificial fixtures, exercise proof
   expiry, governance revocation, wrong-source checks, and a changed head
   or base. Put each denial or hold, with rule-suite ID when GitHub emits
   one, in the PR #269 comment under heading `4. Withdrawal and expiry`.
5. **Destination denial and successful merge.** After a fresh independent
   review, publish `prepare_independent_review_check` and
   `ProtectedIntegration.governance_check`. Confirm GitHub evaluates both
   App checks on the recorded test merge. Create a disposable alternate
   branch at the exact same base if needed; leave the historical
   `canary/alternate` ref intact. Retarget the PR, attempt the integrator
   merge, and record the update-rule denial with both refs unchanged.
   Restore `main`, refresh evidence, and complete one owner-authorized App
   merge. Read back actor, parents, tree and final refs. Put the
   destination rule-suite ID, merge SHA, parents, tree and actor in the
   PR #269 comment under heading `5. Destination denial and merge`.
6. **Seal only after owner acceptance.** After architecture proof,
   independent review of the exact #269 head, and owner acceptance, seal
   `GitHubCanary` with `certify_github_canary`. `required_review_denied`
   must be the numeric rule-suite ID for the failed reviewer check on the
   exact base, head and tree used for the successful merge.
   `retarget_denied_with_both_refs_unchanged` must be the numeric
   destination update denial. Issue `seal_ruleset_readback` only if the
   production destination REST read returns explicit
   `update_allows_fetch_and_merge: false`. If that field is still omitted,
   stop. Do not treat omission or GraphQL `false` as production
   certification. Restore the pre-test ruleset if certification does not
   complete. Put the signed non-secret receipt digests, not keys, in the
   PR #269 comment under heading `6. Certification`.

Leave `IntegrationScope.automatic` unset until step 6 succeeds and the
owner accepts production enrollment.

## Owner actions

- Keep production protections unchanged until a separately accepted
  installation.
- Authorize only the disposable canary window above.
- Accept or reject this verifier change against the exact head, tree
  and live evidence.
- Leave App private keys and tokens in their installed services.

## Credential custody

Use the existing protected launcher callbacks `MergeAdapters.signing_key`
and `MergeAdapters.ruleset_readback`. Resolve vault targets on the host.
Do not place key material, tokens or credential paths that reveal secrets
in GitHub comments or this record.
