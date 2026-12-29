# HTTP contracts

The local model-configuration namespace additionally exposes a separate Groq
one-request acceptance contract. OpenAPI models `GroqAccountEvidence`,
`PrepareGroqAcceptance`, `ApproveGroqAcceptance`, `ExecuteGroqAcceptance` and
`GroqAcceptanceView` are authoritative. POST `/api/model-configuration/groq/acceptance/prepare`
only prepares account/model evidence. POST `/{identifier}/approve` requires the
exact `expected_plan_hash` and `confirmation: "approve_exactly_one_groq_request"`;
POST `/{identifier}/execute` consumes that one-request authority. GET `/{identifier}`
reads its durable result without inference. All identifier paths share the
`/api/model-configuration/groq/acceptance` prefix and retain direct-loopback,
exact-Origin, no-forwarding, active `models.configure` and no-store boundaries.
Successful response-header observations identify RPD/TPM only; the response never
asserts unused account-wide RPM/TPD. No endpoint enables ongoing inference.

Campaign D adds `free_only` to `AutonomousWorkerStatus.modelExecutionMode` and
adds the `20261013_free_ai` migration. The current advertised database head is
`20261016_a_lineage_join`, including quota, dispatch, baseline and lineage history. Existing response
envelopes and event schema versions are preserved. No HTTP endpoint accepts
provider allowance evidence, tokens or cloud activation. The environment-only
activation switch defaults to false and is separate from allowance evidence.
An exhausted/unverified allowance pauses
the native runtime with `free_capacity_unavailable`; task status follows the
existing `under_review` path. See [zero-cost AI](zero-cost-ai.md).

Improvement Lab `SourceProvenance.source_type` also accepts `ci_run`. Its bounded
`CIRunEvidence`/`CIJobEvidence` import contracts project an operator-exported
GitHub Actions JSON run. CI source provenance stays incomplete; job conclusions
do not establish test quality, root cause or comparable experiment definitions.
The existing analysis read envelopes and route permissions remain unchanged.
See [evidence import](self-improvement.md) for the exact CLI export/import commands.

## Improvement backlog

OpenAPI defines `SelectImprovementRequest`, `ImprovementBacklogSelection` and
`ImprovementBacklogItem`. Local POST `/api/self-improvement/backlog/select` requires
active `X-Jarvis-Actor-Id`, native `select_improvement` access on
`administrative_function/improvement_backlog`, and bounded `Idempotency-Key`.
The body supplies one to eight unique persisted `baseline_ids`. New admission is
201; replay/empty/blocked is 200. The native `data` envelope contains `outcome`,
nullable `entry`, `scanned_proposals` and `blocked_proposals`. The immutable entry
retains evidence/proposal/baseline references, experiment digest, work kind,
native task ID and verified selection identity/time.

GET `/api/self-improvement/backlog` requires separate `read_improvement` access;
`offset` is 0..100000 and `limit` 1..100. Items contain current native `task_status`.
Both routes remain loopback-only. Missing actor is 401, permission denial 403,
missing baseline 404, lineage/scan/database conflict 409, emergency-stop admission
423 and invalid contract 422. Existing envelopes, sequences and event versions
remain unchanged. See [operator commands](improvement-backlog.md).

## Existing surfaces

OpenAPI at `/openapi.json` is authoritative. All successful responses use `{ "data": ..., "meta": { "schemaVersion": "1.0" } }`. Domain failures use `{ "error": { "code", "message", "details" } }` with 404 for unknown IDs, 409 for invalid state/idempotency conflicts, 403 for prohibited black risk, and 423 for emergency-stop restrictions.

Routes:

- Health/system: `GET /api/health`, `GET /api/system/status`, `POST /api/system/emergency-stop`, `POST /api/system/resume`
- Departments: `GET /api/departments`, `GET /api/departments/{id}`
- Agents: `GET /api/agents`, `GET /api/agents/{id}`, `POST /api/agents/temporary`
- Tasks: `GET /api/tasks`, `GET /api/tasks/{id}`, `POST /api/tasks`, and `POST /api/tasks/{id}/{pause|resume|retry|cancel}`
- Context: `GET /api/context/assemblies`, `GET /api/context/assemblies/{id}`, and `POST /api/context/assemblies`
  Creation may select at most four distinct `reviewedArtifactIds`. Native resolution
  requires current source-task `results.read` and accepted, hash-bound Library
  provenance. Assemblies freeze optional `reviewedArtifactReferences`; their
  contents remain `prior_model_output`, pass normal context policy, and cannot
  grant authority. Replay and reads recheck original source-task access; list
  reads hide inaccessible assemblies. Empty fields remain omitted for compatible
  legacy serialization. See `docs/context-assembler.md` for project and replay rules.
  New context also reuses accepted artifacts from direct native `requires`
  prerequisites. Source-task read access precedes status/project checks; pending
  prerequisites return 409 and foreign-project prerequisites return 403. The
  automatic/explicit union remains bounded to four distinct artifacts and reuses
  the same frozen provenance and context security checks.
- Workers: `GET /api/workers`, `POST /api/workers`, `POST /api/workers/{id}/{heartbeat|drain|stop}`, and `POST /api/workers/{id}/tasks/acquire`
- Task leases: `POST /api/tasks/{id}/lease/{renew|release|complete|fail}`
- Approvals: `GET /api/approvals`, `GET /api/approvals/{id}`, and `POST /api/approvals/{id}/{approve|reject|edit}`
- History: `GET /api/audit-events`, `GET /api/artifacts`, `GET /api/notifications`, `POST /api/notifications/{id}/read`
- Simulator: `POST /api/simulator/{start|pause|resume|reset|failure|approval}`
- Events: `WS /ws/events`
- Identity and authorization: versioned routes under `/api/identity` for durable identities and lifecycle, rank/role/permission/capability/team definitions, assignments, permission evaluation, bounded hierarchy traversal, resource access policy evaluation, and paginated identity audit history. See [agent identity and RBAC](agent-identity-rbac.md) and OpenAPI for exact contracts.

Approvals are idempotency-guarded: processed, expired, unknown, black-risk, or emergency-blocked decisions never execute. A pending approval discovered past its expiration commits a durable `expired` transition before returning `APPROVAL_EXPIRED`; subsequent attempts return `APPROVAL_ALREADY_PROCESSED`. No Phase 1 command performs a real external action.

Simulator start accepts only idle state with emergency stop inactive. Running, paused, recovery-required, completed, and failed states return typed conflicts without creating a run, checkpoint, audit, or outbox event. Controlled failure is terminal: active or paused work commits a failed checkpoint and becomes ineligible for resume, while idle failure persists system/task state without fabricating a workflow run.

Phase 2A mutation routes accept an optional, printable `Idempotency-Key` header of
at most 200 characters for task creation, approval decisions, task retry,
temporary-agent creation, simulator start, and reset. Same-key/same-request calls
replay the durable response; changed content returns `IDEMPOTENCY_KEY_CONFLICT`
(409). System status additively reports storage, migration, event-session, outbox,
checkpoint, and recovery fields. Health distinguishes process, database, schema,
dispatcher, and recovery state without exposing database paths.

Context creation also accepts `Idempotency-Key`. Its typed request binds an existing task and project to a bounded policy and source set. A new durable assembly returns 201; identical canonical input already stored returns 200 without a duplicate audit or event. `completed` responses include the sanitized `modelRequest`; `review_required` responses withhold it and retain the manifest/report. Stable context errors include `CONTEXT_PROJECT_MISMATCH` (409), configured size/source/token policy errors (422), and the normal task/assembly not-found codes (404). OpenAPI defines the full context request, response, manifest, and model-request shapes.

