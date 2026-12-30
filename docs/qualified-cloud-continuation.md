# Antigravity continuation for autonomous cloud inference

The starting release is `7b9a8e773b811c71e96caa8a4418f9beaf2a85f4`. This follow-up starts from PR #265 head `17a5252d10adde00f19786aabdd62895f6e50eb8` on `codex/qualified-cloud-pipeline-1226`. The implementation candidate is `fb93c8e6493e7d088052083bca6ccc68391da43d` on `cursor/qualified-cloud-intelligence-7e8b`. The published draft is PR #266. The CI repair head is `e8a810840495fdcd44052c27b7ceb8c6cbf8b9fc`. Antigravity published no later commit on that branch. Work continues on a separate feature branch. Do not overwrite `codex/qualified-cloud-pipeline-1226` or interfere with PRs #258 or #264. Keep the follow-up draft until independent Codex review. Do not modify the permanent installation, run live inference, access credentials, change provider controls or deploy.

## Checkpoint this follow-up preserves

PR #265 keeps a pinned installed Ollama planner and local standing coder available in verified free mode. Local planning retains its one-request budget, local-only eligibility, manifest recheck, frozen context authorization and human review. This follow-up adds a separate default-off remote role path. It does not weaken local qualification, authorization, independent review or zero-cost requirements.

Scheduler and development policy hashes cover the changed sources. Before an approved upgrade, reconcile existing active work under its original policy and recheck downstream signed digests. Existing saved results remain reviewable through their original evidence. Never rewrite their bindings. Historical standing scopes omit `remote_coding_bindings` and keep their previous digest. Historical development limits omit `coding_qualification_sha256`.

## Candidate commit and files

Implementation commit: `fb93c8e6493e7d088052083bca6ccc68391da43d`

Changed files:

- `apps/api/app/provider_configuration/standing.py`
- `apps/api/app/model_providers/registry.py`
- `apps/api/app/main.py`
- `apps/api/app/development_agent/hosted.py`
- `apps/api/app/development_agent/config.py`
- `apps/api/app/development_agent/execution.py`
- `apps/api/app/development_agent/dispatch.py`
- `apps/api/app/development_agent/standing_start.py`
- `apps/api/app/development_agent/standing_worker.py`
- `apps/api/app/model_qualification/scheduled_routing.py`
- `apps/api/app/self_improvement/scheduled_planning.py`
- `apps/api/app/self_improvement/schedule.py`
- `apps/api/app/autonomous_worker/service.py`
- `apps/api/app/models/improvement_schedule.py`
- `apps/api/app/models/development_dispatch.py`
- `apps/api/app/models/operational_authorization.py`
- `apps/api/app/operating_development.py`
- `apps/api/app/operating_standing.py`
- `apps/api/tests/test_hosted_development.py`
- `apps/api/tests/test_improvement_schedule.py`
- `apps/api/tests/test_standing_authorization.py`
- `apps/api/tests/test_model_router.py`
- `apps/api/tests/test_provider_qualification_observations.py`
- `docs/provider-configuration.md`
- `docs/qualified-cloud-continuation.md`

## Completed repository work

1. Standing grants may now include `structured_output`. Role mapping records measured `structured_output`. Autonomous planning requires grant `chat` + `structured_output` and screened `planning` + `structured_output` + `trust_boundary`. The native screen includes the mandatory planner trust-boundary case, and a missing, failed or historical screen without that affirmative check cannot admit live planning. Autonomous coding requires grant `code_generation` + `structured_output` and screened `coding` + `structured_output`. Exact provider, namespaced model, profile revision, private digest, account, route authority, current grant, current nonbillable evidence and activation switches remain mandatory. A chat pass, isolated benchmark or manual allowance cannot qualify either role. A succeeded Groq acceptance stays suppressed while it is current. After that receipt expires, or no longer matches the current profile, credential or evidence window, a new exact acceptance may be prepared. In-flight, failed and uncertain outcomes stay closed. Renewal reserves against the existing rate ledger, applies the renewed account limits, and never clears pending reservations or imports benchmark results. Existing reservations stay settleable while the replacement receipt is pending. Renewal settles its own reservation against the latest persisted ledger, so a concurrent settlement, uncertainty flag, or 429 cooldown is not overwritten. A 429 advances that ledger at settlement time and keeps the Retry-After cooldown on the original response time. New dispatch stays closed until that receipt succeeds.
2. `main.py` attaches standing routes before building the development router. Screened standing names cannot be impersonated by a static same-name provider. Copied hosted adapters keep the live configuration guard. Revoked, expired or unqualified screened routes stay unavailable. Explicit hosted selection remains bound to the intended provider, model and route digest. Fallback stays disabled.
3. Scheduled planning keeps the installed profile loader. Remote planning is a separate explicit selection bound to provider, exact model, current role qualification digest and authorized redacted context. The route is revalidated before dispatch and after waits. Local unavailability cannot send context to a remote provider. The one-request cap, no retries and no quota fallback remain.
4. Standing development can admit a qualified cloud coder as a text proposal only. Standing authority, sponsor/reviewer separation, signed scope, plan and workspace identity, selected paths, grant monitoring, lease, native mutation authorization, protected validation and publication authority stay in force. Remote models receive no filesystem, shell, repository or credential access.
5. Planner and coder modes are independently selectable: local/local, cloud/local, local/cloud, and cloud/cloud when each role is separately authorized.

