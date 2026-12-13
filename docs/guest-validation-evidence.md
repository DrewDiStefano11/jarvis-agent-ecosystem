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
   supplied. Fixed signed-result transport is implemented as described below; protected
   enrollment, service deployment and authenticated command delivery remain prerequisites.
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


## Fixed signed-result transport (not activated)

`validation_runner/guest_channel.py` connects Windows `AF_HYPERV` only to the
concrete VM in the protected command binding and fixed service
`00004a56-facb-11e6-bd58-64006a7986d3`. The protected Linux service publishes one
already signed observation on `AF_VSOCK` port19030, accepting only the host CID.
There is no TCP/DNS fallback, command parser, key enrollment or execution trigger.
The native Windows path requires Python3.12+ with Hyper-V socket support; its
absence fails closed without changing the application's Python3.11 baseline.

The versioned frame permits at most65536 UTF-8 JSON bytes, rejects duplicate keys,
unknown versions, truncation and trailing data, requires EOF and shares one
five-second connect/read or accept/write deadline. Read/accept waits recheck
current authority at most100ms apart. Socket loss never retries execution. An already recorded receipt is signature-verified
and checkpoint recovery completes without a second channel read or guest publication.
The optional signed `guest_binding_digest` commits the complete original command
binding. Recovery compares it before returning a measured result; a changed VM,
boot, enrollment, capsule or invocation cannot replay that result. Both optional
provenance fields are omitted when absent, preserving legacy receipt signatures.
A legacy receipt without the binding digest needs the original authenticated-envelope
consumer; the new channel recovery path refuses it.

`ValidationJournalService.receive_guest_observation` acknowledges current original
native authority/checkpoints before I/O, then calls the existing authenticated
consumer, which repeats source/plan/approval/lease/stop checks after I/O. HMAC,
VM/boot/enrollment, invocation provenance and host receipt recovery are unchanged.
A framed or connected guest result cannot produce a passing receipt by itself.

Before physical acceptance an operator must independently approve the fixed service
registration, protected guest service/image, key/VM/boot enrollment and installed
Windows Python socket support. This code changes no registry, Windows feature,
service or production configuration. Verify actual Hyper-V/VSOCK routing without
network adapters and exercise cancellation, forged/foreign results and restart.
Protected command delivery and native lifecycle orchestration remain unfinished;
this one-way result channel is not the complete self-development runner.

Protocol references: [Python socket](https://docs.python.org/3.12/library/socket.html)
and [Microsoft Hyper-V sockets](https://learn.microsoft.com/en-us/windows-server/virtualization/hyper-v/make-integration-service).
Real local socket-pair tests establish framing and journal integration; deterministic
native-address fixtures are not evidence of physical Hyper-V containment.


## Separately approved owned-VM stop maintenance

`validation_journal.containment.OwnedVmContainmentService` composes a stop-only
maintenance action over the existing native task/run/lease, append-only audit,
transactional outbox and runtime checkpoint infrastructure. It is internal and
unregistered by default. The application does not provision its mandatory
protected registration lookup or native adapter factory, create maintenance tasks,
assign permissions, approve plans or activate VM control automatically.

The host service must resolve an original protected `RegisteredValidationVm` by
native registry ID. A caller-supplied `StorageRegistration`, self-hash, VM discovery
or model response is not enrollment. The original source journal intent, task,
workspace, plan hash, capsule, provisioning, ownership, VM/host identity and native
storage IDs stay bound. Trusted creation/enrollment issuance remains a deployment
requirement; deterministic fixtures supply this boundary explicitly.

Maintenance uses a distinct task, run, actor, worker and live lease. The dedicated
`validation.maintenance_stop` task-scoped permission must be explicitly provisioned
for that original source task. The configured independent operator also needs its
existing native control permission and this scoped action. Source execution actors
and maintenance workers cannot self-approve. `preview` freezes the exact plan;
`approve` checks its hash and appends native approval; `prepare` persists intent
and records/validates a maintenance-run checkpoint through the normal execution
fence. A fresh approval/checkpoint cannot be created during emergency stop.

The plan binds the native executable/script paths and hashes, SystemRoot and the
current authority policy fingerprint. Its deadline never exceeds the independent
maintenance lease/run or five minutes from lease acquisition. Stop/inspect use a
shared monotonic bound of at most 120 seconds and recheck current native authority
before, during and after native I/O. Expired/revoked maintenance authority, changed
registry/configuration, clock rollback, source substitution and corrupt history
refuse effects. Source execution lease expiry does not become maintenance authority.

If emergency stop becomes active after this separate intent was acknowledged,
`stop` may claim that still-current preapproved maintenance action. One durable
claim commits before adapter I/O. This does not relax native lease acquisition,
renewal or runtime checkpoint stop fences. Claimed/uncertain recovery calls
`reconcile`, which only inspects the same registered VM; it never repeats stop or
a guest command. A freshly verified off observation is appended with no claim of
guest-test success. The original claim remains uncertain if authority loss prevents
recording the outcome. An intent without its checkpoint requires intervention;
stop cannot manufacture the missing acknowledgement.

Results explicitly retain `runtime_completion_acknowledged=false` and
`capacity_released=false`. The completion observation is durable audit evidence,
not a post-stop runtime checkpoint. Runtime completion reconciliation must wait
for separately valid native authority. Off state alone never frees quarantined
execution capacity, unregisters a VM or deletes storage. Those independently
owned cleanup/reconciliation stages remain required.

Local acceptance uses real isolated SQLite, existing audit/outbox/runtime
checkpoints and application restart. Native registration and Hyper-V transport
observations/effects are deterministic doubles. Real key/enrollment protection,
service deployment, host configuration, Hyper-V stop/containment and owned storage
cleanup still require permanent-host acceptance. No live VM was controlled.

### Linux service identity

Each transient guest unit keeps its full journal unit name. The dynamic login
uses the prefix `jv-` followed by the lowercase unpadded Base32 encoding of the
same 128 bits. The resulting 29 ASCII bytes fit [systemd's strict login format](https://systemd.io/USER_NAMES/).
The existing-account check, unit creation and telemetry comparison use that
same login. A mismatch or a static account prevents acceptance. This mapping
does not enroll a guest or grant execution.
