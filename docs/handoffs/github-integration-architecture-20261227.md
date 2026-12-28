# Production GitHub Integration Architecture & Standing Authorization Design Handoff

Date: 2026-12-27  
Author: Gemini (Independent Research & Architecture Workstream)  
Baseline `main`: `5a4dc8b7c8eea7d6ef04b9446356c0410b385e39`  
Related active PRs: PR #269 (`cursor/app-review-integration-d538`, Grok-owned), PR #267 (`codex/protected-worker-1227`, Codex-owned)

This handoff resolves **Priority 1** (the production GitHub integration architecture blocker) and **Priority 5** (reducing unnecessary recurring owner interaction while preserving fail-closed security and least privilege). It does not modify PR #269, PR #267, repository protections, or production credentials.

---

## 1. Executive Summary: Why Current Production Automatic Integration Remains Blocked

Even after PR #269 lands its canary destination-denial fallback, **two architectural blockers prevent unattended automatic integration (`IntegrationScope.automatic`) on `DrewDiStefano11/jarvis-agent-ecosystem`**:

1. **Non-fork `update_allows_fetch_and_merge` omission permanently blocks production `seal_ruleset_readback` and `verify_rules`:**
   - In GitHub's OpenAPI specification (`RepositoryRuleUpdate`) and backend implementation, `parameters.update_allows_fetch_and_merge` (*"Branch can pull changes from its upstream repository"*) controls fork-to-upstream synchronization (`POST /repos/{owner}/{repo}/merge-upstream`, UI *"Sync fork"*) and **applies exclusively to forked repositories (`repository.fork == true`)**.
   - On any **non-fork repository** (`fork == false`, `parent` absent, `source` absent — true of both canary `DrewDiStefano11/jarvis-merge-canary-253` and production `DrewDiStefano11/jarvis-agent-ecosystem`), GitHub has no upstream parent repository, `POST /repos/{owner}/{repo}/merge-upstream` is architecturally unavailable (HTTP 422), REST ruleset readback **deterministically omits `parameters`** on `{"type": "update"}` regardless of whether `true` or `false` was written, and GraphQL `... on UpdateParameters { updateAllowsFetchAndMerge }` deterministically returns `false` for both writes (empirically confirmed on 27 Dec 2026 via temporary canary ruleset `30604568`).
   - Because PR #269 retains `allow_unobserved_update_flag=False` in production `seal_ruleset_readback` and `verify_rules` (`apps/api/app/routine_merge_authority.py`), production automatic integration can **never** be enrolled on `DrewDiStefano11/jarvis-agent-ecosystem` under explicit REST `false`.

2. **Counted collaborator approvals (`required_approving_review_count >= 1`) require recurring human intervention by Drew on every routine PR:**
   - `verify_main_rules` (`apps/api/app/routine_integration.py`) currently requires `required_approving_review_count >= 1` on `refs/heads/main`.
   - On GitHub, custom GitHub App installations (`jarvis-independent-reviewer-dd11[bot]`, App `6200342`) cannot be added as repository collaborators (`author_association == "NONE"`, collaborator permission `"none"`). Their `APPROVED` pull request reviews **never satisfy `required_approving_review_count >= 1`**, leaving `pull_request.mergeable_state == "blocked"` (`REVIEW_REQUIRED`).
   - Because Drew (`owner_id = 128870501`) is the sole human collaborator on `DrewDiStefano11/jarvis-agent-ecosystem`, keeping `required_approving_review_count >= 1` forces Drew to manually approve every routine PR — violating Requirement 8 (*"No recurring human approval for eligible routine changes"*).
   - Conversely, setting `required_approving_review_count: 0` **without** restricting who may execute `PUT /repos/{owner}/{repo}/pulls/{number}/merge` on `main` is unsafe: once `jarvis/independent-review` and `jarvis/integration-authority` Check Runs succeed on `merge_commit_sha`, those Check Runs remain `"success"` on GitHub after JARVIS's 60-second RSA review receipt expires (or after local SQLite `POLICY_REVOKED` / emergency stop, or before `reconcile_independent_review_check` runs), which would allow another `contents: write` token (such as a standing draft publisher token) to merge the PR directly via GitHub's API.

---

## 2. Primary-Source Evaluation of Candidate GitHub Architectures

