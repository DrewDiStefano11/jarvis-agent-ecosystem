# Durable native inference measurements

`AutonomousWorkerStatus.inferenceMetrics` exposes numeric observations from the
existing native planning/review execution ledger. The System page reads them
from the existing shared AppStore. No extra provider request, quota reservation,
model routing, authority, worker slot or metrics database is introduced.

The activity window includes execution records whose indexed `updated_at` is
within the last 24 hours, ending at the reported observation time. It is a
snapshot of recently updated records, not a dispatch-time event series. Updating
an existing record does not create another record, and reopening the repository
or replaying a completed task does not duplicate its accounted requests.

Definitions:

- Recorded requests sum existing application-accounted request counts. Uncertain
  calls remain accounted under existing recovery rules; these numbers do not
  replace provider quota accounting or prove a provider received every request.
- Recorded input/output tokens sum known ledger fields. Missing fields remain
  unknown; the separate count identifies request-bearing execution records with
  unmeasured usage. Totals may be partial and are not verified full-account usage.
- Mean recorded latency averages available per-execution latency fields, with a
  separate measured-record count. A stored execution may contain multiple model
  calls. This is not an end-to-end throughput benchmark; missing latency stays null.
- Execution completion rate is completed/(completed+failed) for this window.
  Unresolved records are outside that denominator; an empty denominator stays
  null. This is native model execution completion, not successful PR delivery.

The additional aggregate reads numeric columns only; it does not load prompts or
model output for metrics. Existing status integrity checks remain in force and
suppress metrics to unavailable if their execution/runtime evidence is corrupt.
Unavailable infrastructure yields null measurements rather than invented zeros.

Scope is native planning/review. Development proposal dispatches, provider
acceptance, protected testing and PR lifecycle/timing need their own existing-ledger
integration before whole-development throughput can be reported. These readings
alone cannot authorize scale-up. Default worker counts, initial maximum four,
independent operator approval beyond four, $0 spending and exact-plan controls
remain unchanged.
