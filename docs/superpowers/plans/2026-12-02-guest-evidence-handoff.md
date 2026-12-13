# Authenticated guest evidence handoff

Goal: connect the existing protected guest's measured observations to the existing
host receipt verifier and append-only validation journal for one exact started gate.

Architecture: retain the current disabled execution profile. An independently
enrolled guest signs native observations bound to an original host command, boot,
owner, capsule and invocation digest. The host independently verifies that binding,
the complete ordered invocation set and native resource/exit data, then signs the
existing receipt format and persists it through the existing journal. This is not
guest/channel enrollment or evidence of real containment.

No new scheduler, database, transport endpoint, installed service, dependency or
execution switch. Keys remain injected protected-service configuration. Candidate
stdout, JSON outcomes and discovered documentation cannot confer authority.

- [x] Observe an authenticated measurement test fail before implementation.
- [x] Add bounded private observation envelope and exact native binding checks.
- [x] Connect guest-native observations to signing, and host verification to the
  existing receipt protocol, without promoting quarantined captures.
- [x] Connect consumption to a started native journal step; reject tamper, replay,
  wrong boot/owner/invocation, incomplete execution and revoked authority.
- [x] Verify native persistence/checkpoints and lost-ack recovery without rerunning
  candidate code. Run focused regressions, Ruff and required frontend gates.
- [x] Independent review; document exact development completion and host blockers.

Validation: 291 passed/1 skipped before final provenance repair; final selected
runner/evidence/guest-journal set 233 passed/1 existing skip/67 deselected; 29
focused repair tests; frontend typecheck/ESLint/271 Vitest/build; Ruff616 passes.
Independent repair review confirms unknown-exit preservation, complete native
provenance binding and late boundary recheck, with no remaining actionable finding.
Publication and exact-head hosted CI remain pending; production stays disabled.

Review focus: signed data is not isolation; enrollment and boundary checks must be
operator-owned and live. No signatures over candidate assertions. No cross-boot,
cross-command or reordered invocation reuse. Unknown exits remain nonpassing.
Crash recovery must acknowledge an existing result without execution or resigning.
