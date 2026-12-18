# Explicit local development proposals

This default-off path connects bounded source proposals to the existing native admission and exact source-approval workflow. It accepts only the configured native loopback Ollama adapter in `local_only` mode. Hosted OpenAI/Codex development paths remain quarantined. It does not execute generated code, run validation commands, publish changes, install/start models or alter production data.

On the permanent host only, after normal local provider setup and independent model acceptance, set process environment explicitly before starting the API:

```powershell
$env:JARVIS_MODEL_EXECUTION_MODE='local_only'
$env:JARVIS_MODEL_OLLAMA_ENABLED='true'
$env:JARVIS_MODEL_OLLAMA_BASE_URL='http://127.0.0.1:11434'
$env:JARVIS_MODEL_OLLAMA_MODEL='EXACT_INSTALLED_PLANNING_MODEL'
$env:JARVIS_MODEL_OLLAMA_CAPABILITIES='chat,text_generation,code_generation,structured_output'
$env:JARVIS_DEVELOPMENT_ENABLED='true'
$env:JARVIS_DEVELOPMENT_PROVIDER='local'
$env:JARVIS_DEVELOPMENT_MODEL='EXACT_INSTALLED_CODING_MODEL'
$env:JARVIS_DEVELOPMENT_LOCAL_PROVIDER='ollama'
```

These are owner choices, not model-granted authority. The development model may differ from the planning model; the original planning router is not changed. A separate single-provider development router permits one physical attempt and no fallback. Tool-calling capability is removed from this route. The chosen native adapter must already declare code generation and structured output; merely setting development flags does not register a provider or infer capabilities.

Prepare the existing bounded development workspace and native task/runtime/worker/lease authority. Use existing `/admission/preview` and independently authenticated `/admission/approve` flows, supplying `DevelopmentLimits` with the exact configured origin:

```json
{
  "provider": "ollama",
  "model": "EXACT_INSTALLED_CODING_MODEL",
  "local_endpoint": "http://127.0.0.1:11434",
  "completion_criteria": ["Describe an observable source correction and its required validation."]
}
```

This is the limits portion of the existing admission request; workspace/context/authority and exact preview hash remain required. `local_endpoint` permits only a credential-free loopback HTTP(S) origin with valid port and no path/query/fragment. It is part of the approved plan hash. Changing the endpoint, selected model/provider, activation, retry bounds, capability boundary or trusted policy invalidates use of the old authority. Old serialized limits omit the optional endpoint when absent; they do not acquire local execution permission.

After independent admission, call the existing protected `iterations` endpoint. It passes only application-built bounded context and the fixed proposal schema to the selected installed model. Generated text remains untrusted data. Complete normalized usage, exact provider/model/task/correlation, stopped output, no tool calls and a valid source proposal are required by the existing dispatch service. Failed/uncertain physical calls consume their existing reservation and are not blindly repeated. Reusing a committed command recovers durable response/plan evidence instead of repeating inference.

A successful proposal returns `awaiting_source_approval`. It does not alter files. Inspect the native source plan, independently approve its exact hash using the existing source-review service and apply only with the live bounded workspace/lease. A foreign approval is rejected. Native source history, verification/handoff and original task budget remain authoritative; source-plan text cannot authorize its own mutation. Validation and publication stay false until their independent existing requirements are met.

## Evidence boundary

### Explicitly queued native-worker proposals

`JARVIS_DEVELOPMENT_WORKER_ENABLED` defaults false and requires the development
provider itself to be enabled. It neither installs/activates a model nor enrolls
new permissions. An operator must separately approve an exact development admission
whose `DevelopmentLimits` contains `queued_for_worker: true`. False is omitted
from legacy serialization; old admissions do not acquire background consent.
Deployment changes to worker/configuration/resource policy invalidate old plan
approvals through the existing implementation digest.

The existing native worker pool invokes the existing `DevelopmentExecutor` for
those admissions before looking for ordinary planning/tool work. Selection requires
the exact original execution actor, registered worker, still-live original lease,
ready native workspace and current independent admission/source permissions. It
uses the existing protected authority records internally; lease secrets never enter
model context. Expired budgets are skipped so later native work remains eligible.
No new scheduler, run ledger or lease-transfer mechanism is introduced.

Each admission uses a stable `queued-<plan_hash>` command. Durable dispatches own
recovery: failed or uncertain physical calls are not blindly retried, and completed
proposals awaiting source approval do not hot-loop or consume further inference.
An acknowledged proposal can keep its original lease alive only while its original
bounded admission still permits waiting; renewal preserves the token and occurs
outside read transactions. A restarted executor reads the same durable position.

The existing measured CPU/memory/disk gate defers queued starts without work reads;
it is checked again before physical inference after health discovery. Live worker
deactivation is rechecked at dispatch and before response persistence. These are
start/authority controls, not an adaptive four-worker allocator. Keep the native
pool's default concurrency one until separate development/inference/testing/PR
capacity coordination and host acceptance are complete. The initial native maximum
four and its generic slot registrations are unchanged; no automatic scale-up is
introduced by this feature.

