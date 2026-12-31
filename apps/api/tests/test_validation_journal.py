"""Native ownership, append-only journal and conservative crash recovery tests."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from app.agent_runtime.errors import RuntimePermissionDeniedError
from app.core.errors import DomainError
from app.db.models import AuditEventRow, OutboxEventRow, SystemStateRow, TaskLeaseRow
from app.development_validation.evidence import ReceiptVerifier
from app.models.agent_runtime import BeginAttemptCommand, StartAttemptCommand
from app.models.identity import AssignPermissionRequest
from app.models.validation_journal import JournalRequest
from app.validation_journal.service import ValidationJournalService
from tests.agent_runtime_testkit import ts
from tests.guest_evidence_testkit import frame_pair
from tests.test_operational_authorization import candidate as source_verifier  # noqa: F401
from tests.test_validation_evidence import KEY, receipt, state

pytest_plugins = ["tests.test_self_build_workspaces"]


@pytest.fixture(autouse=True)
def native_validation_clock(monkeypatch, request):
    from tests import agent_runtime_testkit, test_self_build_workspaces

    # Persist original native run/event contracts at a coherent current test clock.
    # Do not rewrite snapshots or weaken the append-only execution-ledger checks.
    monkeypatch.setattr(
        agent_runtime_testkit, "BASE_TIME", datetime.now(UTC) - timedelta(seconds=10)
    )
    seconds = getattr(request, "param", 3600)
    if seconds != 3600:
        make_spec = test_self_build_workspaces.make_spec

        def specification(**kwargs):
            return make_spec(**kwargs).model_copy(update={"deadline": ts(seconds)})

        monkeypatch.setattr(test_self_build_workspaces, "make_spec", specification)


def test_slow_boundary_cannot_claim_an_expired_command(authenticated_guest_journal, monkeypatch):
    from app.validation_journal import guest_command
    from app.validation_runner.guest_command import NativeGuestCommandChannel

    app, actor, service, workspace_id, request, snapshot, capsule, binding, _, _ = (
        authenticated_guest_journal
    )
    expired = False
    entered = False

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.now(tz) + (timedelta(days=1) if expired else timedelta(0))

    seal = guest_command.seal_command

    def sealed(*args, **kwargs):
        nonlocal entered
        result = seal(*args, **kwargs)
        entered = True
        return result

    def boundary(expected):
        nonlocal expired
        if entered:
            expired = True

    monkeypatch.setattr(guest_command, "datetime", Clock)
    monkeypatch.setattr(guest_command, "seal_command", sealed)
    channel = NativeGuestCommandChannel(authority_check=lambda: None, boundary_check=boundary)
    monkeypatch.setattr(channel, "send", lambda *a, **k: pytest.fail("expired dispatch"))
    with pytest.raises(DomainError):
        service.dispatch_guest_command(
            actor,
            workspace_id,
            request,
            snapshot.intent.journal_id,
            channel=channel,
            binding=binding,
            capsule=capsule,
            key_id="host-command",
            key_provider=lambda: b"h" * 32,
            boundary_check=boundary,
        )
    assert expired
    with service.repository.sessions() as session:
        for model in (AuditEventRow, OutboxEventRow):
            assert not session.scalar(
                select(model).where(
                    model.event_type == "development_validation.guest_command_dispatch"
                )
            )


@pytest.mark.parametrize("remaining", [-1, 8])
def test_gate_deadline_cannot_be_rebased_by_fresh_authority(authenticated_guest_journal, remaining):
    from app.models.guest_observation import GuestCommandBinding
    from app.validation_journal.guest_command import _native_deadline

    app, actor, service, _, request, snapshot, _, binding, _, _ = authenticated_guest_journal
    expected = GuestCommandBinding.model_validate(binding)
    selected = next(c for c in snapshot.intent.plan.commands if c.gate == expected.gate)
    now = datetime.now(UTC)
    end = now + timedelta(seconds=remaining)
    aged = snapshot.model_copy(
        update={"updated_at": end - timedelta(seconds=selected.timeout_seconds)}
    )
    with app.state.repository.session_factory.begin() as db:
        db.get(TaskLeaseRow, expected.owner.task_id).expires_at = now + timedelta(minutes=5)
        if remaining < 0:
            with pytest.raises(DomainError) as exc:
                _native_deadline(service, actor, request, expected, aged, db)
            assert exc.value.code == "GUEST_COMMAND_UNAVAILABLE"
        else:
            assert _native_deadline(service, actor, request, expected, aged, db) == end


@pytest.mark.parametrize("change", ["lease", "approval", "shorten", "renew"])
def test_dispatched_guest_deadline_uses_original_native_expirations(
    authenticated_guest_journal, monkeypatch, change
):
    from datetime import timedelta

    from app.validation_runner.guest_command import NativeGuestCommandChannel

    app, actor, service, workspace_id, request, snapshot, capsule, binding, _, _ = (
        authenticated_guest_journal
    )
    now = datetime.now(UTC)
    lease_end, approval_end = now + timedelta(seconds=30), now + timedelta(seconds=60)
    if change == "approval":
        approval_end = now + timedelta(seconds=10)
    with app.state.repository.session_factory.begin() as session:
        session.get(TaskLeaseRow, binding["owner"]["task_id"]).expires_at = lease_end
        event = session.get(AuditEventRow, request.approval_id)
        payload = dict(event.payload)
        payload["payload"] = {**payload["payload"], "expiresAt": approval_end.isoformat()}
        event.payload = payload
    messages = []
    channel = NativeGuestCommandChannel(
        authority_check=lambda: None, boundary_check=lambda checked: None
    )
    monkeypatch.setattr(channel, "send", lambda command, **kwargs: messages.append(command))

    def key():
        if change in {"shorten", "renew"}:
            with app.state.repository.session_factory.begin() as session:
                session.get(TaskLeaseRow, binding["owner"]["task_id"]).expires_at = now + timedelta(
                    seconds=2 if change == "shorten" else 90
                )
        return b"h" * 32

    def dispatch():
        return service.dispatch_guest_command(
            actor,
            workspace_id,
            request,
            snapshot.intent.journal_id,
            channel=channel,
            binding=binding,
            capsule=capsule,
            key_id="host-command",
            key_provider=key,
            boundary_check=lambda checked: None,
        )

    if change == "shorten":
        with pytest.raises(DomainError):
            dispatch()
        assert not messages
    else:
        command = dispatch()
        assert command.execution_deadline == min(lease_end, approval_end)
        assert command.expires_at <= command.execution_deadline
        assert len(messages) == 1


@pytest.mark.parametrize("native_validation_clock", [5, 90], indirect=True)
def test_original_run_deadline_caps_or_refuses_guest_execution(
    native_validation_clock, authenticated_guest_journal, monkeypatch
):
    from app.db.models import AgentRuntimeRunRow
    from app.repositories.task_leases import _utc
    from app.validation_runner.guest_command import NativeGuestCommandChannel

    app, actor, service, workspace_id, request, snapshot, capsule, binding, _, _ = (
        authenticated_guest_journal
    )
    messages = []
    channel = NativeGuestCommandChannel(
        authority_check=lambda: None, boundary_check=lambda checked: None
    )
    monkeypatch.setattr(channel, "send", lambda command, **kwargs: messages.append(command))
    with app.state.repository.session_factory.begin() as session:
        session.get(TaskLeaseRow, snapshot.intent.owner.task_id).expires_at = datetime.now(
            UTC
        ) + timedelta(seconds=200)
        end = _utc(session.get(AgentRuntimeRunRow, snapshot.intent.owner.runtime_run_id).deadline)

    def dispatch():
        return service.dispatch_guest_command(
            actor,
            workspace_id,
            request,
            snapshot.intent.journal_id,
            channel=channel,
            binding=binding,
            capsule=capsule,
            key_id="host-command",
            key_provider=lambda: b"h" * 32,
            boundary_check=lambda checked: None,
        )

    if end <= datetime.now(UTC):
        with pytest.raises(DomainError):
            dispatch()
        assert not messages
    else:
        assert dispatch().execution_deadline == end
        assert len(messages) == 1


def test_corrupt_dispatch_binding_cannot_hide_a_claim(authenticated_guest_journal, monkeypatch):
    from copy import deepcopy

    from app.validation_runner.guest_command import NativeGuestCommandChannel

    app, actor, service, workspace_id, request, snapshot, capsule, binding, _, _ = (
        authenticated_guest_journal
    )
    channel = NativeGuestCommandChannel(
        authority_check=lambda: None, boundary_check=lambda checked: None
    )
    calls = []
    monkeypatch.setattr(channel, "send", lambda command, **kwargs: calls.append(command))
    arguments = dict(
        channel=channel,
        binding=binding,
        capsule=capsule,
        key_id="host-command",
        key_provider=lambda: b"h" * 32,
        boundary_check=lambda checked: None,
    )
    service.dispatch_guest_command(
        actor, workspace_id, request, snapshot.intent.journal_id, **arguments
    )
    with app.state.repository.session_factory.begin() as session:
        row = session.scalar(
            select(AuditEventRow).where(
                AuditEventRow.event_type == "development_validation.guest_command_dispatch"
            )
        )
        changed = deepcopy(row.payload)
        changed["payload"]["command"]["binding"]["started_digest"] = "f" * 64
        changed["payload"]["command"]["binding"]["command_run_id"] = "other-command"
        row.payload = changed
    restarted = ValidationJournalService(
        app, state_reader=service.state_reader, receipt_verifier=service.verifier
    )
    with pytest.raises(DomainError):
        restarted.dispatch_guest_command(
            actor, workspace_id, request, snapshot.intent.journal_id, **arguments
        )
    assert len(calls) == 1


def test_competing_guest_dispatchers_claim_once(authenticated_guest_journal, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from app.validation_journal import guest_command
    from app.validation_runner.guest_command import NativeGuestCommandChannel

    _, actor, service, workspace_id, request, snapshot, capsule, binding, _, _ = (
        authenticated_guest_journal
    )
    barrier, calls = Barrier(2), []
    channel = NativeGuestCommandChannel(
        authority_check=lambda: None, boundary_check=lambda checked: None
    )

    signed = []
    sign = guest_command.seal_command

    def record_signing(*args, **kwargs):
        command = sign(*args, **kwargs)
        signed.append(command)
        return command

    monkeypatch.setattr(guest_command, "seal_command", record_signing)

    def key():
        barrier.wait(timeout=30)
        return b"h" * 32

    def send(command, *, authority_check):
        authority_check()
        calls.append(command)

    monkeypatch.setattr(channel, "send", send)

    def dispatch():
        try:
            service.dispatch_guest_command(
                actor,
                workspace_id,
                request,
                snapshot.intent.journal_id,
                channel=channel,
                binding=binding,
                capsule=capsule,
                key_id="host-command",
                key_provider=key,
                boundary_check=lambda checked: None,
            )
            return "sent"
        except DomainError as error:
            return error.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = pool.submit(dispatch), pool.submit(dispatch)
        assert sorted([first.result(timeout=60), second.result(timeout=60)]) == [
            "GUEST_COMMAND_ALREADY_CLAIMED",
            "sent",
        ]
    assert len(calls) == 1
    assert signed == calls


def test_guest_dispatch_rollback_does_not_publish_a_partial_claim(
    authenticated_guest_journal, monkeypatch
):
    from app.validation_runner.guest_command import NativeGuestCommandChannel

    app, actor, service, workspace_id, request, snapshot, capsule, binding, _, _ = (
        authenticated_guest_journal
    )
    channel = NativeGuestCommandChannel(
        authority_check=lambda: None, boundary_check=lambda checked: None
    )
    calls, emit = [], service._emit
    monkeypatch.setattr(channel, "send", lambda command, **kwargs: calls.append(command))

    def broken_emit(session, actor, task_id, kind, payload):
        emit(session, actor, task_id, kind, payload)
        if kind == "guest_command_dispatch":
            raise RuntimeError("lost transaction")

    monkeypatch.setattr(service, "_emit", broken_emit)
    arguments = dict(
        channel=channel,
        binding=binding,
        capsule=capsule,
        key_id="host-command",
        key_provider=lambda: b"h" * 32,
        boundary_check=lambda checked: None,
    )
    with pytest.raises(RuntimeError, match="lost transaction"):
        service.dispatch_guest_command(
            actor, workspace_id, request, snapshot.intent.journal_id, **arguments
        )
    with app.state.repository.session_factory() as session:
        assert (
            session.scalar(
                select(AuditEventRow).where(
                    AuditEventRow.event_type == "development_validation.guest_command_dispatch"
                )
            )
            is None
        )
        assert (
            session.scalar(
                select(OutboxEventRow).where(
                    OutboxEventRow.event_type == "development_validation.guest_command_dispatch"
                )
            )
            is None
        )
    assert not calls
    monkeypatch.setattr(service, "_emit", emit)
    service.dispatch_guest_command(
        actor, workspace_id, request, snapshot.intent.journal_id, **arguments
    )
    assert len(calls) == 1


@pytest.mark.parametrize("attack", ["none", "send_failure", "stop_before", "stop_during"])
def test_guest_command_dispatch_claim_survives_restart(
    authenticated_guest_journal, monkeypatch, attack
):
    from app.validation_runner.guest_command import NativeGuestCommandChannel

    app, actor, service, workspace_id, request, snapshot, capsule, binding, _, _ = (
        authenticated_guest_journal
    )
    channel = NativeGuestCommandChannel(
        authority_check=lambda: None, boundary_check=lambda checked: None
    )
    sent = []

    def stop():
        with app.state.repository.session_factory.begin() as session:
            session.get(SystemStateRow, 1).emergency_stop = True

    def send(message, *, authority_check):
        if attack == "stop_during":
            stop()
        authority_check()
        sent.append(message)
        if attack == "send_failure":
            raise OSError("uncertain send")

    monkeypatch.setattr(channel, "send", send)

    def dispatch(target):
        return target.dispatch_guest_command(
            actor,
            workspace_id,
            request,
            snapshot.intent.journal_id,
            channel=channel,
            binding=binding,
            capsule=capsule,
            key_id="host-command",
            key_provider=lambda: b"h" * 32,
            boundary_check=lambda checked: None,
        )

    if attack == "stop_before":
        stop()
    if attack == "none":
        dispatch(service)
    else:
        with pytest.raises((DomainError, OSError)):
            dispatch(service)
    restarted = ValidationJournalService(
        app, state_reader=service.state_reader, receipt_verifier=service.verifier
    )
    with pytest.raises(DomainError):
        dispatch(restarted)
    assert len(sent) == (1 if attack in {"none", "send_failure"} else 0)
    with app.state.repository.session_factory() as session:
        events = list(
            session.scalars(
                select(AuditEventRow).where(
                    AuditEventRow.event_type == "development_validation.guest_command_dispatch"
                )
            )
        )
        outbox = list(
            session.scalars(
                select(OutboxEventRow).where(
                    OutboxEventRow.event_type == "development_validation.guest_command_dispatch"
                )
            )
        )
        assert len(events) == len(outbox) == (0 if attack == "stop_before" else 1)


@pytest.mark.parametrize("from_media", [False, True])
def test_host_command_frame_to_guest_executor_to_native_receipt(
    authenticated_guest_journal, monkeypatch, tmp_path, from_media
):
    import socket

    from app.validation_runner import source_transfer
    from app.validation_runner.catalog import describe_invocations
    from app.validation_runner.guest_channel import encode_frame, receive_frame
    from app.validation_runner.guest_command import (
        NativeGuestCommandChannel,
        execute_command,
        execute_source_media_command,
    )
    from app.validation_runner.guest_systemd import ProtectedGuestExecutor
    from app.validation_runner.media import build_source_media
    from tests.guest_evidence_testkit import observations

    app, actor, service, workspace_id, request, snapshot, capsule, binding, _, collector = (
        authenticated_guest_journal
    )
    plan, owner = snapshot.intent.plan, snapshot.intent.owner
    selected = next(i for i in describe_invocations(plan) if i.gate == binding["gate"])
    executor = object.__new__(ProtectedGuestExecutor)
    executor.guard = lambda: None
    executor.source = tmp_path / "operator-fixed-source"
    measured = []
    payload = source_transfer.freeze_payload(
        capsule,
        [(capsule.files[0].path, capsule.files[0].mode, b"value = 1\n")],
        authority_check=lambda: None,
    )
    medium = build_source_media(capsule, payload, authority_check=lambda: None)

    def imported(root, expected_capsule, expected_payload, *, authority_check):
        authority_check()
        assert (
            root == executor.source and expected_capsule == capsule and expected_payload == payload
        )

    monkeypatch.setattr(source_transfer, "ensure_linux_guest_source", imported)

    def native_execute(*args, **kwargs):
        assert args == (plan, capsule, owner, binding["command_run_id"], selected.gate)
        assert kwargs["execution_deadline"] > datetime.now(UTC)
        assert not measured
        measured.append(True)
        return {"observations": observations(owner, binding["command_run_id"], selected)}

    monkeypatch.setattr(executor, "execute", native_execute)
    channel = NativeGuestCommandChannel(
        authority_check=lambda: None, boundary_check=lambda checked: None
    )
    result = []

    def send(command, *, authority_check):
        authority_check()
        first, second = frame_pair()
        with first, second:
            second.sendall(encode_frame(command.model_dump(mode="json")))
            second.shutdown(socket.SHUT_WR)
            raw = receive_frame(first, authority_check=authority_check)
        if from_media:
            result.append(
                execute_source_media_command(
                    raw,
                    medium,
                    executor=executor,
                    enrollment_id=binding["enrollment_id"],
                    vm_id=binding["vm_id"],
                    boot_id=binding["boot_id"],
                    host_keys={("fixture-enrollment", "host-command"): b"h" * 32},
                    authority_check=authority_check,
                    binding_check=lambda checked: None,
                    result_key_id="guest-key",
                    result_key_provider=lambda: b"g" * 32,
                )
            )
            return
        result.append(
            execute_command(
                raw,
                executor=executor,
                binding=binding,
                plan=plan,
                capsule=capsule,
                host_keys={("fixture-enrollment", "host-command"): b"h" * 32},
                authority_check=authority_check,
                binding_check=lambda checked: None,
                result_key_id="guest-key",
                result_key_provider=lambda: b"g" * 32,
            )
        )

    monkeypatch.setattr(channel, "send", send)
    service.dispatch_guest_command(
        actor,
        workspace_id,
        request,
        snapshot.intent.journal_id,
        channel=channel,
        binding=binding,
        capsule=capsule,
        key_id="host-command",
        key_provider=lambda: b"h" * 32,
        boundary_check=lambda checked: None,
    )
    assert (
        service.read(actor, workspace_id, snapshot.intent.journal_id).steps[-1].state == "started"
    )
    final = service.consume_guest_observation(
        actor,
        workspace_id,
        request,
        snapshot.intent.journal_id,
        collector=collector,
        binding=binding,
        capsule=capsule,
        observation=result[0],
    )
    assert len(measured) == 1
    assert final.steps[-1].state == "measured"
    assert final.steps[-1].receipt.measurement.native_observation_digest


def delivery_profile():
    from app.models.validation_isolation import IsolationProvisioning

    return IsolationProvisioning(
        backend="hyper_v_vm",
        image_digest="a" * 64,
        dependency_digest="b" * 64,
        collector_identity="collector",
        existing_image_license_confirmed=True,
        limits=dict(
            memory_bytes=2147483648,
            cpu_count=1,
            disk_bytes=1073741824,
            process_count=16,
            wall_seconds=60,
            output_bytes=1024,
        ),
    )


@pytest.fixture
def native_delivery_bundle(journal):
    return _delivery_bundle(journal)


def _delivery_bundle(journal, *, operating=False):
    from app.development_validation.planner import digest
    from app.models.hyper_v_control import HyperVBinding
    from app.models.validation_cleanup import (
        OwnedStorageEntry,
        StorageIdentity,
        StorageRegistration,
    )
    from app.models.validation_isolation import CapsuleFile
    from app.validation_journal.native_delivery import NativeDeliveryJournal
    from app.validation_runner.isolation import build_capsule

    app, actor, _, service, workspace_id, request = journal
    snapshot = service.prepare(actor, workspace_id, request)
    file = CapsuleFile(
        path="apps/api/app/example.py", mode="100644", content_digest="a" * 64, byte_count=1
    )
    if operating:
        (change,) = snapshot.intent.plan.code_state.changes
        file = CapsuleFile(
            path=change.path, mode=change.after_mode, content_digest=change.after_hash, byte_count=1
        )
    capsule = build_capsule(
        snapshot.intent.plan,
        owner=snapshot.intent.owner,
        journal_digest=snapshot.digest,
        native_inventory_digest=digest([file.model_dump(mode="json")]),
        files=[file],
        include_execution_plan=True,
    )
    registration = StorageRegistration(
        binding=HyperVBinding(
            host_identity="fixture-host",
            host_machine_guid="12345678-1234-1234-1234-123456789abd"
            if operating
            else "aaaaaaaa-1234-1234-1234-123456789abc",
            vm_id="12345678-1234-1234-1234-123456789abc",
            ownership_digest="c" * 64,
            provisioning_digest="5" * 64
            if operating
            else digest(delivery_profile().model_dump(mode="json")),
            capsule_digest=capsule.capsule_digest,
        ),
        owner=snapshot.intent.owner,
        journal_digest=snapshot.digest,
        dedicated_root_identity=StorageIdentity(volume_id=1, file_id=1),
        allocation_identity=StorageIdentity(volume_id=1, file_id=2),
        allocation_name="jarvis-validation-" + "a" * 32,
        service_sid="S-1-5-21-1-2-3-4567",
        entries=(
            OwnedStorageEntry(
                path="source.iso", kind="file", identity=StorageIdentity(volume_id=1, file_id=3)
            ),
        ),
    )

    def verify(checked, session):
        assert checked == registration

    effects = NativeDeliveryJournal(
        service,
        actor,
        workspace_id,
        request,
        snapshot.intent.journal_id,
        native_identity_verifier=verify,
    )
    return app, effects, registration, capsule, snapshot.intent.plan


@pytest.mark.parametrize("operating_source", ["hyperv"], indirect=True)
def test_native_delivery_holds_queued_measurement_through_commit(operating_source, monkeypatch):
    import sqlite3
    from contextlib import closing
    from types import SimpleNamespace

    from app.development_agent import native_validation

    delegated, actor, operator, workspace_id, approval, request, _ = operating_source
    service = delegated.journal
    decision = delegated.approve(actor, workspace_id, approval)
    request = request.model_copy(
        update={
            "approval_id": decision.approval_id,
            "expected_plan_hash": decision.plan.execution_plan_hash,
        }
    )
    app, delivery, registration, capsule, plan = _delivery_bundle(
        (service.app, actor, operator, service, workspace_id, request), operating=True
    )
    reader = native_validation.QueuedCommitStateReader(app)
    queue = SimpleNamespace(
        queue_id=approval.queue_id, validation_execution_plan_hash=plan.execution_plan_hash
    )
    monkeypatch.setattr(reader, "_binding", lambda row, session: (actor, None, queue, request))
    captures = []
    changed = False

    def capture(app, actor, workspace, command, *, finalize):
        # A second writer (for example emergency stop) must be able to
        # acquire the database while the native Git measurement is in progress.
        with closing(sqlite3.connect(app.state.engine.url.database, timeout=0)) as other:
            other.execute("BEGIN IMMEDIATE")
            other.rollback()
        captures.append(workspace)

        def guard(*, check_authority):
            assert not check_authority
            if changed:
                raise DomainError("TEST_SOURCE_CHANGED", "Source pin changed.", 409)

        return finalize(plan.code_state, None, (), guard)

    monkeypatch.setattr(native_validation, "capture", capture)
    service.state_reader = reader
    intent = delivery.prepare(registration, capsule, plan, "attach_media", "e" * 64, 4096)
    assert captures == [workspace_id]
    append = delivery._append

    def tamper(*args, **kwargs):
        nonlocal changed
        result = append(*args, **kwargs)
        changed = True
        return result

    with monkeypatch.context() as interrupted:
        interrupted.setattr(delivery, "_append", tamper)
        with pytest.raises(DomainError) as error:
            delivery.claim(intent)
        assert error.value.code == "TEST_SOURCE_CHANGED"
    with service.repository.sessions() as session:
        assert [entry.kind for entry in delivery._history(session, intent)] == ["intent"]
        for model in (AuditEventRow, OutboxEventRow):
            assert (
                len(
                    session.scalars(
                        select(model).where(
                            model.event_type == "development_validation.native_delivery"
                        )
                    ).all()
                )
                == 1
            )
    changed = False
    delivery.claim(intent)
    assert captures == [workspace_id] * 3
    with service.repository.sessions() as session:
        assert [entry.kind for entry in delivery._history(session, intent)] == ["intent", "claimed"]


def test_routine_deployment_waits_for_matching_native_detachment(native_delivery_bundle):
    from app.routine_deployment import _require_settled

    _, effects, registration, capsule, plan = native_delivery_bundle
    for action in ("attach_media", "detach_media"):
        intent = effects.prepare(registration, capsule, plan, action, "e" * 64, 65536)
        effects.claim(intent)
        with effects.service.repository.sessions() as session, pytest.raises(DomainError) as held:
            _require_settled(session)
        assert held.value.code == "ROUTINE_NATIVE_SETTLEMENT_REQUIRED"
        effects.complete(intent, delivery_observation(intent))
        with effects.service.repository.sessions() as session:
            if action == "attach_media":
                with pytest.raises(DomainError) as held:
                    _require_settled(session)
                assert held.value.code == "ROUTINE_NATIVE_SETTLEMENT_REQUIRED"
            else:
                _require_settled(session)


def test_native_delivery_durable_claim_blocks_restart_replay(native_delivery_bundle):
    _, effects, registration, capsule, plan = native_delivery_bundle
    intent = effects.prepare(registration, capsule, plan, "attach_media", "e" * 64, 65536)
    assert effects.prepare(registration, capsule, plan, "attach_media", "e" * 64, 65536) == intent
    effects.require_acknowledged(intent)
    effects.claim(intent)
    with pytest.raises(DomainError, match="never replayed"):
        effects.claim(intent)
    assert effects.uncertain(intent)
    with pytest.raises(DomainError):
        effects.claim(intent)


def test_native_transfer_keeps_original_intent_binding_after_journal_progress(
    native_delivery_bundle, monkeypatch, tmp_path
):
    from contextlib import nullcontext
    from types import SimpleNamespace as NS

    from app.models.validation_cleanup import RegisteredValidationVm
    from app.self_build.native_validation_state import NativeValidationStateReader
    from app.validation_runner import source_storage, source_transfer

    app, effects, registration, original, plan = native_delivery_bundle
    service, actor, workspace_id, request = (
        effects.service,
        effects.actor,
        effects.workspace_id,
        effects.request,
    )
    initial = service.read(actor, workspace_id, effects.journal_id)
    current = initial
    command = plan.commands[0]
    for kind in ("step_intent", "step_started"):
        current = service.advance(
            actor,
            workspace_id,
            request,
            effects.journal_id,
            expected_sequence=current.sequence,
            kind=kind,
            gate=command.gate,
            command_run_id="started-before-transfer",
        )
    native = NS(app=app, preparation=NS(workspace=service.workspace))
    reader = NativeValidationStateReader(native, lambda row, session: "original-native-command")
    owner = initial.intent.owner
    lineage = NS(
        actor_id=actor.actor_id,
        runtime_run_id=owner.runtime_run_id,
        attempt_id=owner.attempt_id,
        worker_id=owner.worker_id,
    )
    proposal = NS(lineage=lineage)
    preparation = NS(plan=NS(proposal=proposal))
    inventory = tuple(
        NS(
            path=file.path,
            identity=NS(mode=file.mode, sha256=file.content_digest, byte_count=file.byte_count),
        )
        for file in original.files
    )
    history = NS(
        current=NS(plan=NS(preparation=preparation)),
        source_snapshot=NS(current_inventory=inventory),
    )

    def capture(actor, workspace, command, *, finalize=None):
        return (
            plan.code_state
            if finalize is None
            else finalize(plan.code_state, history, None, lambda: None)
        )

    monkeypatch.setattr(reader, "capture", capture)
    service.state_reader = reader

    # Only the native byte-inspection boundary is stubbed here; the separate
    # disposable Git test covers it. Journal/delivery/checkpoints remain real.
    def exported(root, capsule, checked_plan, **kwargs):
        kwargs["authority_check"](root, capsule)
        return b"frozen-native-payload"

    monkeypatch.setattr(source_transfer, "export_snapshot", exported)
    transfer = source_transfer.NativeValidationTransfer(journal_service=service, reader=reader)
    from hashlib import sha256

    registration = registration.model_copy(
        update={
            "allocation_name": source_storage._allocation_name(current.digest),
            "service_sid": source_storage.ADMINISTRATORS,
        }
    )

    def verify_registration(expected, session):
        assert expected == registration

    effects.native_verifier = verify_registration
    registered = RegisteredValidationVm(registration=registration, journal_id=effects.journal_id)
    digest = sha256(b"fixture-image").hexdigest()
    size = len(b"fixture-image")
    staged_calls = []
    reopened = []
    monkeypatch.setattr(source_storage, "os", NS(name="nt"))
    monkeypatch.setattr(source_storage, "sys", NS(flags=NS(isolated=1)))
    monkeypatch.setattr(source_storage, "read_maintenance_enrollment", lambda *args: None)

    def medium(capsule, payload, *, authority_check):
        authority_check()
        assert capsule == original and capsule.journal_digest == initial.digest
        assert payload == b"frozen-native-payload"
        return b"fixture-image"

    def stage(
        storage, registry, binding, journal_id, capsule, image, sid, guard, *, started_digest
    ):
        guard()
        assert started_digest == current.digest
        assert (storage, registry) == (tmp_path / "storage", tmp_path / "registry")
        assert (binding, journal_id, image) == (
            registration.binding,
            effects.journal_id,
            b"fixture-image",
        )
        staged_calls.append(started_digest)
        return source_storage.StagedSource(registered, "f" * 64, capsule, digest, size)

    def pin(registry, digest):
        assert registry == tmp_path / "registry"
        if digest == "d" * 64:
            previous = registration.model_copy(
                update={"allocation_name": source_storage._allocation_name(initial.digest)}
            )
            return nullcontext(registered.model_copy(update={"registration": previous}))
        assert digest == "f" * 64
        return nullcontext(registered)

    def reopen(
        storage,
        candidate,
        capsule,
        execution_plan,
        *,
        image_digest,
        image_byte_count,
        authority_check,
    ):
        authority_check(storage, candidate, capsule, execution_plan)
        assert storage == tmp_path / "storage" and candidate == registration
        assert capsule == original and execution_plan == plan
        assert (image_digest, image_byte_count) == (digest, size)
        reopened.append(candidate.allocation_name)
        return nullcontext(storage / candidate.allocation_name / "source.iso")

    monkeypatch.setattr(source_storage, "build_source_media", medium)
    monkeypatch.setattr(source_storage, "_stage_files", stage)
    monkeypatch.setattr(source_storage, "pinned_storage_registration", pin)
    monkeypatch.setattr(source_storage, "pinned_source_media", reopen)

    def allocate(**kwargs):
        return source_storage.stage_native_source(
            transfer,
            actor,
            workspace_id,
            request,
            effects.journal_id,
            storage_root=tmp_path / "storage",
            registry_root=tmp_path / "registry",
            enrollment_digest="a" * 64,
            enrollment_id="fixture-test",
            binding=registration.binding,
            authority_check=lambda: None,
            **kwargs,
        )

    with pytest.raises(DomainError, match="requires reconciliation"):
        allocate(expected_snapshot_digest=initial.digest)
    assert staged_calls == []
    # The original forward admission may expire during an acknowledgement
    # inside allocation, even though the source and recovery authority remain live.
    with monkeypatch.context() as delayed:
        original_fence = service._fence
        acknowledge = service.acknowledge
        staging = False
        expired = False

        def late_ack(*args, **kwargs):
            nonlocal expired
            result = acknowledge(*args, **kwargs)
            if staging:
                expired = True
            return result

        def check(*args, **kwargs):
            if kwargs.get("advancing") and expired:
                raise DomainError("TEST_ADMISSION_EXPIRED", "Admission elapsed.", 409)
            return original_fence(*args, **kwargs)

        def slow_stage(*args, **kwargs):
            nonlocal staging
            staging = True
            return stage(*args, **kwargs)

        delayed.setattr(service, "_fence", check)
        delayed.setattr(service, "acknowledge", late_ack)
        delayed.setattr(source_storage, "_stage_files", slow_stage)
        with pytest.raises(DomainError) as error:
            allocate(expected_snapshot_digest=current.digest)
        assert error.value.code == "TEST_ADMISSION_EXPIRED"
        assert expired and not staged_calls
    staged, intent = allocate(expected_snapshot_digest=current.digest)
    assert allocate(
        resume_registration_digest=staged.registration_digest,
        expected_snapshot_digest=current.digest,
    ) == (staged, intent)
    with pytest.raises(DomainError, match="requires reconciliation"):
        allocate(resume_registration_digest="d" * 64)
    assert staged_calls == [current.digest]
    assert reopened == [registration.allocation_name]
    assert staged.registration == registered
    effects.require_acknowledged(intent)
    assert intent.capsule_digest == original.capsule_digest
    with pytest.raises(DomainError) as stale:
        effects.prepare(
            registration,
            original,
            plan,
            "attach_media",
            digest,
            size,
            expected_snapshot_digest=initial.digest,
        )
    assert stale.value.code == "DELIVERY_JOURNAL_CHANGED"
    with effects.service.repository.sessions() as session:
        assert [entry.kind for entry in effects._history(session, intent)] == ["intent"]


def test_native_delivery_real_checkpoint_and_outbox_unmeasured_observation(native_delivery_bundle):
    app, effects, registration, capsule, plan = native_delivery_bundle
    intent = effects.prepare(registration, capsule, plan, "attach_media", "e" * 64, 65536)
    effects.claim(intent)
    binding = registration.binding
    observation = dict(
        vmId=str(binding.vm_id),
        hostMachineGuid=str(binding.host_machine_guid),
        ownershipDigest=binding.ownership_digest,
        mediaDigest="e" * 64,
        mediaBytes=65536,
        mediaState="attached",
        commandOutcome="unmeasured",
        executionAuthorized=False,
    )
    forged = {**observation, "commandOutcome": "passed", "executionAuthorized": True}
    with pytest.raises(DomainError):
        effects.complete(intent, forged)
    with pytest.raises(DomainError):
        effects.complete(intent, {**observation, "vmId": "foreign"})
    effects.complete(intent, observation)
    effects.require_acknowledged(intent)
    with effects.service.repository.sessions() as session:
        history = effects._history(session, intent)
    assert [entry.kind for entry in history] == ["intent", "claimed", "observed"]
    assert effects._checkpoint(intent, history[-1])[0].resume_cursor == "3"
    with app.state.repository.session_factory() as session:
        audit = list(
            session.scalars(
                select(AuditEventRow).where(
                    AuditEventRow.event_type == "development_validation.native_delivery"
                )
            )
        )
        assert len(audit) == 3
        assert all(
            session.scalar(
                select(OutboxEventRow).where(
                    OutboxEventRow.event_type == row.event_type,
                    OutboxEventRow.sequence_number == row.sequence_number,
                )
            )
            is not None
            for row in audit
        )


def test_next_gate_reuses_started_step_and_checks_physical_settlement(
    native_delivery_bundle, monkeypatch
):
    _, effects, _, _, plan = native_delivery_bundle
    service, actor, workspace, request, journal_id = (
        effects.service,
        effects.actor,
        effects.workspace_id,
        effects.request,
        effects.journal_id,
    )
    started = service.begin_next_gate(actor, workspace, request, journal_id)
    assert service.begin_next_gate(actor, workspace, request, journal_id) == started
    step = started.steps[-1]
    assert step.state == "started" and step.gate == plan.commands[0].gate
    owner = started.intent.owner
    now = datetime.now(UTC)
    measured = service.advance(
        actor,
        workspace,
        request,
        journal_id,
        expected_sequence=started.sequence,
        kind="step_result",
        gate=step.gate,
        command_run_id=step.command_run_id,
        receipt=receipt(
            plan,
            plan.commands[0],
            task_id=owner.task_id,
            runtime_run_id=owner.runtime_run_id,
            attempt_id=owner.attempt_id,
            command_run_id=step.command_run_id,
            started_at=now,
            finished_at=now,
            resources={"wall_time_ms": 0},
        ),
    )
    assert step.gate != "repository_integrity"
    with pytest.raises(DomainError) as denied:
        service.begin_next_gate(actor, workspace, request, journal_id)
    assert denied.value.code == "VALIDATION_RECOVERY_REQUIRED"
    settled = []

    def reject_receipt(receipt):
        raise DomainError("TEST_RECEIPT_REJECTED", "Receipt verification failed.", 409)

    with monkeypatch.context() as patch:
        patch.setattr(service.verifier, "verify", reject_receipt)
        with pytest.raises(DomainError) as rejected:
            service.begin_next_gate(
                actor, workspace, request, journal_id, require_settled=settled.append
            )
        assert rejected.value.code == "TEST_RECEIPT_REJECTED"
        assert not settled
        assert service.read(actor, workspace, journal_id) == measured

    resumed = service.begin_next_gate(
        actor, workspace, request, journal_id, require_settled=settled.append
    )
    assert settled == [measured]
    assert resumed.steps[-1].state == "started"
    assert resumed.steps[-1].gate == plan.commands[1].gate


def test_native_delivery_source_change_cannot_claim_stale_intent(native_delivery_bundle):
    _, effects, registration, capsule, plan = native_delivery_bundle
    intent = effects.prepare(registration, capsule, plan, "attach_media", "e" * 64, 65536)
    reader = effects.service.state_reader
    effects.service.state_reader = lambda row, session: reader(row, session).model_copy(
        update={"head_sha": "f" * 40}
    )
    with pytest.raises(DomainError):
        effects.claim(intent)


def test_native_delivery_concurrent_claim_has_one_winner(native_delivery_bundle):
    from concurrent.futures import ThreadPoolExecutor

    _, effects, registration, capsule, plan = native_delivery_bundle
    intent = effects.prepare(registration, capsule, plan, "attach_media", "e" * 64, 65536)

    def claim():
        try:
            effects.claim(intent)
            return "claimed"
        except DomainError:
            return "denied"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: claim(), range(2)))
    assert sorted(results) == ["claimed", "denied"]


def test_native_delivery_claim_ack_loss_cannot_reexecute(native_delivery_bundle, monkeypatch):
    _, effects, registration, capsule, plan = native_delivery_bundle
    intent = effects.prepare(registration, capsule, plan, "attach_media", "e" * 64, 65536)
    acknowledge = effects._acknowledge
    monkeypatch.setattr(
        effects, "_acknowledge", lambda _: (_ for _ in ()).throw(OSError("ack lost"))
    )
    with pytest.raises(OSError):
        effects.claim(intent)
    monkeypatch.setattr(effects, "_acknowledge", acknowledge)
    effects.prepare(registration, capsule, plan, "attach_media", "e" * 64, 65536)
    with pytest.raises(DomainError):
        effects.claim(intent)
    with effects.service.repository.sessions() as session:
        assert [entry.kind for entry in effects._history(session, intent)] == ["intent", "claimed"]


def delivery_observation(intent):
    binding = intent.registration.binding
    return dict(
        vmId=str(binding.vm_id),
        hostMachineGuid=str(binding.host_machine_guid),
        ownershipDigest=binding.ownership_digest,
        mediaDigest=intent.image_digest,
        mediaBytes=intent.image_byte_count,
        mediaState="attached" if intent.operation == "attach_media" else "detached",
        commandOutcome="unmeasured",
        executionAuthorized=False,
    )


@pytest.mark.parametrize("operation", ["attach_media", "detach_media"])
@pytest.mark.parametrize("uncertain", [False, True])
def test_native_delivery_recovery_reconciles_once_without_reclaim(
    native_delivery_bundle, operation, uncertain
):
    _, effects, registration, capsule, plan = native_delivery_bundle
    intent = effects.prepare(registration, capsule, plan, operation, "e" * 64, 65536)
    with pytest.raises(DomainError, match="original durable claim"):
        effects.require_reconcilable(intent)
    effects.claim(intent)
    if uncertain:
        assert effects.uncertain(intent)
    observation = delivery_observation(intent)
    effects.reconcile(intent, observation)
    effects.reconcile(intent, observation)
    effects.require_acknowledged(intent)
    with effects.service.repository.sessions() as session:
        history = effects._history(session, intent)
        assert [entry.kind for entry in history] == (
            ["intent", "claimed", "uncertain", "reconciled"]
            if uncertain
            else ["intent", "claimed", "reconciled"]
        )
    with pytest.raises(DomainError):
        effects.claim(intent)


def test_native_delivery_recovery_retries_only_checkpoint_after_ack_loss(
    native_delivery_bundle, monkeypatch
):
    _, effects, registration, capsule, plan = native_delivery_bundle
    intent = effects.prepare(registration, capsule, plan, "attach_media", "e" * 64, 65536)
    effects.claim(intent)
    acknowledge = effects._acknowledge
    monkeypatch.setattr(
        effects, "_acknowledge", lambda _: (_ for _ in ()).throw(OSError("ack lost"))
    )
    with pytest.raises(OSError):
        effects.reconcile(intent, delivery_observation(intent))
    monkeypatch.setattr(effects, "_acknowledge", acknowledge)
    effects.reconcile(intent, delivery_observation(intent))
    effects.require_acknowledged(intent)
    with effects.service.repository.sessions() as session:
        assert [entry.kind for entry in effects._history(session, intent)] == [
            "intent",
            "claimed",
            "reconciled",
        ]


@pytest.mark.parametrize(
    "attack", ["state", "forged", "source", "identity", "stop", "lease", "approval"]
)
def test_native_delivery_recovery_rejects_changed_state_and_authority(
    native_delivery_bundle, attack
):
    app, effects, registration, capsule, plan = native_delivery_bundle
    intent = effects.prepare(registration, capsule, plan, "attach_media", "e" * 64, 65536)
    effects.claim(intent)
    observation = delivery_observation(intent)
    if attack == "state":
        observation["mediaState"] = "detached"
    elif attack == "forged":
        observation["commandOutcome"] = "passed"
        observation["executionAuthorized"] = True
    elif attack == "source":
        reader = effects.service.state_reader
        effects.service.state_reader = lambda row, session: reader(row, session).model_copy(
            update={"head_sha": "f" * 40}
        )
    elif attack == "identity":
        effects.native_verifier = lambda *_: (_ for _ in ()).throw(
            DomainError("ORIGINAL_IDENTITY_CHANGED", "Identity changed.", 409)
        )
    elif attack == "stop":
        with app.state.repository.session_factory.begin() as session:
            session.get(SystemStateRow, 1).emergency_stop = True
    else:
        field = "lease_token" if attack == "lease" else "approval_id"
        effects.request = effects.request.model_copy(update={field: "foreign"})
    with pytest.raises(DomainError):
        effects.reconcile(intent, observation)
    with effects.service.repository.sessions() as session:
        assert [entry.kind for entry in effects._history(session, intent)] == ["intent", "claimed"]


@pytest.mark.parametrize("native_state", ["attached", "detached"])
def test_native_media_restart_only_inspects_and_never_repeats_effect(
    native_delivery_bundle, tmp_path, monkeypatch, native_state
):
    from contextlib import contextmanager
    from types import SimpleNamespace

    from app.validation_runner import guest_registry, media

    _, effects, registration, capsule, plan = native_delivery_bundle
    intent = effects.prepare(registration, capsule, plan, "attach_media", "e" * 64, 65536)
    effects.claim(intent)
    calls = []
    path = tmp_path / registration.allocation_name / "source.iso"

    def guard(root, original, checked_capsule, checked_plan):
        assert (root, original, checked_capsule, checked_plan) == (
            tmp_path,
            registration,
            capsule,
            plan,
        )
        calls.append("authority")

    @contextmanager
    def pin(root, original, checked_capsule, checked_plan, **kwargs):
        assert kwargs["image_digest"] == intent.image_digest
        assert kwargs["image_byte_count"] == intent.image_byte_count
        kwargs["authority_check"](root, original, checked_capsule, checked_plan)
        try:
            yield path
        finally:
            calls.append("unpin")

    def invoke(binding, operation, *, media):
        assert binding == registration.binding
        assert operation == "inspect_media"
        assert media == (path, intent.image_digest, intent.image_byte_count)
        calls.append(operation)
        return {**delivery_observation(intent), "mediaState": native_state}

    @contextmanager
    def offline(root, digest, candidate, adapter, *, authority_check):
        assert candidate == registration
        authority_check()
        yield "fixture-enrollment"

    monkeypatch.setattr(media, "pinned_source_media", pin)
    monkeypatch.setattr(guest_registry, "pinned_offline_vm", offline)
    delivery = media.NativeMediaDelivery(
        SimpleNamespace(transport=SimpleNamespace(invoke=invoke)),
        root=tmp_path,
        authority_check=guard,
        durable_effect=effects,
    )

    def forbidden(*args, **kwargs):
        pytest.fail("An interrupted attachment was mutated")

    monkeypatch.setattr(delivery, "attach", forbidden)
    monkeypatch.setattr(delivery, "detach", forbidden)

    def guard_attachment_recovery(original):
        assert original == intent

    def recover():
        return guest_registry.enrolled_source_session(
            tmp_path,
            "f" * 64,
            delivery,
            registration,
            capsule,
            plan,
            image_digest=intent.image_digest,
            image_byte_count=intent.image_byte_count,
            authority_check=lambda: None,
            attachment_recovery_guard=guard_attachment_recovery,
        )

    if native_state == "attached":
        # The recovered custody path reaches the gate without a second attach.
        # Simulate a subsequent gate failure so custody retains the medium.
        with pytest.raises(RuntimeError, match="gate failed"), recover() as (enrollment, restored):
            assert enrollment == "fixture-enrollment" and restored == intent
            with effects.service.repository.sessions() as session:
                assert effects._history(session, intent)[-1].kind == "reconciled"
            raise RuntimeError("gate failed")
    else:
        with pytest.raises(DomainError), recover():
            pytest.fail("Gate entered with media missing")
    assert calls.count("inspect_media") == 1
    assert "unpin" in calls
    with effects.service.repository.sessions() as session:
        assert effects._history(session, intent)[-1].kind == (
            "reconciled" if native_state == "attached" else "claimed"
        )


@pytest.fixture
def journal(workspace):
    app, actor, workspace_service, reserve_request, _, _ = workspace
    reserved = workspace_service.reserve(actor, reserve_request)
    runtime = app.state.agent_runtime_service
    current = runtime.read_run_authorized("run-1", actor)
    beginning = runtime.handle_authorized(
        BeginAttemptCommand(
            run_id="run-1",
            command_id="begin-validation",
            expected_run_version=current.version,
            timestamp=ts(3),
            executor_reference=reserve_request.worker_id,
        ),
        actor,
    )
    runtime.handle_authorized(
        StartAttemptCommand(
            run_id="run-1",
            command_id="start-validation",
            expected_run_version=beginning.snapshot.version,
            timestamp=ts(4),
            attempt_id=beginning.snapshot.active_attempt_id,
        ),
        actor,
    )
    operator = app.state.remote_control_service.access.authenticate(
        "Bearer " + "x" * 48, secure_transport=True
    )
    service = ValidationJournalService(
        app,
        state_reader=lambda row, session: state().model_copy(
            update={"base_sha": row.plan_json["base_sha"]}
        ),
        receipt_verifier=ReceiptVerifier({("fixture", "key-1"): KEY}),
    )
    plan = service.preview(actor, reserved.workspace_id)
    approval = service.approve(operator, reserved.workspace_id, plan.execution_plan_hash)
    request = JournalRequest(
        expected_plan_hash=plan.execution_plan_hash,
        approval_id=approval.approval_id,
        worker_id=reserve_request.worker_id,
        lease_token=reserve_request.lease_token,
    )
    return app, actor, operator, service, reserved.workspace_id, request


def entries(app):
    with app.state.repository.session_factory() as session:
        return list(
            session.scalars(
                select(AuditEventRow)
                .where(AuditEventRow.event_type == "development_validation.journal_entry")
                .order_by(AuditEventRow.sequence_number)
            )
        )


@pytest.fixture
def operating_source(journal, request):
    from app.development_validation.evidence import build_execution_plan
    from app.models.development_validation import FileChange
    from app.models.operational_authorization import (
        ApproveOperatingSourceValidation,
        OperatingHyperVLimits,
        RuntimeGrantIntent,
        RuntimeGrantLimits,
        RuntimeGrantRequest,
        SourceValidationLimits,
    )
    from app.operating_source_validation import OperatingSourceValidation
    from tests.test_operational_authorization import (
        policy_request,
        signed_readback,
    )

    app, actor, operator, service, workspace_id, journal_request = journal
    # Reuse the equipment and immutable pins of the independent-verifier fixture.
    trust = request.getfixturevalue("source_verifier")
    read_native = service.state_reader
    change = FileChange(
        path="docs/example.md",
        before_hash="1" * 64,
        after_hash="2" * 64,
        before_mode="100644",
        after_mode="100644",
    )
    service.state_reader = lambda row, session: read_native(row, session).model_copy(
        update={"changes": (change,)}
    )
    service.state_reader.queue_id = "b" * 64

    def read_for_queue(row, session, queue_id, *, dispatch_id=None, committed_head=False):
        if queue_id != service.state_reader.queue_id:
            raise DomainError("VALIDATION_QUEUE_CHANGED", "Native queue changed.", 409)
        measured = service.state_reader(row, session)
        if committed_head:
            committed = getattr(service.state_reader, "committed", None)
            if committed is None:
                raise DomainError(
                    "VALIDATION_COMMIT_PENDING", "Native commit awaits checkpoint.", 409
                )
            measured = measured.model_copy(update={"head_sha": committed})
        return measured, build_execution_plan(measured, boundary="publication").execution_plan_hash

    service.state_reader.read_for_queue = read_for_queue
    plan = service.preview(actor, workspace_id)
    policy = trust.policy.model_copy(
        update={
            "runtime_grants": RuntimeGrantLimits(lifetime_seconds=90, maximum_renewals=1),
            "source_validation": SourceValidationLimits(
                allowed_paths=(change.path,),
                allowed_gates=tuple(g.gate for g in plan.validation.gates),
                validation_policy_sha256=plan.validation.policy_digest,
                lifetime_seconds=120,
            ),
        }
    )
    if getattr(request, "param", None) == "hyperv":
        from hashlib import sha256

        artifacts = trust.trust.approved_artifacts.model_copy(
            update={
                "host_id": sha256(b"12345678-1234-1234-1234-123456789abd").hexdigest(),
            }
        )
        trust.trust = trust.trust.model_copy(update={"approved_artifacts": artifacts})
        app.state.settings.operating_verifier_trust_json = trust.trust.model_dump_json()
        from app.self_build.policy import digest

        policy = policy.model_copy(
            update={
                "artifacts": artifacts,
                "verifier_trust_sha256": digest(trust.trust.model_dump(mode="json")),
                "hyper_v": OperatingHyperVLimits(
                    vm_id="12345678-1234-1234-1234-123456789abc",
                    provisioning_sha256="5" * 64,
                    source_image_max_bytes=4096,
                ),
            }
        )
    approved = trust.authorization.approve(operator, policy_request(policy))
    readback = trust.authorization.accept_readback(operator, signed_readback(trust, approved))
    intent = RuntimeGrantIntent(
        **trust.reservation.model_dump(exclude={"approval_id"}),
        policy_id=approved.policy_id,
        receipt_id=readback.receipt_id,
    )
    grants = app.state.operating_runtime_grants
    grant_request = RuntimeGrantRequest(
        **intent.model_dump(),
        expected_grant_plan_sha256=grants.preview(actor, intent).plan_sha256,
    )
    grant = grants.issue(actor, grant_request)
    approval = ApproveOperatingSourceValidation(
        **intent.model_dump(),
        grant_id=grant.grant_id,
        queue_id="b" * 64,
        expected_execution_plan_hash=plan.execution_plan_hash,
    )
    return (
        OperatingSourceValidation(service),
        actor,
        operator,
        workspace_id,
        approval,
        journal_request,
        grant_request,
    )


@pytest.mark.parametrize("operating_source", ["hyperv"], indirect=True)
def test_operating_hyperv_scope_pins_host_enrollment_vm_limits_and_source(operating_source):
    from uuid import UUID

    from app.models.hyper_v_control import HyperVBinding
    from app.operating_hyperv import require_operating_hyperv

    delegated, actor, _, workspace_id, approval, request, _ = operating_source
    journal = delegated.journal
    decision = delegated.approve(actor, workspace_id, approval)
    protected = request.model_copy(
        update={
            "approval_id": decision.approval_id,
            "expected_plan_hash": decision.plan.execution_plan_hash,
        }
    )
    binding = HyperVBinding(
        host_identity="host-1",
        host_machine_guid="12345678-1234-1234-1234-123456789abd",
        vm_id="12345678-1234-1234-1234-123456789abc",
        ownership_digest="a" * 64,
        provisioning_digest="5" * 64,
        capsule_digest="b" * 64,
    )
    with journal.repository.leases._write() as session:
        journal._fence(actor, workspace_id, protected, session)
        require_operating_hyperv(
            journal,
            session,
            protected,
            binding,
            enrollment_sha256="b" * 64,
            image_byte_count=4096,
        )
        for change in (
            {"host_machine_guid": UUID("12345678-1234-1234-1234-123456789aba")},
            {"vm_id": UUID("12345678-1234-1234-1234-123456789abe")},
            {"provisioning_digest": "9" * 64},
        ):
            with pytest.raises(DomainError) as denied:
                require_operating_hyperv(
                    journal, session, protected, binding.model_copy(update=change)
                )
            assert denied.value.code == "OPERATING_HYPERV_SCOPE_DENIED"
        for changed_limit in ({"enrollment_sha256": "9" * 64}, {"image_byte_count": 4097}):
            with pytest.raises(DomainError) as denied:
                require_operating_hyperv(journal, session, protected, binding, **changed_limit)
            assert denied.value.code == "OPERATING_HYPERV_SCOPE_DENIED"


def test_operating_source_requires_a_distinct_committed_head_decision(operating_source):
    from app.development_validation.evidence import build_execution_plan

    delegated, actor, _, workspace_id, approval, _, _ = operating_source
    parent = delegated.approve(actor, workspace_id, approval)
    changed = parent.plan.code_state.model_copy(update={"head_sha": "4" * 40})
    expected = build_execution_plan(changed, boundary="publication")
    next_approval = approval.model_copy(
        update={
            "committed_head": True,
            "expected_execution_plan_hash": expected.execution_plan_hash,
        }
    )
    with pytest.raises(DomainError) as pending:
        delegated.approve(actor, workspace_id, next_approval)
    assert pending.value.code == "VALIDATION_COMMIT_PENDING"
    delegated.journal.state_reader.committed = changed.head_sha
    committed = delegated.approve(actor, workspace_id, next_approval)
    assert committed.approval_id != parent.approval_id
    assert committed.plan == expected
    assert delegated.approve(actor, workspace_id, next_approval) == committed


def test_operating_source_decision_is_durable_and_survives_runtime_renewal(operating_source):
    from types import SimpleNamespace

    from app.operating_source_validation import SOURCE_DECISION, OperatingSourceValidation
    from app.validation_journal.guest_command import _native_deadline

    delegated, actor, operator, workspace_id, approval, request, grant_request = operating_source
    decision = delegated.approve(actor, workspace_id, approval)
    assert decision.approved_by == operator.actor_id
    app = delegated.app
    journal = ValidationJournalService(
        app,
        state_reader=delegated.journal.state_reader,
        receipt_verifier=delegated.journal.verifier,
    )
    grants = app.state.operating_runtime_grants
    renewed = grants.issue(
        actor, grant_request.model_copy(update={"previous_grant_id": approval.grant_id})
    )
    assert (
        OperatingSourceValidation(journal).approve(
            actor, workspace_id, approval.model_copy(update={"grant_id": renewed.grant_id})
        )
        == decision
    )
    protected = request.model_copy(
        update={
            "approval_id": decision.approval_id,
            "expected_plan_hash": decision.plan.execution_plan_hash,
        }
    )
    snapshot = journal.prepare(actor, workspace_id, protected)
    assert journal.prepare(actor, workspace_id, protected) == snapshot
    with app.state.repository.session_factory() as session:
        gate = SimpleNamespace(
            owner=snapshot.intent.owner, gate=snapshot.intent.plan.commands[0].gate
        )
        assert (
            _native_deadline(journal, actor, protected, gate, snapshot, session)
            <= renewed.record.expires_at
        )
        for model in (AuditEventRow, OutboxEventRow):
            assert (
                len(session.scalars(select(model).where(model.event_type == SOURCE_DECISION)).all())
                == 1
            )


@pytest.mark.parametrize(
    "invalid", ["plan", "lease", "stop", "revocation", "expiry", "audit", "queue"]
)
def test_operating_source_decision_denies_invalid_authority(operating_source, invalid, monkeypatch):
    from app.models.operational_authorization import RevokeOperatingPolicy

    delegated, actor, operator, workspace_id, approval, request, _ = operating_source
    if invalid == "plan":
        approval = approval.model_copy(update={"expected_execution_plan_hash": "9" * 64})
        with pytest.raises(DomainError):
            delegated.approve(actor, workspace_id, approval)
        return
    decision = delegated.approve(actor, workspace_id, approval)
    protected = request.model_copy(
        update={
            "approval_id": decision.approval_id,
            "expected_plan_hash": decision.plan.execution_plan_hash,
        }
    )
    if invalid == "lease":
        protected = protected.model_copy(update={"lease_token": "wrong-lease"})
    elif invalid == "queue":
        delegated.journal.state_reader.queue_id = "f" * 64
    elif invalid == "expiry":
        from app import operating_source_validation

        class SourceClock(datetime):
            @classmethod
            def now(cls, tz=None):
                return decision.expires_at

        monkeypatch.setattr(operating_source_validation, "datetime", SourceClock)
    elif invalid == "revocation":
        with delegated.app.state.repository.session_factory() as session:
            policy, _ = delegated.authorization.current(
                session, approval.policy_id, datetime.now(UTC)
            )
        delegated.authorization.revoke(
            operator,
            approval.policy_id,
            RevokeOperatingPolicy(expected_policy_sha256=policy.policy_sha256),
        )
    else:
        with delegated.app.state.repository.session_factory.begin() as session:
            if invalid == "stop":
                session.get(SystemStateRow, 1).emergency_stop = True
            else:
                event = session.get(AuditEventRow, decision.approval_id)
                event.payload = {
                    **event.payload,
                    "payload": {
                        **event.payload["payload"],
                        "decision_sha256": "0" * 64,
                    },
                }
    with pytest.raises(DomainError):
        delegated.journal.prepare(actor, workspace_id, protected)
    assert not entries(delegated.app)


@pytest.fixture
def authenticated_guest_journal(journal):
    from hashlib import sha256

    from app.development_validation.planner import digest
    from app.models.development_validation import FileChange
    from app.models.validation_isolation import CapsuleFile
    from app.validation_runner.catalog import describe_invocations
    from app.validation_runner.guest_evidence import GuestEvidenceCollector, seal_observations
    from app.validation_runner.isolation import build_capsule
    from tests.guest_evidence_testkit import observations

    app, actor, operator, old_service, workspace_id, old_request = journal
    file = CapsuleFile(
        path="apps/api/app/example.py",
        mode="100644",
        content_digest=sha256(b"value = 1\n").hexdigest(),
        byte_count=10,
    )

    def reader(row, session):
        return old_service.state_reader(row, session).model_copy(
            update={
                "changes": (
                    FileChange(
                        path=file.path,
                        before_hash=None,
                        before_mode=None,
                        after_hash=file.content_digest,
                        after_mode=file.mode,
                    ),
                )
            }
        )

    service = ValidationJournalService(
        app, state_reader=reader, receipt_verifier=old_service.verifier
    )
    plan = service.preview(actor, workspace_id)
    approval = service.approve(operator, workspace_id, plan.execution_plan_hash)
    request = old_request.model_copy(
        update={"expected_plan_hash": plan.execution_plan_hash, "approval_id": approval.approval_id}
    )
    snapshot = service.prepare(actor, workspace_id, request)
    capsule = build_capsule(
        plan,
        owner=snapshot.intent.owner,
        journal_digest=snapshot.digest,
        native_inventory_digest=digest([file.model_dump(mode="json")]),
        files=[file],
        include_execution_plan=True,
    )
    selected = describe_invocations(plan)[0]
    command_run = "authenticated-command"
    for kind in ("step_intent", "step_started"):
        snapshot = advance(
            service,
            actor,
            workspace_id,
            request,
            snapshot,
            kind,
            gate=selected.gate,
            command_run_id=command_run,
        )
    binding = dict(
        enrollment_id="fixture-enrollment",
        vm_id="12345678-1234-1234-1234-123456789abc",
        boot_id="aaaaaaaa-1234-1234-1234-123456789abc",
        owner=snapshot.intent.owner.model_dump(mode="json"),
        journal_id=snapshot.intent.journal_id,
        started_digest=snapshot.digest,
        capsule_digest=capsule.capsule_digest,
        execution_plan_hash=plan.execution_plan_hash,
        command_run_id=command_run,
        gate=selected.gate,
        invocation_digest=selected.invocation_digest,
    )
    signed = seal_observations(
        binding,
        observations(snapshot.intent.owner, command_run, selected),
        key_id="guest-key",
        key_provider=lambda: b"g" * 32,
        authority_check=lambda: None,
    )
    collector = GuestEvidenceCollector(
        collector_id="fixture",
        key_id="key-1",
        key_provider=lambda: KEY,
        guest_keys={("fixture-enrollment", "guest-key"): b"g" * 32},
        boundary_check=lambda checked: None,
        authority_check=lambda: None,
    )
    return app, actor, service, workspace_id, request, snapshot, capsule, binding, signed, collector


@pytest.mark.parametrize("measured_exit", [True, False])
def test_authenticated_guest_result_recovers_after_native_checkpoint_ack_loss(
    authenticated_guest_journal, monkeypatch, measured_exit
):
    app, actor, service, workspace_id, request, snapshot, capsule, binding, signed, collector = (
        authenticated_guest_journal
    )
    command_keys = {("fixture-enrollment", "host-command"): b"h" * 32}
    journal_id = snapshot.intent.journal_id
    command_run_id = binding["command_run_id"]

    def status(target=service, *, keys=command_keys):
        return target.guest_recovery_status(
            actor, workspace_id, journal_id, command_run_id, command_keys=keys
        )

    initial = status()
    assert initial.state == "no_dispatch_claim" and initial.started_digest == snapshot.digest
    _record_recovery_claim(
        service, actor, workspace_id, request, snapshot, capsule, binding, monkeypatch
    )
    claimed = status()
    assert claimed.state == "dispatch_claimed" and claimed.claim_event_id
    assert not claimed.physical_capacity_released
    if not measured_exit:
        from app.validation_runner.guest_evidence import seal_observations

        observed = list(signed.observations)
        observed[0] = observed[0].model_copy(update={"exit_code": None, "native_result": "signal"})
        signed = seal_observations(
            binding,
            observed,
            key_id="guest-key",
            key_provider=lambda: b"g" * 32,
            authority_check=lambda: None,
        )
    acknowledge = service.acknowledge

    def lost_ack(*args):
        if args[-1].steps and args[-1].steps[-1].state == "measured":
            raise RuntimeError("lost native acknowledgement")
        return acknowledge(*args)

    monkeypatch.setattr(service, "acknowledge", lost_ack)
    with pytest.raises(RuntimeError, match="lost native acknowledgement"):
        service.consume_guest_observation(
            actor,
            workspace_id,
            request,
            snapshot.intent.journal_id,
            collector=collector,
            binding=binding,
            capsule=capsule,
            observation=signed,
        )
    stored = service.read(actor, workspace_id, snapshot.intent.journal_id)
    assert stored.steps[-1].receipt.measurement.outcome == (
        "passed" if measured_exit else "unmeasured"
    )
    count = len(entries(app))
    restarted = ValidationJournalService(
        app, state_reader=service.state_reader, receipt_verifier=service.verifier
    )
    pending = status(restarted)
    assert pending.state == (
        "terminal_receipt_pending_checkpoint"
        if measured_exit
        else "receipt_requires_reconciliation"
    )
    assert pending.claim_event_id == claimed.claim_event_id
    assert pending.guest_binding_digest == claimed.guest_binding_digest
    assert pending.receipt_digest and pending.receipt_checkpoint_id is None
    assert not pending.physical_capacity_released
    assert len(entries(app)) == count

    def do_not_resign():
        raise AssertionError("recovery must retain the original authenticated receipt")

    collector.key_provider = do_not_resign
    recovered = restarted.consume_guest_observation(
        actor,
        workspace_id,
        request,
        snapshot.intent.journal_id,
        collector=collector,
        binding=binding,
        capsule=capsule,
        observation=signed,
    )
    assert recovered == stored and len(entries(app)) == count
    assert restarted._checkpoint(actor, recovered)[0] is not None
    settled = status(restarted)
    assert settled.state == (
        "terminal_receipt_acknowledged" if measured_exit else "receipt_requires_reconciliation"
    )
    assert settled.receipt_digest == pending.receipt_digest and settled.receipt_checkpoint_id
    assert not settled.physical_capacity_released
    with service.repository.sessions.begin() as session:
        session.get(TaskLeaseRow, snapshot.intent.owner.task_id).expires_at = datetime.now(UTC)
        session.get(SystemStateRow, 1).emergency_stop = True
    assert status(restarted) == settled


def _record_recovery_claim(
    service, actor, workspace_id, request, snapshot, capsule, binding, patch
):
    from app.validation_runner.guest_command import NativeGuestCommandChannel

    channel = NativeGuestCommandChannel(
        authority_check=lambda: None, boundary_check=lambda checked: None
    )
    patch.setattr(channel, "send", lambda *args, **kwargs: None)
    return service.dispatch_guest_command(
        actor,
        workspace_id,
        request,
        snapshot.intent.journal_id,
        channel=channel,
        binding=binding,
        capsule=capsule,
        key_id="host-command",
        key_provider=lambda: b"h" * 32,
        boundary_check=lambda checked: None,
    )


@pytest.mark.parametrize(
    "invalid", ["forged", "duplicate", "missing_key", "other_boot", "suspended"]
)
def test_guest_recovery_status_rejects_untrusted_claim_or_late_read_revocation(
    authenticated_guest_journal, monkeypatch, invalid
):
    (
        app,
        actor,
        service,
        workspace_id,
        request,
        snapshot,
        capsule,
        binding,
        observation,
        collector,
    ) = authenticated_guest_journal
    signed = _record_recovery_claim(
        service, actor, workspace_id, request, snapshot, capsule, binding, monkeypatch
    )
    journal_id, command_run_id = snapshot.intent.journal_id, binding["command_run_id"]
    task_id = snapshot.intent.owner.task_id
    keys = {("fixture-enrollment", "host-command"): b"h" * 32}
    if invalid in {"forged", "duplicate"}:
        if invalid == "forged":
            signed = signed.model_copy(update={"authentication_tag": "f" * 64})
        with service.repository.leases._write() as session:
            service._emit(
                session,
                actor,
                task_id,
                "guest_command_dispatch",
                {"command": signed.model_dump(mode="json"), "state": "claimed"},
            )
    elif invalid == "missing_key":
        keys.clear()
    elif invalid == "other_boot":
        from app.validation_runner.guest_evidence import seal_observations

        different_boot = {**binding, "boot_id": "bbbbbbbb-1234-1234-1234-123456789abc"}
        observation = seal_observations(
            different_boot,
            observation.observations,
            key_id="guest-key",
            key_provider=lambda: b"g" * 32,
            authority_check=lambda: None,
        )
        service.consume_guest_observation(
            actor,
            workspace_id,
            request,
            journal_id,
            collector=collector,
            binding=different_boot,
            capsule=capsule,
            observation=observation,
        )
    else:
        from app.validation_journal import guest_recovery

        original = guest_recovery.recorded_signature_matches

        def verify_then_suspend(*args):
            verified = original(*args)
            # After the first journal and task checks, revoke read authority
            # before the snapshot is returned.
            app.state.identity_service.transition(actor.actor_id, "suspended")
            return verified

        monkeypatch.setattr(guest_recovery, "recorded_signature_matches", verify_then_suspend)
    with pytest.raises(
        RuntimePermissionDeniedError if invalid == "suspended" else DomainError
    ) as error:
        service.guest_recovery_status(
            actor, workspace_id, journal_id, command_run_id, command_keys=keys
        )
    assert error.value.code == (
        "runtime_permission_denied" if invalid == "suspended" else "GUEST_RECOVERY_EVIDENCE_INVALID"
    )


@pytest.mark.parametrize("attack", ["signature", "started", "stop", "boundary"])
def test_guest_result_refusal_retains_native_started_intent(authenticated_guest_journal, attack):
    app, actor, service, workspace_id, request, snapshot, capsule, binding, signed, collector = (
        authenticated_guest_journal
    )
    if attack == "signature":
        signed = signed.model_copy(update={"authentication_tag": "0" * 64})
    elif attack == "started":
        binding = {**binding, "started_digest": "f" * 64}
    elif attack == "stop":
        with service.repository.sessions.begin() as session:
            session.get(SystemStateRow, 1).emergency_stop = True
    else:

        def revoked(checked):
            raise DomainError("GUEST_BOUNDARY_REVOKED", "Boundary enrollment was revoked.", 409)

        collector.boundary_check = revoked
    count = len(entries(app))
    with pytest.raises(DomainError):
        service.consume_guest_observation(
            actor,
            workspace_id,
            request,
            snapshot.intent.journal_id,
            collector=collector,
            binding=binding,
            capsule=capsule,
            observation=signed,
        )
    assert len(entries(app)) == count
    assert service.read(actor, workspace_id, snapshot.intent.journal_id) == snapshot
    if attack == "signature":
        recovered = service.reconcile(actor, workspace_id, request, snapshot.intent.journal_id)
        assert recovered.steps[-1].state == "uncertain" and recovered.steps[-1].receipt is None


def test_guest_recovery_rejects_a_second_native_execution_identity(authenticated_guest_journal):
    from app.validation_runner.guest_evidence import seal_observations

    app, actor, service, workspace_id, request, snapshot, capsule, binding, signed, collector = (
        authenticated_guest_journal
    )
    measured = service.consume_guest_observation(
        actor,
        workspace_id,
        request,
        snapshot.intent.journal_id,
        collector=collector,
        binding=binding,
        capsule=capsule,
        observation=signed,
    )
    changed = signed.model_dump(mode="json")["observations"]
    changed[0]["invocation_id"] = "f" * 32
    changed[0]["pid"] += 1
    other = seal_observations(
        binding,
        changed,
        key_id="guest-key",
        key_provider=lambda: b"g" * 32,
        authority_check=lambda: None,
    )
    count = len(entries(app))
    with pytest.raises(DomainError):
        service.consume_guest_observation(
            actor,
            workspace_id,
            request,
            snapshot.intent.journal_id,
            collector=collector,
            binding=binding,
            capsule=capsule,
            observation=other,
        )
    assert service.read(actor, workspace_id, snapshot.intent.journal_id) == measured
    assert len(entries(app)) == count


@pytest.mark.parametrize("revocation", ["stop", "boundary"])
def test_guest_result_rechecks_revocation_during_host_signing(
    authenticated_guest_journal, revocation
):
    app, actor, service, workspace_id, request, snapshot, capsule, binding, signed, collector = (
        authenticated_guest_journal
    )
    active = [True]

    def boundary(checked):
        if not active[0]:
            raise DomainError("GUEST_BOUNDARY_REVOKED", "Boundary enrollment was revoked.", 409)

    def key():
        if revocation == "stop":
            with service.repository.sessions.begin() as session:
                session.get(SystemStateRow, 1).emergency_stop = True
        else:
            active[0] = False
        return KEY

    collector.boundary_check, collector.key_provider = boundary, key
    count = len(entries(app))
    with pytest.raises(DomainError):
        service.consume_guest_observation(
            actor,
            workspace_id,
            request,
            snapshot.intent.journal_id,
            collector=collector,
            binding=binding,
            capsule=capsule,
            observation=signed,
        )
    assert len(entries(app)) == count
    assert service.read(actor, workspace_id, snapshot.intent.journal_id) == snapshot


def advance(service, actor, workspace_id, request, snapshot, kind, **fields):
    return service.advance(
        actor,
        workspace_id,
        request,
        snapshot.intent.journal_id,
        expected_sequence=snapshot.sequence,
        kind=kind,
        **fields,
    )


def test_intent_restart_and_atomic_outbox(journal):
    app, actor, _, service, workspace_id, request = journal
    initial = service.prepare(actor, workspace_id, request)
    assert initial.state == "prepared" and initial.sequence == 1
    assert service.prepare(actor, workspace_id, request) == initial
    restarted = ValidationJournalService(
        app, state_reader=service.state_reader, receipt_verifier=service.verifier
    )
    assert restarted.read(actor, workspace_id, initial.intent.journal_id) == initial
    assert len(entries(app)) == 1
    with app.state.repository.session_factory() as session:
        audit = entries(app)[0]
        outbox = session.scalar(
            select(OutboxEventRow).where(
                OutboxEventRow.event_type == audit.event_type,
                OutboxEventRow.sequence_number == audit.sequence_number,
            )
        )
        assert outbox and outbox.envelope["payload"]["entry"] == audit.payload["payload"]["entry"]
    assert request.lease_token not in initial.model_dump_json()


def test_crash_before_checkpoint_recovers_same_intent(journal, monkeypatch):
    app, actor, _, service, workspace_id, request = journal
    handle = service.runtime.handle_authorized

    def crash(*args, **kwargs):
        raise RuntimeError("checkpoint crash")

    monkeypatch.setattr(service.runtime, "handle_authorized", crash)
    with pytest.raises(RuntimeError):
        service.prepare(actor, workspace_id, request)
    assert len(entries(app)) == 1
    monkeypatch.setattr(service.runtime, "handle_authorized", handle)
    recovered = service.prepare(actor, workspace_id, request)
    assert recovered.sequence == 1 and len(entries(app)) == 1


def test_interrupted_step_reconciles_uncertain_without_invented_success(journal):
    app, actor, _, service, workspace_id, request = journal
    prepared = service.prepare(actor, workspace_id, request)
    gate = prepared.intent.plan.commands[0].gate
    intended = advance(
        service,
        actor,
        workspace_id,
        request,
        prepared,
        "step_intent",
        gate=gate,
        command_run_id="command-1",
    )
    started = advance(
        service,
        actor,
        workspace_id,
        request,
        intended,
        "step_started",
        gate=gate,
        command_run_id="command-1",
    )
    recovered = service.reconcile(actor, workspace_id, request, started.intent.journal_id)
    assert recovered.steps[0].state == "uncertain" and recovered.steps[0].receipt is None
    assert service.reconcile(actor, workspace_id, request, started.intent.journal_id) == recovered
    assert len(entries(app)) == 4


@pytest.mark.parametrize("gate_local_sequence", [True, False])
def test_measured_journal_all_gates_and_finalization(journal, monkeypatch, gate_local_sequence):
    app, actor, _, service, workspace_id, request = journal
    current = service.prepare(actor, workspace_id, request)
    for index, command in enumerate(current.intent.plan.commands):
        reference = "command-" + str(index)
        current = advance(
            service,
            actor,
            workspace_id,
            request,
            current,
            "step_intent",
            gate=command.gate,
            command_run_id=reference,
        )
        current = advance(
            service,
            actor,
            workspace_id,
            request,
            current,
            "step_started",
            gate=command.gate,
            command_run_id=reference,
        )
        finished = datetime.now(UTC)
        elapsed = round((finished - current.updated_at).total_seconds() * 1000)
        from app.models.validation_execution import ResourceMeasurements

        signed = receipt(
            current.intent.plan,
            command,
            task_id=current.intent.owner.task_id,
            runtime_run_id=current.intent.owner.runtime_run_id,
            attempt_id=current.intent.owner.attempt_id,
            command_run_id=reference,
            sequence=1 if gate_local_sequence else index + 1,
            started_at=current.updated_at,
            finished_at=finished,
            resources=ResourceMeasurements(wall_time_ms=elapsed),
        )
        current = advance(
            service,
            actor,
            workspace_id,
            request,
            current,
            "step_result",
            gate=command.gate,
            command_run_id=reference,
            receipt=signed,
        )
        if index == 0:
            before = len(entries(app))
            with pytest.raises(ValueError, match="identity cannot be reused"):
                advance(
                    service,
                    actor,
                    workspace_id,
                    request,
                    current,
                    "step_intent",
                    gate=current.intent.plan.commands[1].gate,
                    command_run_id=reference,
                )
            assert len(entries(app)) == before
    final = advance(service, actor, workspace_id, request, current, "finalized")
    assert final.state == "finalized" and all(s.state == "measured" for s in final.steps)
    assert service.assess(actor, workspace_id, final.intent.journal_id, now=datetime.now(UTC)).ready
    assert service.reconcile(actor, workspace_id, request, final.intent.journal_id) == final
    with pytest.raises(ValueError):
        advance(service, actor, workspace_id, request, final, "finalized")
    # A coherent finalized journal cannot substitute for the original independent
    # operator audit. Exercise actual stored approval provenance, not a plan hash echo.
    from copy import deepcopy

    with app.state.repository.session_factory() as session:
        original = session.get(AuditEventRow, request.approval_id)
        original_payload = deepcopy(original.payload)
        original_task, original_actor, original_kind = (
            original.task_id,
            original.actor,
            original.event_type,
        )
    for tamper in ("plan", "workspace", "task", "self_approval", "kind"):
        with app.state.repository.session_factory.begin() as session:
            original = session.get(AuditEventRow, request.approval_id)
            payload = deepcopy(original_payload)
            if tamper == "plan":
                payload["payload"]["plan"] = {}
            elif tamper == "workspace":
                payload["payload"]["workspaceId"] = "foreign"
            elif tamper == "task":
                original.task_id = None
            elif tamper == "self_approval":
                original.actor = actor.actor_id
            else:
                original.event_type = "foreign"
            original.payload = payload
        with pytest.raises(DomainError) as failure:
            service.assess(actor, workspace_id, final.intent.journal_id, now=datetime.now(UTC))
        assert failure.value.code == "VALIDATION_APPROVAL_REQUIRED"
        with app.state.repository.session_factory.begin() as session:
            original = session.get(AuditEventRow, request.approval_id)
            original.payload = deepcopy(original_payload)
            original.task_id, original.actor, original.event_type = (
                original_task,
                original_actor,
                original_kind,
            )
    assert service.assess(actor, workspace_id, final.intent.journal_id, now=datetime.now(UTC)).ready
    monkeypatch.setattr(service.runtime, "checkpoints_authorized", lambda *args: [])
    with pytest.raises(DomainError):
        service.assess(actor, workspace_id, final.intent.journal_id, now=datetime.now(UTC))


def test_exact_transition_replay_and_conflict(journal):
    app, actor, _, service, workspace_id, request = journal
    prepared = service.prepare(actor, workspace_id, request)
    gate = prepared.intent.plan.commands[0].gate
    intended = advance(
        service,
        actor,
        workspace_id,
        request,
        prepared,
        "step_intent",
        gate=gate,
        command_run_id="command-1",
    )
    assert (
        advance(
            service,
            actor,
            workspace_id,
            request,
            prepared,
            "step_intent",
            gate=gate,
            command_run_id="command-1",
        )
        == intended
    )
    with pytest.raises(DomainError):
        advance(
            service,
            actor,
            workspace_id,
            request,
            prepared,
            "step_intent",
            gate=gate,
            command_run_id="foreign",
        )
    assert len(entries(app)) == 2


@pytest.mark.parametrize("mutation", ["stop", "lease", "plan", "approval"])
def test_lost_authority_cannot_append(journal, mutation):
    app, actor, _, service, workspace_id, request = journal
    prepared = service.prepare(actor, workspace_id, request)
    if mutation == "stop":
        with app.state.repository.session_factory.begin() as session:
            session.get(SystemStateRow, 1).emergency_stop = True
    elif mutation == "lease":
        request = request.model_copy(update={"lease_token": "foreign"})
    elif mutation == "plan":
        request = request.model_copy(update={"expected_plan_hash": "f" * 64})
    else:
        request = request.model_copy(update={"approval_id": "foreign"})
    with pytest.raises(DomainError):
        advance(
            service,
            actor,
            workspace_id,
            request,
            prepared,
            "step_intent",
            gate=prepared.intent.plan.commands[0].gate,
            command_run_id="command-1",
        )
    assert len(entries(app)) == 1


def test_self_approval_refused_and_history_survives_lease_loss(journal):
    app, actor, _, service, workspace_id, request = journal
    prepared = service.prepare(actor, workspace_id, request)
    with pytest.raises(DomainError):
        service.approve(actor, workspace_id, request.expected_plan_hash)
    with app.state.repository.session_factory.begin() as session:
        session.get(TaskLeaseRow, prepared.intent.owner.task_id).lease_token = "different"
    assert service.read(actor, workspace_id, prepared.intent.journal_id) == prepared
    with pytest.raises(DomainError):
        service.reconcile(actor, workspace_id, request, prepared.intent.journal_id)


def test_lost_checkpoint_ack_reuses_persisted_native_checkpoint(journal, monkeypatch):
    app, actor, _, service, workspace_id, request = journal
    native = service.runtime.handle_authorized

    def lost_ack(*args, **kwargs):
        native(*args, **kwargs)
        raise RuntimeError("lost acknowledgement")

    monkeypatch.setattr(service.runtime, "handle_authorized", lost_ack)
    with pytest.raises(RuntimeError):
        service.prepare(actor, workspace_id, request)
    monkeypatch.setattr(service.runtime, "handle_authorized", native)
    recovered = service.prepare(actor, workspace_id, request)
    assert recovered.sequence == 1 and len(entries(app)) == 1
    assert len(service.runtime.checkpoints_authorized("run-1", actor)) == 1


def test_stale_source_state_cannot_append_or_acknowledge(journal):
    app, actor, _, service, workspace_id, request = journal
    prepared = service.prepare(actor, workspace_id, request)
    previous = service.state_reader
    service.state_reader = lambda row, session: previous(row, session).model_copy(
        update={"head_sha": "f" * 40}
    )
    with pytest.raises(DomainError):
        service.reconcile(actor, workspace_id, request, prepared.intent.journal_id)
    assert len(entries(app)) == 1


def test_disabled_operator_and_expired_approval_block_writes(journal):
    app, actor, _, service, workspace_id, request = journal
    prepared = service.prepare(actor, workspace_id, request)
    remote = app.state.remote_control_service
    del app.state.remote_control_service
    with pytest.raises(DomainError):
        service.reconcile(actor, workspace_id, request, prepared.intent.journal_id)
    app.state.remote_control_service = remote
    with app.state.repository.session_factory.begin() as session:
        event = session.get(AuditEventRow, request.approval_id)
        event.payload = {
            **event.payload,
            "payload": {**event.payload["payload"], "expiresAt": "2020-01-01T00:00:00+00:00"},
        }
    with pytest.raises(DomainError):
        service.reconcile(actor, workspace_id, request, prepared.intent.journal_id)
    assert len(entries(app)) == 1


def test_tampered_journal_digest_and_native_checkpoint_refused(journal, monkeypatch):
    app, actor, _, service, workspace_id, request = journal
    prepared = service.prepare(actor, workspace_id, request)
    checkpoint = service.runtime.checkpoints_authorized("run-1", actor)[0]
    forged = checkpoint.model_copy(update={"integrity_digest": "sha256:" + "f" * 64})
    monkeypatch.setattr(service.runtime, "checkpoints_authorized", lambda *args: [forged])
    with pytest.raises(DomainError):
        service.reconcile(actor, workspace_id, request, prepared.intent.journal_id)
    with app.state.repository.session_factory.begin() as session:
        event = session.get(AuditEventRow, entries(app)[0].id)
        entry = {**event.payload["payload"]["entry"], "entry_digest": "f" * 64}
        event.payload = {**event.payload, "payload": {**event.payload["payload"], "entry": entry}}
    with pytest.raises(ValueError):
        service.read(actor, workspace_id, prepared.intent.journal_id)


def test_checkpoint_is_required_before_any_step_advances(journal, monkeypatch):
    app, actor, _, service, workspace_id, request = journal
    prepared = service.prepare(actor, workspace_id, request)
    monkeypatch.setattr(service.runtime, "checkpoints_authorized", lambda *args: [])
    with pytest.raises(DomainError):
        advance(
            service,
            actor,
            workspace_id,
            request,
            prepared,
            "step_intent",
            gate=prepared.intent.plan.commands[0].gate,
            command_run_id="command-1",
        )
    assert len(entries(app)) == 1


def test_skipped_gate_and_early_finalization_are_rejected(journal):
    app, actor, _, service, workspace_id, request = journal
    prepared = service.prepare(actor, workspace_id, request)
    with pytest.raises(ValueError):
        advance(service, actor, workspace_id, request, prepared, "finalized")
    with pytest.raises(ValueError):
        advance(
            service,
            actor,
            workspace_id,
            request,
            prepared,
            "step_intent",
            gate=prepared.intent.plan.commands[-1].gate,
            command_run_id="command-1",
        )
    assert len(entries(app)) == 1


def test_forged_or_wrong_attempt_receipts_never_persist(journal):
    app, actor, _, service, workspace_id, request = journal
    prepared = service.prepare(actor, workspace_id, request)
    command = prepared.intent.plan.commands[0]
    intended = advance(
        service,
        actor,
        workspace_id,
        request,
        prepared,
        "step_intent",
        gate=command.gate,
        command_run_id="command-1",
    )
    started = advance(
        service,
        actor,
        workspace_id,
        request,
        intended,
        "step_started",
        gate=command.gate,
        command_run_id="command-1",
    )
    from app.models.validation_execution import ResourceMeasurements

    finished = datetime.now(UTC)
    signed = receipt(
        started.intent.plan,
        command,
        task_id=started.intent.owner.task_id,
        runtime_run_id=started.intent.owner.runtime_run_id,
        attempt_id="foreign-attempt",
        command_run_id="command-1",
        sequence=1,
        started_at=started.updated_at,
        finished_at=finished,
        resources=ResourceMeasurements(
            wall_time_ms=round((finished - started.updated_at).total_seconds() * 1000)
        ),
    )
    for candidate in (signed, signed.model_copy(update={"authentication_tag": "f" * 64})):
        with pytest.raises(ValueError):
            advance(
                service,
                actor,
                workspace_id,
                request,
                started,
                "step_result",
                gate=command.gate,
                command_run_id="command-1",
                receipt=candidate,
            )
    assert len(entries(app)) == 3


def test_partial_history_cannot_be_assessed_as_final_result(journal):
    _, actor, _, service, workspace_id, request = journal
    prepared = service.prepare(actor, workspace_id, request)
    with pytest.raises(DomainError):
        service.assess(actor, workspace_id, prepared.intent.journal_id, now=datetime.now(UTC))


def test_journal_append_failure_rolls_back_audit_and_outbox(journal, monkeypatch):
    app, actor, _, service, workspace_id, request = journal
    emit = service._emit

    def fail_after_emit(*args, **kwargs):
        emit(*args, **kwargs)
        raise RuntimeError("transaction crash")

    monkeypatch.setattr(service, "_emit", fail_after_emit)
    with pytest.raises(RuntimeError):
        service.prepare(actor, workspace_id, request)
    assert entries(app) == []
    with app.state.repository.session_factory() as session:
        assert (
            list(
                session.scalars(
                    select(OutboxEventRow).where(
                        OutboxEventRow.event_type == "development_validation.journal_entry"
                    )
                )
            )
            == []
        )
    assert service.runtime.checkpoints_authorized("run-1", actor) == []


def test_incoherent_native_attempt_cannot_prepare_intent(journal):
    from app.db.models import AgentRuntimeAttemptRow
    from app.models.agent_runtime import AgentRunAttempt

    app, actor, _, service, workspace_id, request = journal
    snapshot = service.runtime.read_run_authorized("run-1", actor)
    with app.state.repository.session_factory.begin() as session:
        row = session.get(AgentRuntimeAttemptRow, (snapshot.active_attempt_id, "run-1"))
        parsed = AgentRunAttempt.model_validate_json(row.contract_json)
        payload = parsed.model_dump(mode="json")
        payload["state"] = "paused"
        row.contract_json = AgentRunAttempt.model_validate(payload).model_dump_json()
    with pytest.raises(DomainError) as failure:
        service.prepare(actor, workspace_id, request)
    assert failure.value.code == "VALIDATION_ATTEMPT_REQUIRED" and entries(app) == []


def test_operator_cannot_approve_policy_blocked_source_paths(journal):
    from app.models.development_validation import FileChange

    _, actor, operator, service, workspace_id, _ = journal
    previous = service.state_reader
    change = FileChange(
        path=".env", before_hash=None, before_mode=None, after_hash="c" * 64, after_mode="100644"
    )
    service.state_reader = lambda row, session: previous(row, session).model_copy(
        update={"changes": (change,)}
    )
    plan = service.preview(actor, workspace_id)
    assert plan.validation.blocked_paths == (".env",)
    with pytest.raises(DomainError) as failure:
        service.approve(operator, workspace_id, plan.execution_plan_hash)
    assert failure.value.code == "VALIDATION_SOURCE_SCOPE_BLOCKED"


def test_exact_operator_renewal_preserves_original_intent_and_stamps_current_grant(journal):
    app, actor, operator, service, workspace_id, request = journal
    prepared = service.prepare(actor, workspace_id, request)
    with app.state.repository.session_factory.begin() as session:
        event = session.get(AuditEventRow, request.approval_id)
        event.payload = {
            **event.payload,
            "payload": {**event.payload["payload"], "expiresAt": "2020-01-01T00:00:00+00:00"},
        }
    renewed = service.approve(
        operator, workspace_id, request.expected_plan_hash, valid_for_seconds=3600
    )
    current_request = request.model_copy(update={"approval_id": renewed.approval_id})
    assert service.prepare(actor, workspace_id, current_request) == prepared
    updated = advance(
        service,
        actor,
        workspace_id,
        current_request,
        prepared,
        "step_intent",
        gate=prepared.intent.plan.commands[0].gate,
        command_run_id="command-1",
    )
    assert updated.intent.owner.approval_id == request.approval_id
    assert entries(app)[-1].payload["payload"]["authorizationApprovalId"] == renewed.approval_id
    with pytest.raises(DomainError):
        advance(
            service,
            actor,
            workspace_id,
            request,
            updated,
            "step_started",
            gate=prepared.intent.plan.commands[0].gate,
            command_run_id="command-1",
        )


@pytest.mark.parametrize("operation", ["preview", "approve", "prepare", "advance", "reconcile"])
def test_abandoned_workspace_refuses_validation_authority_but_preserves_history(journal, operation):
    from app.models.self_build import AbandonWorkspaceRequest, ApproveWorkspaceAbandonRequest

    app, actor, operator, service, workspace_id, request = journal
    prepared = service.prepare(actor, workspace_id, request)
    plan = service.workspace.preview_abandon(actor, workspace_id)
    approval = service.workspace.approve_abandon(
        operator,
        ApproveWorkspaceAbandonRequest(
            workspace_id=workspace_id, expected_plan_hash=plan.plan_hash
        ),
    )
    service.workspace.abandon(
        actor,
        workspace_id,
        AbandonWorkspaceRequest(
            expected_version=plan.workspace_version,
            expected_plan_hash=plan.plan_hash,
            approval_id=approval.approval_id,
            worker_id=request.worker_id,
            lease_token=request.lease_token,
        ),
    )
    before = len(entries(app))
    with pytest.raises(DomainError) as failure:
        if operation == "preview":
            service.preview(actor, workspace_id)
        elif operation == "approve":
            service.approve(operator, workspace_id, request.expected_plan_hash)
        elif operation == "prepare":
            service.prepare(actor, workspace_id, request)
        elif operation == "reconcile":
            service.reconcile(actor, workspace_id, request, prepared.intent.journal_id)
        else:
            advance(
                service,
                actor,
                workspace_id,
                request,
                prepared,
                "step_intent",
                gate=prepared.intent.plan.commands[0].gate,
                command_run_id="command-1",
            )
    assert failure.value.code == "VALIDATION_OWNER_INACTIVE"
    assert len(entries(app)) == before
    assert service.read(actor, workspace_id, prepared.intent.journal_id) == prepared


def test_historical_journal_survives_policy_upgrade_without_granting_current_authority(
    journal, monkeypatch
):
    from app.development_validation import evidence
    from app.development_validation.planner import digest
    from app.validation_journal import service as journal_service

    _, actor, _, service, workspace_id, request = journal
    prepared = service.prepare(actor, workspace_id, request)
    original = evidence.build_execution_plan

    def upgraded(*args, **kwargs):
        plan = original(*args, **kwargs)
        commands = (
            plan.commands[0].model_copy(update={"policy_fingerprint": "f" * 64}),
            *plan.commands[1:],
        )
        changed = plan.model_copy(update={"commands": commands})
        return changed.model_copy(
            update={
                "execution_plan_hash": digest(
                    changed.model_dump(mode="json", exclude={"execution_plan_hash"})
                )
            }
        )

    monkeypatch.setattr(evidence, "build_execution_plan", upgraded)
    monkeypatch.setattr(journal_service, "build_execution_plan", upgraded)
    assert service.read(actor, workspace_id, prepared.intent.journal_id) == prepared
    with pytest.raises(DomainError):
        service.prepare(actor, workspace_id, request)
    with pytest.raises(ValueError):
        evidence.verify_plan(prepared.intent.plan)


def finalize_fixture(journal, *, failure_kind=None, diagnostic_codes=(), uncertain=False):
    """Signed fixture measurements test storage only, never claim real execution."""
    from app.models.validation_execution import ResourceMeasurements

    _, actor, _, service, workspace_id, request = journal
    current = service.prepare(actor, workspace_id, request)
    for index, command in enumerate(current.intent.plan.commands):
        reference = "verdict-command-" + str(index)
        for kind in ("step_intent", "step_started"):
            current = advance(
                service,
                actor,
                workspace_id,
                request,
                current,
                kind,
                gate=command.gate,
                command_run_id=reference,
            )
        if uncertain and index == 0:
            current = service.reconcile(actor, workspace_id, request, current.intent.journal_id)
            continue
        finished = datetime.now(UTC)
        failing = index == 0 and failure_kind is not None
        signed = receipt(
            current.intent.plan,
            command,
            task_id=current.intent.owner.task_id,
            runtime_run_id=current.intent.owner.runtime_run_id,
            attempt_id=current.intent.owner.attempt_id,
            command_run_id=reference,
            sequence=1,
            started_at=current.updated_at,
            finished_at=finished,
            resources=ResourceMeasurements(
                wall_time_ms=round((finished - current.updated_at).total_seconds() * 1000)
            ),
            outcome="failed" if failing else "passed",
            exit_code=1 if failing else 0,
            failure_kind=failure_kind if failing else None,
            diagnostic_codes=diagnostic_codes if failing else (),
        )
        current = advance(
            service,
            actor,
            workspace_id,
            request,
            current,
            "step_result",
            gate=command.gate,
            command_run_id=reference,
            receipt=signed,
        )
    return advance(service, actor, workspace_id, request, current, "finalized")


def verdict_events(app):
    with app.state.repository.session_factory() as session:
        return list(
            session.scalars(
                select(AuditEventRow).where(
                    AuditEventRow.event_type == "development_validation.verdict_recorded"
                )
            )
        )


def test_verdict_restart_lost_response_and_atomic_outbox(journal):
    app, actor, operator, service, workspace_id, request = journal
    final = finalize_fixture(journal)
    original_approval_id = request.approval_id
    renewed = service.approve(operator, workspace_id, request.expected_plan_hash)
    request = request.model_copy(update={"approval_id": renewed.approval_id})
    result = service.record_verdict(
        actor,
        workspace_id,
        request,
        final.intent.journal_id,
        expected_journal_digest=final.digest,
    )
    assert result.assessment.ready
    assert result.approval_id == original_approval_id
    assert all(f.disposition == "passed" for f in result.repair.findings)
    assert not result.execution_authorized and not result.source_mutation_authorized
    assert not result.publication_authorized
    assert request.lease_token not in result.model_dump_json()
    restarted = ValidationJournalService(
        app, state_reader=service.state_reader, receipt_verifier=service.verifier
    )
    assert restarted.read_verdict(actor, workspace_id, final.intent.journal_id) == result
    assert (
        restarted.record_verdict(
            actor,
            workspace_id,
            request,
            final.intent.journal_id,
            expected_journal_digest=final.digest,
        )
        == result
    )
    assert len(verdict_events(app)) == 1
    event = verdict_events(app)[0]
    assert event.payload["payload"]["authorizationApprovalId"] == request.approval_id
    with app.state.repository.session_factory() as session:
        outbox = session.scalar(
            select(OutboxEventRow).where(
                OutboxEventRow.event_type == event.event_type,
                OutboxEventRow.sequence_number == event.sequence_number,
            )
        )
        assert outbox.envelope["payload"] == event.payload["payload"]

    # Reconstruct the application/runtime repositories from the same isolated
    # database too: the record must not depend on process-local service state.
    from app.main import create_app

    restored_app = create_app(database_url=app.state.settings.database_url)
    restored_actor = restored_app.state.agent_runtime_service.authenticate_actor(actor.actor_id)
    restored = ValidationJournalService(
        restored_app, state_reader=service.state_reader, receipt_verifier=service.verifier
    )
    assert restored.read_verdict(restored_actor, workspace_id, final.intent.journal_id) == result


@pytest.mark.parametrize(
    "failure_kind,code,recommendation",
    [
        ("test", "assertion_failed", "diagnose_failure"),
        ("migration", "migration_failed", "diagnose_failure"),
        ("lint_type_build", "typecheck_failed", "diagnose_failure"),
        ("infrastructure", "unknown", "diagnose_failure"),
        ("watchdog", "timeout", "request_bounded_retry"),
        ("dependency", "dependency_unavailable", "request_bounded_retry"),
    ],
)
def test_journal_backed_diagnosis_retains_classification_and_exact_source(
    journal, failure_kind, code, recommendation
):
    _, actor, _, service, workspace_id, _ = journal
    final = finalize_fixture(journal, failure_kind=failure_kind, diagnostic_codes=(code,))
    diagnosis = service.diagnose(
        actor, workspace_id, final.intent.journal_id, now=datetime.now(UTC)
    )
    finding = diagnosis.findings[0]
    assert finding.failure_kind == failure_kind
    assert finding.diagnostic_codes == (code,)
    assert finding.recommendation == recommendation
    assert finding.reproduction.code_state_hash == final.intent.plan.validation.code_state_hash
    assert finding.reproduction.command_run_id == final.steps[0].command_run_id


def test_uncertain_final_journal_never_records_a_passing_verdict(journal):
    _, actor, _, service, workspace_id, request = journal
    final = finalize_fixture(journal, uncertain=True)
    result = service.record_verdict(
        actor,
        workspace_id,
        request,
        final.intent.journal_id,
        expected_journal_digest=final.digest,
    )
    assert not result.assessment.ready
    assert result.repair.findings[0].disposition == "missing"
    assert result.repair.findings[0].recommendation == "gather_evidence"


def test_changed_source_blocks_verdict_and_historical_diagnosis_is_stale(journal):
    app, actor, _, service, workspace_id, request = journal
    final = finalize_fixture(journal)
    previous = service.state_reader
    service.state_reader = lambda row, session: previous(row, session).model_copy(
        update={"head_sha": "f" * 40}
    )
    with pytest.raises(DomainError, match="changed"):
        service.record_verdict(
            actor,
            workspace_id,
            request,
            final.intent.journal_id,
            expected_journal_digest=final.digest,
        )
    diagnosis = service.diagnose(
        actor, workspace_id, final.intent.journal_id, now=datetime.now(UTC)
    )
    assert diagnosis.source_changed
    assert all(f.disposition == "stale" for f in diagnosis.findings)
    with pytest.raises(ValueError):
        service.assess(actor, workspace_id, final.intent.journal_id, now=datetime.now(UTC))
    assert verdict_events(app) == []


def test_verdict_rollback_and_checkpoint_gap_are_fail_closed(journal, monkeypatch):
    app, actor, _, service, workspace_id, request = journal
    final = finalize_fixture(journal)
    emit = service._emit

    def crash(*args, **kwargs):
        emit(*args, **kwargs)
        raise RuntimeError("verdict transaction crash")

    monkeypatch.setattr(service, "_emit", crash)
    with pytest.raises(RuntimeError):
        service.record_verdict(
            actor,
            workspace_id,
            request,
            final.intent.journal_id,
            expected_journal_digest=final.digest,
        )
    assert verdict_events(app) == []
    with app.state.repository.session_factory() as session:
        assert not list(
            session.scalars(
                select(OutboxEventRow).where(
                    OutboxEventRow.event_type == "development_validation.verdict_recorded"
                )
            )
        )
    monkeypatch.setattr(service.runtime, "checkpoints_authorized", lambda *args: [])
    with pytest.raises(DomainError) as failure:
        service.diagnose(actor, workspace_id, final.intent.journal_id, now=datetime.now(UTC))
    assert failure.value.code == "VALIDATION_RECOVERY_REQUIRED"


def test_forged_persisted_receipt_cannot_create_verdict(journal, monkeypatch):
    from app.development_validation.planner import digest

    app, actor, _, service, workspace_id, request = journal
    final = finalize_fixture(journal)
    # Rewrite a fixture hash chain to prove authentication is independent of it.
    with app.state.repository.session_factory.begin() as session:
        previous = "0" * 64
        for event in session.scalars(
            select(AuditEventRow)
            .where(AuditEventRow.event_type == "development_validation.journal_entry")
            .order_by(AuditEventRow.sequence_number)
        ):
            payload = dict(event.payload["payload"])
            entry = dict(payload["entry"])
            entry["previous_digest"] = previous
            if entry["kind"] == "step_result":
                entry["receipt"] = {**entry["receipt"], "authentication_tag": "f" * 64}
            entry["entry_digest"] = digest({k: v for k, v in entry.items() if k != "entry_digest"})
            previous = entry["entry_digest"]
            event.payload = {**event.payload, "payload": {**payload, "entry": entry}}
    with pytest.raises(DomainError):
        service.record_verdict(
            actor,
            workspace_id,
            request,
            final.intent.journal_id,
            expected_journal_digest=final.digest,
        )
    assert verdict_events(app) == []
    # Isolate receipt authentication from the independently failing checkpoint
    # check. Even a fixture accepting the rewritten chain cannot accept its tag.
    monkeypatch.setattr(service, "_checkpoint", lambda *args: (object(), "fixture", {}))
    with pytest.raises(ValueError, match="unauthenticated"):
        service.diagnose(actor, workspace_id, final.intent.journal_id, now=datetime.now(UTC))


def next_fixture_attempt(journal):
    from app.models.agent_runtime import (
        FailAttemptCommand,
        RequestRecoveryPlanCommand,
        UnblockAgentRunCommand,
    )

    _, actor, _, service, _, request = journal
    runtime = service.runtime
    for index, command_type in enumerate(
        (
            FailAttemptCommand,
            RequestRecoveryPlanCommand,
            UnblockAgentRunCommand,
            BeginAttemptCommand,
            StartAttemptCommand,
        )
    ):
        current = runtime.read_run_authorized("run-1", actor)
        fields = dict(
            run_id="run-1",
            command_id=f"retry-{current.attempt_count}-{index}",
            expected_run_version=current.version,
            timestamp=datetime.now(UTC),
        )
        if command_type is FailAttemptCommand:
            fields.update(failure_category="dependency", failure_detail="Fixture unavailable")
        if command_type is BeginAttemptCommand:
            fields.update(executor_reference=request.worker_id)
            fields.update(
                resume_from_checkpoint_id=runtime.checkpoints_authorized("run-1", actor)[
                    -1
                ].checkpoint_id
            )
        runtime.handle_authorized(command_type(**fields), actor)


@pytest.mark.parametrize("old_failure", [None, "watchdog"])
def test_current_uncertain_journal_cannot_inherit_previous_attempt_result(journal, old_failure):
    _, actor, _, service, workspace_id, request = journal
    finalize_fixture(journal, failure_kind=old_failure, diagnostic_codes=("timeout",))
    next_fixture_attempt(journal)
    final = finalize_fixture(journal, uncertain=True)
    diagnosis = service.diagnose(
        actor, workspace_id, final.intent.journal_id, now=datetime.now(UTC)
    )
    finding = diagnosis.findings[0]
    assert finding.disposition == "missing" and finding.recommendation == "gather_evidence"
    assert finding.reproduction is None
    assert len(finding.supporting_receipt_digests) == 1
    verdict = service.record_verdict(
        actor,
        workspace_id,
        request,
        final.intent.journal_id,
        expected_journal_digest=final.digest,
    )
    assert verdict.repair.findings[0].disposition == "missing"
    assert not verdict.assessment.ready
    assert finding.gate in verdict.assessment.missing


def test_persisted_failed_attempts_consume_retry_budget_and_old_owner_cannot_record(journal):
    app, actor, _, service, workspace_id, request = journal
    first = finalize_fixture(journal, failure_kind="watchdog", diagnostic_codes=("timeout",))
    for expected_remaining in (1, 0):
        next_fixture_attempt(journal)
        final = finalize_fixture(journal, failure_kind="watchdog", diagnostic_codes=("timeout",))
        diagnosis = service.diagnose(
            actor, workspace_id, final.intent.journal_id, now=datetime.now(UTC)
        )
        finding = diagnosis.findings[0]
        assert finding.retries_remaining == expected_remaining
        assert len(finding.supporting_receipt_digests) == 3 - expected_remaining
        assert finding.recommendation == (
            "request_bounded_retry" if expected_remaining else "stop_retrying"
        )
    with pytest.raises(DomainError) as failure:
        service.record_verdict(
            actor,
            workspace_id,
            request,
            first.intent.journal_id,
            expected_journal_digest=first.digest,
        )
    assert failure.value.code == "VALIDATION_OWNER_MISMATCH"
    assert verdict_events(app) == []


@pytest.mark.parametrize("authority", ["stop", "lease", "approval"])
def test_verdict_requires_live_authority(journal, authority):
    app, actor, _, service, workspace_id, request = journal
    final = finalize_fixture(journal)
    if authority == "stop":
        with app.state.repository.session_factory.begin() as session:
            session.get(SystemStateRow, 1).emergency_stop = True
    elif authority == "lease":
        with app.state.repository.session_factory.begin() as session:
            session.get(TaskLeaseRow, final.intent.owner.task_id).lease_token = "other"
    else:
        request = request.model_copy(update={"approval_id": "missing"})
    with pytest.raises(DomainError):
        service.record_verdict(
            actor,
            workspace_id,
            request,
            final.intent.journal_id,
            expected_journal_digest=final.digest,
        )
    assert verdict_events(app) == []


def test_historical_verdict_never_replaces_fresh_assessment(journal):
    from datetime import timedelta

    _, actor, _, service, workspace_id, request = journal
    final = finalize_fixture(journal)
    recorded = service.record_verdict(
        actor,
        workspace_id,
        request,
        final.intent.journal_id,
        expected_journal_digest=final.digest,
    )
    future = recorded.observed_at + timedelta(seconds=3601)
    assert recorded.assessment.ready
    assert service.read_verdict(actor, workspace_id, final.intent.journal_id) == recorded
    current = service.assess(actor, workspace_id, final.intent.journal_id, now=future)
    assert not current.ready and current.stale
    diagnosis = service.diagnose(actor, workspace_id, final.intent.journal_id, now=future)
    assert all(f.disposition == "stale" for f in diagnosis.findings)


def test_tampered_verdict_cannot_be_returned_as_durable_evidence(journal):
    app, actor, _, service, workspace_id, request = journal
    final = finalize_fixture(journal)
    service.record_verdict(
        actor,
        workspace_id,
        request,
        final.intent.journal_id,
        expected_journal_digest=final.digest,
    )
    with app.state.repository.session_factory.begin() as session:
        event = session.get(AuditEventRow, verdict_events(app)[0].id)
        payload = dict(event.payload["payload"])
        verdict = {**payload["verdict"], "current_code_state_hash": "f" * 64}
        event.payload = {**event.payload, "payload": {**payload, "verdict": verdict}}
    with pytest.raises(DomainError) as failure:
        service.read_verdict(actor, workspace_id, final.intent.journal_id)
    assert failure.value.code == "VALIDATION_VERDICT_INVALID"


@pytest.mark.parametrize("attack", ["none", "ack_loss", "tamper", "stop_before", "stop_during"])
def test_guest_channel_to_authenticated_native_journal(
    authenticated_guest_journal, monkeypatch, attack
):
    import socket

    from app.validation_runner.guest_channel import (
        NativeGuestObservationChannel,
        encode_frame,
        receive_frame,
    )

    app, actor, service, workspace_id, request, snapshot, capsule, binding, signed, collector = (
        authenticated_guest_journal
    )
    channel = NativeGuestObservationChannel(
        authority_check=lambda: None, boundary_check=lambda checked: None
    )
    calls = []

    def stop():
        with app.state.repository.session_factory.begin() as session:
            session.get(SystemStateRow, 1).emergency_stop = True

    def receive(expected):
        assert expected.model_dump(mode="json") == binding
        assert not calls, "one-shot publisher cannot be read twice"
        calls.append(True)
        value = signed.model_dump(mode="json")
        if attack == "tamper":
            value["authentication_tag"] = "0" * 64
        first, second = frame_pair()
        with first, second:
            second.sendall(encode_frame(value))
            second.shutdown(socket.SHUT_WR)
            value = receive_frame(first, authority_check=lambda: None)
        if attack == "stop_during":
            stop()
        return value

    monkeypatch.setattr(channel, "receive", receive)
    if attack == "stop_before":
        stop()

    def consume():
        return service.receive_guest_observation(
            actor,
            workspace_id,
            request,
            snapshot.intent.journal_id,
            channel=channel,
            collector=collector,
            binding=binding,
            capsule=capsule,
        )

    if attack in {"none", "ack_loss"}:
        if attack == "ack_loss":
            acknowledge = service.acknowledge

            def lost_ack(*args):
                if args[-1].steps and args[-1].steps[-1].state == "measured":
                    raise RuntimeError("lost channel receipt acknowledgement")
                return acknowledge(*args)

            monkeypatch.setattr(service, "acknowledge", lost_ack)
            with pytest.raises(RuntimeError, match="lost channel receipt"):
                consume()
            service = ValidationJournalService(
                app, state_reader=service.state_reader, receipt_verifier=service.verifier
            )
        measured = consume()
        assert measured.steps[-1].receipt.measurement.native_observation_digest
        assert measured.steps[-1].state == "measured"
        assert consume().steps[-1].receipt == measured.steps[-1].receipt
        for field, changed in (
            ("vm_id", "bbbbbbbb-1234-1234-1234-123456789abc"),
            ("boot_id", "bbbbbbbb-1234-1234-1234-123456789abc"),
            ("enrollment_id", "other-enrollment"),
            ("capsule_digest", "b" * 64),
            ("invocation_digest", "b" * 64),
        ):
            with pytest.raises(DomainError):
                service.receive_guest_observation(
                    actor,
                    workspace_id,
                    request,
                    snapshot.intent.journal_id,
                    channel=channel,
                    collector=collector,
                    binding={**binding, field: changed},
                    capsule=capsule,
                )
        assert len(calls) == 1
    else:
        with pytest.raises(DomainError):
            consume()
        assert len(calls) == (0 if attack == "stop_before" else 1)


@pytest.mark.parametrize("attack", ["none", "peer", "binding", "wildcard"])
def test_native_hyperv_observation_channel_fixed_target(
    authenticated_guest_journal, monkeypatch, attack
):
    import socket
    from types import SimpleNamespace

    from app.models.guest_observation import GuestCommandBinding
    from app.validation_runner import guest_channel as wire

    *_, binding, signed, _collector = authenticated_guest_journal
    first, second = frame_pair()
    target = (str(signed.binding.vm_id), wire.SERVICE_ID)
    calls = []

    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            first.close()

        def settimeout(self, seconds):
            first.settimeout(seconds)

        def connect(self, address):
            calls.append(address)

        def getpeername(self):
            return ("foreign", wire.SERVICE_ID) if attack == "peer" else target

        def recv(self, size):
            return first.recv(size)

    with first, second:
        value = signed.model_dump(mode="json")
        if attack == "binding":
            value["binding"]["boot_id"] = "bbbbbbbb-1234-1234-1234-123456789abc"
        second.sendall(wire.encode_frame(value))
        second.shutdown(socket.SHUT_WR)
        monkeypatch.setattr(wire, "os", SimpleNamespace(name="nt"))
        monkeypatch.setattr(socket, "AF_HYPERV", 34, raising=False)
        monkeypatch.setattr(socket, "HV_PROTOCOL_RAW", 1, raising=False)

        def create(family, kind, protocol):
            assert (family, kind, protocol) == (34, socket.SOCK_STREAM, 1)
            return Connection()

        monkeypatch.setattr(socket, "socket", create)
        transport = wire.NativeGuestObservationChannel(
            authority_check=lambda: None, boundary_check=lambda checked: None
        )
        if attack == "wildcard":
            binding = GuestCommandBinding.model_validate(binding).model_copy(
                update={"vm_id": "00000000-0000-0000-0000-000000000000"}
            )
        if attack == "none":
            assert transport.receive(binding) == signed
        else:
            with pytest.raises(DomainError):
                transport.receive(binding)
        assert calls == ([] if attack == "wildcard" else [target])


@pytest.mark.parametrize("foreign", [False, True])
def test_native_guest_publishes_only_signed_observation_to_host(
    authenticated_guest_journal, monkeypatch, foreign
):
    import socket
    from types import SimpleNamespace

    from app.validation_runner import guest_channel as wire

    *_, signed, _collector = authenticated_guest_journal
    first, second = frame_pair()
    calls = []

    class Listener:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def bind(self, address):
            calls.append(address)

        def listen(self, size):
            assert size == 1

        def settimeout(self, seconds):
            assert 0 < seconds <= 0.1

        def accept(self):
            return first, (99 if foreign else 2, 3000)

    with first, second:
        monkeypatch.setattr(wire, "os", SimpleNamespace(geteuid=lambda: 0))
        monkeypatch.setattr(wire, "sys", SimpleNamespace(platform="linux"))
        for name, value in (
            ("AF_VSOCK", 40),
            ("VMADDR_CID_ANY", 0xFFFFFFFF),
            ("VMADDR_CID_HOST", 2),
        ):
            monkeypatch.setattr(socket, name, value, raising=False)

        def create(family, kind, protocol):
            assert (family, kind, protocol) == (40, socket.SOCK_STREAM, 0)
            return Listener()

        monkeypatch.setattr(socket, "socket", create)
        if foreign:
            with pytest.raises(DomainError):
                wire.publish_guest_observation(signed, authority_check=lambda: None)
        else:
            wire.publish_guest_observation(signed, authority_check=lambda: None)
            assert wire.receive_frame(second, authority_check=lambda: None) == signed.model_dump(
                mode="json"
            )
        assert calls == [(0xFFFFFFFF, wire.PORT)]


@pytest.fixture
def containment_bundle(native_delivery_bundle):
    from pathlib import Path
    from types import SimpleNamespace

    from app.db.models import IdentityPermissionRow
    from app.models.agent_runtime import (
        ClaimAgentRunCommand,
        CreateAgentRunCommand,
        QueueAgentRunCommand,
    )
    from app.models.domain import Task
    from app.models.identity import CreatePermissionRequest
    from app.models.validation_cleanup import MaintenanceRequest, RegisteredValidationVm
    from app.validation_journal.containment import MAINTENANCE_PERMISSION, OwnedVmContainmentService
    from app.validation_runner.hyper_v import NativeHyperVAdapter, NativeHyperVTransport
    from tests.agent_runtime_testkit import make_spec
    from tests.test_agent_runtime_authorization import create_actor

    app, delivery, registration, _, _ = native_delivery_bundle
    now = datetime.now(UTC)
    task = Task(
        id="task-maintenance",
        title="Stop owned validation VM",
        description="Bounded maintenance only",
        request="Stop the enrolled VM; no execution or cleanup",
        createdBy="operator",
        createdAt=now,
        updatedAt=now,
    )
    with app.state.task_leases._write() as session:
        app.state.repository._insert_created_task(session, task)
    actor_id = create_actor(app, "maintenance-worker")
    with app.state.repository.session_factory() as session:
        permissions = list(
            session.scalars(
                select(IdentityPermissionRow).where(
                    IdentityPermissionRow.stable_key.like("runtime.%")
                )
            )
        )
    for permission in permissions:
        app.state.identity_service.assign_permission(
            actor_id,
            AssignPermissionRequest(
                permission_id=permission.id,
                effect="allow",
                resource_type="task",
                resource_id=task.id,
            ),
        )
    runtime = app.state.agent_runtime_service
    actor = runtime.authenticate_actor(actor_id)
    operator = app.state.remote_control_service.access.authenticate(
        "Bearer " + "x" * 48, secure_transport=True
    )
    permission = app.state.identity_service.create_definition(
        "permission",
        CreatePermissionRequest(
            stable_key=MAINTENANCE_PERMISSION,
            display_name="Stop original owned validation VM",
            resource_type="task",
            action="stop_owned_validation_vm",
        ),
    )
    scope = dict(
        permission_id=permission.id, resource_type="task", resource_id=registration.owner.task_id
    )
    grants = []
    for principal in (actor, operator):
        grants.append(
            app.state.identity_service.assign_permission(
                principal.actor_id, AssignPermissionRequest(effect="allow", **scope)
            )
        )
    worker = app.state.task_leases.register_worker("maintenance", "maintenance", lease_seconds=600)
    lease = app.state.task_leases.acquire_task(worker.id, task_id=task.id, lease_seconds=600)[1]
    spec = make_spec(run_id="maintenance-run", task_id=task.id, agent_id=actor_id)
    commands = (
        CreateAgentRunCommand(
            specification=spec,
            command_id="maintenance-create",
            expected_run_version=0,
            timestamp=ts(0),
        ),
        QueueAgentRunCommand(
            run_id=spec.run_id,
            command_id="maintenance-queue",
            expected_run_version=1,
            timestamp=ts(1),
        ),
        ClaimAgentRunCommand(
            run_id=spec.run_id,
            command_id="maintenance-claim",
            expected_run_version=2,
            timestamp=ts(2),
            executor_reference=worker.id,
        ),
        BeginAttemptCommand(
            run_id=spec.run_id,
            command_id="maintenance-begin",
            expected_run_version=3,
            timestamp=ts(3),
            executor_reference=worker.id,
        ),
    )
    for command in commands:
        result = runtime.handle_authorized(command, actor)
    runtime.handle_authorized(
        StartAttemptCommand(
            run_id=spec.run_id,
            command_id="maintenance-start",
            expected_run_version=result.snapshot.version,
            timestamp=ts(4),
            attempt_id=result.snapshot.active_attempt_id,
        ),
        actor,
    )
    request = MaintenanceRequest(
        task_id=task.id, run_id=spec.run_id, worker_id=worker.id, lease_token=lease.leaseToken
    )
    record = RegisteredValidationVm(registration=registration, journal_id=delivery.journal_id)
    registry = {"enrolled-1": record}
    calls, mode = [], {"failure": False, "state": "running", "script_digest": "b" * 64}

    def factory(guard):
        transport = NativeHyperVTransport(
            executable=Path("C:/Windows/System32/WindowsPowerShell/v1.0/powershell.exe"),
            executable_digest="a" * 64,
            script=mode.get("script", Path("C:/protected/control.ps1")),
            script_digest=mode["script_digest"],
            system_root=Path("C:/Windows"),
            authority_check=guard,
        )

        def invoke(binding, operation, **kwargs):
            guard(binding, operation)
            calls.append(operation)
            if operation == "stop":
                if mode["failure"]:
                    if mode["failure"] == "lost-ack":
                        mode["state"] = "off"
                    raise DomainError("HYPERV_EFFECT_UNCERTAIN", "Fixture native stop failed", 409)
                mode["state"] = "off"
            guard(binding, operation)
            return dict(
                vmId=str(binding.vm_id),
                ownershipDigest=binding.ownership_digest,
                hostMachineGuid=str(binding.host_machine_guid),
                observedAt=datetime.now(UTC).isoformat(),
                state=mode["state"],
                memoryAssignedBytes=0,
                memoryStartupBytes=2147483648,
                cpuCount=1,
                hostVmUptimeSeconds=0,
                hostCpuUsagePercent=0,
                connectedNetworkAdapters=0,
                checkpointCount=0,
                dynamicMemory=False,
                automaticStart="nothing",
            )

        transport.invoke = invoke
        return NativeHyperVAdapter(transport, authority_check=guard)

    service = OwnedVmContainmentService(
        app,
        journal_service=delivery.service,
        registration_lookup=lambda key, session: registry[key],
        adapter_factory=factory,
    )
    return SimpleNamespace(
        app=app,
        service=service,
        actor=actor,
        operator=operator,
        request=request,
        record=record,
        registry=registry,
        calls=calls,
        mode=mode,
        scope=scope,
    )


def approve_containment(bundle):
    plan = bundle.service.preview(bundle.actor, "enrolled-1", bundle.request)
    approval = bundle.service.approve(
        bundle.operator, bundle.actor, "enrolled-1", bundle.request, plan.plan_hash
    )
    return plan, approval


def test_owned_containment_uses_distinct_preapproved_native_checkpoint_during_stop(
    containment_bundle,
):
    b = containment_bundle
    plan, approval = approve_containment(b)
    intent = b.service.prepare(b.actor, b.request, approval.approval_id)
    assert intent.kind == "intent"
    with b.app.state.repository.session_factory.begin() as session:
        session.get(TaskLeaseRow, b.record.registration.owner.task_id).expires_at = datetime.now(
            UTC
        ) - timedelta(seconds=1)
        session.get(SystemStateRow, 1).emergency_stop = True
    result = b.service.stop(b.actor, b.request, approval.approval_id)
    assert result.kind == "observed" and result.observation.state == "off"
    assert not result.capacity_released and not result.runtime_completion_acknowledged
    assert b.calls == ["stop", "inspect"]
    assert b.service.stop(b.actor, b.request, approval.approval_id) == result
    with b.app.state.repository.session_factory() as session:
        audits = list(
            session.scalars(
                select(AuditEventRow).where(
                    AuditEventRow.event_type == "development_validation.containment_entry"
                )
            )
        )
        outbox = list(
            session.scalars(
                select(OutboxEventRow).where(
                    OutboxEventRow.event_type == "development_validation.containment_entry"
                )
            )
        )
    assert len(audits) == len(outbox) == 3
    assert b.request.lease_token not in str([r.payload for r in audits])
    assert not hasattr(b.app.state, "owned_vm_containment")


@pytest.mark.parametrize(
    "loss", ["lease", "approval", "permission", "operator", "registry", "foreign-request"]
)
def test_owned_containment_refuses_expired_revoked_or_substituted_authority(
    containment_bundle, monkeypatch, loss
):
    b = containment_bundle
    _, approval = approve_containment(b)
    b.service.prepare(b.actor, b.request, approval.approval_id)
    if loss == "lease":
        with b.app.state.repository.session_factory.begin() as session:
            session.get(TaskLeaseRow, b.request.task_id).expires_at = datetime.now(UTC) - timedelta(
                seconds=1
            )
    elif loss == "approval":
        from app.validation_journal import containment

        future = datetime.now(UTC) + timedelta(seconds=301)

        class ExpiredClock(datetime):
            @classmethod
            def now(cls, tz=None):
                return future

        monkeypatch.setattr(containment, "datetime", ExpiredClock)
    elif loss in {"permission", "operator"}:
        principal = b.actor if loss == "permission" else b.operator
        b.app.state.identity_service.assign_permission(
            principal.actor_id, AssignPermissionRequest(effect="deny", **b.scope)
        )
    elif loss == "registry":
        from uuid import UUID

        registration = b.record.registration
        foreign = registration.model_copy(
            update={
                "binding": registration.binding.model_copy(
                    update={"vm_id": UUID("11111111-2222-3333-4444-555555555555")}
                )
            }
        )
        b.registry["enrolled-1"] = b.record.model_copy(update={"registration": foreign})
    else:
        b.request = b.request.model_copy(
            update={"worker_id": b.record.registration.owner.worker_id}
        )
    with pytest.raises(DomainError):
        b.service.stop(b.actor, b.request, approval.approval_id)
    assert not b.calls


def test_owned_containment_uncertain_restart_inspects_without_stop_replay(containment_bundle):
    from app.validation_journal.containment import OwnedVmContainmentService

    b = containment_bundle
    _, approval = approve_containment(b)
    b.service.prepare(b.actor, b.request, approval.approval_id)
    b.mode["failure"] = True
    with pytest.raises(DomainError):
        b.service.stop(b.actor, b.request, approval.approval_id)
    assert b.calls == ["stop"]
    reopened = OwnedVmContainmentService(
        b.app,
        journal_service=b.service.journal,
        registration_lookup=b.service.registration_lookup,
        adapter_factory=b.service.adapter_factory,
    )
    with pytest.raises(DomainError):
        reopened.stop(b.actor, b.request, approval.approval_id)
    assert b.calls == ["stop"]
    with pytest.raises(DomainError):
        reopened.reconcile(b.actor, b.request, approval.approval_id)
    assert b.calls == ["stop", "inspect"]
    b.mode["state"] = "off"
    result = reopened.reconcile(b.actor, b.request, approval.approval_id)
    assert result.kind == "reconciled" and not result.capacity_released
    assert b.calls == ["stop", "inspect", "inspect"]


def test_owned_containment_cannot_create_new_authority_or_checkpoint_after_stop(containment_bundle):
    b = containment_bundle
    plan, approval = approve_containment(b)
    with b.app.state.repository.session_factory.begin() as session:
        session.get(SystemStateRow, 1).emergency_stop = True
    with pytest.raises(DomainError):
        b.service.prepare(b.actor, b.request, approval.approval_id)
    with pytest.raises(DomainError):
        b.service.approve(b.operator, b.actor, "enrolled-1", b.request, plan.plan_hash)
    with pytest.raises(DomainError):
        b.service.stop(b.actor, b.request, approval.approval_id)
    assert not b.calls


def test_owned_containment_lost_stop_ack_reopens_real_application_without_resend(
    containment_bundle,
):
    from types import SimpleNamespace

    from pydantic import SecretStr

    from app.main import create_app
    from app.remote_control.access import RemoteControlAccess
    from app.validation_journal.containment import OwnedVmContainmentService

    b = containment_bundle
    _, approval = approve_containment(b)
    b.service.prepare(b.actor, b.request, approval.approval_id)
    b.mode["failure"] = "lost-ack"
    with pytest.raises(DomainError):
        b.service.stop(b.actor, b.request, approval.approval_id)
    assert b.mode["state"] == "off" and b.calls == ["stop"]
    reopened = create_app(database_url=b.app.state.settings.database_url)
    try:
        reopened.state.remote_control_service = SimpleNamespace(
            access=RemoteControlAccess(
                reopened.state.identity_service, b.operator.actor_id, SecretStr("x" * 48)
            )
        )
        journal = ValidationJournalService(
            reopened,
            state_reader=b.service.journal.state_reader,
            receipt_verifier=b.service.journal.verifier,
        )
        service = OwnedVmContainmentService(
            reopened,
            journal_service=journal,
            registration_lookup=b.service.registration_lookup,
            adapter_factory=b.service.adapter_factory,
        )
        result = service.reconcile(b.actor, b.request, approval.approval_id)
        assert result.kind == "reconciled" and result.observation.state == "off"
        assert b.calls == ["stop", "inspect"]
        assert not result.runtime_completion_acknowledged and not result.capacity_released
    finally:
        reopened.state.engine.dispose()


def test_owned_containment_intent_ack_loss_cannot_gain_checkpoint_during_stop(
    containment_bundle, monkeypatch
):
    b = containment_bundle
    _, approval = approve_containment(b)
    original = b.service.runtime.handle_authorized

    def fail_checkpoint(*args, **kwargs):
        raise DomainError("FIXTURE_CHECKPOINT_LOST", "Native ack unavailable", 409)

    monkeypatch.setattr(b.service.runtime, "handle_authorized", fail_checkpoint)
    with pytest.raises(DomainError):
        b.service.prepare(b.actor, b.request, approval.approval_id)
    monkeypatch.setattr(b.service.runtime, "handle_authorized", original)
    with b.app.state.repository.session_factory.begin() as session:
        session.get(SystemStateRow, 1).emergency_stop = True
    with pytest.raises(DomainError):
        b.service.prepare(b.actor, b.request, approval.approval_id)
    with pytest.raises(DomainError):
        b.service.stop(b.actor, b.request, approval.approval_id)
    assert not b.calls


def test_owned_containment_corrupt_effect_selector_cannot_hide_uncertain_claim(containment_bundle):
    b = containment_bundle
    _, approval = approve_containment(b)
    b.service.prepare(b.actor, b.request, approval.approval_id)
    b.mode["failure"] = True
    with pytest.raises(DomainError):
        b.service.stop(b.actor, b.request, approval.approval_id)
    with b.app.state.repository.session_factory.begin() as session:
        rows = list(
            session.scalars(
                select(AuditEventRow)
                .where(AuditEventRow.event_type == "development_validation.containment_entry")
                .order_by(AuditEventRow.sequence_number)
            )
        )
        event = rows[-1]
        payload = dict(event.payload)
        event.payload = {
            **payload,
            "payload": {**payload["payload"], "effectId": "foreign-selector"},
        }
    with pytest.raises(DomainError):
        b.service.stop(b.actor, b.request, approval.approval_id)
    with pytest.raises(DomainError):
        b.service.reconcile(b.actor, b.request, approval.approval_id)
    assert b.calls == ["stop"]


def test_owned_containment_native_transport_policy_is_part_of_exact_approval(containment_bundle):
    b = containment_bundle
    _, approval = approve_containment(b)
    b.service.prepare(b.actor, b.request, approval.approval_id)
    b.mode["script_digest"] = "c" * 64
    with pytest.raises(DomainError):
        b.service.stop(b.actor, b.request, approval.approval_id)
    assert not b.calls


def test_owned_containment_native_guard_rechecks_monotonic_bound_after_storage(
    containment_bundle, monkeypatch
):
    from app.validation_journal import containment

    b = containment_bundle
    plan, approval = approve_containment(b)
    b.service.prepare(b.actor, b.request, approval.approval_id)
    with b.service.leases._write() as session:
        b.service._append(plan, approval.approval_id, "claimed", b.actor, session)
    clock = [0.0]
    monkeypatch.setattr(containment, "monotonic", lambda: clock[0])
    guard = b.service._native_guard(b.actor, b.request, approval.approval_id, plan)
    original = b.service._acknowledged

    def delayed(*args, **kwargs):
        result = original(*args, **kwargs)
        clock[0] = 121.0
        return result

    monkeypatch.setattr(b.service, "_acknowledged", delayed)
    with pytest.raises(DomainError):
        guard(plan.source.registration.binding, "stop")
    assert not b.calls


def test_owned_containment_competing_native_claims_send_only_one_stop(containment_bundle):
    from concurrent.futures import ThreadPoolExecutor

    b = containment_bundle
    _, approval = approve_containment(b)
    b.service.prepare(b.actor, b.request, approval.approval_id)

    def stop_once():
        try:
            return b.service.stop(b.actor, b.request, approval.approval_id)
        except DomainError as error:
            return error.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: stop_once(), range(2)))
    assert b.calls.count("stop") == 1
    assert any(not isinstance(result, str) and result.kind == "observed" for result in results)
    assert all(
        not isinstance(result, str) or result == "CONTAINMENT_RECONCILIATION_REQUIRED"
        for result in results
    )


def test_owned_containment_missing_global_sequence_row_refuses_before_effect(containment_bundle):
    b = containment_bundle
    _, approval = approve_containment(b)
    b.service.prepare(b.actor, b.request, approval.approval_id)
    with b.app.state.repository.session_factory.begin() as session:
        session.delete(session.get(SystemStateRow, 1))
    with pytest.raises(DomainError) as error:
        b.service.stop(b.actor, b.request, approval.approval_id)
    assert error.value.code == "CONTAINMENT_RUNTIME_UNAVAILABLE"
    assert not b.calls


def test_guest_assignment_requires_observed_media_and_live_original_step(
    native_delivery_bundle, tmp_path
):
    import json

    from app.validation_runner.guest_backend import PublicationProfile

    _, effects, registration, capsule, plan = native_delivery_bundle
    intent = effects.prepare(registration, capsule, plan, "attach_media", "e" * 64, 65536)
    checked = []

    def bind():
        return effects.started_guest_binding(
            intent,
            capsule,
            enrollment_id="fixture-test",
            boot_id="77777777-1234-4234-8234-123456789abc",
            boundary_check=checked.append,
        )

    def refused():
        with pytest.raises(DomainError, match="acknowledged attachment"):
            bind()

    refused()
    current = effects.service.read(effects.actor, effects.workspace_id, effects.journal_id)
    for kind in ("step_intent", "step_started"):
        current = effects.service.advance(
            effects.actor,
            effects.workspace_id,
            effects.request,
            effects.journal_id,
            expected_sequence=current.sequence,
            kind=kind,
            gate=plan.commands[0].gate,
            command_run_id="first-guest-assignment",
        )
    from app.validation_runner.catalog import describe_invocations
    from app.validation_runner.guest_service import _decode
    from app.validation_runner.guest_systemd import invocation_unit, unit_slice

    def prepare_files(profile):
        return effects.preboot_files(
            intent,
            capsule,
            provisioning=profile,
            enrollment_id="fixture-test",
            command_key_id="command",
            observation_key_id="result",
            authority_check=lambda: None,
        )

    profile = delivery_profile()
    with pytest.raises(DomainError):
        prepare_files(profile.model_copy(update={"image_digest": "c" * 64}))
    refused()
    raw, units = prepare_files(profile)
    publication = PublicationProfile(
        provisioning=profile,
        systemd_run_sha256="a" * 64,
        systemctl_sha256="b" * 64,
        python_sha256="c" * 64,
        optical_device_number=2816,
        pnpm_sha256="d" * 64,
        package_sha256="e" * 64,
        lockfile_sha256="f" * 64,
    )
    with pytest.raises(DomainError, match="Guest assignment checkpoint changed"):
        effects.preboot_bundle(
            intent,
            capsule,
            profile=publication,
            enrollment_id="fixture-test",
            command_key_id="command",
            observation_key_id="result",
            authority_check=lambda: None,
            expected_snapshot_digest="d" * 64,
        )
    bundle = effects.preboot_bundle(
        intent,
        capsule,
        profile=publication,
        enrollment_id="fixture-test",
        command_key_id="command",
        observation_key_id="result",
        authority_check=lambda: None,
    )
    assert json.loads(bundle) == {
        "assignment": json.loads(raw),
        "profile": publication.model_dump(mode="json"),
        "units": {name: content.decode("ascii") for name, content in units.items()},
    }
    (tmp_path / "fixture-preboot.json").write_bytes(bundle)
    assert checked == []
    effects.claim(intent)
    refused()
    with pytest.raises(DomainError, match="acknowledged attachment"):
        prepare_files(profile)
    effects.complete(intent, delivery_observation(intent))
    assert prepare_files(profile) == (raw, units)
    binding = bind()
    assert checked == [binding]
    assert binding.vm_id == registration.binding.vm_id
    assert binding.started_digest == current.digest
    assert binding.command_run_id == "first-guest-assignment"
    assigned = _decode(raw, b"a" * 32, b"b" * 32, str(binding.boot_id), b"c" * 32)
    assert assigned.assignment.binding == binding
    assert assigned.assignment.provisioning_digest == registration.binding.provisioning_digest
    selected = next(item for item in describe_invocations(plan) if item.gate == binding.gate)
    assert len(units) == len(selected.invocations) + 1
    dropin = units["jarvis-validation.service.d/10-assignment.conf"]
    assert dropin.count(b"LoadCredential=") == 4 and b"Restart=no" in dropin
    for index in range(len(selected.invocations)):
        name = unit_slice(invocation_unit(binding.owner, binding.command_run_id, selected, index))
        assert name.encode() in dropin
        assert b"TasksMax=16\n" in units[name] and b"CPUQuota=100%\n" in units[name]
        assert (
            f"MemoryMax={min(selected.command.memory_limit_bytes, 1073741824)}\n".encode()
            in units[name]
        )
    effects.prepare(registration, capsule, plan, "detach_media", "e" * 64, 65536)
    refused()
    with pytest.raises(DomainError, match="acknowledged attachment"):
        prepare_files(profile)
    assert checked == [binding]


def test_default_asgi_app_is_not_created_by_factory_import(tmp_path):
    import os
    import subprocess
    import sys
    from pathlib import Path

    database = tmp_path / "must-not-be-created.db"
    subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            "import sys; sys.path.insert(0, sys.argv[1]); import app.main; "
            'assert "app" not in vars(app.main)',
            str(Path(__file__).resolve().parents[1]),
        ],
        cwd=tmp_path,
        env={
            **os.environ,
            "JARVIS_DATABASE_URL": f"sqlite:///{database.as_posix()}",
            "JARVIS_DATA_DIRECTORY": str(tmp_path),
        },
        capture_output=True,
        check=True,
    )
    assert not database.exists()


def test_protected_maintenance_reopens_runtime_without_starting_server(
    journal, tmp_path, monkeypatch
):
    import os
    from contextlib import contextmanager, nullcontext
    from datetime import timedelta
    from hashlib import sha256
    from pathlib import Path
    from types import SimpleNamespace

    from fastapi.testclient import TestClient
    from sqlalchemy.engine import make_url
    from sqlalchemy.exc import SQLAlchemyError

    from app.development_agent.native_validation import QueuedCommitStateReader
    from app.validation_journal import maintenance_entry
    from app.validation_journal.guest_boot import GuestBootClaim
    from app.validation_journal.guest_launcher import _require_maintenance_entry

    if os.name != "nt":
        pytest.skip("Windows protected maintenance profile")
    app, _, operator, _, _, _ = journal
    settings = app.state.settings
    database = Path(make_url(settings.database_url).database).resolve()
    profile = maintenance_entry.MaintenanceProfile(
        database=database,
        database_owner="S-1-5-32-544",
        operator_id=operator.actor_id,
        repositories={
            "fixture": {
                "repository_identity": "github.com/fixture/repo",
                "primary_root": str(tmp_path / "repo"),
                "worktree_root": str(tmp_path / "worktrees"),
            }
        },
        git_executable=tmp_path / "git.exe",
        git_sha256="a" * 64,
        collector_id="collector",
        receipt_key_id="key",
        system_root=Path(os.environ["SystemRoot"]),
        registration_id="registration",
        enrollment_id="enrollment",
        storage_digest="b" * 64,
        enrollment_digest="c" * 64,
        activation_digest="d" * 64,
        powershell_digest="e" * 64,
    )
    raw = profile.model_dump_json().encode()
    digest = sha256(raw).hexdigest()
    (tmp_path / f"controller-maintenance-{digest}.json").write_bytes(raw)
    claim = GuestBootClaim(
        journal_id="journal",
        started_digest="a" * 64,
        attachment_id="attachment",
        registration_id=profile.registration_id,
        enrollment_id=profile.enrollment_id,
        vm_id="12345678-1234-1234-1234-123456789abc",
        command_run_id="command",
        capsule_digest="b" * 64,
        plan_hash="c" * 64,
        stop_approval_id="approval",
        activation_digest=profile.activation_digest,
        deadline=datetime.now(UTC) + timedelta(minutes=1),
    )
    monkeypatch.setattr(
        maintenance_entry, "sys", SimpleNamespace(flags=SimpleNamespace(isolated=1))
    )
    monkeypatch.setenv(maintenance_entry.ROOT_ENV, str(tmp_path))
    monkeypatch.setenv(maintenance_entry.PROFILE_ENV, digest)
    monkeypatch.setenv("JARVIS_AUTO_MIGRATE", "true")
    monkeypatch.setenv("JARVIS_DEVELOPMENT_ENABLED", "true")
    monkeypatch.setenv("JARVIS_DEVELOPMENT_PROVIDER", "verified")
    monkeypatch.setenv("JARVIS_OPERATING_VERIFIER_TRUST_JSON", "untrusted worker environment")
    acls = []
    monkeypatch.setattr(maintenance_entry, "private_acl", lambda fd, sid: acls.append(sid))
    monkeypatch.setattr(
        maintenance_entry, "private_windows_acl", lambda handle, sid: acls.append(sid)
    )
    monkeypatch.setattr(maintenance_entry, "WindowsCollectorKey", lambda: lambda: b"v" * 32)
    opened = []

    @contextmanager
    def watch(reopened, pins, *, authority_check):
        authority_check()
        opened.append(reopened.app)
        assert reopened.app.state.engine is not app.state.engine
        assert isinstance(reopened.state_reader, QueuedCommitStateReader)
        assert pins.storage_root == tmp_path / "source-storage"
        assert reopened.app.state.remote_control_service.access.actor_id == operator.actor_id
        assert reopened.app.state.settings.model_execution_mode == "disabled"
        assert not reopened.app.state.development_provider_settings.enabled
        assert not reopened.app.state.settings.auto_migrate
        assert not reopened.app.state.settings.operating_verifier_trust_json
        yield reopened

    monkeypatch.setattr(maintenance_entry, "pinned_maintenance_watch", watch)
    _require_maintenance_entry(maintenance_entry.reopen_protected_maintenance)
    with maintenance_entry.reopen_protected_maintenance(claim) as reopened:
        with pytest.raises(RuntimeError, match="cannot start the application server"):
            with TestClient(reopened.app):
                pass
    assert len(acls) == 3
    with pytest.raises(DomainError):
        with maintenance_entry.reopen_protected_maintenance(
            claim.model_copy(update={"activation_digest": "f" * 64})
        ):
            pytest.fail("The mismatched activation reached the watchdog.")
    assert len(opened) == 1
    source_profile = maintenance_entry.ProtectedRuntimeProfile.model_validate(
        profile.model_dump(include=set(maintenance_entry.ProtectedRuntimeProfile.model_fields))
    )
    source_request, source_binding = object(), object()

    def stage(transfer, actor, workspace_id, request, journal_id, **options):
        assert isinstance(transfer.reader, QueuedCommitStateReader)
        assert transfer.journal.app.state.engine is not app.state.engine
        assert not transfer.journal.app.state.settings.auto_migrate
        assert actor.actor_id == operator.actor_id
        assert (workspace_id, request, journal_id) == ("workspace", source_request, "journal")
        assert options["registry_root"] == tmp_path
        assert options["storage_root"] == tmp_path / "source-storage"
        assert options["binding"] is source_binding
        assert options["enrollment_digest"] == profile.enrollment_digest
        options["authority_check"]()
        return "staged"

    monkeypatch.setattr(maintenance_entry, "stage_native_source", stage)
    monkeypatch.delenv(maintenance_entry.PROFILE_ENV)
    assert (
        maintenance_entry.stage_protected_gate_source(
            source_profile,
            operator.actor_id,
            "workspace",
            source_request,
            "journal",
            registry_root=tmp_path,
            enrollment_digest=profile.enrollment_digest,
            enrollment_id=profile.enrollment_id,
            binding=source_binding,
            authority_check=lambda: None,
        )
        == "staged"
    )
    assert not (tmp_path / "controller-activation-v1.json").exists()
    monkeypatch.setenv(maintenance_entry.PROFILE_ENV, digest)
    registration = object()
    fence = SimpleNamespace(
        registration=claim.registration_id,
        enrollment=claim.enrollment_id,
        activation=claim.activation_digest,
        delivery=SimpleNamespace(journal_id=claim.journal_id),
    )
    monkeypatch.setattr(
        maintenance_entry,
        "pinned_storage_registration",
        lambda root, digest: nullcontext(
            SimpleNamespace(registration=registration, journal_id=claim.journal_id)
        ),
    )
    maintenance_entry.preflight_protected_maintenance(
        registry_root=tmp_path,
        enrollment_digest=profile.enrollment_digest,
        fence=fence,
        registration=registration,
    )
    fence.delivery.journal_id = "foreign"
    with pytest.raises(DomainError):
        maintenance_entry.preflight_protected_maintenance(
            registry_root=tmp_path,
            enrollment_digest=profile.enrollment_digest,
            fence=fence,
            registration=registration,
        )
    missing = profile.model_copy(update={"database": tmp_path / "missing.sqlite"})
    with pytest.raises(SQLAlchemyError):
        maintenance_entry._open_runtime(missing)
    assert not missing.database.exists()


def test_configured_guest_boundary_requires_running_enrolled_vm(native_delivery_bundle):
    from types import SimpleNamespace
    from uuid import UUID

    from app.models.guest_observation import GuestCommandBinding
    from app.models.hyper_v_control import HyperVObservation
    from app.validation_journal.guest_launcher import _protected_boundary

    _, delivery, registration, capsule, plan = native_delivery_bundle
    attachment = delivery.prepare(registration, capsule, plan, "attach_media", "e" * 64, 65536)
    enrollment = SimpleNamespace(enrollmentId="guest-test", cpuCount=2, memoryBytes=4294967296)
    command = GuestCommandBinding(
        enrollment_id=enrollment.enrollmentId,
        vm_id=registration.binding.vm_id,
        boot_id=UUID("11111111-1111-1111-1111-111111111111"),
        owner=registration.owner,
        journal_id=delivery.journal_id,
        started_digest="a" * 64,
        capsule_digest=attachment.capsule_digest,
        execution_plan_hash=attachment.execution_plan_hash,
        command_run_id="command-test",
        gate=plan.commands[0].gate,
        invocation_digest="b" * 64,
    )
    clean = HyperVObservation(
        binding=registration.binding,
        observed_at=datetime.now(UTC),
        state="running",
        memory_assigned_bytes=enrollment.memoryBytes,
        memory_startup_bytes=enrollment.memoryBytes,
        cpu_count=enrollment.cpuCount,
        host_vm_uptime_seconds=2,
        host_cpu_usage_percent=0,
        connected_network_adapters=0,
        checkpoint_count=0,
        dynamic_memory=False,
        automatic_start="nothing",
    )
    current, inspected, checked = clean, [], []

    def inspect(binding):
        inspected.append(binding)
        return current

    guard = _protected_boundary(
        SimpleNamespace(adapter=SimpleNamespace(inspect=inspect)),
        attachment,
        enrollment,
        additional_check=checked.append,
    )
    with pytest.raises(DomainError):
        guard(command.model_copy(update={"journal_id": "unrelated-journal"}))
    assert not inspected
    guard(command)
    for change in (
        {"state": "off"},
        {"connected_network_adapters": 1},
        {"checkpoint_count": 1},
        {"dynamic_memory": True},
        {"automatic_start": "other"},
        {"cpu_count": 3},
        {"memory_assigned_bytes": enrollment.memoryBytes + 1},
        {"memory_startup_bytes": enrollment.memoryBytes // 2},
    ):
        current = clean.model_copy(update=change)
        with pytest.raises(DomainError):
            guard(command)
    assert inspected == [registration.binding] * 9
    assert checked == [command]


def test_protected_maintenance_opens_fixed_native_registry(
    native_delivery_bundle, tmp_path, monkeypatch
):
    import os
    from dataclasses import replace
    from hashlib import sha256
    from types import SimpleNamespace

    from app.models.validation_cleanup import RegisteredValidationVm
    from app.validation_journal import maintenance_watch
    from app.validation_runner import guest_registry

    if os.name != "nt":
        pytest.skip("Windows handle pinning")

    _, delivery, registration, _, _ = native_delivery_bundle
    registered = RegisteredValidationVm(registration=registration, journal_id=delivery.journal_id)
    raw = registered.model_dump_json().encode()
    storage_digest = sha256(raw).hexdigest()
    (tmp_path / f"controller-storage-{storage_digest}.json").write_bytes(raw)
    pins = maintenance_watch.MaintenanceDeploymentPins(
        registry_root=tmp_path,
        storage_root=tmp_path / "storage",
        system_root=tmp_path / "system",
        registration_id="registered",
        enrollment_id="enrolled",
        storage_digest=storage_digest,
        enrollment_digest="b" * 64,
        activation_digest="c" * 64,
        powershell_digest="e" * 64,
    )
    seen = []
    monkeypatch.setattr(
        maintenance_watch, "sys", SimpleNamespace(flags=SimpleNamespace(isolated=1))
    )
    monkeypatch.setattr(guest_registry, "private_acl", lambda fd, sid: seen.append(sid))

    def enrollment_record(root, enrollment, original, enrollment_id):
        assert (root, enrollment, original, enrollment_id) == (
            tmp_path,
            pins.enrollment_digest,
            registration.binding,
            pins.enrollment_id,
        )
        return SimpleNamespace(records={"hyper-v-validation-control.ps1": "f" * 64})

    monkeypatch.setattr(maintenance_watch, "read_maintenance_enrollment", enrollment_record)

    def guard(*args):
        return None

    with maintenance_watch.pinned_maintenance_watch(
        delivery.service, pins, authority_check=guard
    ) as watch:
        service = watch.containment
        assert service.registration_lookup(pins.registration_id, None) == registered
        watch.native_identity_verifier(registration, None)
        adapter = service._adapter(guard)
        assert adapter.transport.media_guard is None
        assert adapter.transport.script_digest == "f" * 64
        assert adapter.transport.executable_digest == pins.powershell_digest
        _, _, _, capsule, plan = native_delivery_bundle
        attachment = delivery.prepare(registration, capsule, plan, "attach_media", "e" * 64, 65536)
        native = watch.media_delivery(delivery, attachment)
        media = native.adapter.transport.media_guard
        binding = registration.binding
        original = (
            pins.storage_root / registration.allocation_name / "source.iso",
            "e" * 64,
            65536,
        )
        with pytest.raises(DomainError) as denied:
            media(binding, "attach_media", original)
        assert denied.value.code == "DELIVERY_CLAIM_REQUIRED"
        delivery.claim(attachment)
        media(binding, "attach_media", original)
        media(binding, "inspect_media", original)
        checkpoint = delivery._checkpoint

        def without_claim_ack(intent, entry):
            persisted, identifier, metadata = checkpoint(intent, entry)
            if intent == attachment and entry.kind == "claimed":
                persisted = None
            return persisted, identifier, metadata

        with monkeypatch.context() as lost:
            lost.setattr(delivery, "_checkpoint", without_claim_ack)
            recovered = watch.media_delivery(delivery, attachment)
            recovered.adapter.transport.media_guard(binding, "inspect_media", original)
            with pytest.raises(DomainError):
                recovered.adapter.transport.media_guard(binding, "attach_media", original)
        with pytest.raises(DomainError):
            media(binding, "attach_media", (original[0], "0" * 64, 65536))
        with pytest.raises(DomainError):
            native.adapter.guard(binding, "stop")
        observation = dict(
            vmId=str(binding.vm_id),
            hostMachineGuid=str(binding.host_machine_guid),
            ownershipDigest=binding.ownership_digest,
            mediaDigest="e" * 64,
            mediaBytes=65536,
            mediaState="attached",
            commandOutcome="unmeasured",
            executionAuthorized=False,
        )
        delivery.complete(attachment, observation)
        with pytest.raises(DomainError):
            media(binding, "attach_media", original)
        detach = delivery.prepare(registration, capsule, plan, "detach_media", "e" * 64, 65536)
        with pytest.raises(DomainError):
            media(binding, "detach_media", original)
        delivery.claim(detach)
        media(binding, "detach_media", original)
        with pytest.raises(DomainError):
            service.registration_lookup("foreign", None)
        with pytest.raises(DomainError):
            changed = registration.model_copy(update={"journal_digest": "a" * 64})
            watch.native_identity_verifier(changed, None)
    assert seen == ["S-1-5-32-544"]
    with pytest.raises(DomainError):
        service.registration_lookup(pins.registration_id, None)
    with pytest.raises(DomainError):
        media(binding, "detach_media", original)
    (tmp_path / f"controller-storage-{'0' * 64}.json").write_bytes(raw)
    with pytest.raises(DomainError, match="required safety check") as captured:
        with maintenance_watch.pinned_maintenance_watch(
            delivery.service, replace(pins, storage_digest="0" * 64), authority_check=guard
        ):
            pytest.fail("Changed storage registration was accepted")
    assert captured.value.code == "HYPERV_STORAGE_REGISTRATION_CHANGED"


@pytest.mark.parametrize(
    "case", ["pass", "lost", "shared", "stop", "detach_unclaimed", "detach_claimed"]
)
def test_protected_controller_single_dispatch(
    native_delivery_bundle, containment_bundle, monkeypatch, tmp_path, case
):
    from app.validation_runner.catalog import describe_invocations
    from app.validation_runner.guest_channel import NativeGuestObservationChannel
    from app.validation_runner.guest_command import NativeGuestCommandChannel
    from app.validation_runner.guest_evidence import GuestEvidenceCollector, seal_observations
    from tests.guest_evidence_testkit import observations

    _, effects, registration, capsule, plan = native_delivery_bundle
    intent = effects.prepare(registration, capsule, plan, "attach_media", "e" * 64, 65536)
    effects.claim(intent)
    effects.complete(intent, delivery_observation(intent))
    current = effects.service.read(effects.actor, effects.workspace_id, effects.journal_id)
    selected = describe_invocations(plan)[0]
    for kind in ("step_intent", "step_started"):
        current = effects.service.advance(
            effects.actor,
            effects.workspace_id,
            effects.request,
            effects.journal_id,
            expected_sequence=current.sequence,
            kind=kind,
            gate=selected.gate,
            command_run_id="exchange-command",
        )
    from app.validation_journal.guest_boot import GuestBootFence

    b = containment_bundle
    b.mode["script"] = tmp_path / "control.ps1"
    stop, approval = approve_containment(b)
    b.service.prepare(b.actor, b.request, approval.approval_id)
    fence = GuestBootFence(
        effects,
        b.service,
        maintenance_actor=b.actor,
        maintenance_request=b.request,
        stop_approval_id=approval.approval_id,
        registration_id="enrolled-1",
        enrollment_id="fixture-enrollment",
        activation_digest="b" * 64,
        authority_check=lambda: None,
    )
    claim = fence.claim(intent, capsule)
    sent = []
    reads = []

    def send(self, command, *, authority_check):
        authority_check()
        assert command.execution_deadline <= claim.deadline < stop.deadline
        sent.append(command)

    def receive(self, binding):
        assert sent[0].binding == binding and self.execution_deadline == sent[0].execution_deadline
        reads.append(binding)
        if case == "lost":
            raise OSError("uncertain")
        return seal_observations(
            binding,
            observations(binding.owner, binding.command_run_id, selected),
            key_id="guest-key",
            key_provider=lambda: b"g" * 32,
            authority_check=lambda: None,
        )

    monkeypatch.setattr(NativeGuestCommandChannel, "send", send)
    monkeypatch.setattr(NativeGuestObservationChannel, "receive", receive)

    def guard():
        if case == "stop" and sent:
            raise PermissionError("stopped")

    collector = GuestEvidenceCollector(
        collector_id="fixture",
        key_id="key-1",
        key_provider=lambda: KEY,
        guest_keys={("fixture-enrollment", "guest-key"): b"g" * 32},
        boundary_check=lambda b: None,
        authority_check=guard,
    )

    from app.validation_journal.guest_cutoff import CutoffClient

    cutoff = object.__new__(CutoffClient)
    cutoff.check = lambda c: None

    from app.validation_runner import guest_boot_proof

    def confirm(secret, active, check):
        check()
        return effects.started_guest_binding(
            intent,
            capsule,
            enrollment_id=active.enrollment_id,
            boot_id="77777777-1234-4234-8234-123456789abc",
            boundary_check=lambda b: None,
        )

    monkeypatch.setattr(guest_boot_proof, "authenticate_boot", confirm)

    def exchange():
        return effects.exchange_started_gate(
            intent,
            capsule,
            cutoff=cutoff,
            boot_fence=fence,
            boot_claim=claim,
            boot_key_provider=lambda: b"p" * 32,
            boundary_check=lambda b: None,
            authority_check=guard,
            command_key_id="host-command",
            command_key_provider=lambda: b"g" * 32 if case == "shared" else b"h" * 32,
            observation_key_id="guest-key",
            collector=collector,
        )

    passed = case in {"pass", "detach_unclaimed", "detach_claimed"}
    if passed:
        result = exchange()
        assert result.steps[-1].state == "measured"
        assert result.steps[-1].receipt.measurement.native_observation_digest
        assert fence.measured(intent, claim) == result
        with pytest.raises(DomainError):
            fence.measured(intent, claim.model_copy(update={"started_digest": "9" * 64}))
    else:
        with pytest.raises({"shared": DomainError, "lost": OSError, "stop": PermissionError}[case]):
            exchange()
        state = effects.service.read(effects.actor, effects.workspace_id, effects.journal_id)
        assert state.steps[-1].state == "started"
    if passed or case == "lost":
        with pytest.raises(DomainError):
            exchange()
    assert len(sent) == int(case != "shared")
    assert len(reads) == int(passed or case == "lost")

    if passed:
        import json
        from contextlib import nullcontext
        from dataclasses import replace
        from hashlib import sha256
        from types import SimpleNamespace

        from app.models.validation_cleanup import RegisteredValidationVm
        from app.validation_journal import guest_launcher, maintenance_watch
        from app.validation_runner import source_storage
        from app.validation_runner.guest_backend import PublicationProfile
        from app.validation_runner.guest_partition import SealedGuestPartition, _assigned_layout
        from app.validation_runner.source_transfer import NativeValidationTransfer

        context = maintenance_watch.MaintenanceWatchContext(
            containment=b.service,
            storage_root=tmp_path / "source-storage",
            native_identity_verifier=effects.native_verifier,
            registration_id=fence.registration,
            enrollment_id=fence.enrollment,
            activation_digest=fence.activation,
            authority_check=lambda: None,
        )

        def resume(worker=context, *, recover_detachment=False):
            monkeypatch.setattr(
                guest_launcher,
                "open_protected_controller",
                lambda: nullcontext(
                    (tmp_path, SimpleNamespace(enrollment_digest="a" * 64), worker)
                ),
            )
            return guest_launcher.advance_configured_settled_gate(
                intent.effect_id, approval.approval_id, recover_detachment=recover_detachment
            )

        def forbidden(*args, **kwargs):
            pytest.fail("Recovery attempted to reopen media or run a guest")

        monkeypatch.setattr(maintenance_watch, "reopen_source_capsule", forbidden)
        monkeypatch.setattr(guest_launcher, "run_enrolled_protected_gate", forbidden)

        with pytest.raises(DomainError):
            resume()
        b.service.stop(b.actor, b.request, approval.approval_id)
        with pytest.raises(DomainError, match="Source detachment has not settled"):
            resume()
        if case != "pass":
            from app.validation_runner import media
            from app.validation_runner.hyper_v import NativeHyperVTransport

            detached = effects.detach_intent(intent)
            calls = []

            def pin(root, original, frozen, execution_plan, *, authority_check, **kwargs):
                assert root == context.storage_root
                assert (original, frozen, execution_plan) == (registration, capsule, plan)
                assert kwargs == {
                    "image_digest": intent.image_digest,
                    "image_byte_count": intent.image_byte_count,
                }
                authority_check(root, original, frozen, execution_plan)
                return nullcontext(root / registration.allocation_name / "source.iso")

            native_state = "attached"

            def native(self, binding, operation, *, media=None):
                assert binding == registration.binding
                self.guard(binding, operation)
                calls.append(operation)
                if operation == "inspect":
                    return b.service._adapter(lambda *_: None).transport.invoke(binding, operation)
                self.media_guard(binding, operation, media)
                if operation == "detach_media":
                    assert case == "detach_unclaimed"
                    return delivery_observation(detached)
                assert operation == "inspect_media" and case == "detach_claimed"
                return {**delivery_observation(detached), "mediaState": native_state}

            monkeypatch.setattr(
                guest_launcher, "reopen_source_capsule", lambda *args, **kwargs: capsule
            )
            monkeypatch.setattr(guest_launcher, "pinned_source_media", pin)
            monkeypatch.setattr(media, "pinned_source_media", pin)
            monkeypatch.setattr(NativeHyperVTransport, "invoke", native)
            if case == "detach_claimed":
                effects.prepare(registration, capsule, plan, "detach_media", "e" * 64, 65536)
                effects.claim(detached)
                with pytest.raises(DomainError):
                    resume(recover_detachment=True)
                assert calls == ["inspect_media"]
                native_state = "detached"
            b.mode["state"] = "running"
            with pytest.raises(DomainError):
                resume(recover_detachment=True)
            b.mode["state"] = "off"
            resumed = resume(recover_detachment=True)
            assert resumed.steps[-1].gate == plan.commands[1].gate
            assert resumed.steps[-1].state == "started"
            assert b.calls.count("stop") == 1
            assert calls == (
                ["inspect", "detach_media"] if case == "detach_unclaimed" else ["inspect_media"] * 2
            )
            with effects.service.repository.sessions() as session:
                assert [entry.kind for entry in effects._history(session, detached)] == [
                    "intent",
                    "claimed",
                    "observed" if case == "detach_unclaimed" else "reconciled",
                ]
            return

        detached = effects.prepare(registration, capsule, plan, "detach_media", "e" * 64, 65536)
        effects.claim(detached)
        effects.complete(detached, delivery_observation(detached))

        with pytest.raises(DomainError):
            resume(replace(context, activation_digest="f" * 64))
        b.mode["state"] = "running"
        with pytest.raises(DomainError):
            resume()
        assert (
            effects.service.read(effects.actor, effects.workspace_id, effects.journal_id) == result
        )
        b.mode["state"] = "off"
        advance = effects.service.advance

        def lose_next_intent_ack(*args, **kwargs):
            advanced = advance(*args, **kwargs)
            assert kwargs["kind"] == "step_intent"
            assert advanced.steps[-1].state == "intended"
            raise OSError("next intent response lost")

        with monkeypatch.context() as patch:
            patch.setattr(effects.service, "advance", lose_next_intent_ack)
            with pytest.raises(OSError, match="next intent response lost"):
                resume()
        intended = effects.service.read(effects.actor, effects.workspace_id, effects.journal_id)
        assert intended.steps[-1].state == "intended"
        transfer = object.__new__(NativeValidationTransfer)
        transfer.journal = effects.service
        transfer.freeze = lambda *_: (capsule, b"native-fixture-source")
        monkeypatch.setattr(guest_launcher, "NativeValidationTransfer", lambda **kwargs: transfer)
        monkeypatch.setattr(source_storage, "os", SimpleNamespace(name="nt"))
        monkeypatch.setattr(
            source_storage, "sys", SimpleNamespace(flags=SimpleNamespace(isolated=1))
        )
        monkeypatch.setattr(source_storage, "read_maintenance_enrollment", lambda *_: None)
        medium = b"successor-fixture-iso"
        monkeypatch.setattr(source_storage, "build_source_media", lambda *args, **kwargs: medium)
        attempts = []

        def stage(
            storage, registry, binding, journal_id, original, image, sid, guard, *, started_digest
        ):
            guard()
            assert (storage, registry, binding) == (
                context.storage_root,
                tmp_path,
                registration.binding,
            )
            assert (journal_id, original, image) == (effects.journal_id, capsule, medium)
            assert not attempts
            successor_registration = registration.model_copy(
                update={
                    "allocation_name": source_storage._allocation_name(started_digest),
                    "service_sid": sid,
                }
            )
            attempts.append(
                RegisteredValidationVm(registration=successor_registration, journal_id=journal_id)
            )
            raise OSError("source receipt lost after creating files")

        def open_pin(root, digest):
            assert root == tmp_path and digest == "f" * 64
            return nullcontext(attempts[0])

        def reopen_media(
            storage, registered, original, execution_plan, *, authority_check, **limits
        ):
            authority_check(storage, registered, original, execution_plan)
            assert registered == attempts[0].registration and limits == {
                "image_digest": sha256(medium).hexdigest(),
                "image_byte_count": len(medium),
            }
            return nullcontext(storage / registered.allocation_name / "source.iso")

        monkeypatch.setattr(source_storage, "_stage_files", stage)
        monkeypatch.setattr(source_storage, "pinned_storage_registration", open_pin)
        monkeypatch.setattr(source_storage, "pinned_source_media", reopen_media)
        with pytest.raises(DomainError, match="requires reconciliation"):
            guest_launcher.stage_configured_successor_gate(intent.effect_id, approval.approval_id)
        guest_profile = PublicationProfile(
            provisioning=delivery_profile(),
            systemd_run_sha256="a" * 64,
            systemctl_sha256="b" * 64,
            python_sha256="c" * 64,
            optical_device_number=2816,
            pnpm_sha256="d" * 64,
            package_sha256="e" * 64,
            lockfile_sha256="f" * 64,
        )

        def recover_source(partition=None):
            return guest_launcher.stage_configured_successor_gate(
                intent.effect_id,
                approval.approval_id,
                resume_registration_digest="f" * 64,
                guest_profile=guest_profile,
                command_key_id="command",
                observation_key_id="observation",
                partition=partition,
            )

        result_source = recover_source()
        assert recover_source() == result_source
        resumed = result_source.snapshot
        assert resumed.steps[-1].command_run_id == intended.steps[-1].command_run_id
        assert resumed.steps[-1].state == "started"
        assert resumed.steps[-1].gate == plan.commands[1].gate
        assert resumed.steps[0] == result.steps[0]
        assert result_source.source.registration == attempts[0]
        assert result_source.attachment.effect_id != intent.effect_id
        bundle = json.loads(result_source.preboot_bundle)
        assignment = bundle["assignment"]
        assert assignment["preboot_binding"]["started_digest"] == resumed.digest
        assert assignment["preboot_binding"]["command_run_id"] == intended.steps[-1].command_run_id
        assert assignment["image_digest"] == result_source.attachment.image_digest
        assert assignment["command_key_id"] == "command"
        assert assignment["observation_key_id"] == "observation"
        assert bundle["profile"] == guest_profile.model_dump(mode="json")
        assert result_source.sealed_partition is None

        bundle_digest = sha256(result_source.preboot_bundle).hexdigest()
        prepared_layout = {
            "state": "assigned-reservations",
            "imageSha256": "1" * 64,
            "imageByteCount": 16384,
            "offsets": {"boot.key": 4096, "command.key": 8192, "observation.key": 12288},
            "bundleSha256": bundle_digest,
            "templateSha256": "2" * 64,
        }

        def prepared(**changes):
            raw = json.dumps(dict(prepared_layout, **changes)).encode("ascii")
            return guest_launcher.SuccessorPartition(
                "release-" + "3" * 7,
                tmp_path / "prepared.ext4",
                raw,
                sha256(raw).hexdigest(),
                prepared_layout["templateSha256"],
            )

        sealed = SealedGuestPartition(tmp_path / "protected" / "sealed.ext4", "4" * 64, 16384)
        seals = []

        def seal(
            root,
            release,
            path,
            *,
            layout,
            layout_digest,
            bundle_digest,
            template_digest,
            authority_check,
        ):
            assert (root, release, path) == (tmp_path, prepared().release, prepared().path)
            authority_check()
            _assigned_layout(layout, layout_digest, bundle_digest, template_digest=template_digest)
            seals.append(path)
            authority_check()
            return sealed

        monkeypatch.setattr(guest_launcher, "seal_assigned_guest_partition", seal)
        with pytest.raises(DomainError):
            recover_source(prepared(bundleSha256="0" * 64))
        with pytest.raises(DomainError):
            recover_source(prepared(templateSha256="0" * 64))
        assert not seals
        sealed_result = recover_source(prepared())
        assert sealed_result == result_source._replace(sealed_partition=sealed)
        assert seals == [prepared().path]
        with effects.service.repository.sessions() as session:
            assert [
                entry.kind for entry in effects._history(session, result_source.attachment)
            ] == ["intent"]
        successor_delivery = source_storage.staged_source_delivery(
            effects.service,
            effects.actor,
            effects.workspace_id,
            effects.request,
            effects.journal_id,
            tmp_path,
            result_source.source,
            fence.guard,
        )
        successor_delivery.claim(result_source.attachment)
        with pytest.raises(DomainError):
            recover_source(prepared())
        assert seals == [prepared().path]
        with pytest.raises(DomainError):
            resume()
        assert b.calls.count("stop") == 1


@pytest.mark.parametrize(
    "case",
    [
        "late_guard",
        "expired_gate",
        "insufficient_gate_time",
        "prepared",
        "restart",
        "stop_claimed",
        "no_checkpoint",
        "lost_ack",
        "changed_profile",
    ],
)
def test_guest_boot_requires_current_distinct_maintenance_and_one_claim(
    case, containment_bundle, native_delivery_bundle, monkeypatch
):
    from app.validation_journal.guest_boot import GuestBootFence

    _, delivery, registration, capsule, plan = native_delivery_bundle
    b = containment_bundle
    intent = delivery.prepare(registration, capsule, plan, "attach_media", "e" * 64, 65536)
    if case != "prepared":
        delivery.claim(intent)
        delivery.complete(intent, delivery_observation(intent))
    current = delivery.service.read(delivery.actor, delivery.workspace_id, delivery.journal_id)
    for kind in ("step_intent", "step_started"):
        current = delivery.service.advance(
            delivery.actor,
            delivery.workspace_id,
            delivery.request,
            delivery.journal_id,
            expected_sequence=current.sequence,
            kind=kind,
            gate=plan.commands[0].gate,
            command_run_id="guest-boot-command",
        )
    stop, approval = approve_containment(b)
    if case != "no_checkpoint":
        b.service.prepare(b.actor, b.request, approval.approval_id)

    if case == "prepared":
        from contextlib import nullcontext
        from pathlib import Path
        from types import SimpleNamespace

        from app.validation_journal import guest_launcher, maintenance_watch

        context = maintenance_watch.MaintenanceWatchContext(
            containment=b.service,
            storage_root=Path("registered-storage"),
            native_identity_verifier=delivery.native_verifier,
            registration_id="enrolled-1",
            enrollment_id="guest-test",
            activation_digest="b" * 64,
            authority_check=lambda: None,
        )
        profile = SimpleNamespace(
            enrollment_digest="a" * 64, collector_id="collector", receipt_key_id="receipt"
        )
        monkeypatch.setattr(
            guest_launcher,
            "open_protected_controller",
            lambda: nullcontext((context.storage_root.parent, profile, context)),
        )

        def read_capsule(root, original, *, authority_check):
            assert root == context.storage_root and original == intent
            authority_check()
            return capsule

        def execute(fence, watch, registered, frozen, **kwargs):
            assert fence.containment is b.service
            assert fence.request == b.request and fence.approval == approval.approval_id
            assert (watch, registered, frozen) == (context, registration, capsule)
            assert kwargs["attachment"] == intent and kwargs["receipt_key_id"] == "receipt"
            return "dispatched"

        monkeypatch.setattr(maintenance_watch, "reopen_source_capsule", read_capsule)
        monkeypatch.setattr(guest_launcher, "run_enrolled_protected_gate", execute)

        def launch(*, recover_attachment=False):
            return guest_launcher.run_configured_protected_gate(
                intent.effect_id,
                approval.approval_id,
                release="release-aaaaaaa",
                command_key_id="command",
                observation_key_id="observe",
                start_script_digest="c" * 64,
                boundary_check=lambda binding: None,
                recover_attachment=recover_attachment,
            )

        assert launch() == "dispatched"
        with pytest.raises(DomainError):
            launch(recover_attachment=True)
        delivery.claim(intent)
        with pytest.raises(DomainError):
            launch()
        assert launch(recover_attachment=True) == "dispatched"
        delivery.complete(intent, delivery_observation(intent))
        bound, original, frozen = context.open_prepared_gate(
            intent.effect_id, approval.approval_id, recover_attachment=True
        )
        bound.claim(original, frozen)
        with pytest.raises(DomainError):
            launch(recover_attachment=True)
        return

    def fence():
        return GuestBootFence(
            delivery,
            b.service,
            maintenance_actor=b.actor,
            maintenance_request=b.request,
            stop_approval_id=approval.approval_id,
            registration_id="enrolled-1",
            enrollment_id="guest-test",
            activation_digest="b" * 64,
            authority_check=lambda: None,
        )

    if case in {"expired_gate", "insufficient_gate_time"}:
        from contextlib import contextmanager

        from app.validation_journal.guest_boot import require_fresh_gate

        owner = fence()
        scope = delivery._started_scope
        elapsed = plan.commands[0].timeout_seconds + (1 if case == "expired_gate" else -144)
        aged = current.model_copy(
            update={"updated_at": datetime.now(UTC) - timedelta(seconds=elapsed)}
        )
        assert require_fresh_gate(current) == current.updated_at + timedelta(
            seconds=plan.commands[0].timeout_seconds - 145
        )
        with pytest.raises(DomainError):
            require_fresh_gate(aged)

        @contextmanager
        def delayed(*args, **kwargs):
            with scope(*args, **kwargs) as (session, snapshot, step, selected):
                assert snapshot == current
                yield session, aged, step, selected

        monkeypatch.setattr(delivery, "_started_scope", delayed)
        with pytest.raises(DomainError) as exc:
            owner.claim(intent, capsule)
        assert exc.value.code == (
            "GUEST_COMMAND_UNAVAILABLE" if case == "expired_gate" else "GUEST_BOOT_UNAVAILABLE"
        )
        with delivery.service.repository.sessions() as session:
            assert not owner._claims(session, current.intent.owner.task_id)
        return
    if case == "late_guard":
        from app.validation_journal import guest_boot

        owner = fence()
        checks = []

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return stop.deadline if len(checks) >= 2 else datetime.now(tz)

        monkeypatch.setattr(guest_boot, "datetime", Clock)
        owner.guard = lambda: checks.append(True)
        with pytest.raises(DomainError):
            owner.claim(intent, capsule)
        assert len(checks) >= 2
        with delivery.service.repository.sessions() as session:
            assert not owner._claims(session, current.intent.owner.task_id)
        return
    if case == "no_checkpoint":
        with pytest.raises(DomainError):
            fence().claim(intent, capsule)
        return
    if case == "lost_ack":
        f = fence()

        def lost(*args):
            raise OSError("claim response lost")

        monkeypatch.setattr(f, "require_current", lost)
        with pytest.raises(OSError):
            f.claim(intent, capsule)
    else:
        claim = fence().claim(intent, capsule)
        assert claim.vm_id == registration.binding.vm_id and claim.started_digest == current.digest
        assert claim.deadline < stop.deadline
        if case == "restart":
            from contextlib import nullcontext
            from dataclasses import replace
            from pathlib import Path

            from app.validation_journal import guest_launcher, maintenance_watch
            from app.validation_journal.maintenance_watch import MaintenanceWatchContext

            context = MaintenanceWatchContext(
                containment=b.service,
                storage_root=Path("registered-storage"),
                native_identity_verifier=delivery.native_verifier,
                registration_id="enrolled-1",
                enrollment_id="guest-test",
                activation_digest="b" * 64,
                authority_check=lambda: None,
            )
            peers = []

            def reopen(original):
                assert original == claim
                return nullcontext(context)

            def read_capsule(root, original, *, authority_check):
                assert original == intent and root == context.storage_root
                authority_check()
                return capsule

            def watch(pipe, fence, source, contents, original, *, ready):
                assert source == intent and contents == capsule and original == claim
                peers.append(fence)

            monkeypatch.setattr(guest_launcher, "watch_boot", watch)
            monkeypatch.setattr(maintenance_watch, "reopen_source_capsule", read_capsule)
            guest_launcher._monitor(nullcontext(), None, claim.model_dump_json(), reopen)
            (reopened,) = peers
            assert reopened.actor.actor_id == b.actor.actor_id
            assert reopened.request == b.request
            assert reopened.approval == approval.approval_id
            with pytest.raises(DomainError):
                replace(context, activation_digest="c" * 64).reopen(claim)
            with b.app.state.repository.session_factory.begin() as session:
                session.get(TaskLeaseRow, b.request.task_id).lease_token = "replacement-lease"
            with pytest.raises(DomainError):
                context.reopen(claim)
        elif case == "stop_claimed":
            closed = []
            monkeypatch.setattr(
                "app.validation_journal.guest_interlock.close_start",
                lambda adapter, binding, identity, **kw: closed.append(identity),
            )
            b.service.stop(b.actor, b.request, approval.approval_id)
            assert len(closed) == 1
            b.service.verify_off(b.actor, b.request, approval.approval_id)
            b.mode["state"] = "running"
            with pytest.raises(DomainError):
                b.service.verify_off(b.actor, b.request, approval.approval_id)
            with pytest.raises(DomainError):
                fence().require_current(intent, capsule, claim)
        elif case == "changed_profile":
            different = fence()
            different.activation = "c" * 64
            with pytest.raises(DomainError):
                different.require_current(intent, capsule, claim)
    with pytest.raises(DomainError):
        fence().claim(intent, capsule)
    with b.app.state.repository.session_factory() as session:
        events = list(
            session.scalars(
                select(AuditEventRow).where(
                    AuditEventRow.event_type == "development_validation.guest_boot_claim"
                )
            )
        )
        assert len(events) == 1
        assert (
            session.scalar(
                select(OutboxEventRow).where(
                    OutboxEventRow.event_type == events[0].event_type,
                    OutboxEventRow.sequence_number == events[0].sequence_number,
                )
            )
            is not None
        )


@pytest.mark.skipif(__import__("os").name != "nt", reason="Windows-native boot path")
@pytest.mark.parametrize(
    "case", ["ok", "revoked", "expired", "lost", "stale", "wrong_owner", "unarmed", "bad_stop"]
)
def test_guarded_virtual_machine_start_lifetime(tmp_path, monkeypatch, case):
    from contextlib import nullcontext
    from datetime import timedelta
    from types import SimpleNamespace as NS
    from uuid import uuid4

    from app.development_validation.planner import digest
    from app.validation_journal.guest_boot import GuestBootClaim, GuestBootFence
    from app.validation_runner import guest_registry, media
    from app.validation_runner.hyper_v import NativeHyperVAdapter, NativeHyperVTransport

    log = []
    fence = object.__new__(GuestBootFence)
    fence.delivery = object()
    fence.actor = fence.request = fence.approval = None
    fence.enrollment = "enrollment"
    fence.guard = lambda: None
    vm = uuid4()
    binding = NS(vm_id=vm, host_machine_guid=uuid4(), ownership_digest="a" * 64)
    claim = GuestBootClaim(
        journal_id="journal",
        started_digest="1" * 64,
        attachment_id="attachment",
        registration_id="registration",
        enrollment_id="enrollment",
        vm_id=vm,
        command_run_id="gate",
        capsule_digest="2" * 64,
        plan_hash="3" * 64,
        stop_approval_id="approval",
        activation_digest="4" * 64,
        deadline=datetime.now(UTC) + timedelta(seconds=-1 if case == "expired" else 60),
    )

    def stop(*args):
        log.append("stop")
        return NS(observation=NS(binding=binding, state="running" if case == "bad_stop" else "off"))

    fence.containment = NS(
        stop=stop,
        verify_off=lambda *a: NS(binding=binding),
        _configuration=lambda adapter: "fixture",
        _native_policy=lambda: "fixture",
    )
    fence.claim = lambda *a: claim
    fence.require_current = lambda *a: None
    from app.validation_journal.guest_boot import refuse
    from app.validation_journal.guest_cutoff import CutoffClient

    cutoff = object.__new__(CutoffClient)
    cutoff.check = lambda c: refuse() if case == "unarmed" else None
    cutoff.pipe = NS(close=lambda: None)
    intent = NS(
        registration=NS(binding=binding, allocation_name="owned"),
        image_digest="5" * 64,
        image_byte_count=12,
    )
    monkeypatch.setattr(
        media,
        "pinned_source_media",
        lambda *a, **kw: nullcontext(tmp_path / "owned" / "source.iso"),
    )
    monkeypatch.setattr(
        guest_registry,
        "pinned_offline_vm",
        lambda *a, **kw: nullcontext("other" if case == "wrong_owner" else fence.enrollment),
    )

    def start(script, script_digest, args, guard, timeout):
        guard()
        assert script == tmp_path / "start-enrolled-guest.ps1"
        assert args[args.index("-SourcePath") + 1] == str(tmp_path / "owned" / "source.iso")
        log.append("start")
        if case == "lost":
            raise OSError
        return dict(
            vmId=str(vm),
            claimDigest=digest(claim.model_dump(mode="json")),
            state="running",
            commandOutcome="unmeasured",
        )

    transport = object.__new__(NativeHyperVTransport)
    transport.script = tmp_path / "control.ps1"
    transport._pinned_powershell = start
    adapter = NativeHyperVAdapter(transport, authority_check=lambda *a: None)
    adapter.inspect = lambda b: NS(state="off" if case == "stale" else "running")
    delivery = media.NativeMediaDelivery(
        adapter, root=tmp_path, authority_check=lambda *a: None, durable_effect=fence.delivery
    )

    def run():
        with fence.running_gate(
            delivery,
            intent,
            NS(execution_plan=None),
            registry_root=tmp_path,
            enrollment_digest="6" * 64,
            start_script_digest="7" * 64,
            claim=claim,
            cutoff=cutoff,
        ) as active:
            assert active == claim
            log.append("entered")
            if case == "revoked":
                raise PermissionError

    if case == "ok":
        run()
    else:
        with pytest.raises({"revoked": PermissionError, "lost": OSError}.get(case, DomainError)):
            run()
    if case in {"expired", "wrong_owner", "unarmed"}:
        assert log == []
    elif case in {"stale", "lost"}:
        assert log == ["start", "stop"]
    else:
        assert log == ["start", "entered", "stop"]


def _watch_test_boot(pipe, raw, stopped, revoke, ready):
    from types import SimpleNamespace as NS

    from app.validation_journal.guest_boot import GuestBootClaim, GuestBootFence
    from app.validation_journal.guest_cutoff import watch_boot

    claim = GuestBootClaim.model_validate_json(raw)
    fence = object.__new__(GuestBootFence)

    def current(*args):
        ready.set()
        if revoke.is_set():
            raise PermissionError

    fence.require_current = current
    fence.stop_owned = lambda binding: stopped.set() if binding == claim.vm_id else None
    intent = NS(registration=NS(binding=claim.vm_id))
    try:
        watch_boot(pipe, fence, intent, None, claim)
    except (PermissionError, DomainError):
        pass


@pytest.mark.skipif(__import__("os").name != "nt", reason="Private Windows message pipe")
@pytest.mark.parametrize("case", ["disconnect", "preclosed", "revoked", "wrong", "dead"])
def test_independent_boot_cutoff(case):
    import multiprocessing
    from datetime import timedelta
    from uuid import uuid4

    from app.validation_journal.guest_boot import GuestBootClaim
    from app.validation_journal.guest_cutoff import CutoffClient

    claim = GuestBootClaim(
        journal_id="journal",
        started_digest="1" * 64,
        attachment_id="attach",
        registration_id="registration",
        enrollment_id="enrollment",
        vm_id=uuid4(),
        command_run_id="gate",
        capsule_digest="2" * 64,
        plan_hash="3" * 64,
        stop_approval_id="stop",
        activation_digest="4" * 64,
        deadline=datetime.now(UTC) + timedelta(seconds=45),
    )
    ctx = multiprocessing.get_context("spawn")
    sender, receiver = ctx.Pipe()
    if case == "preclosed":
        from types import SimpleNamespace as NS

        from app.validation_journal.guest_boot import GuestBootFence
        from app.validation_journal.guest_cutoff import watch_boot

        stopped_bindings = []
        fence = object.__new__(GuestBootFence)
        fence.require_current = lambda *_: None
        fence.stop_owned = stopped_bindings.append
        sender.close()
        watch_boot(receiver, fence, NS(registration=NS(binding=claim.vm_id)), None, claim)
        assert stopped_bindings == [claim.vm_id]
        return
    stopped, revoke, ready = ctx.Event(), ctx.Event(), ctx.Event()
    process = ctx.Process(
        target=_watch_test_boot, args=(receiver, claim.model_dump_json(), stopped, revoke, ready)
    )
    process.start()
    receiver.close()
    try:
        assert ready.wait(20)
        client = CutoffClient(sender, process.pid, claim)
        client.check(claim)
        with pytest.raises(DomainError):
            client.check(claim.model_copy(update={"vm_id": uuid4()}))
        if case == "disconnect":
            sender.close()
        elif case == "revoked":
            revoke.set()
        elif case == "wrong":
            sender.send_bytes(b"x" * 48)
        else:
            process.terminate()
            process.join(5)
            with pytest.raises((DomainError, EOFError, OSError)):
                client.check(claim)
            return
        assert stopped.wait(5)
        process.join(5)
        assert process.exitcode == 0
    finally:
        sender.close()
        if process.is_alive():
            process.terminate()
            process.join(5)


def _reopen_launcher_fixture(claim):
    """Spawn fixture. Never touches a real database, VM, or credential."""
    from contextlib import contextmanager
    from pathlib import Path
    from types import SimpleNamespace as NS

    from app.validation_journal.guest_boot import GuestBootFence
    from app.validation_journal.maintenance_watch import MaintenanceWatchContext

    fence = object.__new__(GuestBootFence)
    fence.require_current = lambda *a: None

    def stop(binding):
        if claim.journal_id == "fail" or binding != claim.vm_id:
            raise PermissionError

    fence.stop_owned = stop
    context = MaintenanceWatchContext(
        containment=NS(journal=NS(app=NS(state=NS()))),
        storage_root=Path("fixture-storage"),
        native_identity_verifier=lambda *_: None,
        registration_id=claim.registration_id,
        enrollment_id=claim.enrollment_id,
        activation_digest=claim.activation_digest,
        authority_check=lambda: None,
    )

    def resolve(self, received):
        assert self is context and received == claim
        return fence, NS(registration=NS(binding=claim.vm_id)), None

    @contextmanager
    def opened():
        original = MaintenanceWatchContext.reopen
        try:
            MaintenanceWatchContext.reopen = resolve
            yield context
        finally:
            MaintenanceWatchContext.reopen = original

    return opened()


@pytest.mark.skipif(__import__("os").name != "nt", reason="Private Windows message pipe")
@pytest.mark.parametrize(
    "case", ["ok", "fail", "mismatch", "lost", "untrusted", "unstaged", "unregistered"]
)
def test_protected_single_gate_launcher(monkeypatch, case, native_delivery_bundle):
    from contextlib import contextmanager
    from datetime import timedelta
    from types import SimpleNamespace as NS

    from app.validation_journal import guest_launcher as launcher
    from app.validation_journal.guest_boot import GuestBootClaim, GuestBootFence
    from app.validation_runner.media import NativeMediaDelivery

    _, effects, registration, _, _ = native_delivery_bundle
    events = []
    claim = GuestBootClaim(
        journal_id=case,
        started_digest="1" * 64,
        attachment_id="attach",
        registration_id="registration",
        enrollment_id="enrollment",
        vm_id=registration.binding.vm_id,
        command_run_id="gate",
        capsule_digest="2" * 64,
        plan_hash="3" * 64,
        stop_approval_id="stop",
        activation_digest="4" * 64,
        deadline=datetime.now(UTC) + timedelta(seconds=60),
    )
    fence = object.__new__(GuestBootFence)
    media = object.__new__(NativeMediaDelivery)
    result = object()
    fence.guard = lambda: None
    fence.enrollment, fence.activation = claim.enrollment_id, claim.activation_digest

    def preflight(*args):
        assert args[2] is registration
        assert args[3:5] == (claim.enrollment_id, claim.activation_digest)
        events.append("preflight")
        if case == "unstaged":
            launcher.refuse()

    def issue_claim(*_):
        events.append("claim")
        return claim

    monkeypatch.setattr(launcher, "verify_protected_start", preflight)
    fence.claim = issue_claim

    @contextmanager
    def run(*a, cutoff, **kw):
        events.append("start")
        cutoff.check(claim)
        try:
            yield claim
        finally:
            cutoff.pipe.close()
            cutoff.monitor.join(10)
            events.append("stopped" if cutoff.monitor.exitcode == 0 else "unknown")

    def exchange(*a, cutoff, boot_claim, **kw):
        assert boot_claim == claim
        cutoff.check(boot_claim)
        events.append("exchange")
        if case == "lost":
            raise OSError
        return result

    def measured(*a):
        events.append("verified")
        return object() if case == "mismatch" else result

    fence.running_gate = run
    fence.measured = measured
    fence.delivery = media.effects = effects
    monkeypatch.setattr(effects, "exchange_started_gate", exchange)
    monkeypatch.setattr(
        launcher, "sys", NS(flags=NS(isolated=case != "untrusted"), modules=launcher.sys.modules)
    )

    def execute():
        return launcher.run_protected_gate(
            fence,
            media,
            NS(registration=object() if case == "unregistered" else registration),
            None,
            registry_root=None,
            enrollment_digest=None,
            start_script_digest=None,
            reopen_maintenance=_reopen_launcher_fixture,
            boot_key_provider=None,
            command_key_id=None,
            command_key_provider=None,
            observation_key_id=None,
            boundary_check=None,
            collector=None,
        )

    if case == "ok":
        assert execute() is result
    else:
        with pytest.raises(OSError if case == "lost" else DomainError):
            execute()
    if case in {"untrusted", "unregistered"}:
        assert not events
    elif case == "unstaged":
        assert events == ["preflight"]
    else:
        assert events == [
            "preflight",
            "claim",
            "start",
            "exchange",
            "unknown" if case == "fail" else "stopped",
        ] + (["verified"] if case in {"ok", "mismatch"} else [])


@pytest.mark.parametrize("case", ["ok", "unstaged", "unbound_monitor", "foreign", "failed"])
def test_enrolled_gate_preserves_media_custody(monkeypatch, case, native_delivery_bundle):
    from contextlib import contextmanager
    from types import SimpleNamespace as NS

    from app.validation_journal import guest_launcher as launcher
    from app.validation_journal.guest_boot import GuestBootFence
    from app.validation_runner.media import NativeMediaDelivery
    from app.validation_runner.windows_credential_store import StagedGuestChannelKeys

    _, effects, registration, capsule, _ = native_delivery_bundle
    events = []
    fence = object.__new__(GuestBootFence)
    fence.enrollment, fence.activation = "enrollment", "activation"
    fence.guard = lambda: None
    delivery = object.__new__(NativeMediaDelivery)
    snapshot = object()
    intent = NS(registration=registration)

    def verify_detachment(detached):
        assert detached is intent
        events.append("detachment acknowledged")

    fence.delivery = delivery.effects = effects
    monkeypatch.setattr(effects, "require_detached", verify_detachment)
    monkeypatch.setattr(launcher, "os", NS(name="nt"))
    monkeypatch.setattr(launcher, "sys", NS(flags=NS(isolated=True), modules=launcher.sys.modules))

    def preflight(root, enrollment, target, enrollment_id, activation, script):
        assert args_match(root, enrollment, target, enrollment_id, activation, script)
        events.append("preflight")
        if case == "unstaged":
            launcher.refuse()

    def args_match(root, enrollment, target, enrollment_id, activation, script):
        return (
            root == "registry"
            and enrollment == "enrollment hash"
            and target is registration
            and enrollment_id == "enrollment"
            and activation == "activation"
            and script == "start hash"
        )

    @contextmanager
    def media(root, digest, hardware, native_registration, source, plan, **kwargs):
        assert (root, digest) == ("registry", "enrollment hash")
        assert hardware is delivery and native_registration is registration
        assert source is capsule and plan is capsule.execution_plan
        assert kwargs == {
            "image_digest": "media hash",
            "image_byte_count": 512,
            "authority_check": fence.guard,
        }
        events.append("attached")
        yield "other" if case == "foreign" else "enrollment", intent
        events.append("detached after verified stop")

    def load_keys(root, release, *, authority_check):
        assert (root, release) == ("registry", "release-abc1234")
        assert authority_check is fence.guard
        events.append("keys")
        return StagedGuestChannelKeys(b"a" * 32, b"b" * 32, b"c" * 32)

    def run(bound_fence, hardware, attached, source, **kwargs):
        assert bound_fence is fence and hardware is delivery and attached is intent
        assert source is capsule and kwargs["reopen_maintenance"] is _reopen_launcher_fixture
        assert kwargs["boot_key_provider"]() == b"a" * 32
        assert kwargs["command_key_provider"]() == b"b" * 32
        assert kwargs["collector"].keys == {("enrollment", "observation"): b"c" * 32}
        assert kwargs["collector"].key_provider() == b"d" * 32
        events.append("gate")
        if case == "failed":
            launcher.refuse()
        return snapshot

    monkeypatch.setattr(launcher, "verify_protected_start", preflight)
    monkeypatch.setattr(launcher, "enrolled_source_session", media)
    monkeypatch.setattr(launcher, "run_protected_gate", run)
    monkeypatch.setattr(launcher, "load_staged_guest_channel_keys", load_keys)

    def execute():
        return launcher.run_enrolled_protected_gate(
            fence,
            delivery,
            registration,
            capsule,
            registry_root="registry",
            enrollment_digest="enrollment hash",
            start_script_digest="start hash",
            image_digest="media hash",
            image_byte_count=512,
            reopen_maintenance=(lambda _: None)
            if case == "unbound_monitor"
            else _reopen_launcher_fixture,
            release="release-abc1234",
            command_key_id="command",
            observation_key_id="observation",
            boundary_check=lambda _: None,
            collector_id="collector",
            receipt_key_id="receipt",
            receipt_key_provider=lambda: b"d" * 32,
        )

    if case == "ok":
        assert execute() is snapshot
    else:
        with pytest.raises(DomainError):
            execute()
    assert (
        events
        == {
            "ok": [
                "preflight",
                "keys",
                "attached",
                "gate",
                "detached after verified stop",
                "detachment acknowledged",
            ],
            "unstaged": ["preflight"],
            "unbound_monitor": [],
            "foreign": ["preflight", "keys", "attached"],
            "failed": ["preflight", "keys", "attached", "gate"],
        }[case]
    )


@pytest.mark.parametrize(
    "case", ["stop_first", "start_finished", "parent_lost", "ambiguous", "reconcile"]
)
def test_stop_closes_one_start_before_settlement(tmp_path, monkeypatch, case):
    from types import SimpleNamespace as NS

    from app.validation_journal import guest_interlock as interlock

    identity = "e" * 64
    marker = tmp_path / f"start-{identity}.claim"
    seen = []
    states = iter(["off", "other", "running"])

    def inspect(binding):
        seen.append(next(states))
        return NS(state=seen[-1])

    adapter = NS(
        transport=NS(script=tmp_path / "control.ps1"), guard=lambda *_: None, inspect=inspect
    )
    if case == "start_finished":
        marker.write_bytes(b"running:" + identity.encode("ascii"))
    elif case != "stop_first":
        marker.write_bytes(b"\x00")
    monkeypatch.setattr(interlock, "sleep", lambda _: None)
    if case in ("ambiguous", "reconcile"):
        clock = iter((0, 300))
        monkeypatch.setattr(interlock, "monotonic", lambda: next(clock))
        with pytest.raises(DomainError, match="unresolved start"):
            interlock.close_start(
                adapter,
                None,
                identity,
                monitor_until=interlock.SETTLEMENT_SECONDS,
                reconciling=case == "reconcile",
            )
        assert seen == ([] if case == "reconcile" else ["off"])
        return
    # The original 18 s bound lost a late Running transition.
    clock = iter((0, 19, 32))
    monkeypatch.setattr(interlock, "monotonic", lambda: next(clock))
    interlock.close_start(adapter, None, identity, monitor_until=interlock.SETTLEMENT_SECONDS)
    assert seen == (["off", "other", "running"] if case == "parent_lost" else [])
    with pytest.raises(FileExistsError):
        marker.open("xb")


def _review_state():
    from app.models.development_validation import FileChange

    return state().model_copy(
        update={
            "changes": (
                FileChange(
                    path="apps/api/tests/test_duration.py",
                    before_hash="c" * 64,
                    after_hash="d" * 64,
                    before_mode="100644",
                    after_mode="100644",
                ),
            )
        }
    )


def test_supervised_review_scope_preserves_publication_requirements():
    from app.development_agent.source_validation_approval import review_plan
    from app.development_validation.evidence import build_execution_plan, verify_plan
    from app.validation_runner.catalog import describe_invocations

    current = _review_state()
    review = review_plan(current)
    assert verify_plan(review) == review
    assert review.validation.boundary == "iteration"
    assert tuple(c.gate for c in review.commands) == (
        "backend_ruff",
        "backend_tests",
        "repository_integrity",
    )
    assert review.validation.gates[1].targets == ("apps/api/tests/test_duration.py",)
    assert "tests/test_duration.py" in str(describe_invocations(review))
    publication = build_execution_plan(current, boundary="publication")
    assert publication.execution_plan_hash != review.execution_plan_hash
    assert {c.gate for c in publication.commands} == {
        "backend_ruff",
        "backend_tests",
        "frontend_typecheck",
        "frontend_lint",
        "frontend_tests",
        "frontend_build",
        "repository_integrity",
        "migrations",
    }
    assert all(not gate.targets for gate in publication.validation.gates)
    (single,) = current.changes
    for changes in (
        (),
        (single, single),
        (single.model_copy(update={"path": "apps/api/app/logic.py"}),),
        (single.model_copy(update={"path": "apps/api/tests/test_bad name.py"}),),
        (single.model_copy(update={"after_mode": "100755"}),),
        (single.model_copy(update={"before_mode": "120000"}),),
        (single.model_copy(update={"after_mode": None, "after_hash": None}),),
    ):
        with pytest.raises(DomainError) as denied:
            review_plan(current.model_copy(update={"changes": changes}))
        assert denied.value.code == "DEVELOPMENT_LOCAL_REVIEW_SCOPE"


def test_supervised_review_starts_once_and_is_not_publication(journal):
    from types import SimpleNamespace

    from app.validation_journal.supervised import _prepare, _summary

    app, actor, owner, standard, workspace_id, original = journal

    def read(row, session):
        return _review_state().model_copy(update={"base_sha": row.plan_json["base_sha"]})

    standard.state_reader = read
    local = ValidationJournalService(
        app, state_reader=read, receipt_verifier=standard.verifier, manual_purpose="review"
    )
    before = datetime.now(UTC)
    preview = local.preview(actor, workspace_id)
    decision = local.approve(
        owner, workspace_id, preview.execution_plan_hash, valid_for_seconds=3600
    )
    assert decision.expires_at >= before + timedelta(seconds=3600)
    scope = SimpleNamespace(workspace_id=workspace_id, validation_approval_id=decision.approval_id)
    request = original.model_copy(
        update={
            "approval_id": decision.approval_id,
            "expected_plan_hash": preview.execution_plan_hash,
        }
    )
    with pytest.raises(DomainError) as denied:
        standard.prepare(actor, workspace_id, request)
    assert denied.value.code == "VALIDATION_PLAN_CHANGED"
    first = _prepare(local, actor, scope, request)
    assert first.steps[-1].state == "started"
    assert first.steps[-1].gate == "backend_ruff"
    assert _prepare(local, actor, scope, request) == first
    assert len(entries(app)) == 3
    assert request.lease_token not in str(_summary(first))
    with pytest.raises(DomainError):
        _prepare(
            local,
            actor,
            SimpleNamespace(workspace_id=workspace_id, validation_approval_id="other"),
            request,
        )


def test_supervised_console_rejects_nonisolated_or_unapproved_inputs(monkeypatch, capsys):
    from types import SimpleNamespace

    from app.validation_journal import supervised

    cli = supervised.parser()
    for invalid in (
        ["run", "--attachment", "attach"],
        ["run", "--attachment", "a", "--stop-approval", "b", "--command", "shell"],
        ["stage", "--storage", "../input"],
        ["seal", "--bundle", "a" * 64],
        ["advance", "--attachment", "a", "--stop-approval", "b", "--recover-attachment"],
    ):
        with pytest.raises(SystemExit):
            cli.parse_args(invalid)
    monkeypatch.setattr(supervised, "sys", SimpleNamespace(flags=SimpleNamespace(isolated=False)))
    monkeypatch.setattr(
        supervised,
        "parser",
        lambda: SimpleNamespace(parse_args=lambda: SimpleNamespace(action="stage")),
    )
    monkeypatch.setattr(supervised, "_stage", lambda _: pytest.fail("no effect"))
    assert supervised.main() == 1
    assert "GUEST_BOOT_UNAVAILABLE" in capsys.readouterr().out


def test_supervised_settlement_uses_the_exact_gate_and_replays_without_boot(monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace as NS

    from app.validation_journal import supervised as cli

    records = []
    profile = NS(
        supervised=NS(operator_sid="owner", maintenance_actor_id=None),
        storage_digest="1" * 64,
        activation_digest="2" * 64,
    )
    step = NS(state="measured", gate="backend_tests", receipt=NS(measurement=NS(outcome="passed")))
    previous = NS(digest="3" * 64, steps=(step,), state="active", intent=NS(journal_id="journal"))
    intent = NS(effect_id="attachment", validation_journal_id="journal")
    fence = NS(
        guard=lambda: None,
        recover_measurement=lambda entry, **kw: previous,
        delivery=NS(require_detached=lambda entry: records.append(("detach", entry))),
    )
    context = NS(
        open_settled_gate=lambda att, stop: (fence, intent),
        containment=NS(journal=NS(app=NS(state=NS()))),
    )
    monkeypatch.setattr(
        cli, "open_protected_controller", lambda: nullcontext(("root", profile, context))
    )
    monkeypatch.setattr(cli, "_elevated_owner", lambda: "owner")
    monkeypatch.setenv(cli.PROFILE_ENV, "4" * 64)
    monkeypatch.setattr(cli, "_verify_settlement_off", lambda f, i: records.append(("off", i)))
    monkeypatch.setattr(
        cli, "_advance_settled_gate", lambda f, i, m: records.append(("next", i)) or m
    )
    monkeypatch.setattr(
        cli, "_store_record", lambda r, k, doc, g: records.append((k, doc)) or "5" * 64
    )
    monkeypatch.setattr(cli, "run_enrolled_protected_gate", lambda *a, **kw: pytest.fail("no boot"))
    args = cli.parser().parse_args(
        ["advance", "--attachment", "attachment", "--stop-approval", "stop"]
    )
    assert cli._gate(args)["settlement"] == "5" * 64
    assert [r[0] for r in records] == ["detach", "off", "next", "controller-settled"]
    assert records[-1][1]["maintenance"] == "4" * 64
    records.clear()
    step.receipt.measurement.outcome = "failed"
    answer = cli._gate(args)
    assert answer["steps"][0]["outcome"] == "failed"
    assert [r[0] for r in records] == ["detach", "off", "controller-settled"]
    records.clear()

    def uncertain(*args):
        cli.refuse()

    monkeypatch.setattr(cli, "_verify_settlement_off", uncertain)
    with pytest.raises(DomainError):
        cli._gate(args)
    assert records == [("detach", intent)]


@pytest.mark.parametrize("gate", ["backend_tests", "repository_integrity"])
def test_supervised_successor_refuses_an_unclosed_stop(gate):
    """A crash after journal advance cannot unlock staging or verdict."""
    from contextlib import nullcontext
    from types import SimpleNamespace as NS

    from app.validation_journal import supervised as cli

    scope = NS(
        purpose="review",
        task_id="source",
        workspace_id="workspace",
        maintenance_actor_id="monitor",
        maintenance_task_ids=("first", "second"),
        validation_approval_id="approval",
        execution_plan_hash="e" * 64,
    )
    names = ("backend_ruff", "backend_tests", "repository_integrity")
    steps = tuple(
        NS(
            gate=name,
            state="started" if name == gate else "measured",
            command_run_id="run-" + name,
            receipt=NS(measurement=NS(outcome="passed")),
        )
        for name in names[: names.index(gate) + 1]
    )
    snapshot = NS(intent=NS(owner=NS(approval_id="approval"), journal_id="journal"), steps=steps)
    reader = NS(get=lambda *_: NS(status="in_progress", result=None))
    journal = NS(prepare=lambda *_: snapshot, repository=NS(sessions=lambda: nullcontext(reader)))
    with pytest.raises(DomainError):
        cli._prepare(journal, object(), scope, object())


def _waiting_cutoff(raw, released, pipe, prepared, ready):
    """Exercise the real standby protocol using an independent, inert child."""
    from contextlib import contextmanager
    from types import SimpleNamespace as NS

    from app.validation_journal import guest_launcher
    from app.validation_journal.guest_boot import GuestBootClaim

    claim = GuestBootClaim.model_validate_json(raw)

    @contextmanager
    def controller():
        with _reopen_launcher_fixture(claim) as context:
            try:
                yield None, NS(supervised=True), context
            finally:
                released.set()

    guest_launcher.open_protected_controller = controller
    guest_launcher._standby_monitor(pipe, prepared, ready)


@pytest.mark.skipif(__import__("os").name != "nt", reason="Private Windows message pipe")
@pytest.mark.parametrize("case", ["run", "cancel", "changed"])
def test_supervised_standby_uses_exactly_one_fresh_claim(monkeypatch, case):
    import multiprocessing
    import sys
    from datetime import timedelta
    from functools import partial
    from types import SimpleNamespace as NS
    from uuid import uuid4

    from app.validation_journal import guest_launcher as launcher
    from app.validation_journal.guest_boot import GuestBootClaim

    claim = GuestBootClaim(
        journal_id="journal",
        started_digest="1" * 64,
        attachment_id="attach",
        registration_id="registration",
        enrollment_id="enrollment",
        vm_id=uuid4(),
        command_run_id="gate",
        capsule_digest="2" * 64,
        plan_hash="3" * 64,
        stop_approval_id="stop",
        activation_digest="4" * 64,
        deadline=datetime.now(UTC) + timedelta(seconds=60),
    )
    released = multiprocessing.get_context("spawn").Event()
    monkeypatch.setattr(launcher, "sys", NS(flags=NS(isolated=True), modules=sys.modules))
    monkeypatch.setattr(
        launcher, "_standby_monitor", partial(_waiting_cutoff, claim.model_dump_json(), released)
    )
    with launcher.prepare_supervised_monitor() as child:
        child.wait()
        assert not child.used and not released.is_set()
        with pytest.raises(DomainError), launcher.prepare_supervised_monitor():
            pytest.fail("second supervisor")
        with pytest.raises(DomainError), launcher._watchdog(claim, _reopen_launcher_fixture):
            pytest.fail("standby accepted a foreign resolver")
        if case == "changed":
            altered = claim.model_copy(update={"vm_id": uuid4()})
            with (
                pytest.raises(DomainError),
                launcher._watchdog(altered, launcher.reopen_protected_maintenance),
            ):
                pytest.fail("wrong VM claim")
        elif case == "run":
            with launcher._watchdog(claim, launcher.reopen_protected_maintenance) as client:
                assert child.used and not released.is_set()
                client.check(claim)
            with (
                pytest.raises(DomainError),
                launcher._watchdog(claim, launcher.reopen_protected_maintenance),
            ):
                pytest.fail("standby consumed twice")
    assert released.wait(5) and launcher._standby.get() is None


def test_combined_stage_seals_only_the_unclaimed_original_bundle(
    native_delivery_bundle, monkeypatch, tmp_path, capsys
):
    import json
    from hashlib import sha256
    from types import SimpleNamespace as NS

    from app.validation_journal import supervised as cli
    from app.validation_runner.guest_backend import PublicationProfile

    _, effects, registration, capsule, plan = native_delivery_bundle
    guest = PublicationProfile(
        provisioning=delivery_profile(),
        systemd_run_sha256="a" * 64,
        systemctl_sha256="b" * 64,
        python_sha256="c" * 64,
        optical_device_number=2816,
        pnpm_sha256="d" * 64,
        package_sha256="e" * 64,
        lockfile_sha256="f" * 64,
    )
    scope = NS(
        release="release-" + "a" * 40,
        enrollment_sha256="a" * 64,
        guest_profile_sha256="b" * 64,
        template_sha256=guest.provisioning.image_digest,
        template_layout_sha256="e" * 64,
        workspace_id=effects.workspace_id,
        validation_approval_id=effects.request.approval_id,
        command_key_id="command",
        observation_key_id="result",
    )
    enrolled = NS(
        hostMachineGuid=registration.binding.host_machine_guid,
        vmId=registration.binding.vm_id,
        ownershipDigest=registration.binding.ownership_digest,
        enrollmentId="fixture-test",
    )
    staged = NS(
        registration_digest="6" * 64, capsule=capsule, image_byte_count=65536, image_digest="e" * 64
    )
    records = {}
    sealed = []

    def store(root, kind, content, recheck):
        recheck()
        records[kind] = content
        return sha256(
            content if isinstance(content, bytes) else json.dumps(content).encode()
        ).hexdigest()

    def seal(root, selected, bundle, collector, recheck):
        assert selected is scope and bundle == records["guest-preboot"]
        recheck()
        sealed.append(bundle)
        return "f" * 64, NS(sha256="7" * 64, byte_count=8192)

    def stage(*args, **kwargs):
        assert kwargs["binding"].vm_id == enrolled.vmId
        assert kwargs["binding"].provisioning_digest == registration.binding.provisioning_digest
        assert kwargs["resume_registration_digest"] in (None, staged.registration_digest)
        intent = effects.prepare(
            registration,
            capsule,
            plan,
            "attach_media",
            staged.image_digest,
            65536,
            expected_snapshot_digest=kwargs["expected_snapshot_digest"],
        )
        return staged, intent

    monkeypatch.setenv(cli.PROFILE_ENV, "8" * 64)
    monkeypatch.setattr(
        cli, "_public_record", lambda *a: guest if a[-1] is PublicationProfile else enrolled
    )
    monkeypatch.setattr(cli, "NativeValidationTransfer", lambda **kw: None)
    monkeypatch.setattr(cli, "stage_native_source", stage)
    monkeypatch.setattr(cli, "staged_source_delivery", lambda *a: effects)
    monkeypatch.setattr(cli, "_store_record", store)
    monkeypatch.setattr(cli, "collector_provider", lambda p: None)
    monkeypatch.setattr(cli, "seal_template", seal)

    def apply(*argv):
        return cli._staged(
            cli.parser().parse_args(argv),
            tmp_path,
            NS(supervised=scope),
            effects.service,
            effects.actor,
            effects.request,
            lambda: None,
        )

    first = apply("stage")
    assert "seal" not in first and not sealed
    with pytest.raises(DomainError):
        apply("seal", "--storage", first["storage"], "--bundle", "9" * 64)
    assert not sealed
    combined = apply("stage", "--seal", "--storage", first["storage"])
    assert json.loads(capsys.readouterr().out)["staged"] == first
    assert first["bundle"] == sha256(sealed[0]).hexdigest()
    assert apply("seal", "--storage", first["storage"], "--bundle", first["bundle"]) == combined
    intent = effects.prepare(
        registration, capsule, plan, "attach_media", staged.image_digest, 65536
    )
    effects.claim(intent)
    with pytest.raises(DomainError):
        apply("stage", "--seal", "--storage", first["storage"])
    assert sealed == [records["guest-preboot"]] * 2
