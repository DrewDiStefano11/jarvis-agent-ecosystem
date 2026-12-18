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

### Single-command Linux service boundary

`guest_service.serve_once` reads the fixed read-only credential mount at
`/run/credentials/jarvis-validation.service` as root. Every ancestor must be
root-owned and protected from group and other writes. The files must be regular,
single-link, root-owned and mode 0400. The service requires the following inputs.

- `assignment.json` holds a single original `GuestCommandBinding` in `binding`
  and distinct `command_key_id` and `observation_key_id` fields. For a cold
  boot, `preboot_binding` contains the same fields except `boot_id`. Only
  the protected loader may fill that field from the current Linux kernel.
  Mixed forms and a boot ID in the preboot record are refused.
- `command.key`, `observation.key` and `boot.key` each contain 32 independent random bytes
  provisioned by the trusted enrollment service. Never include any key in
  source media, candidate roots, diagnostics, environment or logs.

The binding must match the running kernel boot ID and the separately verified
host journal. The service receives one authenticated command, uses the existing
source-media executor, and publishes one signed observation. A lost response
requires reconciliation. Repeated invocation cannot replace the execution claim.
Credential provisioning, live host authority, the independently protected
collector, deployment and physical acceptance are still required. No listener
is registered at application startup.

### Offline frontend units

The fixed pnpm profile requires one read-only dependency mount at
`/workspace/apps/web/node_modules`. The operator must pin the dependency image
and its lockfile before authorization. The guest sets
`pnpm_config_verify_deps_before_run=false` to prevent pnpm 11 from implicitly
running an install on the immutable worktree. It also sets
`pnpm_config_offline=true`. The existing network namespace, read-only source
and output allowlist remain unchanged. Backend commands do not depend on pnpm.
Publication still requires all mandatory gates.

### Resource accounting and temporary writes

The protected bootstrap must provision a fresh top-level slice named
`jv<32 lowercase invocation hex digits>.slice` with CPU, task and memory
accounting enabled and the same limits as its single transient unit. Retain
the slice until the collector finishes. The executor checks its initial
counters, device and inode, the manager's slice assignment and the final
kernel counters. Missing or replaced accounting requires reconciliation.
Ordinary service cgroups may disappear before exit status is collected.

The root image includes an empty `/scratch` directory. The unit allocates a
size-limited private tmpfs there, sets HOME and TMPDIR accordingly, and denies
access to /tmp and /var/tmp. Each approved output mount consumes its own
share of the same scratch budget. The fixed frontend profile requires exact
package.json and pnpm-lock.yaml digests from the separately approved image
profile in that order. Unrecognized workspace overrides are refused.

### Deriving the protected guest assignment

`NativeDeliveryJournal.started_guest_binding` requires the original acknowledged
attachment observation or reconciliation, the exact embedded plan and capsule,
the current started step and the validation checkpoint. A corresponding detach
intent disqualifies the attachment. The VM comes from the original storage
registration. Only the protected controller may supply the enrollment and boot
identity and must verify them against the live guest. Revalidate on dispatch
and receipt. The resulting assignment cannot start a VM or authorize a command.

### Protected command and result exchange

`NativeDeliveryJournal.exchange_started_gate` composes one previously started
guest gate. The protected host controller must provide live authority and boot
verification, an independently enrolled command key and a collector scoped to
one guest observation key. The method verifies key separation, derives the
binding from the acknowledged attachment, claims and sends once, then calls
the existing authenticated result consumer. No startup registration is added.

The result listener may become available only after the guest finishes work.
The host may reconnect only on an explicit connection refusal before a socket
has connected, within the original signed deadline. Each connection and frame
share a five-second cap. Authority and boot checks continue during the wait.
A partial frame, a lost send, expiry or revocation never causes a second
dispatch. Recover the original journal state and apply the independently
authorized containment procedure on uncertainty. A timeout does not free
capacity or establish a test outcome.

### Offline enrollment and media custody

