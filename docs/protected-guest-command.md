# Protected original-command delivery

The internal ValidationJournalService.dispatch_guest_command method sends one
already acknowledged step_started gate over the fixed Hyper-V command service.
It does not create approval, start a VM, register a service, enable the validation
runner, or produce passing test evidence. No HTTP command-import route exists.

The host checks the current native source, exact operator approval, original task
lease/attempt, emergency stop and journal checkpoint. It verifies the source
capsule against the original intent and regenerates fixed invocations from the
approved plan. A host-command HMAC (domain jarvis-host-command-v1) covers the
complete GuestCommandBinding, key identifier, fixed execute_gate action and
15-second issue/expiry window. The message carries no argv, executable path,
source bytes, credential, model assertion, replacement plan or activation flag.
Protected host signing keys are distinct from guest observation and host receipt
keys. Unknown keys, future/expired messages and mismatched bindings fail closed.

Before socket I/O, a transaction appends development_validation.guest_command_dispatch
to the existing audit/outbox under the global runtime state lock. The claim names
the original started digest and command run. Competing dispatchers and restarted
services cannot send that command twice. A crash after claim, timeout, cancellation
or missing delivery acknowledgement requires reconciliation; do not resend a
claimed command, reset its claim, or infer a passing result from a successful send.
Stored claims are authenticated before their identifiers are read; corrupt lineage
cannot disappear from replay detection. Historical expiry never releases a claim.
Changing the protected command signing key within a task fails closed and requires
explicit reconciliation; rotation never silently invalidates existing claims.
The journal stays started until the existing independently authenticated guest
observation consumer records a native measurement and checkpoint.

NativeGuestCommandChannel permits only a concrete enrolled VM and the fixed
00004a57-facb-11e6-bd58-64006a7986d3 service (Linux VSOCK port19031). There is no
TCP, DNS, wildcard VM, shell or automatic retry. It rechecks live host authority
and boundary identity during delivery. The protected Linux root listener accepts
only the host CID and one bounded versioned frame with mandatory EOF. The same
five-second deadline, strict JSON and 65536-byte bound as the result channel apply.
The result-only service remains separate on port19030.

The protected service must call authenticate_command/execute_command with its
locally protected plan, capsule, exact expected binding and enrollment key map.
execute_command routes only to the existing ProtectedGuestExecutor; its fixed
catalog, source verification, root namespace/systemd controls, resource bounds,
native observations and signing remain in force. Executor claim_execution and
its authority/command guards must be backed by protected durable native state.
This slice does not substitute a callback returning true for that deployment
requirement, and does not install a production service composition.

## Read retained recovery evidence

Trusted host tooling can call `ValidationJournalService.guest_recovery_status`
for one workspace, journal and command-run ID with the protected historical
command key map. The projection checks current workspace/task/runtime read
permission, then authenticates the original one-shot dispatch claim and its
started checkpoint. If a result exists, it independently verifies the receipt
and reports whether the exact result checkpoint was acknowledged. It marks
unknown exits for reconciliation. Missing historical keys, duplicate claims
and mismatched lineage refuse. The read issues no command or acknowledgement
and works after the original lease expires.

A future active-command capacity gate must acquire the slot atomically with
the original dispatch claim, account for legacy unresolved claims, and release
only against the exact stopped invocation evidence. The signed-result path
can link the receipt to that claim's enrollment, VM, boot and execution
binding. Stop-only maintenance currently proves that the registered VM is off.
Capacity release would also need durable proof that the observed stop
terminated the specific claimed boot and command. A claimed dispatch, send
return, slot timer, lease expiry, supervisor crash or uncertain journal state
does not establish that fact. The read projection never releases capacity.

## Permanent-host acceptance still required

Before any separate activation approval, verify the real Windows/Python Hyper-V
socket support; exact VM/boot/enrollment and creation records; root-owned image,
service and distinct protected keys; durable guest execution claims; protected
local capsule/plan import; accepted containment/network/credential exclusion;
clock coherence within the short command lifetime; and live exhaustion, cancel,
stop, restart and owned-cleanup behavior. Reconcile uncertain commands using native
service/cgroup identities and original journal evidence. Do not execute candidate
code on the development host or enable the default-disabled runner to test wiring.

## Deterministic verification

Tests exercise real bounded socket framing and native journal/lease/approval/
checkpoint/audit/outbox transactions with temporary databases, signature/expiry/
binding tamper, fixed native peer selection, host-only listening, competing claims,
transaction rollback, restart/send uncertainty, and command-to-executor-to-signed
observation-to-native-receipt flow. Kernel execution observations in the latter
are deterministic fixtures; these tests do not attest real Hyper-V containment.