All candidate GitHub mechanisms were evaluated against the eight mandatory properties:
1. Genuine independent automated review
2. Exact reviewer App identity verification
3. Exact candidate and destination binding
4. Required CI enforcement
5. Review withdrawal and expiration enforcement
6. Denial of unauthorized merges
7. Protected integration
8. No recurring human approval for eligible routine changes

| Candidate Architecture | Supported on `DrewDiStefano11/jarvis-agent-ecosystem`? | Satisfies All 8 Properties + $0 Cost? | Primary Failure / Verdict |
| --- | --- | --- | --- |
| **A. GitHub Merge Queue (`merge_queue` ruleset)** | **No** | No | Merge queues are restricted to **organization-owned** public repositories or GitHub Enterprise Cloud private org repositories; unavailable on user-owned repositories (`owner.type == "User"`). Does not resolve counted App approvals or non-fork `update` parameter omission. |
| **B. Copilot Code Review Auto-Approval** (*Allow Copilot approvals to count toward merge requirements*) | Yes (paid plans only) | **No** | Requires paid GitHub Copilot plan + AI credits (violates `$0.00` usage mandate). Platform privilege is hardcoded exclusively to `copilot-pull-request-reviewer[bot]`, not self-hosted `ReviewerApp` (`6200342`), and cannot emit JARVIS's offline RSA `jarvis-review-v1` receipt. |
| **C. Machine-User Collaborator Account (2nd human/bot GitHub user with write access)** | Yes | **No (degraded custody & recurring maintenance)** | User accounts cannot hold `checks: write` (only GitHub Apps can publish `integration_id`-pinned Check Runs) and require fine-grained PAT lifecycle renewal rather than 1-hour ephemeral RS256 installation tokens. |
| **D. Custom Deployment Protection Rules (`deployment_protection_rule` webhook App on Actions Environments)** | Yes | **No** | Gates GitHub Actions workflow jobs targeting an Environment, **not** Git ref updates or `PUT /pulls/{number}/merge` calls by `contents: write` credentials. |
| **E. Recommended: Layered Three-Ruleset + Attributed Production Destination-Denial Architecture (`L3R-APD`)** | **Yes (supported today on user-owned Free/Pro repos)** | **Yes — satisfies all 8 properties at $0.00** | Uses GitHub ruleset layering on `refs/heads/main` (empty-bypass policy ruleset + single-purpose `update` ruleset with `Integration` `bypass_mode: "pull_request"` only for the Integrator App) plus an attributed two-parent merge Rule-Suite denial on a non-`main` probe ref in the **production** repository bound to ruleset `updated_at` and shape. |

### Authoritative Primary Sources