Queued execution only prepares the native source proposal. It does not approve or
apply source mutation, run candidate code, qualify validation evidence, publish a
PR or promote production. Existing explicit iterations and correction APIs remain
available under their original authority. Do not set the host flag on a permanent
installation until its chosen model/worker/permissions have independent acceptance;
this campaign's deterministic fixtures are not live model or host certification.

### Admitted improvement work

An improvement selected by the existing guarded scheduler/backlog remains the same
native task throughout workspace reservation and development. No bridge creates a
duplicate coding task or grants scheduler execution authority. For that task,
development admission resolves the native append-only backlog entry and original
analysis, verifies proposal/weakness/evidence/scope/experiment lineage, and binds
an optional `improvement_evidence` envelope into the exact operator-approved plan.
The envelope includes the analysis digest, original proposal and frozen experiment,
selected observations and source provenance. Normal tasks omit the new field.

Protected admission reads re-resolve the evidence, including immediately before
physical inference after asynchronous provider health checks. Missing, ambiguous
or changed native origins refuse; replacing the task description cannot substitute
another baseline. Correction workspaces retain the original evidence binding.
The policy digest includes the resolver and evidence contracts; deployments changing
these semantics invalidate previous approvals and require a fresh exact review.

The model request includes the complete hashed evidence as external reference
data through the existing Context Assembler. It is neither operator instruction
nor execution authority. Frozen criteria cannot be silently truncated or omitted;
incomplete, redacted, unsafe or over-budget context refuses before inference.
Operator completion criteria and independently approved source scope remain required.
Existing physical-request reservations, leases, stop checks, native source review,
mutation approval, validation and publication gates remain authoritative.

This connection does not activate the scheduler, providers, protected tests or PR
publication. The scheduler still only admits advisory tasks under its existing
policy. Parallel development coordination and host-protected validation require
their separate acceptance described in the campaign ledger.

Tests use a real loopback HTTP server implementing controlled Ollama responses, real migrated temporary SQLite, native disposable Git workspace/source services and independent native approvals. They demonstrate proposal persistence, no mutation before approval, real approved source-byte changes, replay without another model call, and nonpassing validation/publication handoff. Fast controls cover no factory network/client construction, disabled/hosted/remote/unsupported providers, one physical attempt, endpoint validation and stale live configuration.

These tests do not establish real model coding quality, secure candidate-code execution, sandbox containment, live GitHub publication or independent production operation. Complete permanent-host model/isolation acceptance separately. No real Ollama model was installed, downloaded, started or benchmarked on the development computer.

## Cloud forwarding and last-moment authority

