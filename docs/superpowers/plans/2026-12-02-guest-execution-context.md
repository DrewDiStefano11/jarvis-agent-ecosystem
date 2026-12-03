# Approved guest execution context delivery

Close the existing receiver's missing plan/capsule context by reusing its frozen
capsule, single-file optical media and signed host command. No new transport,
scheduler, database, guest service registration or activation.

Add an optional embedded ExecutionPlan to SourceCapsule, omitted when absent so
legacy capsule hashes/payloads remain unchanged. The real native freeze composer
includes its already approved immutable plan. The capsule digest covers that
body, and the independently authenticated host command binds both capsule and
execution-plan hashes. Media bytes alone never supply authority.

Before parsing untrusted media context, verify the signed command and current
local enrollment/VM/boot identity. Parse only a bounded canonical capsule header,
compare against the signed expected digest, require its embedded current fixed
plan and verify every source byte with existing payload/media validators. Reuse
the no-follow guest importer and existing authenticated executor with the original
signed execution deadline; no input-selected argv or path is accepted.

- [x] Add red legacy/embedded-plan and authenticated context substitution tests.
- [x] Extend capsule/factory/native freeze with legacy-omitted plan metadata.
- [x] Reuse existing strict media/payload framing for authenticated bootstrap.
- [x] Connect verified context to existing guest import/execution and receipts.
- [x] Verify header bounds/canonical form, tamper, stale/foreign identity, source
      bytes, no execution from metadata alone and native host freeze integration.
- [ ] Focused checks, independent review, publish; keep full service/physical host
      enrollment/watchdog/containment acceptance explicitly incomplete.

Existing media.py changes must enter the packaged policy fingerprint. Do not let
self-hashes, key labels, catalog metadata or model text grant execution authority.

Local validation:387 regression tests passed,14 platform skips;1 real native
source-freeze test passed; Ruff621,4396 collected; frontend typecheck, ESLint,
274 Vitest and build passed. Independent source review found no blocker.
Linux filesystem cases await required CI; root-service/VM acceptance pending.
