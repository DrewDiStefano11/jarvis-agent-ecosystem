# Native source to immutable validation capsule

Goal: derive the complete source capsule and immutable transfer payload directly
from existing protected native source inspection, retaining its original pins.
The caller cannot choose source roots, inventory subsets or Git commands.

Reuse NativeValidationStateReader, original validation journal approval/owner and
checkpoints, build_capsule/export_snapshot, and existing optical media codec.
No VM launch, external transmission, key, service or new execution authority.

- [x] Observe missing transfer composer fail before implementation.
- [x] Resolve the original journal and protected native workspace/command mapping.
- [x] Build complete capsule inventory from current native snapshot inside pins;
  export exact bytes with existing transfer implementation and live native guards.
- [x] Re-fence original validation authority before returning immutable data.
- [x] Actual disposable Git→journal→capsule/payload→media roundtrip; source tamper
  and stop during sealing refuse; required static/frontend gates; independent review.

The capsule still declares execution_authorized=false. Protected channel/lifecycle
enrollment and containment acceptance remain separate unfinished prerequisites.

Validation: native reader6 pass; compatibility231 pass/1 existing skip; actual
native Git/journal/capsule/media and late-stop/extra-source case passes in131.52s;
real progressed-journal/delivery binding regression failed before repair, passes
after. Frontend typecheck/ESLint/271 Vitest/build and Ruff616 pass. Independent
review confirms original-intent repair and reports no remaining actionable finding.
Exact-head hosted CI is required after publication; no full readiness claim.
