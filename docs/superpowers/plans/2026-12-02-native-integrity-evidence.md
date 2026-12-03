# Native repository integrity evidence

Goal: satisfy the existing host-native repository-integrity gate using actual
protected native Git recovery/source observations, without executing candidate code.

Reuse NativeValidationStateReader/inspect_recovery and retain their source,
metadata, original creation and authority pins through receipt signing. Resolve
the native command using the existing protected workspace mapping. Use the
existing receipt format/verifier/journal; no new runner, database or authority.

- [x] Observe missing native integrity collector test fail in a disposable native Git fixture.
- [x] Extend the existing state reader with a pinned finalization callback.
- [x] Produce the fixed integrity receipt only from the exact native state,
  matching owner and complete snapshot provenance, with live guards before/after signing.
- [x] Prove forged plans/foreign owner/source tamper/revocation refuse before evidence.
- [x] Focused compatibility tests, frontend gates and Ruff; independent review.
- [ ] Preserve checkpoint and publish only with required branch approval.

Passing this gate does not attest test execution or guest containment and cannot
replace the other required gates. Production runner/channel registration stays
disabled. Unavailable CPU/memory measurements remain null.

Validation: first native fixture2 passed; compatibility229 passed/1 existing skip;
final native fixture3 passed (including late stop/source tamper/partial readiness);
frontend typecheck/ESLint/271 Vitest/build; Ruff616/diff checks. Independent review
confirms pin lifetime, authority/source identity and fresh metadata provenance,
with no actionable finding. Exact-head hosted CI remains required after publication.
