# Event contracts and transitions

Campaign D records physical dispatch identity in `model.call.started`,
`model.retry.started`, and `model.fallback.started`, with provider/model,
`dispatchKind`, and durable `requestCount`. `model.call.failed` records sanitized
`failureCategory` for each failed physical attempt before retrying or switching.
These append-only audit/outbox records contain
no prompt, output, credential, or raw provider body. Existing envelope versions
and sequence semantics are preserved. See [zero-cost AI](zero-cost-ai.md).

Every `EventEnvelope` includes `eventId`, `schemaVersion`, `eventType`, `timestamp`, `sequenceNumber`, `correlationId`, optional `taskId`/`agentId`, `source`, and typed payload data. Event families are `agent.status.changed`, `task.*`, `approval.*`, `context.*`, `system.*`, `temporary_agent.*`, and `error.*`. A `system.snapshot` is sent immediately after connection.

Phase 2B adds `worker.registered`, `worker.draining`, `worker.stopped`, `task.lease.acquired`, `task.lease.renewed`, `task.lease.released`, and `task.lease.expired`. Completion and failure continue to use compatible `task.completed`, `task.retrying`, and `task.failed` names. Lease events contain the worker ID, attempt number, expiration/checkpoint where applicable, and a non-secret token fingerprint; the bearer token is never published.

Sequence numbers strictly increase per simulator session. Clients ignore `sequence <= lastSequence`; a gap (`sequence != lastSequence + 1`) requires HTTP resynchronization. Reset cancels the runner, reseeds state, and restarts sequencing.

Representative valid agent transitions include `idle → assigned → planning`, planning into thinking/research/review/delivery, `researching ↔ executing_tool`, `researching → waiting_for_agent`, `reviewing → researching|delivering`, `failed → retrying → planning|researching`, active states → paused, and paused → stored previous state. Same-state updates are allowed for progress only. Direct `idle → reviewing`, `completed → researching`, and `failed → delivering` are invalid. `app/core/transitions.py` is the executable transition map.

Emergency stop stores each active agent's prior state, marks it paused, and freezes the simulator checkpoint. System resume restores those states; simulator resume is a separate explicit command.

Discovering an expired pending approval during a decision commits one `approval.expired` event with the approval row, audit transition, and outbox envelope. The triggering decision receives `APPROVAL_EXPIRED`; later attempts receive `APPROVAL_ALREADY_PROCESSED` and do not emit another expiration event.

Phase 2A adds `eventSessionId` to each envelope. The complete validated envelope enters the SQLite outbox in the command commit before WebSocket publication. Sequence numbers never repeat inside one session; reset creates a new session. Stable event IDs make retry delivery safe, and one failed client cannot block dispatch.

Initial connection and client-requested `resync` snapshots are requester-only
synchronization frames at the current committed cursor. They do not consume a
sequence number, enter the outbox, create audit history, or broadcast to other
clients. Clients must treat malformed envelopes or sequence gaps as a reason to
request a fresh snapshot and perform HTTP resynchronization.

Immediate publication and background outbox polling share a dispatch boundary so one committed row is not concurrently republished. Corrupted envelopes consume attempts against their durable row identity and stop at the configured ceiling.
Immediate delivery also rechecks the durable row under that boundary when
background polling obtains it first.
After a completed API lifespan, a new event loop creates fresh dispatcher
synchronization primitives and reads the durable pending sequence from SQLite.

Frontend duplicate detection is scoped to `eventSessionId`. A session change resets the stored sequence before evaluating the new event, so a new session's sequence-zero snapshot and subsequent low-numbered events are accepted.

Reset records its audit as the final monotonically increasing sequence in the old event session, then atomically rotates the active session and resets its counter to zero. The first subsequent event in the new session starts at sequence one.

`context.assembly.created` uses source `context-assembler`, the assembly ID as `correlationId`, and the associated task ID. Its payload contains `assemblyId`, status, request hash, and included/excluded/redaction/injection/conflict counts. Source text, credentials, model messages, and injection excerpts are prohibited from both the event and audit payload. Identical canonical input already stored does not emit another event.


Native workspace creation emits `self_build.workspace_creation.phase_recorded`
and `self_build.workspace_creation.checkpoint_acknowledged` through the existing
transactional outbox. Phase records contain the typed operation, exact approved
plan and measured registration/source prefix evidence plus intent digest. Private
ownership nonce and lease tokens are never published. Native runtime checkpoints
bind operation/attempt, phase recovery cursor and canonical integrity digest;
the workspace projection acknowledges their identifier after verification. Ready
publication follows the verified complete-source checkpoint, preserving the
interrupted finalization gap for idempotent recovery. Audit history is append-only.

`self_build.source_edit_plan.persisted` may include `originRequestHash`, a
64-character SHA-256 digest binding an internal development proposal's exact
inputs. It is written with the plan and matching audit/outbox event in one
transaction. Exact command replay emits no event. The optional field grants no
execution or mutation authority and contains no raw source, lease or credential.
The event envelope version and sequence/session rules remain unchanged.
