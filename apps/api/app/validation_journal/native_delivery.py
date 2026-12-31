"""Durable one-effect media intent/claim; never replay an uncertain attachment.

Reuses native approvals/leases, append-only audit, transactional outbox and runtime
checkpoints. No public importer, VM startup or passing execution receipt exists.
"""

from contextlib import contextmanager
from datetime import UTC, datetime
from functools import wraps

from sqlalchemy import select

from app.agent_runtime.repository import RuntimeExecutionFence
from app.db.models import AuditEventRow, SystemStateRow
from app.development_validation.planner import digest
from app.models.agent_runtime import RecordCheckpointCommand
from app.models.native_delivery import NativeDeliveryEntry, NativeDeliveryIntent
from app.models.validation_cleanup import StorageRegistration
from app.operating_hyperv import require_operating_hyperv
from app.validation_journal.reducer import ZERO_DIGEST, fold
from app.validation_journal.service import fail
from app.validation_runner.isolation import verify_capsule


def pinned_delivery(operation):
    """Pin a single synchronous journal call, never a guest or native process lifetime."""

    @wraps(operation)
    def run(self, *args, **kwargs):
        return self.with_source(lambda: operation(self, *args, **kwargs))

    return run


class NativeDeliveryJournal:
    def __init__(
        self, service, actor, workspace_id, request, journal_id, *, native_identity_verifier
    ):
        self.service, self.actor = service, actor
        self.workspace_id, self.request, self.journal_id = workspace_id, request, journal_id
        # Must authenticate original native creation records and intended host,
        # not enroll whatever filesystem/VM happens to exist at recovery time.
        self.native_verifier = native_identity_verifier

    def with_source(self, operation):
        return self.service.with_queued_source(
            self.actor, self.workspace_id, self.request, operation
        )

    def _validation(self, session, *, advancing=False):
        # SQLite _write uses BEGIN IMMEDIATE. On row-locking databases, acquire
        # the existing global sequence/stop row before history reads and appends.
        if (
            session.scalar(select(SystemStateRow).where(SystemStateRow.id == 1).with_for_update())
            is None
        ):
            fail("DELIVERY_RUNTIME_UNAVAILABLE", "Native runtime state is missing.")
        row, run, plan = self.service._fence(
            self.actor, self.workspace_id, self.request, session, advancing=advancing
        )
        snapshot = fold(self.service._entries(session, row.task_id, self.journal_id))
        if (
            snapshot.intent.owner.workspace_id != self.workspace_id
            or snapshot.intent.owner.runtime_run_id != run.run_id
            or snapshot.intent.owner.attempt_id != run.active_attempt_id
            or snapshot.intent.plan != plan
            or snapshot.intent.owner.lease_fingerprint != row.lease_fingerprint
            or snapshot.intent.owner.approval_id != self.request.approval_id
        ):
            fail(
                "DELIVERY_AUTHORITY_CHANGED",
                "Native delivery requires the original live authority.",
            )
        return row, snapshot, plan

    def _history(self, session, intent):
        rows = list(
            session.scalars(
                select(AuditEventRow)
                .where(
                    AuditEventRow.task_id == intent.registration.owner.task_id,
                    AuditEventRow.event_type == "development_validation.native_delivery",
                    AuditEventRow.payload["payload"]["effectId"].as_string() == intent.effect_id,
                )
                .order_by(AuditEventRow.sequence_number)
                .limit(5)
            )
        )
        entries, prior = [], ZERO_DIGEST
        transitions = {
            "intent": {"claimed"},
            "claimed": {"observed", "uncertain", "reconciled"},
            "uncertain": {"reconciled"},
            "observed": set(),
            "reconciled": set(),
        }
        try:
            for row in rows:
                entry = NativeDeliveryEntry.model_validate(row.payload["payload"]["entry"])
                if (
                    entry.effect_id != intent.effect_id
                    or entry.sequence != len(entries) + 1
                    or entry.previous_digest != prior
                    or digest(entry.model_dump(mode="json", exclude={"entry_digest"}))
                    != entry.entry_digest
                    or (not entries and (entry.kind != "intent" or entry.intent != intent))
                    or (entries and entry.kind not in transitions[entries[-1].kind])
                ):
                    raise ValueError("invalid native delivery history")
                entries.append(entry)
                prior = entry.entry_digest
        except (KeyError, TypeError, ValueError):
            fail("DELIVERY_HISTORY_INVALID", "Native delivery history failed integrity checks.")
        return tuple(entries)

    def _fence(self, session, intent, *, advancing=False):
        row, snapshot, plan = self._validation(session, advancing=advancing)
        if (
            intent.validation_journal_id != self.journal_id
            or intent.registration.owner != snapshot.intent.owner
            or intent.execution_plan_hash != plan.execution_plan_hash
            or intent.registration.binding.capsule_digest != intent.capsule_digest
        ):
            fail("DELIVERY_AUTHORITY_CHANGED", "Native delivery source or owner changed.")
        self.native_verifier(intent.registration, session)
        require_operating_hyperv(
            self.service,
            session,
            self.request,
            intent.registration.binding,
            image_byte_count=intent.image_byte_count,
        )
        return row, snapshot

    def _append(self, session, intent, kind, *, observation_digest=None):
        history = self._history(session, intent)
        body = dict(
            effect_id=intent.effect_id,
            sequence=len(history) + 1,
            previous_digest=history[-1].entry_digest if history else ZERO_DIGEST,
            kind=kind,
            timestamp=datetime.now(UTC),
            intent=intent if kind == "intent" else None,
            observation_digest=observation_digest,
        )
        provisional = NativeDeliveryEntry(**body, entry_digest=ZERO_DIGEST)
        entry = NativeDeliveryEntry.model_validate(
            {
                **provisional.model_dump(mode="json"),
                "entry_digest": digest(
                    provisional.model_dump(mode="json", exclude={"entry_digest"})
                ),
            }
        )
        self.service._emit(
            session,
            self.actor,
            intent.registration.owner.task_id,
            "native_delivery",
            {"effectId": intent.effect_id, "entry": entry.model_dump(mode="json")},
        )
        # Re-read and validate the complete chain in the same transaction.
        return self._history(session, intent)[-1]

    @pinned_delivery
    def prepare(
        self,
        registration,
        capsule,
        plan,
        operation,
        image_digest,
        image_byte_count,
        *,
        expected_snapshot_digest=None,
    ):
        registration = StorageRegistration.model_validate(registration.model_dump(mode="json"))
        verify_capsule(
            capsule,
            plan,
            owner=registration.owner,
            journal_digest=registration.journal_digest,
            native_inventory_digest=capsule.inventory_digest,
        )
        fields = dict(
            validation_journal_id=self.journal_id,
            registration=registration.model_dump(mode="json"),
            execution_plan_hash=plan.execution_plan_hash,
            capsule_digest=capsule.capsule_digest,
            operation=operation,
            image_digest=image_digest,
            image_byte_count=image_byte_count,
        )
        intent = NativeDeliveryIntent(effect_id="delivery-" + digest(fields)[:40], **fields)
        with self.service.repository.leases._write() as session:
            _, snapshot = self._fence(session, intent, advancing=operation == "attach_media")
            if expected_snapshot_digest is not None and snapshot.digest != expected_snapshot_digest:
                fail("DELIVERY_JOURNAL_CHANGED", "Started validation checkpoint changed.")
            origin = self.service._entries(session, registration.owner.task_id, self.journal_id)[0]
            if registration.journal_digest != origin.entry_digest:
                fail(
                    "DELIVERY_JOURNAL_CHANGED", "Capsule must bind the original validation intent."
                )
            if self.service._checkpoint(self.actor, snapshot)[0] is None:
                fail(
                    "DELIVERY_CHECKPOINT_REQUIRED",
                    "A validated source journal checkpoint is required.",
                )
            history = self._history(session, intent)
            if not history:
                self._append(session, intent, "intent")
        self.service.repository.leases.repository.refresh_event_cursor()
        self._acknowledge(intent)
        return intent

    def _checkpoint(self, intent, entry):
        owner = intent.registration.owner
        identifier = f"delivery-checkpoint-{intent.effect_id}-{entry.sequence}"
        metadata = {
            "effectId": intent.effect_id,
            "sequence": entry.sequence,
            "validationJournalId": self.journal_id,
            "executionPlanHash": intent.execution_plan_hash,
        }
        matches = [
            c
            for c in self.service.runtime.checkpoints_authorized(owner.runtime_run_id, self.actor)
            if c.checkpoint_id == identifier
        ]
        if matches and (
            len(matches) != 1
            or matches[0].attempt_id != owner.attempt_id
            or matches[0].integrity_digest != "sha256:" + entry.entry_digest
            or matches[0].state_reference != "native-delivery:" + intent.effect_id
            or matches[0].resume_cursor != str(entry.sequence)
            or matches[0].metadata != metadata
        ):
            fail("DELIVERY_CHECKPOINT_INVALID", "Native delivery checkpoint is incoherent.")
        return (matches[0] if matches else None), identifier, metadata

    @pinned_delivery
    def _acknowledge(self, intent):
        with self.service.repository.leases._write() as session:
            self._fence(session, intent)
            entry = self._history(session, intent)[-1]
        existing, identifier, metadata = self._checkpoint(intent, entry)
        if existing is None:
            owner = intent.registration.owner
            runtime = self.service.runtime.read_run_authorized(owner.runtime_run_id, self.actor)

            def guard(session):
                self._fence(session, intent)
                if self._history(session, intent)[-1] != entry:
                    fail("DELIVERY_HISTORY_CHANGED", "Native delivery changed before checkpoint.")

            self.service.runtime.handle_authorized(
                RecordCheckpointCommand(
                    run_id=owner.runtime_run_id,
                    command_id="ack-" + identifier,
                    expected_run_version=runtime.version,
                    timestamp=datetime.now(UTC),
                    checkpoint_id=identifier,
                    attempt_id=owner.attempt_id,
                    state_reference="native-delivery:" + intent.effect_id,
                    integrity_digest="sha256:" + entry.entry_digest,
                    resume_cursor=str(entry.sequence),
                    checkpoint_metadata=metadata,
                ),
                self.actor,
                execution_fence=RuntimeExecutionFence(
                    task_id=owner.task_id,
                    worker_id=self.request.worker_id,
                    lease_token=self.request.lease_token,
                ),
                commit_guard=guard,
            )
        if self._checkpoint(intent, entry)[0] is None:
            fail(
                "DELIVERY_CHECKPOINT_REQUIRED",
                "Native delivery checkpoint acknowledgment is missing.",
            )

    @pinned_delivery
    def require_acknowledged(self, intent, *, original_only=False):
        intent = NativeDeliveryIntent.model_validate(intent.model_dump(mode="json"))
        with self.service.repository.leases._write() as session:
            self._fence(session, intent)
            history = self._history(session, intent)
            if (
                not history
                or self._checkpoint(intent, history[0 if original_only else -1])[0] is None
            ):
                fail(
                    "DELIVERY_CHECKPOINT_REQUIRED", "Persisted native intent needs acknowledgment."
                )

    @contextmanager
    def _started_scope(
        self, intent, capsule, *, preboot=False, recover_attachment=False, unclaimed_only=False
    ):
        """Hold the original native lock while checking the exact guest gate."""
        from app.validation_runner.catalog import describe_invocations

        intent = NativeDeliveryIntent.model_validate(intent.model_dump(mode="json"))
        if intent.operation != "attach_media" or intent.capsule_digest != capsule.capsule_digest:
            fail("DELIVERY_ATTACHMENT_REQUIRED", "Original source attachment required.")
        detach = self.detach_intent(intent)
        with self.service.repository.leases._write() as session:
            _, snapshot = self._fence(session, intent)
            history = self._history(session, intent)
            states = {"observed", "reconciled"}
            if preboot:
                states.add("intent")
            if recover_attachment:
                states.update({"claimed", "uncertain"})
            if (
                not history
                or history[-1].kind not in states
                or (unclaimed_only and history[-1].kind != "intent")
                or self._checkpoint(intent, history[0 if recover_attachment else -1])[0] is None
                or self._history(session, detach)
                or not snapshot.steps
                or snapshot.steps[-1].state != "started"
                or self.service._checkpoint(self.actor, snapshot)[0] is None
            ):
                fail(
                    "DELIVERY_ATTACHMENT_REQUIRED",
                    "A current acknowledged attachment and started gate are required.",
                )
            origin = self.service._entries(session, snapshot.intent.owner.task_id, self.journal_id)[
                0
            ]
            if (
                intent.registration.journal_digest != origin.entry_digest
                or capsule.journal_digest != origin.entry_digest
                or capsule.execution_plan != snapshot.intent.plan
            ):
                fail("DELIVERY_JOURNAL_CHANGED", "Original validation source changed.")
            step = snapshot.steps[-1]
            selected = next(
                (
                    item
                    for item in describe_invocations(snapshot.intent.plan)
                    if item.gate == step.gate
                ),
                None,
            )
            if selected is None or selected.gate == "repository_integrity":
                fail("GUEST_COMMAND_UNAVAILABLE", "Guest gate required.")
            verify_capsule(
                capsule,
                snapshot.intent.plan,
                owner=snapshot.intent.owner,
                journal_digest=origin.entry_digest,
                native_inventory_digest=capsule.inventory_digest,
            )
            yield session, snapshot, step, selected

    @staticmethod
    def detach_intent(attachment):
        fields = attachment.model_dump(mode="json", exclude={"effect_id"})
        fields["operation"] = "detach_media"
        return NativeDeliveryIntent(effect_id="delivery-" + digest(fields)[:40], **fields)

    @pinned_delivery
    def authorize_media(self, attachment, operation):
        """Recheck durable authority immediately before and during native media I/O."""
        if attachment.operation != "attach_media" or operation not in {
            "attach_media",
            "detach_media",
            "inspect_media",
        }:
            fail("DELIVERY_AUTHORITY_CHANGED", "Original source attachment required.")
        detach = self.detach_intent(attachment)
        with self.service.repository.leases._write() as session:
            self._fence(session, attachment, advancing=operation == "attach_media")
            attach_history = self._history(session, attachment)
            detach_history = self._history(session, detach)
            if operation == "inspect_media":
                intent, history = (
                    (detach, detach_history)
                    if detach_history
                    else (
                        attachment,
                        attach_history,
                    )
                )
                if len(history) >= 2 and self._checkpoint(intent, history[0])[0] is not None:
                    return
            else:
                intent, history = (
                    (attachment, attach_history)
                    if operation == "attach_media"
                    else (detach, detach_history)
                )
                if (
                    history
                    and history[-1].kind == "claimed"
                    and self._checkpoint(intent, history[-1])[0] is not None
                    and (
                        (operation == "attach_media" and not detach_history)
                        or (
                            operation == "detach_media"
                            and attach_history
                            and attach_history[-1].kind in {"observed", "reconciled"}
                            and self._checkpoint(attachment, attach_history[-1])[0] is not None
                        )
                    )
                ):
                    return
        fail("DELIVERY_CLAIM_REQUIRED", "Native media operation needs its original durable claim.")

    @pinned_delivery
    def detachment_state(self, attachment, *, expected_snapshot=None):
        """Resolve the recovery action from the original durable media history."""
        if attachment.operation != "attach_media":
            fail("DELIVERY_AUTHORITY_CHANGED", "Original source attachment required.")
        detach = self.detach_intent(attachment)
        with self.service.repository.leases._write() as session:
            _, snapshot = self._fence(session, attachment)
            if expected_snapshot is not None and snapshot != expected_snapshot:
                fail("DELIVERY_JOURNAL_CHANGED", "Measured validation checkpoint changed.")
            attached = self._history(session, attachment)
            if (
                not attached
                or attached[-1].kind not in {"observed", "reconciled"}
                or self._checkpoint(attachment, attached[-1])[0] is None
            ):
                fail("DELIVERY_ATTACHMENT_REQUIRED", "Acknowledged source attachment required.")
            history = self._history(session, detach)
            if not history or history[-1].kind == "intent":
                return "unclaimed"
            if (
                history[-1].kind in {"observed", "reconciled"}
                and self._checkpoint(detach, history[-1])[0] is not None
            ):
                return "settled"
            return "inspect"

    def require_detached(self, attachment):
        """Check the acknowledged, observed removal of this exact source medium."""
        if self.detachment_state(attachment) != "settled":
            fail("DELIVERY_RECONCILIATION_REQUIRED", "Source detachment has not settled.")

    @pinned_delivery
    def preboot_files(
        self,
        intent,
        capsule,
        *,
        provisioning,
        enrollment_id,
        command_key_id,
        observation_key_id,
        authority_check,
        expected_snapshot_digest=None,
        unclaimed_only=False,
    ):
        """Return the assignment before attachment so the service disk can be sealed."""
        import json

        from pydantic import TypeAdapter

        from app.models.validation_execution import Identifier
        from app.validation_runner.guest_systemd import accounting_units
        from app.validation_runner.isolation import provisioning_digest

        authority_check()
        intent = NativeDeliveryIntent.model_validate(intent.model_dump(mode="json"))
        binding = intent.registration.binding
        if (
            provisioning_digest(provisioning) != binding.provisioning_digest
            or provisioning.backend != "hyper_v_vm"
            or not binding.vm_id.int
            or command_key_id == observation_key_id
        ):
            fail("GUEST_BOOT_UNAVAILABLE", "Original single-VM provisioning required.")
        names = TypeAdapter(Identifier)
        with self._started_scope(intent, capsule, preboot=True, unclaimed_only=unclaimed_only) as (
            _,
            snapshot,
            step,
            selected,
        ):
            if expected_snapshot_digest is not None and snapshot.digest != expected_snapshot_digest:
                fail("DELIVERY_JOURNAL_CHANGED", "Guest assignment checkpoint changed.")
            original = self._assignment_fields(
                intent, snapshot, step, selected, names.validate_python(enrollment_id)
            )
            original["owner"] = original["owner"].model_dump(mode="json")
            original["vm_id"] = str(binding.vm_id)
            payload = dict(
                preboot_binding=original,
                provisioning_digest=binding.provisioning_digest,
                image_digest=intent.image_digest,
                image_byte_count=intent.image_byte_count,
                command_key_id=names.validate_python(command_key_id),
                observation_key_id=names.validate_python(observation_key_id),
            )
            raw = json.dumps(
                payload, sort_keys=True, separators=(",", ":"), allow_nan=False
            ).encode("ascii")
            if len(raw) > 16384:
                fail("GUEST_BOOT_UNAVAILABLE", "Oversized assignment.")
            units = accounting_units(
                snapshot.intent.owner, step.command_run_id, selected, provisioning.limits
            )
        authority_check()
        return raw, units

    def preboot_bundle(
        self,
        intent,
        capsule,
        *,
        profile,
        enrollment_id,
        command_key_id,
        observation_key_id,
        authority_check,
        expected_snapshot_digest=None,
        unclaimed_only=False,
    ):
        """Serialize the exact assigned guest configuration without credential bytes."""
        import json

        from app.validation_runner.guest_backend import PublicationProfile

        if type(profile) is not PublicationProfile:
            fail("GUEST_BOOT_UNAVAILABLE", "A trusted guest publication profile is required.")
        profile = PublicationProfile.model_validate(profile.model_dump(mode="json"))
        assignment, units = self.preboot_files(
            intent,
            capsule,
            provisioning=profile.provisioning,
            enrollment_id=enrollment_id,
            command_key_id=command_key_id,
            observation_key_id=observation_key_id,
            authority_check=authority_check,
            expected_snapshot_digest=expected_snapshot_digest,
            unclaimed_only=unclaimed_only,
        )
        raw = json.dumps(
            {
                "assignment": json.loads(assignment),
                "profile": profile.model_dump(mode="json"),
                "units": {name: content.decode("ascii") for name, content in units.items()},
            },
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
            allow_nan=False,
        ).encode("ascii")
        if len(raw) > 131072:
            fail("GUEST_BOOT_UNAVAILABLE", "Oversized guest preparation bundle.")
        authority_check()
        return raw

    def _assignment_fields(self, intent, snapshot, step, selected, enrollment_id):
        return dict(
            enrollment_id=enrollment_id,
            vm_id=intent.registration.binding.vm_id,
            owner=snapshot.intent.owner,
            journal_id=self.journal_id,
            started_digest=snapshot.digest,
            capsule_digest=intent.capsule_digest,
            execution_plan_hash=intent.execution_plan_hash,
            command_run_id=step.command_run_id,
            gate=step.gate,
            invocation_digest=selected.invocation_digest,
        )

    @pinned_delivery
    def started_guest_binding(self, intent, capsule, *, enrollment_id, boot_id, boundary_check):
        """Bind an acknowledged step to a separately authenticated live boot."""
        from app.models.guest_observation import GuestCommandBinding
        from app.validation_runner.guest_command import verify_binding

        intent = NativeDeliveryIntent.model_validate(intent.model_dump(mode="json"))
        with self._started_scope(intent, capsule) as (_, snapshot, step, selected):
            binding = GuestCommandBinding(
                boot_id=boot_id,
                **self._assignment_fields(intent, snapshot, step, selected, enrollment_id),
            )
            if not binding.boot_id.int or not binding.vm_id.int:
                fail("GUEST_COMMAND_UNAVAILABLE", "Concrete VM and boot identity required.")
            verify_binding(binding, snapshot.intent.plan, capsule)
            boundary_check(binding)
            return binding

    def exchange_started_gate(
        self,
        intent,
        capsule,
        *,
        boot_fence,
        boot_claim,
        cutoff,
        boot_key_provider,
        boundary_check,
        authority_check,
        command_key_id,
        command_key_provider,
        observation_key_id,
        collector,
    ):
        """Protected controller only. A failed exchange needs containment/reconciliation."""
        from app.validation_journal.guest_boot import GuestBootFence
        from app.validation_journal.guest_cutoff import CutoffClient
        from app.validation_runner.guest_boot_proof import authenticate_boot
        from app.validation_runner.guest_channel import NativeGuestObservationChannel
        from app.validation_runner.guest_command import NativeGuestCommandChannel
        from app.validation_runner.guest_evidence import GuestEvidenceCollector

        if (
            type(cutoff) is not CutoffClient
            or type(boot_fence) is not GuestBootFence
            or boot_fence.delivery is not self
        ):
            fail("GUEST_BOOT_UNAVAILABLE", "Original protected boot fence required.")

        def live():
            authority_check()
            cutoff.check(boot_claim)

        def current_boot():
            live()
            boot_fence.require_current(intent, capsule, boot_claim)
            return boot_claim.deadline

        current_boot()
        enrollment_id = boot_claim.enrollment_id
        if (
            type(collector) is not GuestEvidenceCollector
            or set(collector.keys) != {(enrollment_id, observation_key_id)}
            or len({command_key_id, observation_key_id, collector.key_id}) != 3
        ):
            fail("GUEST_COMMAND_UNAVAILABLE", "Independent enrolled keys required.")
        proof_key = boot_key_provider()
        if (
            type(proof_key) is not bytes
            or len(proof_key) != 32
            or not any(proof_key)
            or proof_key
            in (
                command_key_provider(),
                collector.keys[(enrollment_id, observation_key_id)],
                collector.key_provider(),
            )
        ):
            fail("GUEST_BOOT_UNAVAILABLE", "Distinct boot credentials required.")
        proven = authenticate_boot(proof_key, boot_claim, live)
        binding = self.started_guest_binding(
            intent,
            capsule,
            enrollment_id=enrollment_id,
            boot_id=proven.boot_id,
            boundary_check=boundary_check,
        )
        if proven != binding:
            fail("GUEST_BOOT_UNAVAILABLE", "Boot assignment differs from approved journal.")

        def require_binding(current):
            if current != binding:
                fail("GUEST_COMMAND_UNAVAILABLE", "Guest assignment changed.")

        def boundary(current):
            require_binding(current)
            # This also runs inside the dispatch write lock. Never wait for
            # a peer which must acquire that same lock here. The transport
            # checks the independent cutoff before and throughout I/O.
            authority_check()
            boundary_check(current)

        def key():
            boundary(binding)
            secret = command_key_provider()
            observation = collector.keys[(binding.enrollment_id, observation_key_id)]
            receipt = collector.key_provider()
            if (
                any(
                    type(k) is not bytes or len(k) != 32 or not any(k)
                    for k in (secret, observation)
                )
                or type(receipt) is not bytes
                or not 32 <= len(receipt) <= 64
                or not any(receipt)
                or len({secret, observation, receipt, proof_key}) != 4
                or boot_key_provider() != proof_key
            ):
                fail("GUEST_COMMAND_UNAVAILABLE", "Independent protected credentials required.")
            boundary(binding)
            return secret

        context = (self.actor, self.workspace_id, self.request, self.journal_id)
        command = self.service.dispatch_guest_command(
            *context,
            # The journal checks the full live boot, authority and hardware
            # around transmission. The channel challenges the independent
            # watchdog during framing and requires the exact binding.
            channel=NativeGuestCommandChannel(authority_check=live, boundary_check=require_binding),
            binding=binding,
            capsule=capsule,
            key_id=command_key_id,
            key_provider=key,
            boundary_check=boundary,
            current_boot=current_boot,
        )
        boundary(binding)
        if command.execution_deadline is None or command.binding != binding:
            fail("GUEST_COMMAND_UNAVAILABLE", "Dispatch identity or deadline changed.")
        channel = NativeGuestObservationChannel(
            authority_check=live,
            boundary_check=boundary,
            execution_deadline=command.execution_deadline,
        )
        return self.service.receive_guest_observation(
            *context,
            channel=channel,
            collector=collector,
            binding=binding,
            capsule=capsule,
        )

    @pinned_delivery
    def claim(self, intent):
        self.require_acknowledged(intent)
        with self.service.repository.leases._write() as session:
            self._fence(session, intent, advancing=intent.operation == "attach_media")
            history = self._history(session, intent)
            if history[-1].kind != "intent":
                fail(
                    "DELIVERY_RECONCILIATION_REQUIRED",
                    "Claimed delivery must be observed, never replayed.",
                )
            self._append(session, intent, "claimed")
        self.service.repository.leases.repository.refresh_event_cursor()
        self._acknowledge(intent)

    @pinned_delivery
    def complete(self, intent, observation):
        from app.validation_runner.media import verify_media_observation

        verify_media_observation(
            observation,
            intent.registration.binding,
            "attached" if intent.operation == "attach_media" else "detached",
            intent.image_digest,
            intent.image_byte_count,
        )
        with self.service.repository.leases._write() as session:
            self._fence(session, intent)
            if self._history(session, intent)[-1].kind != "claimed":
                fail("DELIVERY_RECONCILIATION_REQUIRED", "Native delivery needs its exact claim.")
            self._append(session, intent, "observed", observation_digest=digest(observation))
        self.service.repository.leases.repository.refresh_event_cursor()
        self._acknowledge(intent)

    def uncertain(self, intent):
        # If lease/permission loss prevents appending, the persisted claim already
        # means uncertain and remains unreplayable. Never hide the original error.
        def record():
            with self.service.repository.leases._write() as session:
                self._fence(session, intent)
                if self._history(session, intent)[-1].kind == "claimed":
                    self._append(session, intent, "uncertain")
            self.service.repository.leases.repository.refresh_event_cursor()

        try:
            self.with_source(record)
        except Exception:
            return False
        return True

    @pinned_delivery
    def require_reconcilable(self, intent):
        """Allow observation of an original claim, never replay or fresh adoption."""
        intent = NativeDeliveryIntent.model_validate(intent.model_dump(mode="json"))
        with self.service.repository.leases._write() as session:
            self._fence(session, intent)
            history = self._history(session, intent)
            if not history or history[-1].kind == "intent":
                fail("DELIVERY_CLAIM_REQUIRED", "Recovery requires an original durable claim.")
            if self._checkpoint(intent, history[0])[0] is None:
                fail("DELIVERY_CHECKPOINT_REQUIRED", "Original intent acknowledgment is missing.")

    @pinned_delivery
    def reconcile(self, intent, observation):
        """Persist freshly verified native configuration after lost acknowledgment.

        Requires original live execution authority. Expired or stopped runs need
        separately authorized maintenance containment, not authority resurrection.
        This transition never establishes command execution or frees capacity.
        """
        from app.validation_runner.media import verify_media_observation

        self.require_reconcilable(intent)
        verify_media_observation(
            observation,
            intent.registration.binding,
            "attached" if intent.operation == "attach_media" else "detached",
            intent.image_digest,
            intent.image_byte_count,
        )
        observation_digest = digest(observation)
        with self.service.repository.leases._write() as session:
            self._fence(session, intent)
            history = self._history(session, intent)
            last = history[-1]
            if last.kind in {"claimed", "uncertain"}:
                self._append(session, intent, "reconciled", observation_digest=observation_digest)
            elif last.kind not in {"observed", "reconciled"} or (
                last.observation_digest != observation_digest
            ):
                fail("DELIVERY_OBSERVATION_CHANGED", "Native configuration differs from history.")
        self.service.repository.leases.repository.refresh_event_cursor()
        self._acknowledge(intent)