- **Rulesets & `Restrict updates` (`update` rule):** [Available rules for rulesets — GitHub Docs](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/available-rules-for-rulesets)
- **REST OpenAPI `RepositoryRuleUpdate` & `update_allows_fetch_and_merge`:** [REST API endpoints for rules — GitHub Docs](https://docs.github.com/en/rest/repos/rules) and [Terraform `github_repository_ruleset` specification](https://registry.terraform.io/providers/integrations/github/latest/docs/resources/repository_ruleset#update_allows_fetch_and_merge-1) (*"Branch can pull changes from its upstream repository. This is only applicable to forked repositories."*)
- **Upstream fork sync (`merge-upstream` unavailable on non-forks):** [Sync a fork branch with the upstream repository (`POST /repos/{owner}/{repo}/merge-upstream`) — GitHub Docs](https://docs.github.com/en/rest/branches/branches#sync-a-fork-branch-with-the-upstream-repository)
- **Rule layering & intersection of bypass lists:** [About rulesets: Rule layering — GitHub Docs](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/about-rulesets#about-rule-layering) (*"If multiple rulesets target the same branch... the most restrictive version of the rule applies"*; an actor must hold bypass permission on every blocking ruleset)
- **Pull-request-only bypass (`bypass_mode: "pull_request"`):** [Creating rulesets for a repository: Granting bypass permissions — GitHub Docs](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/creating-rulesets-for-a-repository#granting-bypass-permissions-for-your-branch-or-tag-ruleset)
- **Required status checks on head SHA vs. test merge SHA (`refs/pull/{n}/merge`):** [Troubleshooting required status checks — GitHub Docs](https://docs.github.com/en/pull-requests/how-tos/merge-and-close-pull-requests/troubleshooting-required-status-checks) (*"Test merge commit has a status: The test merge commit must pass. Test merge commit has no status: The head commit must pass."*)
- **Merge queue organization-only restriction:** [Managing a merge queue — GitHub Docs](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/configuring-a-merge-queue/managing-a-merge-queue)
- **Copilot Code Review counted approval plan & billing requirements:** [Configuring automatic code review by Copilot — GitHub Docs](https://docs.github.com/en/copilot/using-github-copilot/code-review/configuring-automatic-code-review-by-copilot)
- **GitHub App installation token permissions (`checks: write`, `contents: write`, `pull_requests: write`):** [Permissions required for GitHub Apps — GitHub Docs](https://docs.github.com/en/rest/authentication/permissions-required-for-github-apps)

---

## 3. Detailed Specification of Recommended Architecture (`L3R-APD`)

### 3.1 Four Separated GitHub App / Credential Principals

To ensure no automated process ever shares `User(owner_id)` identity or merge capability:

| Role | Principal Type | Required Repository Permissions | May Merge to `main`? | May Push `codex/jarvis-*`? |
| --- | --- | --- | --- | --- |
| **Publisher** (`Jarvis/GitHub/standing-draft`) | Dedicated GitHub App (recommended over owner PAT so `owner_id not in publisher_ids`) | `contents: write`, `pull_requests: write` (`metadata: read`) | **Denied server-side** by Ruleset B (`update` on `main`) | Yes (listed in Ruleset C `destination_bypass_app_ids`) |
| **Independent Reviewer** (App `6200342`) | GitHub App + offline RSA receipt signer | `pull_requests: write`, `checks: write`, `contents: read` | **Denied** (no `contents: write` + blocked by Ruleset B) | No |
| **Governance Verifier** (App `6366293`) | GitHub App | `checks: write`, `contents: read`, `pull_requests: read`, `actions: read` | **Denied** (no `contents: write` + blocked by Ruleset B) | No |
| **Routine Integrator** (App `6366235`) | GitHub App (mints read/PR-ready token first; mints `contents: write` token only after SQLite `MERGE_CLAIM`) | `contents: write`, `pull_requests: write`, `actions: read`, `checks: read` | **Yes — sole PR-merge actor on `main`**, still bound by Ruleset A (`bypass_actors: []`) | **Denied server-side** by Ruleset C (`update` on `~ALL` except `main`) |
| **Rules Verifier** | Read-only settings reader + offline Ed25519 key (`rules_verifier_key`) | `administration: read` (to read ruleset `bypass_actors` and `/rulesets/rule-suites/{id}`) | **Denied** (read-only) | No |

### 3.2 Three Layered Active Branch Rulesets

#### Ruleset A — `main-policy-gate`
- **Target:** `branch`, `enforcement: "active"`, `conditions: {"ref_name": {"include": ["refs/heads/main"], "exclude": []}}`
- **Bypass list:** **`[]` (STRICTLY EMPTY — zero bypass actors, including Integrator and Owner)**
- **Rules:**
  1. `deletion`
  2. `non_fast_forward`
  3. `pull_request`:
     - `required_approving_review_count: 0` *(permitted in JARVIS verifier **only** when Ruleset B + `review_app_id` + `governance_app_id` are active and verified; JARVIS's internal `RepositoryTarget.minimum_approvals = 1` remains enforced via `ReviewerApp.confirms()`!)*
     - `dismiss_stale_reviews_on_push: true`
     - `required_review_thread_resolution: true`
     - `allowed_merge_methods: ["merge"]` *(prevents squash/rebase from altering the verified two-parent `merge_commit` tree)*
  4. `required_status_checks`:
     - `strict_required_status_checks_policy: true`
     - All 11 `CI_JOBS` pinned to `integration_id: 15368` (GitHub Actions)
     - `jarvis/independent-review` pinned to `integration_id: <review_app_id>` (`6200342`)
     - `jarvis/integration-authority` pinned to `integration_id: <governance_app_id>` (`6366293`)

#### Ruleset B — `main-merge-actor-gate`
- **Target:** `branch`, `enforcement: "active"`, `conditions: {"ref_name": {"include": ["refs/heads/main"], "exclude": []}}`
- **Rules:** **Exactly `[ {"type": "update"} ]`** (no other rules)
- **Bypass list:**
  - `[{"actor_type": "Integration", "actor_id": <integrator_app_id>, "bypass_mode": "pull_request"}]`
  - *(Optional owner lane, **only** if `owner_id not in scope.publisher_ids` so no automated service holds an owner PAT)*: `{"actor_type": "User", "actor_id": <owner_id>, "bypass_mode": "pull_request"}`. Even with this entry, Ruleset A (`bypass_actors: []`) still forces Drew's non-routine PRs to pass all 11 CI jobs, `jarvis/independent-review`, thread resolution, and `jarvis/integration-authority` (issued via `prepare_owner_check` from Drew's Ed25519 `OwnerAcceptance`), and `bypass_mode: "pull_request"` still blocks direct `git push origin main`!

#### Ruleset C — `non-main-destination-fence`
- **Target:** `branch`, `enforcement: "active"`, `conditions: {"ref_name": {"include": ["~ALL"], "exclude": ["refs/heads/main"]}}`
- **Rules:** `[ {"type": "update"} ]`
- **Bypass list:** Publisher App(s) in `destination_bypass_app_ids` (and optionally `User(owner_id)`), with **Integrator App (`pins.app_id`), Reviewer App (`pins.review_app_id`), and Governance App (`pins.governance_app_id`) strictly absent**.

### 3.3 Why `L3R-APD` Solves Both the Stale-Check Window and the Omitted REST Parameter

1. **Closing the 60-second RSA proof expiry / withdrawal window without human counted reviews:**
   - When `required_approving_review_count == 0` on Ruleset A, GitHub evaluates `jarvis/independent-review` and `jarvis/integration-authority` on `pr.merge_commit_sha`.
   - Because Ruleset B enforces `{"type": "update"}` on `refs/heads/main` and grants `bypass_mode: "pull_request"` **only** to the Integrator App (`6366235`), **every other credential (including the Publisher App) receives a server-side GitHub ruleset denial if it attempts `PUT /pulls/{n}/merge`**, even while both Check Runs remain green!
   - The sole permitted caller (`ProtectedIntegration`) executes `before_send()` immediately prior to `PUT /pulls/{n}/merge` (`apps/api/app/routine_integration.py`), re-verifying:
     - `ReviewerApp.confirms()` (60-second RSA timestamp `0 <= time.time() - issued <= 60`, exact `base`, `head`, `pr`, `review_id`, and `APPROVED` state not superseded by `CHANGES_REQUESTED` or `DISMISSED`),
     - `authorized()` (local SQLite `POLICY_REVOKED` absent, emergency stop off, live installation guard valid, 1-hour validation receipts unexpired), and
     - `self.strict()` (60-second signed `RulesetReadback` matching live rulesets A, B, and C).
   - Meanwhile, `reconcile_independent_review_check` flips withdrawn/superseded `jarvis/independent-review` Check Runs to `conclusion: "failure"`, enforcing dual defense-in-depth at both GitHub Ruleset A and the protected integrator.

2. **Certifying production Ruleset C without interpreting omitted `update_allows_fetch_and_merge`:**
   - Never infer `false` from REST omission and never assume canary enforcement proves production enforcement.
   - Instead, require **both**:
     1. **Authenticated non-fork verification (`reader.repository()`):** `repo["id"] == target.repository_id`, `repo["fork"] is False`, `"parent" not in repo`, and `"source" not in repo`. (If `repo["fork"] is True`, continue to require explicit REST `parameters == {"update_allows_fetch_and_merge": False}` and fail closed on omission.)
     2. **Attributed Production Rule-Suite Merge Denial (`ProductionDestinationProof`) bound to ruleset immutability:**
        - One-time during production ruleset enrollment (and after any edit to Ruleset C), run one denied PR-merge probe using the production Integrator App (`pins.bot_id`) against a dedicated non-`main` probe PR targeting `refs/heads/jarvis/destination-fence-probe` (a branch with no other matching rulesets).
        - GitHub rejects the merge under production Ruleset C (`pins.destination_ruleset_id`), leaves both refs unchanged, and records a permanent numeric Rule-Suite evaluation on the **production repository** (`GET /repos/{owner}/{repo}/rulesets/rule-suites/{denial_id}`).
        - `seal_ruleset_readback` and `verify_rules` verify:
          - `denial["repository_id"] == reader.target.repository_id` (production repo ID, not canary),
          - `denial["actor_id"] == pins.bot_id`,
          - `denial["ref"] == proof.denied_destination != "refs/heads/main"`,
          - `denial["before_sha"] == proof.before_sha` and live branch `proof.denied_destination` still equals `proof.before_sha`,
          - `denial["after_sha"]` resolves via `/git/commits/{after_sha}` to a **two-parent merge commit** `[proof.before_sha, proof.probe_head_sha]` (proving an actual PR merge candidate—not merely a direct ref push—was denied by Ruleset C, addressing Codex's P1 finding on PR #269 as well!),
          - `rule_evaluations` contains `rule_source.id == pins.destination_ruleset_id`, `rule_type == "update"`, `enforcement == "active"`, `result == "fail"`, and
          - **Immutability fence:** `datetime.fromisoformat(destination_ruleset["updated_at"]) <= datetime.fromisoformat(denial["pushed_at"])` and `digest(_ruleset_shape(destination_ruleset)) == proof.ruleset_shape_sha256`. Any subsequent edit to production Ruleset C advances `updated_at` / changes `ruleset_shape_sha256` and immediately fails closed (`ROUTINE_DESTINATION_UNVERIFIED`) until re-certified.

---

## 4. Crucial Repository Compatibility Catch: `collector.py` & `RoutineIntegrator`

During codebase audit against `L3R-APD`, three exact code paths were identified that **must** be updated together when Grok implements `L3R-APD` after PR #269:

1. **`apps/api/app/github_publication/collector.py:75-78` (`required_policy`):**
   - Today:
     ```python
     elif kind in {"deletion", "creation", "non_fast_forward"}:
         continue
     else:
         blockers.append("additional_repository_rule_unconfirmed:" + kind)
     ```
   - Adding Ruleset B (`{"type": "update"}` on `refs/heads/main`) causes `GET /repos/{owner}/{repo}/rules/branches/main` (`reader.rules()`) to include `{"type": "update", "ruleset_id": pins.main_actor_ruleset_id}`.
   - `required_policy()` will emit `"additional_repository_rule_unconfirmed:update"`, causing `RoutineIntegrator._advance -> gates()` to raise `ROUTINE_PR_NOT_READY`!
   - **Required adjustment:** Keep `collector.py` fail-closed by default for unpinned callers! In `RoutineIntegrator._advance -> gates()`, **only** when `scope.automatic` has `main_actor_ruleset_id` and every `rule["type"] == "update"` in `reader.rules()` has `rule["ruleset_id"] == scope.automatic.main_actor_ruleset_id` (already verified by `self.strict()`), strip `"additional_repository_rule_unconfirmed:update"` from `observed.policy_blockers` before calling `assess(observed)`. Any unpinned `update` ruleset on `main` continues to block!

2. **`apps/api/app/routine_merge_authority.py` (`verify_rules` bypass check on `sources`):**
   - Today `verify_rules` asserts `if identifier in sources: _require(snapshot["bypass_actors"] == [])` for **every** ruleset matching `main`.
   - **Required adjustment:** Partition `sources` on `main` into:
     - Policy rulesets (`sources - {pins.main_actor_ruleset_id}`): must be non-empty and every one must still have `snapshot["bypass_actors"] == []`.
     - Pinned `pins.main_actor_ruleset_id` (when configured): must have `conditions == {"ref_name": {"include": ["refs/heads/main"], "exclude": []}}`, `rules` containing **only** `[{"type": "update"}]` (no parameters on non-fork; explicit `update_allows_fetch_and_merge: False` on fork), and `bypass_actors` equal strictly to `[{"actor_type": "Integration", "actor_id": pins.app_id, "bypass_mode": "pull_request"}]` (plus optional `User(owner_id, "pull_request")` **only** if `pins.allow_owner_pr_merge is True` and `pins.owner_id not in scope.publisher_ids`; reject `"always"` or `"exempt"` modes!).

3. **`apps/api/app/routine_integration.py` (`verify_main_rules`):**
   - Keep `required_approving_review_count >= 1` mandatory whenever `review_app_id is None` or `main_actor_ruleset_id is None`.
   - Permit `required_approving_review_count == 0` **only** when `review_app_id is not None`, `governance_app_id is not None`, `main_actor_ruleset_id is not None`, `dismiss_stale_reviews_on_push is True`, `required_review_thread_resolution is True`, and `allowed_merge_methods == ["merge"]`.
   - Keep `RepositoryTarget.minimum_approvals = 1` unchanged so `collect()` + `assess()` + `confirmed_reviews()` still require an RSA-verified `ReviewerApp` `APPROVED` review on `head_sha`.

### Proposed Contract Additions (`apps/api/app/routine_merge_authority.py`)

```python
class ProductionDestinationProof(Contract):
    denied_rule_suite_id: PositiveID
    denied_destination: str = Field(pattern=r"^refs/heads/[A-Za-z0-9._/-]+$", max_length=220)
    before_sha: Commit
    probe_head_sha: Commit
    denied_merge_sha: Commit
    ruleset_shape_sha256: Digest
    pushed_at: datetime


class MergeAppPins(Contract):
    app_id: PositiveID
    installation_id: PositiveID
    bot_id: PositiveID
    owner_id: PositiveID
    slug: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,38}$")
    destination_ruleset_id: PositiveID
    destination_bypass_app_ids: tuple[PositiveID, ...] = Field(default=(), max_length=16)
    governance_app_id: PositiveID
    review_app_id: PositiveID | None = None
    main_actor_ruleset_id: PositiveID | None = None
    allow_owner_pr_merge: bool = False
    production_destination_proof: ProductionDestinationProof | None = None
    rules_verifier_key: PublicKey
    canary_sha256: Digest
```

*(Serialize `main_actor_ruleset_id`, `allow_owner_pr_merge=False`, and `production_destination_proof=None` out when unset, matching PR #269's `@model_serializer` backward-compatibility pattern for existing counted-review fingerprints.)*

### Required Regression Tests for `L3R-APD` Follow-Up PR

1. Reject `required_approving_review_count == 0` if any of `review_app_id`, `governance_app_id`, `main_actor_ruleset_id`, or `allowed_merge_methods == ["merge"]` is missing.
2. Reject `main_actor_ruleset_id` if `bypass_mode` is `"always"` or `"exempt"`, if any extra rule or actor is present, or if `allow_owner_pr_merge=True` while `owner_id in scope.publisher_ids`.
3. Reject `additional_repository_rule_unconfirmed:update` when an unpinned `update` ruleset targets `main`, and accept when the sole `update` rule on `main` comes from `pins.main_actor_ruleset_id`.
4. Reject `ProductionDestinationProof` if `repository["fork"] is True` without explicit REST `false`, if `denial["repository_id"] != target.repository_id`, if `after_sha` is not a two-parent merge commit `[before_sha, probe_head_sha]`, if the probe ref moved, or if `destination_ruleset["updated_at"] > denial["pushed_at"]`.
5. Prove end-to-end routine low-risk `advance()` succeeds with `required_approving_review_count == 0` + RSA-confirmed `ReviewerApp` approval + passing `jarvis/independent-review` + passing `jarvis/integration-authority` + 11 passing Actions jobs, while expired 60s RSA proof or dismissed review still halts `before_send()` before `PUT /pulls/{n}/merge`.

---

## 5. Priority 5 Audit: Standing Authorization & Eliminating Unnecessary Recurring Owner Interaction

Drew is the sole human owner. Below is the complete audit of every authorization checkpoint across the autonomous lifecycle, distinguishing **one-time / high-risk owner gates** (preserve) from **avoidable recurring human loops** (eliminate via supported standing mechanisms):

| Lifecycle Checkpoint | Current Behavior on `main` (+ #267 / #269) | Cause of Owner Interaction | Supported Unattended Resolution (Preserving Least Privilege) |
| --- | --- | --- | --- |
| **1. Provider & model activation** | One-time DPAPI key save, nonbillable evidence, Groq acceptance / 6-case native qualification; 30-day local profile freshness (`PROFILE_MAX_AGE = 30d`). | Legitimate zero-cost & model-drift safeguard; Groq receipts renew automatically on expiry/429 (`4fb27f4a`). | **Keep 30-day qualification TTL**; run scheduled read-only reminder diagnostics 5 days before `valid_until` / `PROFILE_MAX_AGE` so Drew only re-confirms monthly or when model digests change. |
| **2. Scheduled discovery & planning** | `ImprovementScheduler` -> `queue_scheduled_planning` -> `AutonomousWorkerService` pauses at `model_result_review_required`. | Legitimate separation between planner output and code mutation. | Provision the existing distinct **`local-result-reviewer`** RBAC agent + automated host review worker (see §5.1 below) for low-risk routine items; escalate medium/high-risk plans to Drew's Inbox. |
| **3. Child task admission (`accept_review`)** | `operating_standing.accept_review(auth, task_id, signature)` requires an Ed25519 detached signature from `standing.reviewer_public_key` (`L4` in Dec 27 audit). | **Missing host producer process** (repository deliberately excludes signing keys from the API/worker). | **Host-side automated reviewer daemon** running under a separate Windows local account holding the `reviewer_public_key` private key: polls paused low-risk scheduled planning runs, runs deterministic + independent qualified reviewer model checks, records `ResultReviewRow` as `local-result-reviewer`, signs `review_message(...)`, and invokes `accept_review`. Zero recurring Drew action for low-risk items; high/critical priority or hard-gate items already fail closed in `review_message()` (`operating_standing.py:39-46`)! |
| **4. Worker installation & sponsor checks** | Failed on stock supervisor (`L2`, `L3`). | Implementation gap in stock supervisor launch/IPC. | **Owned by Codex PR #267** (`InstalledWorker` pipe + `standing_sponsor` check without operator credentials in worker). |
| **5. Standing operating policy & runtime grant renewal** | `operating_standing.issue` issues 1-hour task policy (`decision_lifetime_seconds=300`); `operating_installation` attests installed artifacts via `readback-installed.ps1`; worker renews live grant within policy window (`PR #257`). | Already automated once `python -I -m app.operating_installation` runs as its separate Windows scheduled task! | **No recurring owner interaction** once Codex registers the `operating_installation` task under its separate verifier SID. |
| **6. Draft PR publication** | Refused by supervisor worker launcher in #267 to preserve credential separation; runs via dedicated `InstalledWorker` publisher pass with `Jarvis/GitHub/standing-draft`. | Intentional credential custody separation. | Run a separate low-privilege Windows scheduled task for the standing publisher (`Jarvis/GitHub/standing-draft` using a dedicated Publisher GitHub App — **no PAT expiration!**). |
| **7. GitHub PR review & merge (`integrate_once`)** | Blocked by GitHub counted human approval (`required_approving_review_count >= 1`) and non-fork `update_allows_fetch_and_merge` REST omission. | **Platform limitation + verifier omission requirement.** | Adopt **`L3R-APD`** (§3–§4 above): Reviewer App `6200342` + Governance App `6366293` + Integrator App `6366235` with ephemeral RS256 installation tokens. **Eliminates 100% of recurring human PR approvals and PAT rotations** for low-risk routine paths (`scope.allowed_paths`), while holding `Risk.MODERATE` and `Risk.HIGH` for Drew's explicit `OwnerAcceptance` (`prepare_owner_check`). |
| **8. Application rollout (`rollout_once`)** | `WindowsRollout.advance` verifies two-parent merge, merged `main` CI, backup, settlement guard, and startup measurement (`startup_digest`). | Automatic for compatible source-only low-risk releases; blocks only when interpreter/venv/Node/wrapper `startup_sha256` or Hyper-V scope changes. | **Keep one-time owner approval** for dependency, startup wrapper, migration-chain, or Hyper-V media changes. Routine low-risk Python/TS/docs changes within `allowed_paths` deploy unattended. |

### 5.1 Unavoidable One-Time Owner Enrollments (Exact Scope Summary)

Drew only needs to perform **one-time** setup (and rare high-risk approvals):
1. **GitHub Rulesets & App Installations (One-Time):** Install dedicated Publisher, Reviewer (`6200342`), Governance (`6366293`), Integrator (`6366235`), and read-only Rules Verifier Apps; configure Rulesets A, B, and C; authorize the one-time disposable canary certification and one-time production non-`main` destination denial probe.
2. **Windows Service / Task Principals (One-Time, Codex Host Scope):** Separate local Windows accounts/tasks for (a) Supervisor + Installed Worker, (b) `operating_installation` artifact verifier, (c) Independent Reviewer signer (`local-result-reviewer` + `ReviewerApp` proof producer), (d) Standing Draft Publisher, and (e) Integrator / Service-Owner Rollout (`routine_host`).
3. **High-Risk / Trust-Boundary Changes (Event-Driven Only):** Any PR outside `scope.allowed_paths` or classified `Risk.MODERATE` / `Risk.HIGH` automatically holds for Drew's cryptographic `OwnerAcceptance` (1-hour expiry, single exact `GovernanceSubject` tree/parents).
