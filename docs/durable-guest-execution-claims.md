# Durable protected guest execution claims

The existing ProtectedGuestExecutor now creates a concrete guest-local replay
fence before its injected native authority claim and before the first unit launch.
The external claim remains necessary for live authority; an injected no-op cannot
bypass the local persistence fence. No service or runner is registered or activated.

claim_execution_once uses the executor's existing protected spool. It requires
Linux root, an absolute fixed guest path, and pinned no-follow directory handles
for every ancestor. Every handle must be root-owned and not group/world writable.
The spool must be provisioned by the operator; the executor does not create it.
Enrollment/live authority guards must verify that it is the original protected
spool, not a replacement directory. Candidate code sees a separate root and cannot
write this spool or its parent namespace.

A deterministic .jarvis-command-<digest> marker binds the immutable journal owner
and command run. Plan, gate or boot changes cannot change that filename and hide
an earlier claim. The bounded record includes original owner/run and plan/
invocation fingerprints for reconciliation. Creation uses O_EXCL and the existing
no-follow file primitives. The complete record is written and fsynced, then its
parent directory is fsynced; current authority is checked around those operations.
Only then may the existing native authority hook and restricted executor continue.

An existing, partial, corrupted or linked marker refuses execution. A write, fsync,
authority or acknowledgement failure leaves the marker in place. There is no
automatic marker deletion, successful-resume interpretation, retry or passing
evidence from a claim. The existing signed native-observation consumer remains
the only route to test receipts. Any marker reconciliation or storage destruction
belongs to protected operator/owned-cleanup authority, never candidate instructions.

The implementation remains part of the existing guest_systemd.py packaged policy
fingerprint, so changed implementation requires a new exact plan approval.

## Evidence and remaining acceptance

Windows fixtures prove platform refusal before I/O, executor ordering before both
invocations, existing combined resource bounds, and the authenticated native
command/receipt workflow. Those do not prove Linux durability. The existing Linux
native CI job explicitly runs eight real filesystem cases: exclusive record and
file/parent fsync, partial record, file and directory sync failures, stop after
write, competing threads, child-process exit75/restart replay, and symlink/hardlink
refusal. They use temporary directories and execute only deterministic test code.
The storage primitive is tested unprivileged; the root-owned ancestry wrapper and
actual service namespace still require protected guest acceptance.

Before deployment, verify the real root-owned spool, native identity binding,
persistent storage/fsync behavior under crash and power loss, command/lease expiry,
live host revocation and VM stop, guest reboot, resource exhaustion and owned
cleanup. Full protected service/image/key/lifecycle composition remains incomplete;
neither skipped Windows cases nor green unit tests authorize candidate execution.