Context preparation reads current durable task input. Its commit writes only the
assembly, audit, event, and keyed response, preserving unrelated task and agent
updates made by a separate worker. The same transaction rechecks the task's
project and request; changed input returns `CONTEXT_TASK_CHANGED` (409) without
storing a stale assembly. API startup and shutdown similarly update only lifecycle
columns, preserving worker results, event cursors, and emergency-stop state.

Reset hashing uses only the stable client action, never event-session or workflow state. An in-progress claim is owned by the request that created it; duplicate in-progress or conflicting requests cannot abandon another request's claim.

For every keyed mutation, the terminal idempotency response is written by the same unit of work as the domain rows, audit entry, checkpoint (when present), and transactional outbox event. A failed commit reloads cached domain state from the database and the owning request abandons only its uncompleted claim; a committed command is immediately replayable even if response delivery or outbox publication is interrupted.

Task creation accepts optional `correctionOfTaskId`. It creates a fresh `queued`
task containing the operator's corrected title, description/request, and priority,
and inherits the existing source task's `projectId`. The source must exist and be
`under_review`, `failed`, `cancelled`, or `completed`; other states return
`TASK_CORRECTION_NOT_ALLOWED` (409). Unknown sources return `TASK_NOT_FOUND` (404).
The transaction rechecks source eligibility and project; a concurrent project
change returns `TASK_CORRECTION_SOURCE_CHANGED` (409). The source task, results,
artifacts, runtime, review state, and permissions remain unchanged. Creation does
not prepare or queue a model run; the operator does those separately for the new
task. The durable correction link appears on the task, its `task.created` outbox
event, and creation audit payload. It is separate from parent/child delegation.
Only the new task is inserted, so creation cannot flush stale API task or agent
state over newer worker data. A correction and its audit, event, and keyed retry
response commit atomically. Replaying the same key returns the same task even
after restart or a lost acknowledgement; changing the correction source or request
under that key conflicts. Absent/null correction fields are omitted during
serialization, preserving legacy creation hashes and response payloads.

Pending idempotency claims carry a durable 30-second lease by default (`JARVIS_IDEMPOTENCY_LEASE_SECONDS`). Same-request retries cannot take an unexpired lease. After expiration, one requester atomically renews the existing claim; ownership is bound to the exact lease token so stale requests cannot abandon or complete a reclaimed claim. Completed responses remain durable and canonical-request conflicts remain unchanged.

Failed outbox deliveries are selected only while `publishAttemptCount` is below `JARVIS_OUTBOX_MAX_ATTEMPTS` (default 10). Exhausted rows remain durable and visible as failed for operator inspection but are not retried on later dispatcher polls or restarts.

Health and system status report exhausted outbox rows separately from the compatible aggregate pending count. Any exhausted row degrades health until an operator repairs or explicitly reconciles it; healthy eligible envelopes continue dispatching. Dispatch uses the durable row ID for attempt accounting even when an envelope's embedded ID is corrupted.

Health additively reports context readiness/count. System status additively reports the durable context assembler state and assembly/source/security counts. Review-required content is a domain outcome and does not by itself make the API unhealthy.

Phase 2B workers register a stable `instanceId`, then acquire an eligible task before processing it. Acquisition returns the compatible task plus a capability-bearing `leaseToken`; only the matching worker/token pair may renew, release, complete, or fail that attempt. Tokens are never placed in audit or event payloads—only a one-way fingerprint is recorded. A stale, expired, cancelled, or superseded token returns `TASK_LEASE_LOST` (409). Repeating a successful completion with the same attempt token is idempotent.

Workers in `draining` state cannot acquire work and release their active leases. Cancellation atomically revokes an active lease before returning. Acquisition returns `data: null` for an empty or dependency-blocked queue. Lease duration defaults to `JARVIS_TASK_LEASE_SECONDS`; callers may request a bounded override. Health and system status add active worker, active lease, expired lease, and stale worker counts without changing existing fields.

New autonomous runtime create/queue commands require the durable task to remain
`queued` or `retrying` within the command transaction. Otherwise they return
`AUTONOMOUS_TASK_NOT_READY` (409) without a run/event/audit/idempotency mutation.
Already accepted command IDs remain replayable after task completion. General
runtime commands without autonomous execution keep their existing behavior.

Autonomous execution specifications accept optional `response_format: planning_review_json_v1`.
It enables bounded planning JSON generation preferences; it adds no tools or remote access.
Absent values are omitted during serialization so legacy persisted commands and checkpoints
retain their hashes. New values participate in command identity and execution-request hashing.

## Explicit workspace tool execution (integration checkpoint)

`GET /api/tool-workspaces` returns configured aliases and their allowed tools/read/write
prefixes (`workspaceId`, `displayName`, `allowedTools`, `readPrefixes`, `writePrefixes`,
`ready`, `reasonCode`). Host paths are never returned. This read-only capability list
requires no runtime actor; all execution and result endpoints authenticate
`X-Jarvis-Actor-Id` through the existing identity service.

An autonomous runtime with `execution_type: workspace_plan` must capture
`response_format: workspace_plan_json_v1`. Its result retains all planning/review fields
and adds one to eight fixed `steps`: `{tool, path, content?, expectedContentHash?}`. Tools
are `workspace.list`, `workspace.read`, `workspace.write`, and `workspace.report`.
`ModelExecutionResult.resultHash` identifies the exact reviewed plan. Existing planning
requests omit the new fields when absent, preserving their recorded request hashes.

`POST /api/tool-executions/authorize` accepts:

```json
{
  "commandId": "operator-authorization-1",
  "sourceExecutionId": "exec-...",
  "expectedPlanHash": "64 lowercase hexadecimal characters",
  "scope": {
    "workspaceId": "lab",
    "allowedTools": ["workspace.list", "workspace.read", "workspace.report"],
    "readPrefixes": ["inputs"],
    "writePrefixes": ["reports"],
    "maximumBytes": 65536,
    "maximumSteps": 8
  }
}
```

The source must be a completed workspace plan, the actor must be the configured local
worker identity and already hold source create/queue/execute access, and every proposed
step must fit the explicit scope. The trusted local operator action provisions existing
runtime permissions only for a new linked task; existing denials are preserved. It
creates a durable authorization intent, task, audit record and outbox event atomically,
then idempotently creates and queues the existing runtime. Interrupted setup can be
replayed with the same actor and command ID; changed contents return
`IDEMPOTENCY_KEY_CONFLICT`. The source task/runtime stay unchanged, and the new task
inherits its source project.

Responses include `executionId`, `sourceExecutionId`, `sourceTaskId`, `taskId`,
`runtimeRunId`, `targetAgentId`, `workspaceId`, `planHash`, `scope`, `stage`, `steps`,
`artifacts`, bounded `failureCode`, and timestamps. Stages are `preparing`, `queued`,
`running`, `completed`, `failed`, or `paused`. Step records carry their index,
tool/path, `pending|started|completed|failed` status, bounded observation, optional
artifact ID and failure code.

`GET /api/tool-executions?taskId=...` finds both source and execution task history.
`GET /api/tool-executions/{executionId}` reads one durable projection.
`GET /api/tool-artifacts/{artifactId}` returns the descriptor plus verified UTF-8 content.
Artifact descriptors contain `artifactId`, `executionId`, `taskId`, `relativePath`,
`contentHash`, `byteCount`, and `mediaType`. Downloads use the immutable stored content;
they do not widen filesystem read scope or read arbitrary host paths. Source runtime
read access and (once created) linked execution runtime read access are required for
results and artifacts. Source-only readers do not inherit workspace observations.