## Host activation prerequisites

These features stay off until the host owner separately completes all of the following. This repository change does not activate them.

1. Keep `JARVIS_MODEL_EXECUTION_MODE=free_only` and set `JARVIS_MODEL_VERIFIED_CLOUD_ENABLED=true` only after independent zero-cost account evidence is current.
2. Save the exact provider profile, credential and namespaced model. Include `structured_output` and the role capability on the standing allowance. List the provider in `JARVIS_MODEL_AUTO_QUALIFIED_PROVIDERS`.
3. Run the native screen on that exact revision and credential. Confirm the current screen measured the required role, structured output and, for planning, the trust-boundary case. A passing bounded text screen without those measurements is insufficient. If the previous Groq acceptance succeeded and then expired, prepare a new exact acceptance against the current profile and credential. Do not clear the rate ledger.
4. After a fresh screen, the existing local operator GET `/api/model-configuration/profiles` returns an optional `qualified_planner` on each profile. This requires the dashboard origin and a current `models.configure` actor. Read only this projection. It includes the exact three schedule pins and the account evidence expiry. A null projection means the role is unavailable. This view reserves no tokens, sends no prompts and creates no grant. The dispatch must still fit the current shared quota, profile revision, screen, account and task authority. For remote planning, pin `remote_planner_provider`, `remote_planner_model`, the current `remote_planner_binding_sha256` from the live role binding, and `remote_context_authorized=true`. Do not combine that pin with a local profile, profile pool or local runtime assignment. Remote context requires a separate disclosure decision and task-scoped runtime authority. A failed or unavailable route stays held. Use the separately approved local policy for future work after reconciling pending tasks. Never automatically resend, change provider or transmit a local task.
5. For remote coding, add the current coding role binding to standing `remote_coding_bindings`, set development provider `verified`, and pin the exact hosted provider and namespaced model. Source mutation, validation and publication remain local and independently authorized.
6. Reconcile in-flight scheduled planning and development under the previous policy digests before deploying this revision. Recompute schedule and development policy digests after the upgrade.
7. Standing workers still require the measured launcher, protected receipt verifier and live installation guard. The stock CLI continues to refuse standing startup.

## Evidence and remaining review

Windows CI on `0e7ad2aba86a3073356ee7071bbbf727ffeb2c02` failed two shards:
- `backend-tests-models`: `test_production_executor_refuses_even_an_enabled_injected_router` raised because incomplete executor settings had no `provider`.
- `backend-tests-system`: `test_revocation_during_provider_health_prevents_inference_post[worker_authority]` raised because a historical limits fixture omitted `coding_qualification_sha256`.

The repair treats a missing provider as not verified and a missing remote coding binding as absent, then still fails closed through the existing router and qualification gates. After the repair, both previously failing tests passed locally. `python scripts/backend_ci.py check` collected 5558 tests. Ruff format and lint passed. Full Linux shard reruns still cannot complete Windows-only native mutation, Hyper-V and credential-protection cases; those remain Windows-host checks. Independent Codex review is required before merge. Merge PR #265 first, then this follow-up. Do not merge this draft from the implementing session.

## Secondary worker trust check

The stock worker entry point still calls `run()` with no `InstalledWorker`. When standing trust is present, `_install_worker` refuses startup unless a verification-only receipt client and live installation guard are supplied. That repository fence is present. The remaining production launcher, receipt service and host installation stay with the permanent-host owner.


## Free request capacity and saved development results

A verified cloud developer needs available capacity before a new model request.
If capacity is exhausted, the worker leaves new requests pending. The router and
provider recheck capacity at dispatch and reserve it against the shared ledger.
A response from the last allowed request still goes through the current route,
qualification, authorization and lease checks. Its receipt and saved proposal
can be recovered while the account is out of capacity, with zero repeat calls.
The next request requires fresh capacity under the existing no-paid-fallback
policy.

Scheduled hosted planning checks the explicitly selected route's free
eligibility after task authorization and before context assembly or queueing.
When the route is unavailable, the scheduler logs
`reason=free_route_unavailable` and leaves the current admission pending.
The precheck does not reserve quota. The provider still reserves against
the shared ledger at dispatch, using the actual request and current policy.
Local planning remains a separately selected policy. Changing the selection
changes the schedule digest and requires reconciliation of existing admissions.
