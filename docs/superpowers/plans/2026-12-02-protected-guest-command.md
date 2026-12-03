# Protected guest command delivery

Goal: connect one acknowledged, operator-approved journal command to the existing
restricted guest executor without granting authority to candidate input.

Design: reuse GuestCommandBinding and the bounded Hyper-V/VSOCK framing. A
domain-separated host signature covers the binding and a short expiry. The guest
uses its protected local plan/capsule and independently enrolled expected binding;
the wire never supplies argv, executable paths, credentials, or a new plan.
Before I/O the existing append-only audit/outbox records a one-shot dispatch claim
under the native lease/approval/stop fence. A failed or lost send is uncertain,
never automatically resent. Guest executor claim_execution remains the durable
guest-side execution fence and service enrollment must supply that protected
implementation; this change does not install a service or activate execution.

Implementation:
- [x] Add failing tests for host signature/binding/expiry and gate selection.
- [x] Add strict signed command contract and protected verifier/executor bridge.
- [x] Extend fixed socket transport with separate command port, host-only peer,
      bounded frame and no TCP fallback.
- [x] Add native journal one-shot dispatch with transaction/audit/outbox; prove
      stop/restart/send uncertainty cannot repeat execution.
- [x] Run focused backend, Ruff and frontend gates; independent review.
- [ ] Publish reviewed exact commit and record CI/recovery state.

Production acceptance still requires real host/VM/boot enrollment, protected keys,
durable guest claims, root-owned service/image, containment and live stop tests.
No new runtime registration or permission changes belong in this slice.