The protected operator configuration supplies the original registry directory
and the independently recorded SHA-256 of `controller-enrollment-v1.json`.
`pinned_offline_vm` holds the administrator-owned, protected record and its
15 original files read-only during the session. It checks the provisioning
receipt, host and VM identity, management script and stopped VM observation.
The enrollment describes the offline baseline only. The recorded child disk
digest is a baseline measurement. A boot controller must independently verify
the selected disk chain and boot image immediately before each authorized start.

On Windows the protected host can use `stage_native_source` with the trusted
native source reader, the original approval and lease, and separate preprotected
registry and source-storage directories. It freezes the full approved inventory,
creates a protected allocation and `source.iso` exclusively, and records their
original volume and file IDs. It reopens the image with the native delivery
identity checks before writing the SHA-256-pinned storage registration. It then
acknowledges the attachment intent in the existing delivery journal. Use the
returned registration pin for the independent watchdog, and use the returned
attachment intent to prepare the exact guest assignment. Each started checkpoint has its own allocation. If staging was interrupted after the
storage record was pinned, pass that independently recorded digest as
`resume_registration_digest` to `stage_protected_gate_source`. The controller
revalidates current source and approval, reopens the exact allocation and ISO
read-only, verifies their native identities and the rebuilt medium digest, and
acknowledges the original attachment intent. A missing pin or incomplete record
requires protected reconciliation. Both entry paths perform zero VM effects.

If the controller is interrupted after the attachment claim but before the
first boot claim, its installed launcher can use `recover_attachment=True`
with the original attachment and stop-approval IDs. It verifies the current
source and maintenance authority, pins the original ISO, and inspects the
stopped VM's current attachment while custody is held. Recovery may then
proceed through the original first-boot claim and watchdog path. A boot
claim, detachment intent, active stop, incomplete authority, or changed
media blocks this entry point.

After a signed measurement and the original maintenance stop are durable,
`advance_configured_settled_gate(..., recover_detachment=True)` can resume the
last media step. It resolves the original measurement and requires a fresh Off
observation. A detachment with no claim uses the existing one-time detach
operation. An already claimed detachment is verified by inspection only. If
the medium remains attached after a claim, the controller stops for
reconciliation. Only an acknowledged detachment permits journal advancement.

For successive guest gates, the installed controller can call
`stage_configured_successor_gate` with the previous attachment and stop
approval IDs. It checks the previous passed receipt, confirmed stop and
acknowledged detachment, advances the exact journal, and stages the new
source and attachment intent under the original source lease and approval.
After interruption it can reopen the immediate started successor and use
its independent storage pin. A successor whose boot is already claimed
uses the regular protected recovery path. The controller still requires
sealing, activation and distinct maintenance approval before starting
the next VM boot. When the caller supplies the independently verified
`guest_profile` and distinct command and observation key IDs, the same
entry point builds the secret-free preboot bundle after verifying that
the staged attachment still belongs to the exact successor checkpoint.
For sealing, use the approved reservation builder with the returned bundle.
Resume the same successor with `resume_registration_digest`, the same publication
profile and key IDs, and a `SuccessorPartition` containing the release, prepared
partition path, layout bytes, layout SHA-256 and independently pinned inert
template SHA-256. The controller regenerates the bundle from the durable
checkpoint and unclaimed attachment intent. It verifies the builder's bundle
and template digests and rechecks the exact assignment through sealing.
Use the returned `sealed_partition` path, SHA-256 and byte count for independent
readback and the approved VHDX overlay procedure. Repository integrity and
finalization produce no guest artifacts. If sealing is interrupted after output
creation, preserve the protected output for reconciliation before retrying.

`enrolled_source_session` also holds the original allocation and the source
ISO through attachment and confirmed stopped-VM detachment. It requires the
native delivery journal and current approval checks. A failure retains the
durable effect history for reconciliation. Neither the registration nor a
result permits deleting storage or releasing quarantined capacity.

### One protected boot

