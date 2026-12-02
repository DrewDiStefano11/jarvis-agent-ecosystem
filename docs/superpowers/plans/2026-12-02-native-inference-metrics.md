# Durable native inference measurements

Goal: expose recorded request/usage/latency and execution completion measurements
from the existing native planning/review ledger through shared System status.

Reuse ModelExecutionRow and AutonomousWorkerRepository.status. Aggregate only
numeric ledger columns for records updated within the last24h using the existing
updated_at index; never load prompts/provider bodies for metrics. Preserve unknown
usage/latency and unavailable infrastructure explicitly. No quota/router change.

- [x] Observe real native worker→persisted ledger→status metrics test fail.
- [x] Add typed default-unavailable metrics and one existing-repository aggregate.
- [x] Render scope/window and known/unknown values from existing shared state.
- [x] Verify restart/replay no double counting, partial usage and time window,
  required backend/frontend/static checks; independent review.

Scope is native planning/review records, not development proposal dispatches,
provider acceptance, PR throughput or protected-test concurrency. These remain
unfinished parts of coordinated allocation. Do not scale workers from this alone.

Validation: 126 native worker/API/scheduler tests pass; frontend typecheck/ESLint/
274 Vitest/build; Ruff613. Independent review reports no actionable findings.
The native fixture verifies actual durable execution, replay, fresh repository
instance/no provider recall, unknown usage and old-record exclusion. Full
development/PR throughput and exact-head hosted validation remain outstanding.
