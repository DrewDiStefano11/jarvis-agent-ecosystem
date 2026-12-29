# Free-only inference readiness

Ordinary Home chat uses the configured loopback Ollama model. Its exact
installed manifest, shared inference admission and emergency stop are checked
before inference. Memory and document context should use only the local paths
available in the installed release. Separately qualified hosted Home takes one
explicitly disclosed general message, with no conversation history, memory,
documents or workspace state attached. It makes a single attempt and never
automatically falls back. Task planning uses its existing authorization, exact
model eligibility, request budgets and checkpointed retry and fallback rules.
Any configured hosted fallback needs its own current qualifying evidence and
activation. A catalog entry or model name grants no eligibility.
[Home conversation](home-conversation.md) · [Provider configuration](provider-configuration.md)
· [Shared inference admission](shared-inference-capacity.md)

Check account eligibility and quota freshness separately. The model pool shows
saved observations with their source, scope, unit and freshness. Use an
account-wide observation once even when repeated across models. Read local
inference slots as occupied reservations, including holds after uncertain
requests. In usage evidence, preserve missing counts as unknown, and record
provider-reported tokens separately from estimates. Include failed and uncertain
requests when counting attempts. A lost response can still consume a
reservation or provider capacity. The pool projects native and manual sources
with different coverage, so use the respective records and provider receipts
when reconciling a sample. [Model pool](model-pool.md)

## Estimate an ordinary day

Use this synthetic workload as a starting sample. The counts are user actions,
and the provider or local request count must be measured for each path.

| Sample actions | Example | What to count |
| --- | --- | --- |
| 8 general questions | Ask for a comparison or writing suggestion | Model calls and context growth on follow-ups. A separately authorized hosted turn is at most one dispatch. |
| 2 memory questions | Ask for a preference saved for the check | Local context and latency, when supported by the installed release. |
| 2 document questions | Use a small synthetic note and ask for a fact | Local extraction and inference separately, when supported by the installed release. |
| 1 directed planning task | Prepare a bounded plan for organizing a mock folder | Every authorized planning attempt, including any supported retry or fallback. |
| 1 result summary | Summarize a fixture result | Observe whether the installed path uses a stored view or calls a model. |
| 1 daily briefing | Review existing local status and reminders | Count inference only if the selected briefing path actually dispatches it. |
| Optional evaluation | Run a separately requested, bounded model check | Actual calls, cases, repetitions and tokens, budgeted outside the 15-action day. |

For each exact model and verified quota scope, place the planned calls in the
actual minute, day or other windows. Multiply the number of actions by observed
calls per action, count input and output tokens in the provider's reported
units, and hold back room for retries and uncertain attempts. Where a route
admits on a conservative token reservation, compare that reservation with
remaining tokens before dispatch. Check every required request and token
window independently and use the most restrictive one. A stale or unknown
account limit yields no usable hosted capacity estimate for the affected
scope. Use the provider's reset time and time zone, and verify that qualification
remains current throughout the sample.

For example, if all eight general questions are individually approved for
qualified hosted Home, budget eight requests spread across the intended
windows. The current Home ceiling gives an upper bound of 1,280 output tokens
and 60,000 combined reserved tokens for those eight attempts. Use the actual
per-request bound and any tighter provider limits. This arithmetic describes
the application's maximum request shape and establishes no available quota.
Use local wall time, CPU, available RAM, and slot wait under the existing
concurrency ceiling to estimate how much of the 15-action day fits the host.
There is no measured daily throughput or verified production account allowance
from the remote fixture run.

## Permanent-host acceptance

1. Record the installed release, configured execution mode, and exact local
   model. Run the read-only `python scripts/permanent-host-acceptance.py
   --discover --runtime-diagnostics` from the installed checkout. Compare the
   Ollama service and installed model identity with System and Resources.
2. In local Home, send one synthetic general question and one follow-up.
   Check the displayed model, expected answer and saved turn after reload.
   If present, use one small synthetic memory or document example through its
   approved local control. Try one bounded existing task planning action only
   with its normal authorization. Record actual calls, slot waits, response
   time, quality, CPU and available RAM, including activity shared with the
   worker. Use the existing model evaluation procedure only if separately
   requested. [Permanent-host runbook](permanent-host-acceptance.md)
   · [Model evaluations](model-benchmarks.md)
3. Before a hosted check, verify current account-specific nonbillable and
   exact-model evidence, scoped remaining requests and tokens, reset windows,
   and approved activation. If separately authorized, run the existing
   one-request qualification/acceptance flow and use its exact receipt. The
   synthetic Home screen and any one-message hosted follow-up each need their
   own authorization and budget. Reconcile the exact model, attempt count,
   receipt, reported usage, quota observations and account billing view.
   Stop the hosted portion if anything is missing, expired or contradictory.
   [Provider qualification](model-qualification.md)
   · [Qualified Home procedure](home-conversation.md)
4. In an isolated acceptance instance, exercise the existing stopped or
   unavailable local path with an approved controlled interruption while
   normal work is idle. Confirm the turn stays incomplete, the same request
   never dispatches again, and the original route recovers after its hold
   clears. Use intercepted rate-limit or outage fixtures for hosted failure
   and verify any already-authorized task fallback keeps the exact route
   conditions and records the actual selected model. Keep ordinary Home
   local and qualified hosted Home single-attempt.
5. Record observed constraints and the routes verified on the installed
   revision. Treat the remaining workload rows as estimates until measured.
   Initial local deployment can use the small local checks and existing
   release gates. Optional hosted checks and broader model evaluations can
   remain pending.
