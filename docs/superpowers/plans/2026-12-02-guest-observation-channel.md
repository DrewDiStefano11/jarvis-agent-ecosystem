# Protected guest observation channel

Extend existing signed observations with fixed Hyper-V/VSOCK result transport:
no TCP fallback, commands, execution trigger, scheduler or enrollment. Host targets
only the protected binding VM and fixed Linux VSOCK service GUID. Guest publishes
one already signed observation to its host. Bound frame/version/EOF/total deadline;
recheck current authority and boundary. Journal preflight before network I/O,
existing authenticated consumer owns receipt/audit/outbox/checkpoint/recovery.

Test missing module first, then real socket-pair framing/fragmentation/truncation/
oversize/trailing bytes/deadline/revocation; deterministic native-address fixtures;
isolated journal channel→authenticated receipt and stop-before-I/O. Run focused
backend/Ruff/frontend gates and independent review. Physical Hyper-V/VSOCK/service/
key/containment acceptance remains external. Windows channel requires Python3.12+
socket support; project baseline3.11 paths keep working. No registry/service changes.

References: https://docs.python.org/3.12/library/socket.html and
https://learn.microsoft.com/en-us/windows-server/virtualization/hyper-v/make-integration-service
Linux VSOCK port is first DWORD of service GUID. Operator must approve enrollment.