The existing autonomous worker dispatches authorized tool runs using task leases and
runtime claim/attempt/checkpoint/completion commands. Each file operation is preceded
by a durable started record. Bounded file execution, current policy/lease/emergency
checks and the completed step/outbox commit share the SQLite write boundary. If a
process stops after atomic replacement but before commit, recovery adopts only the
already matching desired content hash. Completed observations and artifacts are not
executed again. Task completion rechecks runtime state and permissions inside its own
transaction. A filesystem failure pauses the task for operator review; correction
means creating and authorizing a new reviewed plan.

This slice executes the fixed steps the operator reviewed. List/read observations are
stored and displayed, but are not fed to another model for synthesis. It exposes no
shell, Python, cloud, network, or unrestricted absolute-path tool.

## Registry identity audit attribution

Audit records may include `actorIdentityId` for an authenticated registry identity.
This is distinct from the simulated-agent foreign key. Legacy responses can retain
registry attribution through the existing `verifiedActorId` alias in `actorAgentId`;
new remote records explicitly use `actorIdentityId`. The native
append-only audit row stores the verified identity in its existing actor column;
no token or credential is returned. Records without registry attribution retain
their existing actor fields.

## Authenticated remote operations

Explicit remote mode adds typed `/api/remote` routes described in
[remote operation](remote-operation.md). Responses retain native `data` envelopes
and domain error codes. Goal/agent/audit pages contain `items` and nullable
`nextOffset`. Graph and model-result inspection can return null. Status exposes
durable stop, simulator/recovery status, event session and last sequence without
database/host credentials. Runtime commands accept only native pause requests,
resume and cancellation requests. OpenAPI remains authoritative locally; its
documentation endpoints are unavailable on the dedicated TLS listener.
Remote grants supplement native RBAC without widening worker/tool authority.

## Independent result verification

Queued `planning_review` autonomous specifications accept an optional immutable
`verification_criteria` array of up to eight unique criteria. Supported modes are
`field_nonempty`, `field_contains`, `test_evidence`, and `semantic`. The criterion
contract reserves `artifact`, but queued planning specifications reject it during
validation until verification after authorized tool completion is implemented.
Descriptions and containment values are trimmed and must contain non-whitespace text.
OpenAPI defines the exact field bounds and the structured `VerificationResult`.
Legacy specifications omit an empty policy to preserve their command hashes.

`GET /api/model-executions/{executionId}/verification` returns
`TypedApiResponse[VerificationResult | null]` with existing runtime read RBAC.
Verification outcomes are `passed`, `needs_correction`, `failed`, `unverifiable`;
only passing verification allows opted-in tasks to complete. Other outcomes pause
for operator review. Errors `VERIFICATION_PROVENANCE_MISMATCH`,
`VERIFICATION_RECORD_CORRUPT`, `VERIFICATION_REQUIRED`, and
`VERIFICATION_IN_PROGRESS` fail closed. See [independent verification](independent-verification.md)
for evidence, recovery, request budgets and acceptance boundaries.

An optional frozen `correction_policy` enables one same-specialist planning
correction for failed/needs-correction results using native retries. It requires
explicit verification criteria and a frozen run deadline bounded by the policy.
Absent policy is omitted from legacy serialization. Fixed limits are one retry,
eight planning/critic dispatches across two cycles and 1–3600 elapsed seconds.
Run-version-fenced native checkpoints reserve each physical dispatch before
provider access. Unknown recovered worker acknowledgements consume their slot
and pause with `model_dispatch_outcome_unknown` for operator reconciliation.
Native review checkpoints bind verifier/policy digests; model text grants no
authority. Unverifiable, human-review-required and exhausted correction pause for
operator review. See [planning correction](planning-correction.md). Node-level
reassignment/replanning remains unavailable.

Optional `coordinator_verification` freezes policy version
`coordinator-verification-1`, two reviewer requests per node attempt and
`maximum_elapsed_seconds` (1–3600). It requires planning-review execution and a
bounded run deadline. Absent policy is omitted from legacy serialization. Critic
dispatches, responses and verdicts use native runtime checkpoints and consume
the existing 38-dispatch coordinator budget. Native reservation refuses exhausted
budgets before inference and leaves coordination blocked for operator review.
Node success and task completion
revalidate exact passing proof, planned inputs, criteria, policy and source
checkpoint inside their native transactions. Unknown critic outcomes never
redispatch; unavailable/invented evidence fails closed. New inference is barred
after the deadline; durable proof reconciliation retains live authority fences.
This adds no permission, execution approval, reassignment or versioned replan.


### Native workspace creation

Self-Build remains disabled by default. On the configured Windows native mutation
adapter, `POST /api/self-build/workspaces/{workspace_id}/creation/preview` accepts
an existing measured `inspection_id` and returns the immutable creation plan.
`POST /api/remote/self-build/workspace-creation/approve` requires the configured
HTTPS bearer operator, workspace/inspection identifiers and exact plan hash.
`POST /api/self-build/workspaces/{workspace_id}/creation` accepts that approval,
original worker/lease and exact plan hash under the authenticated runtime actor.
`GET` on the same creation path returns durable historical evidence. Responses
retain the typed `data` envelope; SQL remains in services/repositories.

The plan binds the exact generated branch/base/inventory, measured pinned Git,
creation implementation policy, Windows platform, 4096 files, 8 MiB per file and
64 MiB total. No checkout filters/hooks or arbitrary commands execute. Ready
requires verified raw file bytes, the dedicated index and registration digest,
complete source digest and a native final checkpoint. Intermediate phases retain
checkpoint crash gaps; only the original live lease/attempt and current separate
operator approval can resume. Foreign/uncertain files are preserved. Initial
workspace markers permit bounded list/read only; editing, code execution and
publication need later separately approved capabilities. POSIX mutation returns
`SELF_BUILD_CHECKOUT_PLATFORM_UNAVAILABLE` before filesystem effects.


The reservation's compatible `checkout_state=unobserved` field does not attest
source bytes; use the creation record for measured native readiness. Configure
`self_build.workspace.materialize` task permissions for both the runtime actor
and the separate authenticated operator through the existing identity/RBAC service.
Historical evidence remains readable after execution is disabled; changed policy,
expired/revoked approval or a successor lease cannot silently resume mutation.
When authenticated remote operator service is disabled, persisted creation approvals
return `SELF_BUILD_APPROVAL_UNAVAILABLE` before intent or native effects. Windows
inventory validation rejects aliased path components and file/directory collisions
with `SELF_BUILD_MATERIALIZATION_UNSAFE` before target/branch registration.

Campaign C integration (2026-10-16) retains both native/publication operator routes and current shared model-router persistence. The real composed commit/recovery acceptance case has a bounded 600-second test budget for fixture setup plus two native executions on Windows hosted runners (existing 300-second runs reached the second completion guard before timing out). Assertions, production deadlines, authority checks and recovery invariants are unchanged.

## Development admission and source review

New development task admissions are additionally bounded by the operator setting
`JARVIS_DEVELOPMENT_MAX_ACTIVE_TASKS` (integer 1-4, default 1), independently of
worker and inference concurrency. Preview is advisory; approval repeats global
active-admission counting and source/subsystem checks in its native transaction.
`DEVELOPMENT_TASK_CAPACITY_BUSY` refuses a new slot; `DEVELOPMENT_TASK_CAPACITY_INVALID`
fails closed for an invalid current native ceiling. Existing own-task replay retains
its slot when a ceiling is lowered and still requires original approval/lease/source
authority. Request/response envelopes and plan schemas are unchanged.

