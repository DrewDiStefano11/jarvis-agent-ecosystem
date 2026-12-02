# Protected guest observation handoff

The native guest measurement, authenticated host projection and durable journal
handoff are implemented independently of deployment. No production collector,
guest service/channel, enrollment, key or executable validation profile is
registered by this code. Deterministic fixtures cannot establish containment.

`ProtectedGuestExecutor.execute_authenticated` calls the existing root-only
systemd/cgroup executor and signs only its returned observations. Its required
binding guard must authenticate the original host-issued command, enrolled VM,
current boot and protected service. Candidate output is hashed by the existing
FIFO collector; stdout/stderr are never parsed as status or authority.

`GuestEvidenceCollector` requires separately configured guest keys and a live
host boundary guard. It verifies a domain-separated HMAC, exact original command
binding, complete ordered invocation list, deterministic systemd unit identities,
distinct invocation IDs, empty cgroups and shared output bounds. It derives the
result from measured exits, native service results and resource counters. An
unknown exit remains unknown; contradictory zero-exit/resource-event observations
cannot pass. A native resource overrun is nonpassing even with an exit of zero.

The host signs the existing receipt protocol with a separate host key. Receipt
output digests commit to the ordered per-invocation captured-output hashes using
the `guest-output-digests-v1` domain, rather than claiming to hash concatenated
raw output. The optional native observation digest commits to the complete
authenticated guest payload, including VM/boot, systemd invocation IDs and PIDs.
It is omitted from legacy receipts, preserving their original signed wire shape.

`ValidationJournalService.consume_guest_observation` requires the original
acknowledged started step and reuses approval, current source/policy, native
owner/attempt/lease, checkpoint and emergency-stop fences. A result is appended
with the existing transactional audit/outbox and checkpoint path. Recovery
authenticates the same guest observation and retains the existing signed receipt;
it does not run a command or sign another receipt. Different native execution
identities cannot replace a recorded result. Failed authentication leaves no
result; existing `reconcile` marks unfinished work uncertain without rerunning it.
The host-native repository integrity gate is deliberately refused by this guest
consumer. Its separate [native integrity producer](native-integrity-evidence.md)
uses existing protected Git observations, and must be composed into the host
lifecycle. Complete publication validation still requires every other gate.

## Permanent-host activation order

1. Integrate reviewed feature heads only after required exact-head CI. Record the
   resulting deployed SHA and follow `docs/windows-host-setup.md`. Build with
   `pnpm --dir apps/web build`, run `scripts\jarvis.ps1 doctor`, and keep all
   autonomous execution, publication and production promotion disabled.
2. Run `python scripts/permanent-host-acceptance.py` and its separate
   `--fixture-controls` mode. These are offline controls, not host isolation or
   model-quality evidence. Preserve each fresh evidence directory.
3. On the permanent laptop, independently authorize read-only administrator
   discovery with `scripts\probe-validation-isolation.ps1 -DeploymentRole production`.
   Record the actual host identity, feature/service state and measured capacity.
   Authorize any Windows feature/firmware/reboot changes separately.
4. Prepare and pin a credential-free Linux dependency image and protected root
   service outside candidate authority. Provision only an independently approved
   VM/allocation using original native ownership records, fixed CPU/memory/disk,
   disconnected networking and no host mounts/redirection. This enrollment and
   native creation/start composition are not implemented by this handoff.
5. Establish and authenticate the protected guest→host control channel. Bind each
   original command to actual VM/boot/enrollment and journal-start digest. Enroll
   independent guest and host collector keys under protected service identities;
   the existing host credential target is `Jarvis.ValidationCollector.v1`.
   No default key, environment key, arbitrary candidate key or enrollment API is
   supplied. Channel transport/enrollment remain unimplemented prerequisites.
6. Use the [native capsule handoff](native-source-capsules.md) to derive complete
   immutable source from the original native inspection, then compose media/native delivery journal,
   root guest import, executor and this result consumer. Verify exact source,
   sealed tool/dependency identities and original allocation ownership. Add the
   separate host-native repository integrity producer described above. Do not replace these checks
   with fixture callbacks or signed guest claims.
7. Perform actual adversarial containment, network/host-secret exclusion,
   resource/output/process exhaustion, cancellation, emergency stop, stale/forged
   evidence, host restart, uncertain-effect reconciliation and owned cleanup
   acceptance. Demonstrate a broken and corrected disposable repository with
   exact-state independent receipts. Record real observations, not declarations.
8. Independently approve activation only after all prerequisites pass. Start at
   one worker (`JARVIS_AUTONOMOUS_WORKER_MAX_CONCURRENCY=1`). Queued development
   additionally requires the original exact admission's `queued_for_worker=true`
   and `JARVIS_DEVELOPMENT_WORKER_ENABLED=true` under the existing provider and
   runtime authority. These flags alone cannot enable protected execution.

Host access is required for steps 3–5 and 7. Step 6 still has development-side
native lifecycle/channel composition work; it is not dismissed as host-only.
Measured parallel allocation and the complete candidate→independent review→test→
draft PR cycle remain separate unfinished prerequisites. Production merging,
deployment and authority changes retain independent operator approval.