Known `-cloud`/`:cloud` model identifiers (case-insensitive) are refused during construction and live activation checks. Model names and a loopback URL alone cannot prove that the daemon has no remote forwarding or renamed cloud aliases. Permanent-host acceptance must verify Ollama's own cloud features are disabled before this path is activated. The owner can use Ollama's documented `OLLAMA_NO_CLOUD=1` or `disable_ollama_cloud` configuration on that host; this application does not alter/start/restart Ollama or treat an application flag/model response as proof of daemon isolation. See [Ollama's configuration documentation](https://github.com/ollama/ollama/blob/main/docs/faq.mdx).

Immediately before physical inference, the router callback rechecks the original native admission/lease/runtime/emergency-stop authority and current provider/model/endpoint/activation. A revocation during asynchronous health/discovery requests prevents the subsequent inference POST. Health reads do not grant execution authority. Complete provider response validation and exact independent source approval remain required afterward.

The shared native Ollama adapter also denies known cloud suffixes before client construction in local_only and free_only modes. This protects ordinary native adapter calls as well as development proposals; it does not prove the absence of renamed remote aliases.

Queued polling normalizes emergency stop through the worker's existing pause
error path, keeping worker slots alive while authority is stopped. A candidate
whose independent workspace-creation approval expired is skipped without dispatch
or lease renewal, so later eligible native work can progress. Other authority
failures remain fenced errors.


## Separate admitted development-task capacity

`JARVIS_DEVELOPMENT_MAX_ACTIVE_TASKS` is an operator-configured integer from 1 to
4, default 1. It bounds durable admitted development tasks globally across
repositories, independently of planning workers and inference requests. Increasing
inference or worker concurrency does not increase this limit, grant development
approval or activate execution. Keep the default until separate capacity and host
acceptance requirements are met; no automatic scaling is implemented.

Preview is advisory. Native admission repeats the capacity and source/subsystem
conflict checks under its existing SQLite `BEGIN IMMEDIATE` transaction before
persisting an admission. Active ownership is derived from existing task/admission
rows, survives restart, and includes failed tasks with retries remaining. Completed,
cancelled and retry-exhausted tasks release their task slot. A lower ceiling blocks
new admissions but preserves exact replay/correction of already admitted tasks.
Malformed ownership fails closed, and disjoint repositories still share the global
ceiling. At higher limits, conflicting paths/subsystems remain serialized.

`DEVELOPMENT_TASK_CAPACITY_BUSY` explains a refused new admission. This is an
admitted-task ceiling, not validation capacity, PR/CI backlog coordination or
adaptive resource allocation. System displays the configured limit and validated
durable reservation count through the existing shared application state. Missing,
corrupt or unreachable records report unavailable counts rather than zero. This
read-only observation never grants task, source or execution authority.


## Approved development commit preparation

The existing development API adds
`POST /api/development/workspaces/{workspace_id}/iterations/{dispatch_id}/commit-preparation`.
It accepts the original `authority`, `mutation` request and an existing
`PrepareNativeCommitRequest` as `preparation`. The executor must be enabled, and
its original admission, exact dispatch/editing binding, complete changed-file
selection, workspace ownership, native actor/worker/lease and emergency-stop
checks remain current. Partial or foreign selection/identity is refused as
`DEVELOPMENT_COMMIT_LINEAGE_INVALID`.

Before this transition, an independent configured operator must approve the exact
commit inspection plan and then the exact measured preparation plan through the
existing commit-preparation APIs. Commit metadata, branch/selection hashes and
approval IDs do not grant authority themselves. The composer never creates these
approvals or infers them from model output, a successful mutation or stage labels.

The transition calls the existing applied-source binder. Its preparation audit
record/outbox event and acknowledged native checkpoint own the recovery position.
Retry the same preparation command and exact approved plan after a lost response;
restart reuses that durable intent/checkpoint without another proposal request,
source mutation, Git index change or reference update. Revoked or expired authority
still blocks advancement and requires explicit operator recovery.

The response is `AppliedCommitPreparation`, with `git_commit_created: false`.
This is source measurement and checkpointed preparation, not a Git commit,
independent candidate-review verdict, protected test pass, PR publication or merge.
Existing protected-validation consumers and separate publication approvals remain
required before those effects. Autonomous execution remains disabled by default.


Explicit native worker continuation uses the typed preview/queue routes documented
in `api-contracts.md`. Queueing is a separate independent operator choice of exact
persisted native requests; no latest-approval search or model-selected authority
exists. With genuinely verified B evidence and configured native publication
boundaries, the existing development worker advances actual native commit and
feature push/draft PR journals. Unconfigured host/guest/credential boundaries
remain closed. Draft PR handoff pauses the task for human review and retains its
original admission; manual review/merge remains separate.

Post-PR limitation: existing hosted-CI observation still requires live native
execution authority. After review pause releases the original task lease, fresh
operator recovery authority is required for further native observation or release;
this change supplies neither stale-lease bypass nor automatic admission release.
The task exposes its exact native `publication:` reference and the checkpoint
retains the exact PR number/publication digest. A bounded recovery confirms an
already requested native review pause without minting a lease or effect authority.

Native PR delivery can now be independently accepted or rejected through the
[native review contract](api-contracts.md#independent-native-pr-delivery-review).
Acceptance closes only the delivered task/runtime after exact acknowledged native
queue/C/review proof and current operator permissions; rejection cancels them.
Physical VM capacity, branch merge and current CI/B validity remain separately
controlled. Exact command replay revalidates original source proof and current
rights, including after a committed acknowledgement is lost and the app restarts.

The worker rechecks the current route, worker enablement, original task and dispatch,
workspace authority and remaining budget in the waiting lease write transaction.
If authorization changes during the scan, renewal fails without extending the lease.


### Ranked coding admission previews

Set `JARVIS_DEVELOPMENT_CODING_PROFILE_POOL` to a JSON array of up to four
distinct operator-pinned coding profile SHA-256 values. This setting applies
to the local development provider. Keep the existing local model and endpoint
configuration. Each candidate needs a usable coding qualification and matching
installed Ollama manifest. The preview ranks current candidates by qualification
score, case pass rate, and p95 latency.

Send the existing preview request shape to
`POST /api/development/workspaces/{workspace_id}/admission/preview-qualified`.
The request retains its workspace authority, selected source paths, completion
criteria, and execution limits. The service chooses the provider, model, local
endpoint and profile within those limits. Submit the returned exact limits and
plan hash through the existing admission approval. Preview performs bounded
metadata checks. The approved run retains one exact model and the runner
rechecks qualification and pool membership at dispatch. This option leaves
existing single-model configuration available when no pool is configured.


If a queued admission no longer matches the development route or its approved
profile pin is removed, the worker records an admission deferral and checks
other queued work. The deferral does not reserve a model dispatch or substitute
a different model. Restoring the exact route lets the worker reconsider the
still-valid admission, subject to its existing lease and time budget.
