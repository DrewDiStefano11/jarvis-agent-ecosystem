"""Offline, isolated exercise of the operator flow with transport and custody fixtures."""

import json
import os
import subprocess
import sys
import time
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from app.development_agent import owner_trial as trial
from tests.native_git import native_git_executable


def test_confirmation_retries_the_same_operation(monkeypatch, capsys):
    terminal = SimpleNamespace(isatty=lambda: True)
    monkeypatch.setattr(trial, "sys", SimpleNamespace(stdin=terminal, stdout=terminal))
    current = "a" * 64
    previous = "b" * 64
    responses = iter(("", f"approve {previous}", current, f"approve {current}"))
    prompts = []

    def respond(prompt):
        prompts.append(prompt)
        return next(responses)

    monkeypatch.setattr("builtins.input", respond)
    trial.consent("inspect registered Git metadata", {"detail": "Review me"}, current)

    output = capsys.readouterr().out
    assert prompts == ["Approve inspect registered Git metadata, or type decline > "] * 4
    assert output.count(f"Approval input: approve {current}") == 4
    assert output.count("Review me") == 1
    assert "No approval entered" in output
    assert output.count("Input did not match this operation") == 2


@pytest.mark.parametrize("interruption", ["decline", EOFError, KeyboardInterrupt])
def test_confirmation_can_be_declined(monkeypatch, interruption):
    from app.core.errors import DomainError

    terminal = SimpleNamespace(isatty=lambda: True)
    monkeypatch.setattr(trial, "sys", SimpleNamespace(stdin=terminal, stdout=terminal))

    def respond(_):
        if interruption == "decline":
            return interruption
        raise interruption

    monkeypatch.setattr("builtins.input", respond)
    with pytest.raises(DomainError) as refused:
        trial.consent("reserve the disposable workspace", {})
    assert refused.value.code == "OWNER_TRIAL_REFUSED"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("elapsed", "failure"),
    [
        (0, None),
        (trial.WINDOW + 1, None),
        (trial.WINDOW + 3, None),
        (0, "reload"),
        (0, "claim"),
        (0, "scope"),
    ],
)
async def test_desktop_abandonment_releases_the_original_lease(
    tmp_path, monkeypatch, capsys, elapsed, failure
):
    from datetime import UTC, datetime, timedelta

    from sqlalchemy import select

    from app.agent_runtime.service import AgentRuntimeService
    from app.core.errors import DomainError
    from app.db.models import AuditEventRow, TaskLeaseRow
    from app.models.agent_runtime import ClaimAgentRunCommand
    from app.repositories.sqlalchemy import SqlAlchemyRepository

    for name in ("source", "trees", "data"):
        (tmp_path / name).mkdir()
    monkeypatch.chdir(tmp_path)
    for key in tuple(os.environ):
        if key.upper().startswith("JARVIS_"):
            monkeypatch.delenv(key)
    terminal = SimpleNamespace(isatty=lambda: True)
    monkeypatch.setattr(
        trial,
        "sys",
        SimpleNamespace(stdin=terminal, stdout=terminal, stderr=sys.stderr, executable="python"),
    )
    started = now = datetime.now(UTC)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now.astimezone(tz) if tz else now.replace(tzinfo=None)

    monkeypatch.setattr(trial, "datetime", Clock)
    monkeypatch.setattr(trial.owner_run, "datetime", Clock)
    monkeypatch.setattr("app.identity.service.now", lambda: now)
    monkeypatch.setattr("app.repositories.task_leases.datetime", Clock)
    release = trial.Release(
        operator_sid="S-1-5-21-1-2-3-1001",
        release="release-" + "a" * 40,
        **{name: "a" * 64 for name in trial.Release.model_fields if name.endswith("sha256")},
    )
    workspace_inputs = iter(("", "approve " + "b" * 64, "decline"))

    def respond(prompt):
        nonlocal now
        if prompt.startswith("Approve enroll "):
            now += timedelta(seconds=2)
            return capsys.readouterr().out.split("Approval input: ")[-1].strip()
        assert prompt.startswith("Approve reserve the disposable workspace,")
        answer = next(workspace_inputs)
        if elapsed and answer == "decline":
            now = started + timedelta(seconds=elapsed)
        return answer

    monkeypatch.setattr("builtins.input", respond)
    scope_file = tmp_path / "review-scope.json"
    error_code = "OWNER_TRIAL_REFUSED"
    if failure == "reload":
        error_code = "TEST_RELOAD_FAILED"
        reload_repository = SqlAlchemyRepository.reload
        fault_injected = False

        def fail_acquisition_reload(repository):
            nonlocal fault_injected
            with repository.session_factory() as session:
                if not fault_injected and session.scalar(select(TaskLeaseRow.task_id).limit(1)):
                    fault_injected = True
                    raise DomainError(error_code, "Fault after acquisition committed.", 409)
            return reload_repository(repository)

        monkeypatch.setattr(SqlAlchemyRepository, "reload", fail_acquisition_reload)

    if failure == "claim":
        error_code = "TEST_CLAIM_FAILED"
        handle = AgentRuntimeService.handle_authorized

        def fail_runtime_claim(self, command, actor, **kwargs):
            if isinstance(command, ClaimAgentRunCommand):
                raise DomainError(error_code, "Fault after the lease was acquired.", 409)
            return handle(self, command, actor, **kwargs)

        monkeypatch.setattr(AgentRuntimeService, "handle_authorized", fail_runtime_claim)

    if failure == "scope":
        error_code = "TEST_SCOPE_WRITE_FAILED"

        async def proposed(*_):
            return object(), object()

        monkeypatch.setattr(trial, "workspace", lambda *_: ("workspace-fixture", object()))
        monkeypatch.setattr(trial, "propose", proposed)
        queued = SimpleNamespace(queue_id="a" * 64)
        approved = SimpleNamespace(
            approval_id="approval-fixture", plan=SimpleNamespace(execution_plan_hash="b" * 64)
        )
        monkeypatch.setattr(trial, "review", lambda *_: (queued, approved))

    def persist_scope(_):
        assert failure == "scope"
        scope_file.write_text("partial", encoding="utf-8")
        raise DomainError(error_code, "Fault while persisting the protected scope.", 409)

    with pytest.raises(DomainError) as refused:
        await trial.exercise(
            tmp_path,
            release,
            "a" * 40,
            "c" * 64,
            persist_scope,
        )
    assert refused.value.code == error_code
    if failure == "scope":
        assert scope_file.read_text(encoding="utf-8") == "partial"
    else:
        assert not scope_file.exists()
    assert list((tmp_path / "trees").iterdir()) == []

    repository = trial.RepositoryPolicy(
        repository_identity=trial.REPO,
        primary_root=str(tmp_path / "source"),
        worktree_root=str(tmp_path / "trees"),
    )
    with trial.application(tmp_path, repository, release, "c" * 64) as app:
        assert app.state.repository.system_control_snapshot().emergencyStop == (elapsed == 0)
        with app.state.task_leases.session_factory() as session:
            assert session.scalars(select(TaskLeaseRow)).all() == []
            events = session.scalars(select(AuditEventRow.event_type)).all()
    assert events.count("task.lease.acquired") == 1
    cleanup_event = "task.lease.expired" if elapsed > trial.WINDOW + 2 else "task.lease.released"
    assert events.count(cleanup_event) == 1
    assert "self_build.workspace.approved" not in events


