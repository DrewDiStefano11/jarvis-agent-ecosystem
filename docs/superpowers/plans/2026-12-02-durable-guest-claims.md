# Durable guest execution claims

Goal: make an exclusive, durable local claim mandatory in the existing protected
guest executor before the first native unit launch. Reuse its protected spool,
filesystem primitives and external live-authority claim hook. No database, new
orchestrator, service registration or execution activation.

Design: a deterministic filename binds immutable owner and command run, independent
of gate/plan/boot changes. Create with O_EXCL/no-follow under pinned root-owned,
non-group/world-writable ancestors. Write a bounded provenance record, fsync file
and parent directory, recheck authority, then call the existing authority claim.
Any existing, partial or corrupted marker blocks replay; no automatic deletion or
retry. Loss before fsync cannot have launched execution; loss after successful
fsync remains a physical-storage acceptance requirement.

- [x] Add failing executor-order/refusal tests and real Linux filesystem cases.
- [x] Implement marker creation in guest_systemd.py, already policy-fingerprinted.
- [x] Connect marker before injected claim and all native invocations.
- [ ] Obtain Linux CI evidence for concurrent callers, process exit/restart, partial marker, fsync failure,
      symlink/hardlink, authority loss and default platform refusal.
- [x] Run focused backend/Ruff, retain verified identical frontend tree evidence,
      independently review; keep real guest containment unclaimed.
- [ ] Publish reviewed candidate and record native Linux CI result before readiness.

Linux persistence tests use isolated temporary directories and no candidate code;
the root-service wrapper remains Linux/root-only. Actual permanent guest enrollment,
storage power-loss acceptance, VM lifecycle and host stop still require deployment.
