# Independent GitHub App review canary — host handoff

Keep `IntegrationScope.automatic` unset. Counted approvals remain required.
This successor replaces the live sequence in
[the 26 December canary record](app-review-canary-20261226.md). The protected
Codex host session owns credential custody, canary writes and live probes.
Do not change production rulesets from this handoff.

## Current repository candidate

The combined App-review implementation, fail-closed regression coverage and
this handoff are published together against current `main`. Counted-review
installations keep their previous policy encoding. The destination verifier
still requires an explicit REST `update_allows_fetch_and_merge: false`.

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

## Ruleset verification finding

Public and authenticated REST reads of ruleset `30348018` still return
`{"type":"update"}` with no `parameters` object on API versions `2022-11-28`
and `2026-03-10`. The same omission appears on
`GET /repos/.../rules/branches/canary/alternate`. GraphQL without an inline
fragment returns `"parameters": {}`. GraphQL with
`... on UpdateParameters { updateAllowsFetchAndMerge }` currently returns
`false` for both `30348018` and the disabled probe `30348323`. No observed
ruleset returned `true`, so GraphQL has not been shown to distinguish a
configured false value from a default. REST omission is not `false`.
Unobserved enforcement is not valid. The verifier stays fail-closed.

A later verifier change may consume GraphQL only after the host records both
boolean values on disposable rulesets and proves the live destination denial.
Until then, certification needs behavioral evidence, not a readback default.

## Outstanding live evidence

Record non-secret request IDs, numeric rule-suite IDs, actor, ref, and
unchanged before/after SHAs for every probe. Missing evidence is a
certification blocker.

1. Pause conflicting canary credential issuance. Record ruleset versions,
   installation IDs, effective bypass lists and both branch SHAs. Confirm
   installed App permission scopes without exporting keys or tokens.
2. Refresh a synthetic PR or canary PR `#7` onto a recorded base, head, test
   merge and tree. Refresh the eleven hosted checks and resolve threads.
3. Withhold reviewer success. Using the real integrator App, capture GitHub
   denial, unchanged `main`, and the numeric rule-suite ID. Isolate the
   reviewer gate: publish both legitimate App successes, then withdraw
   reviewer success while governance success remains visible. Never mint a
   synthetic success.
4. Dismiss or revoke the signed review. Confirm the protected integrator
   holds before minting a merge token. Reconcile with
   `reconcile_independent_review_check`, confirm the bound checks fail, and
   retry the ordinary App merge. Require GitHub denial and unchanged refs.
   Exercise expiry, governance revocation, wrong-source checks, and a
   changed head or base on sacrificial fixtures.
5. After a fresh independent review, publish
   `prepare_independent_review_check` and
   `ProtectedIntegration.governance_check`. Confirm GitHub evaluates both
   App checks on the recorded test merge. Retarget the PR, attempt the
   integrator merge, and record the update-rule denial with both refs
   unchanged. Restore `main`, refresh evidence, and complete one
   owner-authorized App merge. Read back actor, parents, tree and final refs.
6. On a disposable destination ruleset, write
   `update_allows_fetch_and_merge` first `true` then `false`. Record REST
   ruleset GET, REST branch-rules GET, GraphQL without a fragment, and
   GraphQL `updateAllowsFetchAndMerge` for each write. Restore the original
   destination configuration. Do not treat any omitted or empty parameter
   object as `false`.
7. After architecture proof, independent review and owner acceptance of any
   later verifier change, seal `GitHubCanary` with `certify_github_canary`
   and issue a fresh `seal_ruleset_readback`. `required_review_denied` must
   be the numeric rule-suite ID for the failed reviewer check on the exact
   base, head and tree used for the successful merge. Restore the pre-test
   ruleset if certification does not complete.

## Owner actions

- Keep production protections unchanged until a separately accepted
  installation.
- Authorize only the disposable canary window above.
- Accept or reject any later verifier change against the exact head, tree
  and live evidence.
- Leave App private keys and tokens in their installed services.

## Credential custody

Use the existing protected launcher callbacks `MergeAdapters.signing_key`
and `MergeAdapters.ruleset_readback`. Resolve vault targets on the host.
Do not place key material, tokens or credential paths that reveal secrets
in GitHub comments or this record.
