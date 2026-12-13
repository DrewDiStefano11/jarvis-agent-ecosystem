# Native repository integrity receipt

`NativeIntegrityCollector` implements only the existing host-native
`repository_integrity` gate. It does not run candidate code, tests, scripts,
plugins, hooks or dependency installers. It is not an executable guest profile.

The collector requires the existing `NativeValidationStateReader` and resolves
the original native Git command through its protected workspace mapping. It
matches workspace/task/run/worker/lease/actor and the native commit's original
attempt, then compares a freshly measured native CodeState to the exact execution
plan. `inspect_recovery` retains the existing creation/source/metadata pins and
original authority checks throughout finalization, key access and signing.

The existing host receipt protocol authenticates a digest of the complete source
snapshot, native commit record, fresh recovery preview (including measured metadata
digest) and exact CodeState. No candidate-supplied state, source subset or clean
status assertion is accepted. Source changes and foreign/stale ownership refuse
before a receipt is returned. Guards run again after key access and before pins
are released. CPU and peak memory remain null because this collector does not
measure them; no zero resource measurements are invented.

The gate's successful native verification maps to exit0 in the existing fixed
command receipt. No candidate process exit is asserted. stdout/stderr are empty
because the native check exposes no command output. Repository/code/plan/command
and task/run/attempt lineage retain the existing receipt shape and verifier.

The native receipt can enter `ValidationJournalService.advance(step_result)` only
for the original started integrity step, with the same independent exact-plan
approval, source, owner, lease, attempt, stop and checkpoint checks as other
receipts. Passing this gate alone cannot satisfy the other publication gates or
prove guest isolation. Existing unmeasured `QuarantinedEvidenceCollector` remains
nonqualifying; only its signing implementation is shared.

Production service, credentials, channel and runner registration remain disabled.
This completes the native integrity producer, not the full autonomous validation
lifecycle. Reuse this producer when composing the activation sequence in
[the guest evidence runbook](guest-validation-evidence.md). Protected guest/image
and channel enrollment, original native allocation/start/cleanup composition,
physical containment and interruption acceptance still remain prerequisites.
