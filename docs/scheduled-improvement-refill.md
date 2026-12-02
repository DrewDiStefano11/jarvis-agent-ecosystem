# Scheduled native improvement continuity

The existing API lifecycle polls ImprovementScheduler once per minute. For an
enabled, independently configured policy with auto_admit=true, a completed analysis
window can select its next eligible independent proposal when the current native
improvement task becomes terminal. It reuses the frozen analysis: no recapture,
reanalyzing, model request or competing scheduler. The original cycle result stays
immutable; refill history refers to real native backlog entries and tasks.

maximum_admissions_per_cycle bounds sequential admissions1..32 (default32). This is
not a worker count or concurrency increase. Setting1 preserves the old single-admission
window behavior. The active improvement admission limit remains1; retryable failures
continue to reserve their scope. Duplicate proposals cannot be selected again within
the same baseline. Empty/drained work stops polling selections for that window.
Priority/evidence ordering and native active-scope exclusion remain authoritative.

A durable refill intent enters the existing append-only improvement store before
admission. Original actor permission, current source/policy, native claim ownership,
resources and emergency stop are checked at intent, task and result write boundaries.
Native task creation uses existing transactional audit/outbox and idempotency. If
the task commit succeeds but acknowledgement is lost, restart resumes that intent
before opening another interval, even across rollover. It recovers the original task;
it never creates a substitute or bulk catches up historical windows. Corrupt intent,
result or backlog lineage fails closed. An authority/policy change is not a grant to
resume an older captured policy.

Authenticated GET /api/self-improvement/schedule reports original result, bounded
refills and pending_refill. Created tasks appear through the existing Tasks API,
snapshot/events and shared frontend state. No separate frontend queue or planning
engine. Source changes, model inference and protected execution still require their
original native approvals, bounded workspace, quotas, leases/checkpoints and stop.

Permanent-host activation remains independent: keep scheduler/auto_admit disabled
until the owner approves the exact actor, deployed SHA/configuration/safety evidence
and existing RBAC. Start with one worker/inference slot and a deliberately bounded
admission window (maximum_admissions_per_cycle may be set1 for the first pilot).
Read status and real native tasks before increasing throughput. This setting neither
activates cloud inference nor makes protected testing, PR publication or production
promotion autonomous. Development/protected-test/PR capacity coordination, dependencies
and authenticated command/lifecycle composition remain unfinished prerequisites.

Acceptance uses disposable migrated databases, native task leases/completion,
actual background API lifecycle, authenticated HTTP/task state, transactional
outbox/audit, concurrent ticks and actual process interruption/restart with interval
rollover. The test clock accelerates the existing minute poll only in fixtures.
No live model, generated-code execution, guest or production host was activated.
