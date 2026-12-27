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

REST omission is not `false`. GraphQL `false` is not a distinguishable
configured value. Unobserved enforcement is not valid. The verifier stays
fail-closed and still requires explicit REST
`update_allows_fetch_and_merge: false`. Any alternate proof needs a separate
reviewed and owner-accepted design.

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

## Outstanding live evidence

Record non-secret request IDs, numeric rule-suite IDs, actor, ref, and
unchanged before/after SHAs for every probe. Missing evidence is a
certification blocker.

1. Pause conflicting canary credential issuance. Record ruleset versions,
   installation IDs, effective bypass lists and both branch SHAs. Confirm
   installed App permission scopes without exporting keys or tokens.
2. Create a fresh native canary publication under the isolated canary pins
   above. Record its base, head, prospective merge and tree. Refresh the
   eleven hosted checks and resolve threads. Do not reuse canary PR `#7`.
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
6. After architecture proof, independent review and owner acceptance of any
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