System status and initial event snapshots add `developmentCapacity`: `status`
(`available`, `waiting`, `unavailable`), `maximumActiveTasks` (1 through 4),
`admittedTasks` and `observedAt`. Counts use the same bounded native ownership
validation as admission. Failed tasks with remaining retries retain capacity;
terminal tasks release it. Unavailable measurements have null count/time. This
projection reports reservation capacity, not execution readiness or permission.

OpenAPI now describes authenticated POST endpoints under
`/api/development/workspaces/{workspace_id}`: `admission/preview`,
`admission/read`, `iterations`, and `iterations/{dispatch_id}/source-review`.
They preserve TypedApiResponse envelopes and native runtime actor authentication.
Admission preview/read require the original native creation authority, lease and
bounded selection. Source review returns a protected native EditingPlanRecord;
requests cannot import repository observations, model responses or validation
results. Plan content is available only under the original task/owner fences.

Independent approval is POST
`/api/remote/development/workspaces/{workspace_id}/admission/approve`, registered
only when remote control is enabled. It uses the existing bearer/secure-transport
operator authentication and resolves the requested execution actor through native
runtime authentication. Current operator, independent exact preview hash,
repository ownership, original lease/run/attempt and source pins are rechecked
by the admission service. A body never supplies permissions or filesystem evidence.

Production `iterations` remains disabled by default and for all hosted development providers. An explicitly configured native loopback Ollama path can produce bounded proposals under independently approved admission, including the exact optional `DevelopmentLimits.local_endpoint`. See [local development proposals](local-development-proposals.md). There is no HTTP model-response importer.
No OpenAI API key is read; future Codex app-server activation remains contingent
on Campaign D's independent billing/credit/recharge safeguards. Admission and
review alone do not approve native source mutation, validate code or publish it.


### Development correction snapshot

POST `/api/development/workspaces/{workspace_id}/iterations/{dispatch_id}/baseline`
accepts `CaptureDevelopmentBaseline` (native creation authority plus exact approved
mutation reference) and returns `TypedApiResponse[BaselineSummary]`. It is an
owner/lease-fenced historical snapshot capture, with no provider dispatch or source
effect. The private snapshot is not accepted from HTTP/model payloads. The summary
explicitly grants no freshness, validation, execution or publication authority.


### Correction workspace approval

POST `/api/development/workspaces/{workspace_id}/correction/preview` accepts
`PreviewCorrectionWorkspace` and returns `TypedApiResponse[LineagePlan]`.
POST `/api/remote/development/workspaces/{workspace_id}/correction/approve` accepts
`ApproveCorrectionWorkspace` and returns `TypedApiResponse[LineageRecord]` under
existing operator authentication. Each binds a native destination, protected
baseline and repair scope to the unchanged original task budget. It grants no
source effect, validation success, live inference activation or publication.
Campaign repair (2026-10-16): development dispatch and shared nonbillable quota migrations converge at 20261016_a_review_join without rewriting either deployed predecessor. The development request fixture binds the same captured assembly limits as production admission; tiny-context tests still exercise source truncation refusal.
Baseline and lineage integrations add guarded merge revisions 20261016_a_baseline_join and 20261016_a_lineage_join. Existing branch revision identities remain unchanged; runtime status and OpenAPI advertise the resulting single head.


### Guarded improvement schedule status

GET `/api/self-improvement/schedule` returns `TypedApiResponse[ImprovementScheduleStatus]`.
The local operator boundary, existing `X-Jarvis-Actor-Id` identity authentication and
`read_improvement` permission on `administrative_function/improvement_schedule` apply.
The projection contains current enabled/admission flags, interval and the latest
capture window/result/native task reference for the exact current policy. It does
not return observations or grant activation, scheduling or execution authority.

An enabled automatic admission policy also returns `admission_capacity`. This
includes active work across policy revisions because older selections can
still occupy a slot. A disabled schedule or analysis-only policy returns
no capacity reading. A missing draft count means that limit was not
measured. The current capture, result, refill history and pending refill
still refer to the exact current policy. The service checks read access
and obtains these records in one SQLite snapshot. Reading the schedule
never releases an older selection or grants permission to dispatch it.
The scheduler contracts and OpenAPI are authoritative; see
[operator configuration and recovery](guarded-improvement-scheduler.md).

### Verified hosted development admission

`DevelopmentLimits.hosted_route_digest` optionally binds the selected development
provider, fixed endpoint, exact model/capabilities and current Campaign D allowance.
It cannot coexist with `local_endpoint`; absent optional fields remain omitted
from serialized historical limits. A changed binding requires new exact native
admission. `FreeAllowance.capabilities` defaults to chat/text generation and accepts
only implemented text capabilities. Hosted coding requires explicit code generation
and structured output plus all existing activation/account/quota controls. These
contracts grant no source effects, candidate execution or paid inference. See
[hosted development proposals](hosted-development-proposals.md).

### Local model provider configuration

OpenAPI defines `/api/model-configuration/setup`, `/profiles`, and
`/profiles/{provider_name}/metadata`. Setup requires the explicit
`configure_model_operator` confirmation and provisions only `models.configure`
for the `model_configuration` administrative resource. Profile operations require
that active actor via `X-Jarvis-Actor-Id`, a direct loopback peer and the exact
configured web Origin. Forwarded requests are rejected. Responses are uncached.

Profile writes use `expected_revision` CAS, write-only `api_key` and explicit
`clear_credential`. Views exclude credentials and private allowance evidence.
Native audit and outbox records bind each encrypted profile revision. Saving
never changes activation flags or queues inference. Restart services after
configuration changes; old provider snapshots are fenced immediately.

Groq metadata checking performs one bounded fixed-endpoint model-catalog GET,
with redirects/proxies disabled and sanitized results. Its requested/completed
audit pair records no response body or key. A missing completion represents an
interrupted or superseded check; no automatic retry occurs. Catalog access does
not establish billing eligibility, quota or successful inference. Other hosted
integrations have no metadata-check capability in this version. See
[operator setup](provider-configuration.md).

### Separately enabled remote browser transport

POST `/api/remote/session` accepts the configured bearer credential on the exact
canonical HTTPS Origin and returns `TypedApiResponse[RemoteBrowserSession]` plus
a Secure/HTTPOnly/SameSite=Strict host-only opaque cookie. POST
`/api/remote/session/restore` requires that cookie, exact Origin and
`X-Jarvis-Session: restore`. POST `/api/remote/session/logout` requires the cookie
and its `X-Jarvis-CSRF` header and returns `TypedApiResponse[bool]`. All existing
remote operations accept that cookie only with one matching CSRF header; bearer
plus session credentials are rejected. Existing native permissions and command
transaction checks still apply. The default browser boundary remains disabled.
See [browser operation](remote-browser-operation.md); models/OpenAPI are authoritative.

POST `/api/remote/self-build/workspaces/preview` accepts native `WorkspaceIntent`
and returns `TypedApiResponse[WorkspacePlan]`, requiring remote read and native
task read permission. It is read-only derivation. The browser uses the existing
`/api/remote/self-build/workspaces/approve` contract after exact-hash confirmation;
native actor independence, workspace permission, policy/hash, emergency stop and
expiry remain authoritative. Runtime browser controls use existing
`RemoteRuntimeCommand` and current expected run versions. No worker
confirmation/completion command is added. Local model-configuration routes remain
outside the remote gateway's dedicated route allowlist.

`FreeAllowance` retains its existing complete-window representation. Groq additionally
accepts account-only evidence with all of `window_start`, `resets_at` and
`remaining_requests` absent/null; partial windows and absent windows for every other
integration remain invalid. Its generated JSON Schema describes both alternatives.
This extension grants no quota: native Groq receipt/header tracking is mandatory.