@pytest.mark.skipif(os.name != "nt", reason="Windows-only native worktree custody")
@pytest.mark.timeout(1250)
@pytest.mark.asyncio
async def test_operator_acceptance(tmp_path, monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace

    from app.core.errors import DomainError
    from app.model_providers.ollama import OllamaProvider
    from app.model_qualification.runner import run_fixture_qualification
    from app.validation_journal import maintenance_entry as entry
    from app.validation_journal import supervised
    from app.validation_runner.source_transfer import NativeValidationTransfer

    start = time.monotonic()
    git = native_git_executable()
    monkeypatch.setattr(trial, "GIT", git)
    root = tmp_path / "source"
    for d in (root, tmp_path / "trees", tmp_path / "data"):
        d.mkdir()

    def g(*args):
        env = {
            key: os.environ[key]
            for key in ("SYSTEMROOT", "WINDIR", "TEMP", "TMP")
            if key in os.environ
        }
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0")
        return (
            subprocess.run(
                [str(git), "-c", "core.hooksPath=" + os.devnull, *args],
                check=True,
                capture_output=True,
                cwd=root,
                env=env,
            )
            .stdout.strip()
            .decode()
        )

    g("init", "--template=", "--initial-branch=main")
    for file, data in (
        (trial.SUBJECT, b"def validate_slots(offsets, image_length):\n    pass\n"),
        ("scripts/marker.txt", b"temporary\n"),
        ("apps/api/tests/__init__.py", b""),
    ):
        path = root / file
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    g("add", "--all")
    g(
        "-c",
        "user.name=Fixture",
        "-c",
        "user.email=owner@example.invalid",
        "-c",
        "commit.gpgsign=false",
        "commit",
        "-m",
        "base",
    )
    base = g("rev-parse", "HEAD")
    g("remote", "add", "origin", "https://" + trial.REPO + ".git")
    g("update-ref", "refs/remotes/origin/main", base)
    (fixture,) = await run_fixture_qualification(
        personas=("fixture-model/qualified",), roles=["coding"]
    )
    profile = fixture.model_dump(mode="json") | {
        "inference_mode": "installed_local",
        "warnings": [],
        "provider": "ollama",
        "model": trial.MODEL,
        "run": {"local_model_digest": "a" * 64},
    }
    path = tmp_path / "data/model-qualification/approved/coding"
    path.mkdir(parents=True)
    raw = json.dumps(profile).encode()
    coding = sha256(raw).hexdigest()
    (path / (coding + ".json")).write_bytes(raw)
    release = trial.Release(
        operator_sid="S-1-5-21-1-2-3-1001",
        release="release-" + "2" * 40,
        git_sha256=sha256(Path(git).read_bytes()).hexdigest(),
        **{
            k: sha256(k.encode()).hexdigest()
            for k in trial.Release.model_fields
            if k.endswith("sha256") and k != "git_sha256"
        },
    )
    monkeypatch.chdir(tmp_path)
    for key in list(os.environ):
        if key.startswith("JARVIS_"):
            monkeypatch.delenv(key)
    approvals = []
    interactive_consent = trial.consent

    def confirm(operation, value, pin=None):
        data = value.model_dump(mode="json") if hasattr(value, "model_dump") else value
        assert '"lease_token"' not in json.dumps(data) and "authorization" not in data
        if operation == "admit one loopback request":
            assert data["limits"]["final_lf_for_new_file"] == trial.TEST
        if operation == "apply only the reviewed test to the disposable workspace":
            raw = data["untrustedProposal"]["files"][0]["text"]
            reviewed = data["exactSourceForApproval"]["after"]
            assert not raw.endswith("\n") and reviewed["text"] == raw + "\n"
            assert reviewed["digest"] == sha256(reviewed["text"].encode()).hexdigest()
        if operation == "persist this queue selection without consuming it":
            terminal = SimpleNamespace(isatty=lambda: True)
            responses = iter(("", "approve " + "0" * 64, f"approve {pin or trial.digest(data)}"))
            with monkeypatch.context() as prompt:
                prompt.setattr(trial, "sys", SimpleNamespace(stdin=terminal, stdout=terminal))
                prompt.setattr("builtins.input", lambda _: next(responses))
                interactive_consent(operation, value, pin)
        approvals.append(operation)
        print(round(time.monotonic() - start), operation, flush=True)

    monkeypatch.setattr(trial, "consent", confirm)
    monkeypatch.setattr("app.self_improvement.schedule.resources_available", lambda _: True)
    calls = []

    def transport(request):
        if request.method == "GET" and request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": trial.MODEL, "digest": "a" * 64}]})
        assert request.method == "POST" and request.url.path == "/api/chat" and not calls
        body = json.loads(request.content)
        assert (
            body["think"] is False and body["options"]["temperature"] == 0 and "tools" not in body
        )
        calls.append(request.url.path)
        proposal = dict(
            schema_version="1.0",
            context_hash=body["format"]["properties"]["context_hash"]["enum"][0],
            summary="Test slot offsets",
            completion_criteria=["Check coverage."],
            files=[
                dict(
                    operation="add",
                    path=trial.TEST,
                    before_digest=None,
                    text="def test_coverage():\n    assert 2 + 2 == 4",
                )
            ],
        )
        return httpx.Response(
            200,
            json=dict(
                model=trial.MODEL,
                done=True,
                done_reason="stop",
                prompt_eval_count=100,
                eval_count=150,
                message={"role": "assistant", "content": json.dumps(proposal)},
            ),
        )

    async with httpx.AsyncClient(
        base_url=trial.ENDPOINT, transport=httpx.MockTransport(transport), trust_env=False
    ) as provider:
        monkeypatch.setattr(OllamaProvider, "_client_or_new", lambda self: (provider, False))
        scope, _ = await trial.exercise(tmp_path, release, base, coding, lambda _: None)
    assert calls == ["/api/chat"] and len(approvals) == 11
    assert not (root / trial.TEST).exists()
    written = tmp_path / "trees" / scope.supervised.workspace_id / trial.TEST
    assert written.read_bytes() == b"def test_coverage():\n    assert 2 + 2 == 4\n"
    print("reopen", round(time.monotonic() - start), flush=True)
    with monkeypatch.context() as shim:
        shim.setattr(entry, "sys", SimpleNamespace(flags=SimpleNamespace(isolated=True)))
        shim.setattr(entry, "os", SimpleNamespace(name="nt", O_RDONLY=os.O_RDONLY))
        shim.setattr(entry, "windows_directory", lambda *a, **kw: nullcontext(1))
        shim.setattr(entry, "private_windows_acl", lambda *a: None)
        shim.setattr(entry, "private_acl", lambda *a: None)
        shim.setattr(entry, "collector_provider", lambda _: lambda: b"k" * 32)

        def protected():
            return entry._open_protected_journal(scope, authority_check=lambda: None)

        shim.setattr(supervised, "_elevated_owner", lambda: "S-1-5-21-1-2-3-1203")
        with pytest.raises(DomainError), protected():
            pytest.fail("Wrong Windows owner accepted")
        shim.setattr(supervised, "_elevated_owner", lambda: release.operator_sid)
        s = scope.supervised
        with protected() as journal:
            actor, request = entry.supervised_source(journal)

            def run():
                snapshot = supervised._prepare(journal, actor, s, request)
                assert (
                    snapshot.steps[-1].gate == "backend_ruff"
                    and snapshot.steps[-1].state == "started"
                )
                print("prepared", round(time.monotonic() - start), flush=True)
                transfer = NativeValidationTransfer(
                    journal_service=journal, reader=journal.state_reader
                )
                capsule, payload = transfer.freeze(
                    actor, s.workspace_id, request, snapshot.intent.journal_id
                )
                print("frozen", round(time.monotonic() - start), len(payload), flush=True)
                assert capsule.execution_plan.execution_plan_hash == s.execution_plan_hash
                assert all(item.path != ".jarvis-workspace.json" for item in capsule.files)
                with pytest.raises(DomainError):
                    supervised._prepare(
                        journal,
                        actor,
                        s,
                        request.model_copy(update={"expected_plan_hash": "0" * 64}),
                    )
                # Separate services, independent pins, original live lease. A
                # writer cannot open the lock while both readers observe it.
                with protected() as watchdog:

                    def challenge():
                        secondary, proof = entry.supervised_source(watchdog)
                        with watchdog.repository.leases._write() as session:
                            _, _, plan = watchdog._fence(
                                secondary, s.workspace_id, proof, session, advancing=True
                            )
                            assert plan == snapshot.intent.plan
                        private = tmp_path / "trees" / (".jarvis-owner-" + s.workspace_id)
                        with (
                            pytest.raises(OSError),
                            (private / ".jarvis-workspace.lock").open("r+b"),
                        ):
                            pytest.fail("Mutating workspace access during validation")
                        print("watch", round(time.monotonic() - start, 2), flush=True)

                    entry.with_supervised_source(watchdog, challenge)
                with pytest.raises(DomainError):
                    supervised._review(
                        tmp_path, journal, actor, scope, request, snapshot, lambda: None
                    )

                return _fixture_receipts(
                    journal, actor, scope, request, snapshot, shim, tmp_path, capsule
                )

            identifier = entry.with_supervised_source(journal, run)
            from app.development_agent import local_review

            # Even a recorded verdict cannot replace either protected stop.
            with shim.context() as incomplete:
                read = supervised._pinned_registry_record

                def missing(root, name, pin):
                    if name.startswith("controller-settled-"):
                        supervised.refuse()
                    return read(root, name, pin)

                incomplete.setattr(supervised, "_pinned_registry_record", missing)
                with pytest.raises(DomainError):
                    supervised._finish_review(journal, s, identifier)

            # A lost pause-confirmation response must not repeat any guest
            # operation, re-acquire a lease or grant publication authority.
            def lost(*args, **kwargs):
                raise RuntimeError("confirmation lost")

            with shim.context() as interrupted:
                interrupted.setattr(local_review, "confirm", lost)
                with pytest.raises(RuntimeError, match="confirmation lost"):
                    supervised._finish_review(journal, s, identifier)
        with protected() as reopened:
            answer = supervised._finish_review(reopened, s, identifier)
            assert answer == {
                "task": s.task_id,
                "journal": identifier,
                "state": "under_review",
                "runtime": "paused",
                "published": False,
            }
            assert supervised._finish_review(reopened, s, identifier) == answer
            with pytest.raises(DomainError):
                entry.supervised_source(reopened)


def _fixture_receipts(journal, actor, profile, request, snapshot, shim, tmp_path, capsule):
    """Test-only signed receipts. No boot, VM, external authority or publication."""
    from datetime import UTC, datetime

    from app.core.errors import DomainError
    from app.models.validation_execution import ResourceMeasurements
    from app.validation_journal import supervised
    from app.validation_runner.collector import sign_measurement
    from tests.test_validation_evidence import receipt

    shim.setattr("app.validation_runner.guest_registry.private_acl", lambda *_: None)
    shim.setenv(supervised.ROOT_ENV, str(tmp_path))
    owner = snapshot.intent.owner
    address = (actor, owner.workspace_id, request, snapshot.intent.journal_id)
    for i in range(2):
        close = _stop_actor(journal, profile, snapshot, capsule, shim, i)
        finished = datetime.now(UTC)
        step = snapshot.steps[-1]
        m = receipt(
            snapshot.intent.plan,
            snapshot.intent.plan.commands[i],
            task_id=owner.task_id,
            runtime_run_id=owner.runtime_run_id,
            attempt_id=owner.attempt_id,
            command_run_id=step.command_run_id,
            started_at=snapshot.updated_at,
            finished_at=finished,
            native_observation_digest="2" * 64,
            guest_binding_digest="3" * 64,
            resources=ResourceMeasurements(
                wall_time_ms=round((finished - snapshot.updated_at).total_seconds() * 1000)
            ),
        )
        signed = sign_measurement(
            m.measurement,
            collector_id=profile.collector_id,
            key_id=profile.receipt_key_id,
            key_provider=lambda: b"k" * 32,
            authority_check=lambda: None,
        )
        snapshot = journal.advance(
            *address,
            expected_sequence=snapshot.sequence,
            kind="step_result",
            gate=step.gate,
            command_run_id=step.command_run_id,
            receipt=signed,
        )
        snapshot = journal.begin_next_gate(
            *address, expected_snapshot=snapshot, require_settled=lambda _: None
        )

        # The next marker was persisted, but the maintenance process died.
        # Never consume it until the exact stop task and run have closed.
        with pytest.raises(DomainError):
            supervised._prepare(journal, actor, profile.supervised, request)
        if i == 1:
            with pytest.raises(DomainError):
                supervised._review(
                    tmp_path, journal, actor, profile, request, snapshot, lambda: None
                )
        close(tmp_path, snapshot)
        assert supervised._prepare(journal, actor, profile.supervised, request) == snapshot

    def save(root, kind, document, check):
        check()
        assert kind == "review" and document["purpose"] == "local_review_only"
        assert document["change"]["path"] == trial.TEST
        raw = json.dumps(document, sort_keys=True, separators=(",", ":")).encode()
        digest = sha256(raw).hexdigest()
        (root / (kind + "-" + digest + ".json")).write_bytes(raw)
        return digest

    shim.setattr(supervised, "collector_provider", lambda _: lambda: b"k" * 32)
    shim.setattr(supervised, "_store_record", save)
    result = supervised._review(tmp_path, journal, actor, profile, request, snapshot, lambda: None)
    assert result["assessment"]["ready"] and result["review"]
    return snapshot.intent.journal_id


def _stop_actor(journal, profile, snapshot, capsule, shim, index):
    from types import SimpleNamespace

    from app.core.errors import DomainError
    from app.models.hyper_v_control import HyperVBinding
    from app.models.validation_cleanup import (
        RegisteredValidationVm,
        StorageIdentity,
        StorageRegistration,
    )
    from app.validation_journal import supervised
    from app.validation_journal.containment import OwnedVmContainmentService

    s = profile.supervised
    registration = StorageRegistration(
        binding=HyperVBinding(
            host_identity="fixture-host",
            host_machine_guid="aaaaaaaa-1234-1234-1234-123456789abc",
            vm_id="12345678-1234-1234-1234-123456789abc",
            ownership_digest="c" * 64,
            provisioning_digest="5" * 64,
            capsule_digest=capsule.capsule_digest,
        ),
        owner=snapshot.intent.owner,
        journal_digest=capsule.journal_digest,
        dedicated_root_identity=StorageIdentity(volume_id=1, file_id=1),
        allocation_identity=StorageIdentity(volume_id=1, file_id=2),
        allocation_name="jarvis-validation-" + "a" * 32,
        service_sid="S-1-5-32-544",
        entries=(),
    )
    registered = RegisteredValidationVm(
        registration=registration, journal_id=snapshot.intent.journal_id
    )
    from datetime import UTC, datetime

    from app.db.models import TaskLeaseRow
    from app.models.validation_cleanup import MaintenanceRequest
    from app.validation_journal import owner_run
    from app.validation_runner.hyper_v import NativeHyperVAdapter, NativeHyperVTransport

    calls = []

    def factory(guard):
        transport = NativeHyperVTransport(
            executable=Path("C:/Windows/System32/WindowsPowerShell/v1.0/powershell.exe"),
            executable_digest="a" * 64,
            script=Path("C:/fixture/control.ps1"),
            script_digest="b" * 64,
            system_root=Path("C:/Windows"),
            authority_check=guard,
        )

        def invoke(binding, operation, **kwargs):
            guard(binding, operation)
            calls.append(operation)
            return dict(
                vmId=str(binding.vm_id),
                ownershipDigest=binding.ownership_digest,
                hostMachineGuid=str(binding.host_machine_guid),
                observedAt=datetime.now(UTC).isoformat(),
                state="off",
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

    containment = OwnedVmContainmentService(
        journal.app,
        journal_service=journal,
        registration_lookup=lambda *_: registered,
        adapter_factory=factory,
    )
    context = SimpleNamespace(
        containment=containment, registration_id="fixture", authority_check=lambda: None
    )
    with pytest.raises(DomainError):
        supervised._start_maintenance(context, profile, s.maintenance_task_ids[1 - index])
    from datetime import timedelta

    from sqlalchemy import select

    from app.db.models import AgentPermissionAssignmentRow, IdentityPermissionRow

    # The same direct grants that authorize stopping now must survive through the
    # whole reserved window. Losing either principal must block before claiming.
    for actor_id, key, resource in (
        (profile.operator_id, "remote.control", "remote_control"),
        (profile.operator_id, "validation.maintenance_stop", s.task_id),
        (s.maintenance_actor_id, "validation.maintenance_stop", s.task_id),
        (s.maintenance_actor_id, "runtime.read", s.maintenance_task_ids[index]),
        (s.maintenance_actor_id, "runtime.checkpoint", s.maintenance_task_ids[index]),
        (s.maintenance_actor_id, "runtime.complete", s.maintenance_task_ids[index]),
    ):
        with containment.leases._write() as session:
            row = session.scalars(
                select(AgentPermissionAssignmentRow)
                .join(
                    IdentityPermissionRow,
                    AgentPermissionAssignmentRow.permission_id == IdentityPermissionRow.id,
                )
                .where(
                    AgentPermissionAssignmentRow.agent_id == actor_id,
                    IdentityPermissionRow.stable_key == key,
                    AgentPermissionAssignmentRow.resource_id == resource,
                )
            ).one()
            reference, expires = row.id, row.expires_at
            row.expires_at = datetime.now(UTC) + timedelta(seconds=200)
        with pytest.raises(DomainError) as limited:
            supervised._start_maintenance(context, profile, s.maintenance_task_ids[index])
        assert limited.value.code == "CONTAINMENT_AUTHORITY_EXPIRED"
        with containment.leases._write() as session:
            assert session.get(TaskLeaseRow, s.maintenance_task_ids[index]) is None
            session.get(AgentPermissionAssignmentRow, reference).expires_at = expires
    run_id = supervised._start_maintenance(context, profile, s.maintenance_task_ids[index])
    monitor = journal.runtime.authenticate_actor(s.maintenance_actor_id)
    assert journal.runtime.read_run_authorized(run_id, monitor).state == "running"
    with pytest.raises(DomainError):
        supervised._start_maintenance(context, profile, s.maintenance_task_ids[index])

    stop_id = s.maintenance_task_ids[index]
    with containment.leases._write() as session:
        lease = session.get(TaskLeaseRow, stop_id)
        request = MaintenanceRequest(
            task_id=stop_id, run_id=run_id, worker_id=lease.worker_id, lease_token=lease.lease_token
        )
    operator = journal.runtime.authenticate_actor(profile.operator_id)
    plan = containment.preview(monitor, context.registration_id, request)
    approval = containment.approve(
        operator, monitor, context.registration_id, request, plan.plan_hash
    )
    containment.prepare(monitor, request, approval.approval_id)
    step = snapshot.steps[-1]
    record = {
        "stopApproval": approval.approval_id,
        "journal": snapshot.intent.journal_id,
        "gate": step.gate,
        "gateCommand": step.command_run_id,
        "stopTask": stop_id,
        "stopRun": run_id,
    }
    with pytest.raises(DomainError):
        owner_run.finish_stop(context, profile, record, "a" * 64)
    containment.stop(monitor, request, approval.approval_id)

    def close(root, successor):
        with containment.leases._write() as db, pytest.raises(DomainError):
            supervised._require_gate_stop(db, s, successor, stop_id)
        if index == 0:
            # The original run and lease are still live, but belong to Ruff.
            stale = SimpleNamespace(maintenance_run=run_id, begin_task=None, run_attachment=None)
            with shim.context() as resumed:
                resumed.setattr("builtins.input", lambda _: pytest.fail("wrong gate prompted"))
                with pytest.raises(DomainError):
                    supervised._approve_maintenance(stale, root, profile, context)
        record["snapshot"] = successor.digest
        raw = json.dumps(record, sort_keys=True, separators=(",", ":")).encode()
        pin = sha256(raw).hexdigest()
        (root / ("controller-settled-" + pin + ".json")).write_bytes(raw)

        class Expired(datetime):
            @classmethod
            def now(cls, tz):
                return plan.deadline + timedelta(seconds=1)

        with shim.context() as expired:
            expired.setattr(owner_run, "datetime", Expired)
            with pytest.raises(DomainError):
                owner_run.finish_stop(context, profile, record, pin)

        def gap(*_):
            raise RuntimeError("stop completion interrupted")

        with shim.context() as broken:
            broken.setattr(containment.leases, "complete_task_in_session", gap)
            with pytest.raises(RuntimeError, match="stop completion interrupted"):
                owner_run.finish_stop(context, profile, record, pin)
        with containment.leases._write() as db, pytest.raises(DomainError):
            supervised._require_closed_stops(db, s, successor, index + 1)
        for _ in range(2):
            assert owner_run.finish_stop(context, profile, record, pin) == stop_id
        assert calls == ["stop", "inspect"]
        with pytest.raises(DomainError):
            owner_run.finish_stop(context, profile, record, "b" * 64)

    return close


@pytest.mark.asyncio
async def test_only_enrolled_owner_can_emergency_stop_trial(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from sqlalchemy import select

    from app.core.errors import DomainError
    from app.db.models import AuditEventRow, OutboxEventRow
    from app.main import create_app

    data = tmp_path / "data"
    data.mkdir()
    app = create_app(
        database_url="sqlite:///" + (data / "trial.db").as_posix(),
        recover_interrupted_workflow=False,
    )
    sid = "S-1-5-21-1-2-3-444"
    release = trial.Release(
        operator_sid=sid,
        release="release-" + "a" * 40,
        **{
            k: sha256(k.encode()).hexdigest()
            for k in trial.Release.model_fields
            if k.endswith("sha256")
        },
    )
    seen = []
    monkeypatch.setattr(trial, "consent", lambda _, value: seen.append(value))
    try:
        owner, source, _, _ = await trial.enroll(
            app, release, SimpleNamespace(model_dump=lambda **kw: {}), "0" * 40, "1" * 64
        )
        assert seen[0]["operator"]["administration"]["system.control"] == "system_control"
        for actor, identity in ((owner, sid + "9"), (source, sid)):
            with pytest.raises(DomainError):
                await trial.stop_trial(tmp_path, actor, identity)
        app.state.task_leases.assert_execution_enabled()
        for _ in range(2):
            await trial.stop_trial(tmp_path, owner, sid)
        with pytest.raises(DomainError) as stopped:
            app.state.task_leases.assert_execution_enabled()
        assert stopped.value.code == "EMERGENCY_STOP_ACTIVE"
        with app.state.task_leases.session_factory() as session:
            event = session.scalars(
                select(AuditEventRow).where(AuditEventRow.event_type == "system.emergency_stop")
            ).one()
            assert event.actor == event.payload["actorIdentityId"] == owner
            assert (
                session.scalar(
                    select(OutboxEventRow).where(
                        OutboxEventRow.event_session_id == event.event_session_id,
                        OutboxEventRow.sequence_number == event.sequence_number,
                        OutboxEventRow.event_type == event.event_type,
                    )
                )
                is not None
            )
    finally:
        app.state.engine.dispose()


def test_standalone_launch_requires_fresh_tty_and_exact_run_confirmation(monkeypatch):
    from types import SimpleNamespace

    from app.core.errors import DomainError
    from app.validation_journal import supervised

    profile = SimpleNamespace(
        activation_digest="1" * 64, supervised=SimpleNamespace(execution_plan_hash="2" * 64)
    )
    monkeypatch.setenv(supervised.PROFILE_ENV, "3" * 64)
    args = SimpleNamespace(attachment="attachment", stop_approval="stop", recover_attachment=False)
    terminal = SimpleNamespace(isatty=lambda: True)
    monkeypatch.setattr(supervised, "sys", SimpleNamespace(stdin=terminal, stdout=terminal))
    prompts = []

    def confirm(prompt):
        answer = prompt.removeprefix("Confirm ").removesuffix(" > ")
        prompts.append(answer)
        return answer

    monkeypatch.setattr("builtins.input", confirm)
    supervised._confirm_launch(args, profile)
    assert prompts[0].startswith("run ")
    monkeypatch.setattr("builtins.input", lambda _: prompts[0].replace("run ", "stop "))
    with pytest.raises(DomainError):
        supervised._confirm_launch(args, profile)
    monkeypatch.setattr("builtins.input", lambda _: prompts[0])
    args.recover_attachment = True
    with pytest.raises(DomainError):
        supervised._confirm_launch(args, profile)
    args.recover_attachment = False
    terminal.isatty = lambda: False
    with pytest.raises(DomainError):
        supervised._confirm_launch(args, profile)
