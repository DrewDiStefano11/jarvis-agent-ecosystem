# Guarded improvement scheduler

Status: implemented advisory scheduling; disabled by default. This is part of criterion F, not a claim that autonomous code experiments or permanent-host operation have passed.

The API lifespan checks for one due cycle every 60 seconds only when the operator has explicitly enabled its policy. The existing supervisor owns the API process. There is no second supervisor or executable-work ledger. With the default empty policy, no scheduler task starts and no evidence is collected.

## Operator configuration and authority

`JARVIS_IMPROVEMENT_SCHEDULE_JSON` accepts one bounded JSON object (maximum 8192 characters):

| Field | Default / requirement |
| --- | --- |
| enabled | false |
| actor_id | exact existing active operator identity; required for activation |
| interval_seconds | 3600; permitted 300–86400 |
| lookback_seconds | 3600; permitted 300–86400 |
| repo_sha | required 40-character lowercase Git revision when enabled |
| configuration_fingerprint | required 64-character lowercase digest when enabled |
| safety_fingerprint | required 64-character lowercase digest when enabled |
| auto_admit | false; optionally select one advisory native task |
| queue_planning | false. Reconcile current-policy admission receipts into bounded local planning runs |

The three evidence fingerprints are operator assertions about the installation and configuration. They do not prove deployment identity or independently verify a host. Runtime-history provenance retains its original `repo_sha=unknown`; the scheduler never relabels it as independently verified code/model evidence.

Use the existing identity administration flow to grant `analyze_improvement` on resource type `administrative_function`, resource ID `improvement_schedule`. Optional admission additionally requires existing `select_improvement` permission on `improvement_backlog`. Read status requires `read_improvement` on `improvement_schedule`. Configuration grants no permissions, creates no actor, and approves no source plan. Policy changes require an API restart; existing live identity denials, suspension, emergency stop and service policy revocation are checked at each write boundary.

No scheduler activation, native user-logon task registration, model installation or actual Ollama inference was performed on the development machine.

## Durable behavior

A cycle collects the existing bounded scalar RuntimeHistorySource for one UTC-aligned interval end and lookback window. It freezes typed redacted observations and provenance in a unique append-only `schedule_capture` row in the existing `self_improvement_records` table. The capture identity binds the operator policy, selected implementation source digests and UTC window. A unique database key makes the first committed snapshot authoritative if collectors race.

One oldest unfinished capture for the current policy resumes before any new window. Missed completed historical windows are not replayed in bulk. Changing policy creates a new identity; previous captures/results remain retained evidence.

Native idempotency claims arbitrate cycle ownership. Analysis replays the frozen capture through the existing deterministic evaluator. Optional admission goes through the existing backlog selector and native task creation transaction, including audit and transactional outbox. A scheduler fence checks its own claim, current permission, policy, emergency stop, resources and a maximum of one active improvement backlog task inside the admission transaction. Native retryable failed tasks still count as active. An admission that committed before its acknowledgement was lost replays the same native task, rather than creating another.

The append-only `schedule_result` and completed cycle idempotency response commit together. A crash after capture, analysis, or admission can resume without rereading changing evidence or duplicating the admitted task. Abandonment releases only the caller's uncompleted native claim. A lost/expired claim cannot commit analysis, admission or the cycle result.

Default-off `auto_admit` records analysis only. Empty evidence creates no invented proposals. Saturated resource gates and unknown resource state defer work; CPU must be below 85%, available memory at least 512 MiB and free runtime-directory disk at least 1 GiB. Evidence overflow fails closed; reduce the configured lookback rather than silently truncating. The existing bounded native idempotency lease also caps work; repeated expiry requires investigation, not unlimited retries or extending execution authority.

## Read status

`GET /api/self-improvement/schedule` uses the standard typed response envelope, local operator boundary and `X-Jarvis-Actor-Id` authentication plus the read permission above. It returns current configured policy flags, interval, latest capture ID/window and its completed result/native task reference. It omits raw observations. OpenAPI is authoritative. This endpoint is a read projection; it does not start, configure, approve or execute a cycle.

## Limits and host acceptance

The scheduler analyzes existing evidence and can queue bounded planning on the native worker. Development, protected validation, and publication each retain their existing exact approvals.

The API cancels the scheduler before broker/database shutdown. Actual unattended boot/logon, extended idle/resource behavior and permanent-host recovery still require acceptance on the chosen host. The permanent-host matrix remains partial. Executable experiments require the separately verified isolation and protected validation collector; no fixture result substitutes for that evidence.