The controller can derive the preboot assignment and accounting units from an
acknowledged attachment intent and the original started journal step. This lets
deployment seal the service disk before attaching the source media. A claimed
but unobserved attachment blocks assignment preparation until it is reconciled.
The registered provisioning digest fixes the limits. Install the drop-in in
the separately reviewed systemd image. Boot and command dispatch require an
acknowledged attachment observation or reconciliation.

`NativeDeliveryJournal.preboot_bundle` produces the assignment, pinned publication
profile and systemd units without credential bytes. From the approved inert
template, `scripts/prepare-guest-key-reservations.py` verifies the exact bundle
digest, installs and reads back those files, and makes a separate partition
with three fixed 32-byte credential markers. The builder records the marker
offsets, full image digest and bundle digest after filesystem verification.
With no bundle it produces an inert, disabled reservation image.

The protected Windows process uses `seal_assigned_guest_partition` with the exact
bundle and layout digests. It exclusively creates the output in the protected
release folder, verifies the partition and markers before writing, then verifies
and hashes the sealed result. The offline Linux builder handles only non-secret
inputs. Do not open a production sealed partition in that builder. Hand the
sealed result's digest to the approved VHDX overlay procedure. Only the verified
assigned candidate can proceed to controller activation and the separate
watchdog-gated start.

Before startup, a distinct maintenance actor needs an approved and checkpointed
stop intent. A transactional audit and outbox claim binds the gate, attachment,
VM, activation and maintenance approval. Its deadline reserves 155 seconds of
the original stop window. Lost acknowledgments require reconciliation.

The protected launcher must give two distinct processes the two ends of a
private Windows message pipe, with no spare copies. The maintenance process
runs `watch_boot` using independently opened database sessions. It checks the
same claim, stops on loss of the controller or authority, and enforces both
wall and monotonic deadlines. The controller checks fresh responses before
startup and throughout I/O. Both use the same durable stop claim. An uncertain
stop keeps capacity quarantined.

The start script requires separate protected activation and a pinned service
disk. It refuses the diagnostic child. After the command socket is listening,
the root service answers one authenticated host challenge over Hyper-V port
19033. The nonce and full binding must verify before command dispatch.
This proves possession of the boot credential and binds the reported kernel
ID to this exchange. Separate image, firmware, isolation and authority checks
remain mandatory. No launcher, keys, activation or deployment are installed by
importing these modules.

### Protected launcher

The launcher checks the protected enrollment and activation records and the
pinned startup script before it consumes a one-shot boot claim or spawns the
watchdog. An incomplete deployment returns HYPERV_ACTIVATION_UNAVAILABLE at
that point. The native start script still rechecks disk, media and the final
VM state before boot.

An installed controller can enter through
`guest_launcher.run_configured_protected_gate` with the persisted attachment
and stop approval IDs. It reopens the pinned maintenance profile and original
source and maintenance leases. Both intents must be acknowledged. It then
uses the same enrolled launcher and separate watchdog process. The trusted
deployment supplies the enrolled release, channel key IDs, startup script
digest and physical boundary check. The controller reads the receipt key from
its own Windows credential store.

The media transport accepts only the registered ISO path, digest and size.
Attach and detach require their respective current acknowledged claims.
After a lost acknowledgement, the controller may inspect the originally
claimed medium for reconciliation. A missing acknowledgement never grants
another media mutation.

