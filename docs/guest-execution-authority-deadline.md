# Signed native execution authority deadline

The original-command host dispatcher now derives execution_deadline from existing
native records. It takes the earliest current task lease, current exact operator
approval, coherent original run deadline when present, and fixed gate timeout.
Run specification, snapshot and native row deadlines must agree. Missing,
incoherent or expired native authority refuses dispatch; message content and model
output cannot supply or extend it.

The host signature covers that deadline. Delivery expiry is the earlier of the
existing fifteen-second window and execution expiry. Before the one-shot dispatch
claim and around channel I/O, the host rechecks original authority. A shortened
lease, approval or run bound refuses the old command. A renewal cannot widen its
already signed deadline. Existing durable claims still prevent automatic resend.

SignedGuestCommand retains its existing schema version and can read old signed
history: a missing execution_deadline is omitted from canonical serialization,
preserving old signatures. The authenticated execution bridge refuses a missing
deadline. There is no permissive legacy execution path, new HTTP route, approval
grant, automatic lease renewal or runtime registration.

The guest converts the verified UTC deadline into a conservative monotonic
whole-command budget before source checks and durable claims. It also respects
the existing gate and isolation limits. Source validation, claim persistence,
external native authority checks and every invocation consume the same budget;
none resets it. UTC/monotonic expiry is checked at those boundaries. Setup expiry
prevents the first unit launch. Unknown, naive, expired or excessive bounds refuse.

The existing systemd command compiler uses the remaining floored budget with one
second of fixed manager-dispatch slack. NativeSystemdControl requires exactly one
bounded RuntimeMaxSec and verifies, before physical process launch and after
command authorization, that the entire configured kernel runtime fits the shared
remaining deadline. A larger setup/image/authorization delay refuses the stale
timeout. Once its native client process starts, ongoing guards enforce expiry
without incorrectly demanding that its original full duration still fit. Existing
fixed argv authorization, image pins, resource controls, unit ownership and native
stop/reconciliation remain in force.

## Verification and deployment limits

Deterministic tests cover original native lease/approval/run bounds, expiry,
shortening versus renewal, preserved legacy signatures, rejection of legacy
execution and unsigned deadline tamper, shared multi-invocation budgets, expiry
during source/claim setup, fully expired and partially consumed launch budgets,
and post-launch guard behavior. Real temporary native journal transactions cover
source/approval/checkpoint/restart/one-shot audit/outbox/receipt behavior.

The test clock is established before original run/event creation. Persisted
snapshots are never rewritten to bypass the runtime execution ledger. Linux-only
durable spool tests remain explicit CI evidence rather than Windows passes.

This bound does not replace emergency stop. Protected host/guest clock coherence,
actual systemd manager dispatch and kernel stop timing, independent host watchdog
and VM stop/revocation, root service/image/key/namespace enrollment, secret/network
exclusion, restart and owned cleanup still require service composition and real
host acceptance. No candidate code or VM execution is activated by this change.