The acceptance/runtime branch contains the separate free-capacity control taxonomy fix. Integrate that reviewed change before operational rollout so unavailable free capacity remains a control condition rather than a repair target.

## Bounded planning handoff

An enabled policy with both `auto_admit` and `queue_planning` explicitly
authorizes the scheduler to queue text planning for its own admitted tasks.
The configured scheduler identity must also be the enabled native worker
identity. Use a compatible loopback Ollama adapter with
`JARVIS_MODEL_EXECUTION_MODE=local_only`. Hosts that separately enable verified
cloud execution for other operations can keep this local path in `free_only`
with `JARVIS_MODEL_VERIFIED_CLOUD_ENABLED=true` and the required account
allowances. Selecting `free_only` alone leaves scheduled planning unavailable.
The scheduled worker restricts eligibility checks and dispatch to its pinned
local adapter. It cannot send the frozen context to a hosted provider or
fall back on quota, timeout or manifest failure.
Native task-scoped runtime permissions still apply.
An operator can grant those permissions for an admitted task. The scheduler
creates no permission assignments.

A selection receipt can occupy the active task slot before native planning
is authorized. For `work_limit` with no eligible run, correlate the queued
task with the supervisor's API log. `runtime_permission_denied` includes the
permission key and decision reason. Check the current worker's permissions on
the exact task and its admission under the current policy digest. Use the
existing Planning setup or identity administration to authorize the exact task
if the operator approves it. If the operator declines, use native cancellation
to settle the admission and release capacity. Preserve both dispositions in
the audit history.

Each admission binds one immutable task input and native run specification
to the current scheduler policy. The worker rechecks that binding and
scheduler permission before dispatch. The run allows one structured request
with at most 1,536 output tokens and no repair calls. It pauses for operator
review even when the model marks the output ready. Workspace actions, source
changes, commits and publication require their own existing authorization.
A committed admission or created run can be reconciled on the next tick.
Disabling or changing the scheduling policy defers its pending runs. Use
native cancellation to retire them when the prior policy will not be restored.

Scheduled planning accepts an installed Ollama planner that passed the current
qualification policy and evaluation suite within the preceding 30 days. The
operator pins the exact approved profile file SHA-256 in
`planner_profile_sha256` and stores that file under
`JARVIS_DATA_DIRECTORY/model-qualification/<sha256>.json`. Use the existing
installed-local qualification CLI to produce the profile. The runner records
the Ollama model manifest digest only when it matches before and after
evaluation. The worker binds the exact provider and model and compares the
manifest again immediately before inference. A missing, changed, expired,
fixture, or unqualified profile blocks dispatch. The scheduler defers
planning when evidence is absent and continues advisory analysis.

An operator can instead supply up to four distinct approved profile digests in
`planner_profile_pool`. The scheduler ranks qualified profiles using the existing
role scores after checking each model's installed manifest through its local
Ollama adapter. Pins for the same provider and model share one manifest lookup
per ranking pass. The highest-ranked pin whose manifest matches represents that
model. Measured pass rate and p95 latency break equal-score ties. The scheduler
selects the highest-ranked model that fits the frozen context.
The native run records the selected profile digest, provider, and model. If that
model later changes or the profile becomes stale, dispatch refuses the request.
The scheduler considers alternatives before queueing. It makes no fallback
inference call for an already queued run. Updating `scheduled_routing.py`
changes both the scheduled improvement policy digest and the development
admission policy digest: saved scheduled planning results remain reviewable,
while queued planning bindings and prior-digest development roots or same-task
correction lineages fail closed. Drain or retire queued bindings and active
development roots under the existing revision before updating, and admit
post-cutover follow-ups as new tasks.
Changes to `scheduled_planning.py` also change the scheduled improvement policy
digest. An unplanned admission under the old digest still counts against
capacity and needs disposition under the old revision before cutover.

An operator can accept a scheduled planning result in Inbox and explicitly
create a development draft. The review transaction creates the same-project
draft with a native prerequisite on the accepted planning task. The draft
reserves the original improvement scope while active. Development admission
pins the reviewed artifact and original improvement evidence, and checks the
actor's result-read permission before using that material as reference data.
The draft still needs the normal workspace, exact source plan, validation,
commit and publication approvals.