An isolated protected host process can use
`guest_launcher.run_enrolled_protected_gate` to check activation and the
maintenance entry point before preparing a media attachment. It holds the
original enrolled source session through the verified gate and stops before
detachment on an uncertain result. The lower-level `run_protected_gate` entry
point still requires an open enrolled source session.
The combined entry point opens the protected release's fixed `boot.key`,
`command.key` and `observation.key` files, checks owner and ACL on open handles,
and requires a separately supplied, distinct host receipt credential before
media attachment. The keys remain in the protected host process.
The caller supplies a deployment-owned module function that opens the original
maintenance context from protected storage in a new Windows process. It must
construct its own engine, sessions, authorization checks and native VM adapter
and yield a `MaintenanceWatchContext`. The watchdog resolves the original stop
approval, source and maintenance leases, and attachment intent in its own
sessions. It checks the fingerprints and protected deployment pins and reads
the capsule from the original registered read-only ISO before arming.
The protected entry can use `pinned_maintenance_watch` with its independently
opened journal and configured pins. This holds the original
`controller-storage-<sha256>.json` in the protected enrollment directory and
binds the inspection and stop transport to the enrolled management script and
pinned Windows PowerShell image. Its configuration guard must remain independent
of source execution authority. Inspecting or stopping the enrolled VM does not
depend on the activation record. The launcher still requires that record before
allowing a start.
The launcher sends the non-secret boot claim to that process at
creation. Do not pass a session, lease token, credential, application object,
model value or serialized request through the pipe.

The parent waits for a fresh response before allowing a start. Closing the
pipe asks the watchdog to complete its original approved stop. If the parent
dies, pipe EOF has the same effect. If the watchdog dies, the controller uses
the same single-claim stop service. An observed or reconciled stop is read back.
A claimed or uncertain stop cannot be retried. The controller never kills the
watchdog on a join timeout. A transport or watchdog failure requires
reconciliation even if the measurement was already committed.

The launcher returns only the re-read, signed measurement of the same started
gate. A measured failure remains a failure. Deployment must still provide
independently protected maintenance storage, the activation record, a guest
service image, and physical acceptance before invoking the launcher.

### Backend guest service

The protected guest entry point is `guest_backend.serve_backend_once`.
It requires an isolated root Python process and a protected backend profile.
The registered provisioning digest, read-only credential assignment and
kernel boot ID must agree. Supply the deployment's authorization and independent
cleanup checks. This service handles only `backend_ruff` and `backend_tests`.

Provision separate root-owned directories under `/srv/jarvis` for `root`,
`source` and `spool`. Keep credentials and the service outside that root.
The service reads the registered block device at `/dev/sr0` without mounting
it. The preboot record fixes the source image byte count and SHA-256 digest.
Parsing the source still requires the signed gate command. The systemd adapter
checks the exact catalog invocation, paths, output pipes, environment and
resource limits before launch. Stop authority is limited to the assigned units.

### Protected publication image

The backend-only entry point rejects a publication profile. The separate
`guest_backend.serve_publication_once` entry point accepts a protected
`PublicationProfile` and runs exactly one signed catalog gate. The image must
pin the pnpm executable at `/opt/jarvis/pnpm/bin/pnpm.mjs`, package manifest,
and lockfile in addition to the backend profile. Provision root-owned,
read-only dependencies at `/srv/jarvis/modules` and verified artwork from
`scripts/office-assets.json` at `/srv/jarvis/office`. Include both trees in
the independently verified image. Only the build mounts artwork. Reject a
candidate containing files under that mount. No network install is available.

The frontend writes TypeScript and Vite caches to per-invocation temporary
mounts beneath node_modules. The build also receives temporary dist storage.
The migration check uses temporary .local storage and a disposable database.
Repository integrity stays host-native. Browser checks remain unsupported by
this profile. Missing pins, unsupported commands and unverified image contents
block deployment. Unit tests check argument construction and refusal paths.
Physical image, nested mount, cold boot and live resource acceptance remain
required before production execution.

### Startup and maintenance ordering

The pinned start script and stop service must share the same protected
directory and native policy. Both compete to create the same exclusive file
for the durable boot claim. Maintenance can close admission before startup.
The launcher retains its handle until Hyper-V reports Running. An interrupted
start leaves an unresolved marker. An Off sample cannot settle that marker.
The original stop may contain a late Running transition. Unresolved claims
require protected reconciliation and cannot be retried or deleted.

The controller checks the live VM again under inspect-only maintenance
authority after reading the durable stop result. A stale Off observation
cannot authorize completion. Synthetic interleavings do not establish
physical acceptance. Verify controller loss during startup on the enrolled
machine before enabling deployment.