New event `planning_model.dispatch_intent` uses envelope schema version 1.0 and the
`PlanningInferenceIntent` payload contract. Its task, planning stage, input fingerprint
and bounded request index identify one durable dispatch scope. The audit and outbox
commit atomically before inference; duplicate/interrupted attempts return
`PLANNING_DISPATCH_ALREADY_STARTED` without another provider request. Existing
event sequencing and session semantics remain unchanged.

The optional sidecar concurrency setting accepts 1–4 slots (default 1). Each slot
uses the existing worker and lease contracts; no event version changes. Invalid
live concurrency fails with `AUTONOMOUS_WORKER_CONCURRENCY_INVALID`. Direct local
HTTP and WebSocket access now validates loopback Host and the exact configured
browser Origin before dispatch, while preserving CLI access without browser
headers and the remote gateway's separate authentication boundary.


`GET /api/self-improvement/candidates` adds the typed `ImprovementCandidate`
contract in the existing response envelope. Local operator and native backlog
read permission are required. Discovery is advisory over the latest eight
persisted analyses; pagination follows native ordering and scope deduplication.
No selected/task fields or execution authority are returned. Existing backlog
selection, error codes, events, sequence semantics and Alembic head are unchanged.
See [discovery semantics](self-improvement.md#read-only-candidate-discovery).

## Durable goal drafts (Jarvis 2.0 intake slice)

### Linked follow-up requests

`CreateGoalRequest` additionally accepts optional `continuedFromGoalId` (native
identifier, maximum 80 characters). It creates a fresh goal and native task linked
to that saved goal; it never rewrites earlier tasks, results, conversations or
consent. The local goals boundary is unchanged. A missing parent returns
`GOAL_NOT_FOUND` before domain mutation. A repeated key with a different parent
returns the existing idempotency conflict. Fields remain omitted for older
standalone requests/responses, preserving their original replay hashes.

Follow-up responses expose `continuedFromGoalId`, `previousGoals` (chronological
`id`, `taskId`, original `request`, at most eight ancestors) and
`historyTruncated`. Older requests remain independently retrievable; all original
text is preserved. Invalid/cyclic bounded history returns `GOAL_HISTORY_INVALID`.
Migration `20261202_followups` follows `20261106_goal_plans`; it adds a nullable
indexed self-reference without rebuilding goals referenced by planning records.
Downgrade refuses to discard populated follow-up links.

Home's explicit **Follow up on this request** action freezes the selected parent
alongside the request, retry key, actor and optional fresh consent before network
dispatch. Reload and later navigation cannot retarget uncertain work. History
buttons reopen the actual earlier goal and its own task/output. Each follow-up
requires its own planning-consent capture; draft follow-ups inherit no authority.

Planning supplies prior requests as hashed `task_request` context, with newer
requests ranked first within the existing context assembler. Current instructions
remain exact operator input. Deterministic context fitting accounts for the full
provider-visible wire request, including schema and framing, without increasing
the one-request/7500-token envelope. The native manifest records truncated and
excluded historical sources. Included/truncated sources retain original hashes;
excluded source IDs resolve to the immutable saved requests. A request that cannot fit is
refused before execution; saving a draft remains available. Model output is not
silently recalled as operator input. This slice supports linked, context-aware
new work; structured clarification/resumption and in-place goal revision remain
subsequent work.

`POST /api/goals` accepts strict `CreateGoalRequest` with `request` (3–2000
characters, at least three characters after trimming). It preserves the original
text unchanged and requires `Idempotency-Key` (1–120 characters). The 201 response
is `TypedApiResponse[Goal]`: `id`, `conversationId`, `taskId`, display-only `title`,
`disposition: "draft"`, UTC `createdAt` and original user `messages`. Replaying the
same key/body returns the original result; a changed payload conflicts through
native idempotency. No context assembly, provider reservation, model call, worker
selection or runtime queue is authorized or performed by intake.

`GET /api/goals?offset=0&limit=30` returns recent drafts, newest first (ID tie
break), with offset 0–100000 and limit 1–100. `GET /api/goals/{goal_id}` restores
one saved conversation; an unknown ID returns `GOAL_NOT_FOUND` (404).

These endpoints use the existing trusted local operator peer/Host/Origin boundary,
matching local task intake. They are not added to the separately authenticated
remote gateway allowlist. Draft saving may occur while emergency stop is active;
it conveys no execution authority. Native runtime, RBAC and exact-scope checks
remain required for future admission.

Migration `20261106_goals`, following `20261102_groq`, adds
`workspace_conversations`, `workspace_messages` and `workspace_goals`, with foreign
keys linking original input to one existing native task. The goal/message/task,
`task.created` audit/outbox event and completed idempotency response commit in the
same native transaction. The event adds optional `goalId` while preserving the
existing task payload, schema version and sequence allocation. Downgrade refuses
to discard any saved conversation, message or goal. No existing runtime state or
credentials are migrated by these tables.

Home (`/`) exposes draft intake and the latest 30 saved conversations through
`apps/web/src/state/useGoalsState.ts`. A pending request/key is retained in this
browser tab's session storage before dispatch. Explicit retry reuses the exact
request/key after a lost acknowledgement or reload. Storage denial prevents
submission and displays an error. This slice does not implement conversational
follow-up, autonomous execution, result review, attachments, archive/trash or
permanent erasure; the broader campaign remains incomplete. The prior dashboard
is preserved at `/mission-control`; all former task, agent, planning, approval,
Office, project, audit, system and model routes remain. `/work` and `/inbox` are
compatible aliases during navigation migration.

## Bounded direct planning (stacked on Jarvis intake)

Opt-in context requests may supply `executionBudget`: `maximumRequests`,
`maximumTokens`, `maximumAttempts` and unique `stages`. Each stage names one of
team_selection, decomposition, planning, specialist_execution, independent_review,
synthesis, validation, retry, repair or correction and specifies maximum requests,
input tokens and output tokens. Integers are strict; stage request sums and full
request token reservations must fit aggregate maxima. Budgets limit execution and
never grant provider, identity, tool or source authority.

The currently supported graph is exactly one planning request/attempt. Other
stages may have zero caps; enabled multi-stage graphs return
`EXECUTION_GRAPH_UNSUPPORTED` before organizational inference. Direct requests skip
legacy team selection/decomposition on initial assembly and replay, preserve the
budget in the immutable assembly input hash/payload, and preflight the actual
worker messages/schema/UTF-8 framing/completion bound before context persistence.
Oversized requests return `EXECUTION_BUDGET_EXCEEDED` without dispatch.

Bounded direct planning requires exact native Ollama/OpenAI-compatible adapters
with CHAT and STRUCTURED_OUTPUT support. Unsupported/unconfigured implementations
return `BOUNDED_PROVIDER_REQUIRED` (503), including ChatGPT/Codex transports whose
native turns do not enforce this physical completion/request envelope. This
restriction does not remove their legacy integrations. The direct worker applies
an explicit provider allowlist, rechecks the exact routed adapter/model and
request envelope before transport, and enforces reported input/output/total caps.
Existing account eligibility, activation, current native quota, RBAC, leases,
checkpoints and emergency stop remain mandatory. The admitted one-request graph
uses its normal atomic native reservation; there is no second quota ledger.

New browser planning submissions capture immutable `budgetProfile: "direct-v1"`:
one request/attempt, 7,500 conservative total tokens (5,964 input/framing/schema +
1,536 output), no extra model review/repair/retry. Recovery retains that profile
with original IDs and input hash; inconsistent profile/output-format records are
rejected. Existing saved submissions without a profile keep their exact legacy
body; workspace-plan/tool authorization is unchanged. Do not change direct-v1
numbers when adding future profiles. General multi-agent graph reservations,
configurable UI budgets and standing automatic Home admission remain unfinished.

## Saved planning-result review

Bounded Home planning adds a separately consented path; see the goal-planning
section below. Its trusted policy requires operator review even when the original
model response does not request it. The original model flag is never rewritten.

OpenAPI contracts in `app.models.result_review` define the local operator API:

- `GET /api/results/operator` discovers an existing reviewer without provisioning.
- `POST /api/results/operator/setup` requires the literal confirmation
  `enable_local_result_review`. It initially creates a separate reviewer identity
  and `results.read` / `results.review` task permissions. Repeated setup preserves
  inactive identities, expired/revoked grants and explicit denials. It grants no
  dispatch, model configuration or workspace authority.
- `GET /api/results/reviews` returns up to 100 accessible, reviewable planning
  outputs, newest first. Storage candidates are paged before permission/staleness
  filtering so inaccessible records cannot hide an older eligible output.
- `POST /api/results/executions/{execution_id}/review` accepts a
  `ReviewResultCommand`. The actor, execution, original result hash, run version,
  checkpoint and task timestamp must match. Decisions are `accept`,
  `request_changes` or `reject`; request changes requires a full revised request.
- `GET /api/results/artifacts` lists accessible accepted native result artifacts.
  `GET /api/results/artifacts/{artifact_id}/content` returns the original canonical
  JSON bytes, verifies their SHA-256/provenance, and enforces task read permission.

Every endpoint requires the exact configured local browser Origin, loopback peer
and absence of forwarding headers, and returns `Cache-Control: no-store`.
Decision replay binds the entire original command and actor through the existing
native processed-command ledger; conflicting command reuse returns 409. No review
operation performs inference, reserves model capacity or authorizes workspace tools.

Native runtime events, decision receipt, task projection, real artifact content,
audit and transactional outbox commit together. Acceptance atomically resumes the
paused attempt and succeeds attempt/run; rejection and requested changes use native
cancellation events. Request changes creates exactly one queued correction draft,
with no runtime admission. Original result JSON/hash/`requiresHumanReview` and
generation completion time remain unchanged; operator decisions are separate.
Emergency stop, active leases/related work, target lifecycle and stale/corrupt
result/context/checkpoint positions block finalization. Migration
`20261106_results` follows `20261106_goals`; downgrade refuses populated review or
artifact-content history.

## Bounded planning from Home

Legacy `POST /api/goals` remains draft-only. New submissions may explicitly carry
`planningConsent: { policyId, policyHash }` with the configuring operator header.
The request's native idempotency identity also binds that actor. Goal responses
add an optional immutable `planning` link (policy/hash/run); old bodies/responses
omit new fields. A captured pending draft never acquires later enabled consent.

The local `/api/goal-planning` namespace requires exact configured Origin, loopback
peer and no forwarding headers; responses are no-store. It provides:

- `GET /operator` and explicit `POST /operator/setup` with confirmation
  `configure_bounded_goal_planning`. The separate configuration identity has only
  `goals.configure` administrative-function access, not global runtime/tools rights.
- `GET /policy` returns actual scope/consumed goal permissions and configuration
  availability; no provider health/model requests or automatic setup.
- `POST /policy` requires an Idempotency-Key, confirmation
  `allow_bounded_goal_planning`, expected revision, maximumGoals1–20, an aware
  expiresAt within24hours and immutable profile `direct-v1`. The UI chooses one
  hour. Native idempotency resolves exact consent retries even after configuration
  becomes unavailable. New configuration supersedes older scope.
- `POST /policy/{id}/revoke` requires its exact policy hash; repeated revocation
  is inert. Current worker changes, expiry, inactivity, revocation and native
  denials block new admission/dispatch. Setup never enables providers, workers,
  cloud inference, workspace permissions or scheduling.
- `GET /goals/{id}` shows native admission state and bounded diagnostic code.
  `POST /goals/{id}/retry` reuses the existing captured task/context/run scope;
  it does not consume another goal permission or create another attempt.

The hashed scope fixes one request, one attempt,7500 conservative total tokens
(5964input/schema/framing +1536output), no repair/retry/critic/organizational/tool
calls, and mandatory operator review. Native provider activation/current verified
eligibility, full actual wire budget and native quota reservations remain
authoritative. The maximumGoals counter bounds standing authorization; it is not
a second inference quota ledger.

Goal/task/context, immutable authority binding, expiring task-specific native
worker grants, one consumed permission, audit/outbox and creation idempotency
receipt commit atomically. Concurrent API instances cannot cross the final slot.
Native deterministic Create/Queue commands own admission recovery position.
Post-save refusal preserves the creation receipt and diagnostic; explicit retry
uses the same commands. A linked task cannot substitute another context, worker,
run or wider execution graph, including through legacy metadata-free paths.
Native leasing/model write fences recheck consent independently of model/run
metadata. Unrelated manual/legacy planning paths retain their existing behavior.

The native worker pauses these outputs for operator review without changing
result JSON/hash or its original review flag, including restart/finalization
recovery. Saved-result authority remains separate. The read-protected
`GET /api/results/tasks/{task_id}/executions` exposes up to20 actual executions
for Home; goal configuration permission alone cannot read model output.

Migration `20261106_goal_plans` follows results and refuses populated authority
history downgrade. Automatic cleanup, general graph profiles, conversational
clarification revisions, attachments and full Work retention remain subsequent
campaign scope; this API does not imply those capabilities are available.


System status now includes inferenceCapacity with status (available/waiting/unavailable),
maximumConcurrentRequests, occupiedSlots and observedAt. Counts are shared native
router reservations, including bounded uncertain outcomes; unavailable counts remain
null. Existing HTTP/event envelopes and worker status fields are unchanged. This
observation is not quota, provider activation, task authority or validation capacity.


Scheduled improvement policy adds maximum_admissions_per_cycle (strict integer1..32,
default32). This bounds admissions from a frozen analysis window. The independent
maximum_active_tasks policy is a strict integer1..4 (default1), counts durable native
owners including retryable failures, and appears in schedule status. It bounds
admission rather than workers, inference or protected validation. Setting the cycle limit1 retains one-admission window
behavior. Scheduling and auto_admit remain disabled by default. Existing schedule
status preserves its original immutable result and adds maximum_admissions_per_cycle,
refills (bounded native selection history) and pending_refill (original durable intent).
Schedule status also reports the default-off queue_planning flag. When enabled,
it allows the scheduler to queue one bounded native loopback planning run per
current-policy admission, subject to existing runtime permissions and operator review.
Each result refers to the same frozen capture/baseline; task.created audit/outbox,
Task HTTP/snapshot/event contracts and source/development approvals are reused.
Protected validation result transport has no new HTTP endpoint. Internal
`ValidationJournalService.receive_guest_observation` preflights current native
journal authority, receives one fixed Hyper-V/VSOCK signed observation and reuses
`consume_guest_observation` for HMAC, exact binding, receipt and checkpoint recovery.
Transport failure is `GUEST_CHANNEL_UNAVAILABLE`; it grants no execution authority.
The optional signed measurement guest_binding_digest binds complete guest command
identity for no-I/O recovery and is omitted when absent, preserving legacy receipt
signatures. Existing HTTP endpoints and response envelopes are unchanged.

Protected original-command delivery also has no HTTP importer. Internal
`ValidationJournalService.dispatch_guest_command` requires an acknowledged started
step, exact current native authority, matching original capsule and protected
enrollment. It appends a one-shot dispatch claim to audit/outbox before fixed native
socket I/O; a claimed or uncertain command cannot be resent after restart.
`SignedGuestCommand` contains only the exact binding, fixed action and short signed
lifetime. Guest verification uses its protected local plan/capsule and the existing
restricted executor. Delivery never counts as passing execution evidence. See
[protected guest command delivery](protected-guest-command.md) for remaining host
composition and acceptance requirements. Runtime registration stays disabled.

The existing restricted guest executor also requires a concrete exclusive durable
local execution marker before its native authority callback and before any unit
launch. This is internal protected spool state, not a new HTTP API or execution
grant. Existing/partial markers and persistence failure refuse replay; the native
observation/receipt contracts remain authoritative for measured results. See
[durable guest execution claims](durable-guest-execution-claims.md).

SignedGuestCommand adds optional execution_deadline to its internal signed
contract. Absent values are omitted to preserve historical signatures; executable
commands require a present, current bound derived by the host from original native
lease/approval/run records. Guest whole-command and final kernel runtime limits
consume that signed bound. Existing HTTP envelopes and public activation controls
are unchanged. See [native execution deadline](guest-execution-authority-deadline.md).

Internal `SourceCapsule` adds optional `execution_plan`, omitted when absent so
historical capsule serialization stays compatible. Native freezing includes the
approved plan. The authenticated media bootstrap requires it, verifies the signed
host identity and capsule digest before use, and retains the original execution
deadline. It introduces no HTTP endpoint or activation permission. See
[native source capsule handoff](native-source-capsules.md).


### Internal owned-VM containment contracts

`models.validation_cleanup` adds `RegisteredValidationVm`, `MaintenanceRequest`,
`MaintenanceOwner`, `ContainmentPlan`, `ContainmentApproval` and hash-chained
`ContainmentEntry`. They are internal host-service contracts, not new HTTP/model
routes. Exact independent approval and a previously acknowledged maintenance-run
intent checkpoint precede stop-only native effects. Observation entries explicitly
retain `runtime_completion_acknowledged=false`, `capacity_released=false` and
`execution_authorized=false`; they cannot qualify a validation gate or promotion.
Existing response envelopes, event versions and journal sequence semantics remain.
See [owned-VM stop maintenance](guest-validation-evidence.md#separately-approved-owned-vm-stop-maintenance).
## Native repository research

`/api/research/github` adds typed envelopes for `POST /plans`,
`POST /plans/{plan_hash}/approve`, `POST /plans/{plan_hash}/advance`,
`GET /records/{record_id}`, `POST /evaluations`, and `POST /evaluations/find`.
OpenAPI models in `models/research_execution.py` define their exact requests.
Plan preview/advance requires an authenticated native actor with a running owned
attempt and exact task lease; approval/evaluation uses the existing independently
configured operator bearer/cookie authentication. Distinct `research.github.*`
permissions do not reuse workspace or publication authority. Responses use
`Cache-Control: no-store`. Execution defaults off; the endpoints do not activate it.

`CreateContextAssemblyRequest.researchEvaluationIds` selects at most two distinct
native evaluation hashes. `ContextAssembly.researchReferences` freezes evaluation,
evidence, original source-task and rendered-content hashes. Empty fields are omitted
to preserve historical serialization. Native source resolution and subsequent
assembly read/list/idempotent replay and worker dispatch all recheck current source
permissions. Research content remains untrusted `external_content`, including after
operator review. See [bounded metadata research](research-retrieval.md#native-public-repository-metadata-research)
for endpoints, resource quotas, uncertain-outcome recovery and unavailable import.

`POST /api/research/github/evaluations/search` adds bounded local prior-decision
lookup: literal trimmed `query` (1–128 characters) plus one to four distinct
`sourceTaskIds`. It returns at most ten existing `RepositoryEvaluation` records,
including rejected decisions, without network/model calls or writes. All original
source rights are checked before enumerating up to 256 audit-backed candidates;
overflow refuses with `RESEARCH_SEARCH_HISTORY_LIMIT`. Every candidate is verified
before any matching or result cap. This is explicit source-scoped search, with no
inaccessible counts or global semantic discovery. See the native research contract
in [research retrieval](research-retrieval.md#search-prior-native-evaluations-locally).


Pinned source-reference reading uses existing research plans with operation=source,
source_path (one regular file, 1..4 path segments, maximum 64KiB) and an exact
evaluation_record_id. The original same-task/revision metadata evaluation must
record compatible license and reviewed dependencies/security with reuse/adapt.
Distinct research.github.fetch_source permission gates ingestion at preview and
each effect fence; existing task research.read/runtime.read govern retained output.
Independent exact-plan approval, fixed GitHub endpoints, observed quotas and durable
intent/checkpoints remain mandatory. Symlinks, submodules, oversized/binary content
and changed pins refuse; sensitive content is withheld after hashing. Evaluated
source patterns enter existing untrusted research context with no import, install
or execution authority. No filesystem clone or external code execution is added.
Development iterations expose authenticated
`POST /api/development/workspaces/{workspace_id}/iterations/{dispatch_id}/commit-preparation`.
`PrepareDevelopmentCommit` combines existing workspace authority, original source
mutation request and independently approved `PrepareNativeCommitRequest`. It returns
existing `AppliedCommitPreparation` after complete exact dispatch/source linkage
checks; `DEVELOPMENT_COMMIT_LINEAGE_INVALID` refuses partial/foreign input. Existing
preparation intent/audit/outbox/checkpoint semantics own replay; the route grants no
Git commit, validation, publication or promotion authority.


### Explicitly selected native development stages

`POST /api/development/workspaces/{workspace_id}/iterations/{dispatch_id}/native-commit/preview`
accepts `PreviewDevelopmentNative` and returns `CommitValidationPreview`: the exact
independently approved native plan, original publication-bound B execution plan
and deterministic journal ID. No commit or passing validation is produced.
Operator-only routes under `/api/remote/development/workspaces/{workspace_id}/iterations/{dispatch_id}`
are `native-commit/queue` (`QueueDevelopmentCommit`) and `publication/queue`
(`QueueDevelopmentPublication`), returning `NativeQueueSelection`. OpenAPI remains
authoritative. These routes require separately enabled remote operator authority.

After reviewing the native commit preview and queuing that exact revision, the
configured operator can submit
`POST /api/remote/development/workspaces/{workspace_id}/iterations/{dispatch_id}/native-commit/validation/approve`.
The request carries the active `queue_id` and `expected_execution_plan_hash`.
The journal rechecks the operator, acknowledged selection, original lease and
native source before writing the approval. The resulting `JournalApproval`
expires after five minutes. The operation issues source validation authority
only. Protected source staging, receipts, commit execution and VM operations
retain their existing gates.

Queue selectors freeze explicit native command/approval/plan references, original
dispatch/editing/run/attempt and, for commits, exact future B journal/execution
hashes. The independent operator selects each stage; model output and task
metadata cannot select approvals. Replacements explicitly name the superseded
queue ID. The selector contains no lease secret. Existing task audit/outbox and
acknowledged runtime checkpoints persist selection; native journals alone own
progress/recovery. Missing/invalid/stale authority defers and scans other work.
Absent or unfinished validation does not spend native effect/recovery attempts.

Only explicitly worker-queued, enabled development can advance selected stages.
The default commit-validation consumer and publication/credentials remain absent.
Trusted host composition may configure `JournalNativeCommitConsumer` through
`configure_commit_validation`, using the real B journal, protected receipt verifier
and independent boundary guard. It requires exact acknowledged final evidence,
independent validation approval and current signed receipts/source authority.
It configures no guest, signing key, fake receipt or external credential.

A native draft-PR receipt is checkpointed with the exact queue/receipt digest,
then the existing native runtime/task review pause releases only the task lease
and sets `under_review` with its `publication:` reference. No result acceptance,
merge, completion or validation/VM capacity release is implied. The original
admission continues counting toward development capacity while review is pending.
A pause acknowledgement loss leaves durable awaiting-review state; it is never
selected for another model call or publication effect.

Post-PR limitation: existing hosted-CI observation still requires live native
execution authority. After review pause releases the original task lease, fresh
operator recovery authority is required for further native observation or release;
this change supplies neither stale-lease bypass nor automatic admission release.
The task exposes its exact native `publication:` reference and the checkpoint
retains the exact PR number/publication digest. A bounded recovery confirms an
already requested native review pause without minting a lease or effect authority.

Native stage lease monitoring renews the same original task lease near expiry
under current exact queue/operator/native approval checks, bounded by original
admission time. Cancellation or monitor failure revokes the current native guard
and waits for its actual thread settlement before another poll. A proved review
handoff intentionally stops renewal; no replacement lease or effect is inferred.

### Independent native PR delivery review

`GET/POST /api/remote/results/native-publications/{workspace_id}/{publication_id}/review`
uses the existing configured authenticated independent operator through the
remote HTTPS gateway. The existing `/api/results/native-publications` paths
retain their authentication requirements. Current
`results.read`, `results.review` and native runtime/source read rights are checked
before replay and under the native commit fence. `ReviewNativePublicationCommand`
binds the original run/attempt/version, task timestamp, queue ID, frozen C digest,
review proof and acknowledged checkpoint. It is excluded from generic runtime/API
command unions. Required typed proof/effect callbacks reject no-op finalization.

The service verifies the entire current C chain before selecting the exact
acknowledged prefix frozen by the original review pause; later same-identity
observations do not become current-validation claims. Missing/tampered evidence,
queue supersession, source changes, live work or a different prior decision refuse.
Accept completes the existing task/run; reject uses existing cancellation semantics.
One immutable native audit/outbox receipt and runtime command identity own atomic
replay/restart. No ModelExecution, Library artifact, merge, execution or physical
capacity release is invented. Receipt flags `automatic_merge_allowed`,
`current_validation_claimed` and `physical_capacity_released` remain false.


`POST /api/remote/results/native-publications/{workspace_id}/{publication_id}/observe`
accepts only `expected_delivery_digest`. It requires the configured independent
operator, current native review/source read permissions and distinct task-scoped
self_build.github.observe. It verifies acknowledged queue/C/review lineage and
current repository/broker/profile scope, then collects read-only REST and GraphQL
metadata. Permission, stop, profile and a 30-second result deadline are checked
before and after network operations. Transport timeouts apply per operation.
It works after lease release and accepted/rejected result finalization without
restoring execution authority or reusing an expired execution approval. Output
contains fresh bounded PR metadata and the frozen delivered commit. Both head
readings must equal the delivered commit. An initial mismatch refuses before
fetching check or review metadata. Compare observed and approved base
SHAs to detect base drift, and use the collection completeness and check fields
to assess CI. A GitHub check conclusion of `timed_out` or `startup_failure` is
recorded as reported. Both block a required check and call for investigation
before any correction is proposed. Historical `failed` entries retain their
original meaning. Observations are read-only and grant no execution or merge
authority. Default unconfigured publication remains closed.

Authorized post-delivery observation requests use their own durable process-bound slots.
`JARVIS_GITHUB_OBSERVATION_MAX_CONCURRENCY` defaults to 1 and accepts 1 through
16. A saturated stage returns `NATIVE_PUBLICATION_OBSERVATION_CAPACITY_BUSY`
with HTTP 429 before GitHub I/O. A slot is released after synchronous I/O exits.
After a failed database release, the next authorized request retries the fenced
cleanup. Across restarts, an expired slot owned by a live process remains
occupied until settled. `GET /api/system/status` reports slot occupancy as
`githubObservationCapacity` when trusted observation is configured and the
reservations can be read. The status measures slots and grants no provider rights.
The independent `githubPublicationCapacity` field measures active branch and
draft PR operations under the trusted publishing profile. Reading the count
neither resolves credentials nor authorizes publication.

An optional trusted `JARVIS_GITHUB_OBSERVATION_WATCH_JSON` policy enables
background observation through the existing API scheduling lifecycle. It
defaults to an empty, disabled policy. Enabled policy requires `operator_id`,
UTC `expires_at` no more than seven days from startup, and one to eight exact
`targets` with `workspace_id`, `publication_id` and `delivery_digest`.
`interval_seconds` accepts 60 through 86,400 and defaults to 300. The selected
operator must match the configured remote operator and retain direct
`self_build.github.watch` permission on each source task in addition to
the existing review and observation authority. Trusted publication
configuration must already be available.

The watch stores one current-window receipt per exact target. A durable
reservation prevents another request in that window after restart or an
uncertain acknowledgement. A provider rate response pauses scheduled reads
for the repository until the persisted retry deadline. The receipt contains exact repository, PR, head,
base, timestamp, completeness and check counts. The read endpoint is
`GET /api/remote/results/native-publications/{workspace_id}/{publication_id}/watch?delivery_digest=...`.
The existing gateway, live source checks and the active watch policy govern
that read. A missing current receipt returns an empty data value. A receipt
provides observation evidence and requires independent authorization for any
subsequent correction.

## Project association on goal intake

`POST /api/goals` accepts optional `projectId` using the native task ID format
`^[A-Za-z0-9][A-Za-z0-9._:-]{0,119}$`. Omission preserves the legacy request fingerprint.
An explicit value participates in idempotency and is stored on the linked task.
Read it through the task identified by `taskId`. A follow-up inherits the original
task's project. A different explicit project returns HTTP 409 with
`GOAL_PROJECT_MISMATCH` before capture. Start a separate request to change scope.
Project IDs grant no permissions. Planning still requires valid bounded consent.

### Project-restricted planning consent

`POST /api/goal-planning/policy` accepts an optional exact `projectId` with the
same format. A missing ID preserves the previous all-project behavior and
legacy configuration fingerprint. A restricted policy stores the ID in the
hashed consent scope (internal version 1.1). Older guards reject that version.
The policy view reports the restriction. Mismatched or unassigned requests
with restricted consent get HTTP 409 `GOAL_PLANNING_PROJECT_MISMATCH` before
admission. Consent is checked again inside the native creation transaction
and on guarded dispatch. A scoped follow-up inherits its parent project but
still requires fresh matching consent on submission. No existing draft is
backfilled. Changing consent replaces the previous policy and can block
dispatch of its outstanding work. The existing one-attempt planning budget,
expiry, revocation, RBAC, emergency stop and review requirements remain.

## Home document references

`POST /api/conversations/turns` accepts an optional `documents` selection
containing `projectId` and up to six `documentIds`. A request that omits the
selection uses the conversation's authorized links if it has any. An optional
`expectedDocumentIds` rejects stale link snapshots with
`DOCUMENT_LINKS_CHANGED` before inference. Home sends its observed IDs, including
an empty list for text-only turns. The server monitors disconnection during
document inference with either an explicit selection or saved links. A successful
grounded turn saves its links and answer together. `PUT /api/conversations/{identifier}/documents`
replaces the links without running a model, and an empty selection detaches all
files. It accepts the same optional expected-link snapshot.

The conversation view returns visible `documents`, a
`documentsUnavailable` indicator, and per-turn `documentGrounded` and
`documentAnswer` fields. Answer blocks cite 1-based entries in the evidence
array. Identical excerpts from distinct worksheets, pages or sections remain
eligible as separate sources within the evidence budget. Readback withholds
grounded replies whose files are no longer linked or authorized. All routes
retain existing response envelopes and local operator origin restrictions. The
qualified hosted turn contract has no document fields. See
[Library documents](document-library.md) for limits and acceptance checks.