A retry-exhausted development successor or an independently reviewed native
draft delivery settles the original finding for admission purposes. The
scheduler can use the freed slot for other work and reconsider the same scope
when materially new evidence appears. Delivery review records the disposition
of the draft and carries no merge or experiment validation authority.

## Opt-in local planning assignment

The optional local_runtime_assignment_id pins a **single native direct assignment**
in the installed schedule. Absence retains task-by-task authorization. This option
only accepts one planner_profile_sha256, local_only at execution, an interval of
at least 3600 seconds, maximum_active_tasks 1 and maximum_admissions_per_cycle 1.
A grant covers up to 30 days. One task permits one local planning request, at most
1536 output tokens, 300 seconds and no repair, tool, filesystem or publication.
Operator review remains mandatory. Goal consents and scheduled source work are
separate. This setting never replenishes a goal budget.

After reviewed installation, use owner-only identity administration to create
permission schedule.local_planning with resource_type administrative_function
and action local_planning. Use the existing worker and verify all nine enabled
runtime definitions, analyze_improvement on improvement_schedule and
select_improvement on improvement_backlog. Assign the new permission directly
to that worker with effect allow, resource_type administrative_function, resource_id
equal to the approved local planner profile SHA-256 and an explicit UTC expiry.
Pin the returned assignment ID in the schedule, refresh configuration and safety
fingerprints and restart both processes. Broad grants, role grants and settings
alone cannot activate this route. No public runtime command receives the internal
actor. Audit the identity assignment, local_admission input binding, schedule_plan
binding and runtime authorization metadata together.

This route assumes trusted owner administration of the local identity API.
For immediate revocation assign a direct deny to the same worker, permission
and exact profile resource, or suspend the worker. Emergency stop remains
available. If renewal may be wanted, set the deny to expire at the original
allow's expiry. A shorter deny can let that allow become effective again.
The public identity API has no assignment revocation endpoint. A permanent
deny continues to defeat a new allow on that resource. Never edit the database
to remove it. For a planned renewal let both grants expire, verify that the
model remains qualified and issue a separately approved, nonoverlapping
direct allow. Pin the new assignment ID, refresh both fingerprints and restart
both processes. Held work keeps its original binding.

Dispatch reserves the one request
inside the same serialized write that checks current authority, task binding,
denials, lease and runtime state. The worker checks again before provider I/O.
An already sent request cannot be recalled. A crash before reservation leaves
an unused preparation recoverable. Each lease acquisition, including recovery,
must find the single slot free. Admission rechecks the grant at commit. Lease
renewal and result storage both verify the original assignment and live task
inside their own write transactions. A denial after dispatch cannot erase a
sent-call record. It prevents further renewal and result storage. After
reservation, a crash without a durable result pauses the task for review
with `model_dispatch_outcome_unknown` when recovery is authorized. If the
result was saved, recovery verifies the same active attempt, repairs a missing
result checkpoint under the replacement lease and resumes the review pause.
An observed provider failure gets its own failure event and operator review.
Do not replay the request or infer a result from a start event. Expiration
blocks new admissions until explicit renewal. A new assignment changes the policy
digest and never adopts old tasks. Before dispatch, a cancelled task's created
or queued run can settle on the next worker pass only while its original grant and
binding remain valid. After revocation the worker cannot settle the run.
Reconcile that run explicitly through an independently authorized runtime
cancellation. The cancelled task cannot dispatch a model request.

Unleased denied work, expired former assignments for that worker and
paused plans or failed requests awaiting operator review can yield capacity
while retaining semantic scope and history. This includes an interrupted
attempt only after its lease is recovered and the task is retrying. It never
enters a new planning queue. A failed request has no reviewable result.
Inspect its task and failure events for disposition. The combined limit is
eight held tasks, including any eligible prior admission. Seven held tasks
leave room for one more plan. At eight the scheduler reports `work_limit`
even when no worker is busy. Review or cancel held tasks before accepting
more.

During an upgrade the owner can also name one hold_unstarted_task_id in the
new policy. Use the exact task-improve ID from the previous scheduler result.
This permanent record remains queued for explicit disposition. It yields a
slot only while it is the same worker's older admission with no local grant
receipt, run or lease, and with a missing or denied creation or queue right.
The old scope stays reserved. The new grant never starts that task. Omit this
field to retain the original capacity accounting, or remove it after explicit
disposition. A separate task with different evidence can continue at the next
eligible interval. Replacing this policy requires a restart and changes its
digest.
