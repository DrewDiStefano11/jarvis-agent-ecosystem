# Shared native inference admission

Use existing IdempotencyRecordRow transactional reservations (same pattern as the
improvement scheduler) to bound physical calls across native API/worker processes.
Do not add a scheduler/table/service. ModelRouter remains authoritative for routing,
qualification, exact approved model selection, provider quotas and zero spending.
Derived local/verified development routers inherit the same capacity object.

Settings default one inference slot, independently configurable1..4; values above4
are rejected pending separate operator authorization. The reservation algorithm is
not hard-coded to4. Fresh existing CPU/RAM/storage measurements can pause admission;
no automatic scale-up. All existing development/test/PR limits remain separate.

Reserve before physical dispatch and its native request checkpoint; bounded async
wait does not consume provider quota or permit fallback. Apply provider hard timeout;
success frees the original token, uncertain failure/cancel retains bounded reservation
until deadline+grace. Expired claims recover after restart; never rerun a request.
Recheck original claim and emergency stop immediately before provider invocation.
Expose configured/held inference slots via existing System state and dashboard.

Tests: disposable migrated SQLite, independent engines/thread arbitration, restart,
old-owner release, capacity reduction, resource/stop refusal, simultaneous routed
fixture calls, failures/cancellation, original callback and quota/fallback behavior.
Run existing router/provider/native worker/API regressions and all frontend gates.
No live model or cloud account activation. This slice is not the whole parallel
self-development prerequisite; native source conflicts/leases and protected validation
remain mandatory before raising development admission beyond one.
