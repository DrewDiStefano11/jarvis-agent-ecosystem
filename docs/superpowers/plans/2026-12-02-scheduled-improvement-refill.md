# Durable scheduled backlog refill

Extend existing minute-poll scheduler, frozen analysis, native backlog/task creation,
transactional idempotency and outbox. When an opted-in auto_admit cycle has free
capacity, select its next eligible independent proposal without recapture/reanalysis.
Keep one active improvement task; sequential throughput is not worker scale-up.
Bound each analysis window with maximum_admissions_per_cycle (1..32, default32).
Setting1 retains single-admission-per-window behavior. Scheduler/auto_admit remain
disabled by default. Existing task/source/development approvals remain mandatory.

Original cycle result remains immutable. Append refill results in existing improvement
record store with ordinal/capture/baseline and native selected task reference. Stable
native idempotency keys recover task-created/result-ack loss without duplicate work.
Recheck actor/policy/lease/resources/stop at each admission and record boundary.
Expose refill history through existing authenticated schedule status; actual tasks
use existing task.created audit/outbox and shared frontend task state.

TDD: two frozen independent proposals; busy wait; native completion→same-window refill;
window limit; restart and lost acknowledgement; duplicate concurrent schedulers;
failed task with remaining retries keeps its scope; controls; HTTP status/native task
visibility. No new scheduler/table/provider/VM or generated code execution.


Review repair: original cycle completion alone could hide unfinished refill after
interval rollover. Persist refill_intent before task creation and include outstanding
intent in oldest-cycle recovery. Retain live native claim fences and exact entry
lineage. Rollover regression failed before fix; actual child-process ack-loss and
existing background-loop/native task completion tests now cover the composed flow.
