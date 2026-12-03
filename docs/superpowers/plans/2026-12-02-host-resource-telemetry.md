# Measured host resources for native admission

Goal: expose measured CPU, available memory and available storage through the
existing shared System status, and reuse that same measurement policy in the
existing improvement resource gate. Keep all worker limits and authority unchanged.

Architecture: one bounded native read function returns typed measured/unknown
state; HTTP and WebSocket status sample in a thread and reuse a short cached
snapshot. The existing frontend AppStore remains the source of truth. Unknown
measurement fails admission closed and is displayed as unavailable, never zero.
Existing simulator resources remain explicitly labelled demonstration data.

- [x] Observe native sampling/API and System display tests fail before implementation.
- [x] Add bounded resource model and native sampler; reuse it from existing scheduler.
- [x] Wire HTTP/WebSocket shared status without blocking the event loop.
- [x] Display measurement time, actual values and admission blockers in System.
- [x] Verify unknown/nonfinite/error states, low resources and shared contract/schema;
  backend Ruff/pytest and frontend typecheck/ESLint/Vitest/build; independent review.

This supplies measured resource evidence only. Separate development/inference/
testing/PR allocation and measured throughput/quota-aware scale-up remain unfinished.
Default one worker, maximum four, no new authority and no automatic scale-up.

Validation: 70 API/scheduler tests pass including real restart recovery; final
post-ordering-repair API36 pass; required frontend typecheck/ESLint/273 Vitest/build;
Ruff613 and diff checks. Actual native development-host read verified the sampler.
Independent review reports no actionable findings. Hosted exact-head CI remains
required after publication; complete resource-aware parallel allocation is pending.
