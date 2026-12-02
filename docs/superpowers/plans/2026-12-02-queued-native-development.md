# Queued native development proposals

Goal: let the existing worker pool prepare a source proposal from an independently
approved native admission without a repeated manual iterations call.

Reuse existing runtime/actor, worker registration, lease, exact admission,
checkpoint, durable dispatch, source review, budget and provider transport. Both
default-off process configuration and a hashed per-admission worker opt-in are
required. Restore exact native authority internally, select only matching live
owners, and use a deterministic command identity. Generated output stays data.
No source mutation, generated-code execution, validation, publication or promotion
is automated by this slice. Resource-aware parallel allocation remains separate.

- [x] Observe default-off regression fail before implementation.
- [x] Add optional consent with legacy omission, configuration validation and native worker hook.
- [x] Require measured resources, current worker activation and original fenced authority.
- [x] Preserve durable replay/unknown outcomes and bounded original-lease waiting.
- [x] Real native worker/loopback fixture, disable-before-inference, explicit opt-out, restart and no repeated request: 49 selected worker/local tests pass.
- [x] Frontend typecheck/ESLint/271 Vitest/build and Ruff612 pass.
- [x] Repair review finding: exhausted oldest admission must not starve later native tasks; native regression failed before fix and passes after.
- [x] Independent repair review confirms fix, no remaining actionable findings; final static gates pass. Hosted exact-head CI remains required after publication.

Review focus: no consent inheritance, no foreign worker/lease adoption, no raw
authority in prompts/logs, no uncertain automatic retries, no terminal busy loop,
budget/activation revocation before effects and useful progress after exhausted work.
