"""The real supervisor must reach an independently measured, keyless worker."""

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.autonomous_worker import __main__ as worker
from app.core.errors import DomainError
from app.development_validation.evidence import ReceiptVerifier, build_execution_plan
from app.models.operational_authorization import MachineInstallationTrust
from app.runtime_supervisor.supervisor import build_process_registry
from tests.test_automatic_installation import machine
from tests.test_runtime_supervisor import make_config
from tests.test_standing_authorization import candidate as candidate
from tests.test_standing_authorization import live_deadline as live_deadline
from tests.test_standing_authorization import workspace as workspace
from tests.test_validation_evidence import KEY, receipt, state


def worker_argv(tmp_path, **extra):
    config = make_config(
        tmp_path,
        JARVIS_AUTONOMOUS_WORKER_ENABLED="true",
        JARVIS_MODEL_EXECUTION_MODE="local_only",
        JARVIS_MODEL_OLLAMA_ENABLED="true",
        JARVIS_AUTONOMOUS_WORKER_ACTOR_ID="worker-actor",
        JARVIS_AUTONOMOUS_WORKER_INSTANCE_ID="limited",
        **extra,
    )
    return next(p.argv for p in build_process_registry(config) if p.name == "autonomous_worker")


@pytest.fixture
def enrolled(candidate):
    sensor = machine(candidate, attest=False)
    trust = candidate.trust.model_dump(mode="json")
    trust["standing"].update(
        draft_publication=None,
        hyper_v=dict(vm_id=str(uuid4()), provisioning_sha256="3" * 64, source_image_max_bytes=100),
    )
    trust["activation_digest"] = "4" * 64
    sensor.trust = MachineInstallationTrust.model_validate(trust)
    settings = sensor.app.state.settings
    settings.operating_verifier_trust_json = sensor.trust.model_dump_json()
    settings.autonomous_worker_actor_id = sensor.trust.standing.runtime_actor_id
    settings.autonomous_worker_max_concurrency = 1
    settings.remote_control_enabled = False
    settings.remote_operator_token = None
    sensor.app.state.remote_control_service = None
    candidate.authorization.runtime_installation = None
    return sensor


def test_ordinary_worker_has_no_implicit_authority(tmp_path):
    assert worker_argv(tmp_path)[1:] == ("-m", "app.autonomous_worker")
    assert (
        worker_argv(tmp_path, JARVIS_SUPERVISOR_IMMUTABLE_STARTUP="1")[-1]
        == "app.autonomous_worker"
    )


@pytest.mark.parametrize("workspace", ["scheduled_development"], indirect=True)
def test_supervisor_selects_only_the_fixed_isolated_entrypoint(tmp_path, enrolled):
    env = {"JARVIS_OPERATING_VERIFIER_TRUST_JSON": enrolled.trust.model_dump_json()}
    assert worker_argv(tmp_path, **env)[-1] == "app.autonomous_worker"
    actual = worker_argv(
        tmp_path,
        **env,
        JARVIS_SUPERVISOR_IMMUTABLE_STARTUP="1",
        JARVIS_WORKER_LAUNCHER="untrusted.module",
        JARVIS_WORKER_PIPE="untrusted",
    )
    assert actual[1:] == ("-I", "-B", "-X", "utf8", "-m", "app.operating_worker")


@pytest.mark.parametrize("workspace", ["scheduled_development"], indirect=True)
def test_verification_only_channel_checks_exact_receipt_and_fresh_installation(
    enrolled, monkeypatch
):
    from app import operating_worker
    from app.validation_journal import worker_verification as protected

    app = enrolled.app
    observed = enrolled.measure()
    key_holder = ReceiptVerifier({("fixture", "key-1"): KEY})
    profile = SimpleNamespace(
        database=protected.worker_database(app), operating_verifier_trust=enrolled.trust
    )
    checked = []

    def exchange(raw):
        checked.append(raw)
        return protected.answer(enrolled, profile, key_holder, observed, raw)

    monkeypatch.setattr(operating_worker, "exchange", exchange)
    installed = operating_worker.installation(app)
    worker._install_worker(app, installed)
    verifier = app.state.development_validation_journal_service.verifier
    assert not isinstance(verifier, ReceiptVerifier) and not hasattr(verifier, "_keys")
    assert app.state.operating_authorization.require_installation() == enrolled.trust
    exact = receipt(build_execution_plan(state()))
    assert verifier.verify(exact) == exact.measurement
    assert len(set(checked)) == len(checked)
    with pytest.raises((ValueError, DomainError)):
        verifier.verify(exact.model_copy(update={"authentication_tag": "0" * 64}))
    with pytest.raises((ValueError, DomainError)):
        verifier.verify(
            exact.model_copy(
                update={"measurement": exact.measurement.model_copy(update={"output_bytes": 13})}
            )
        )
    observed["result"]["ObservedAtUtc"] = datetime.now(UTC) - timedelta(minutes=6)
    for guard in (
        app.state.standing_worker_guard,
        app.state.operating_authorization.require_installation,
    ):
        with pytest.raises(DomainError):
            guard()
    with pytest.raises((ValueError, DomainError)):
        verifier.verify(exact)
    assert all(KEY not in item and b"signing" not in item for item in checked)
    assert json.loads(checked[0])["receipt"] is None


def test_unavailable_or_replayed_confirmation_cannot_serve_as_a_guard(monkeypatch):
    from app import operating_worker
    from app.validation_journal.worker_verification import confirmation

    client = operating_worker._Client("a" * 64)
    seen = []

    def playback(raw):
        seen.append(raw)
        return confirmation(seen[0])

    monkeypatch.setattr(operating_worker, "exchange", playback)
    client.guard()
    with pytest.raises(DomainError):
        client.guard()
    assert len(set(seen)) == 2

    def unplug(raw):
        raise TimeoutError

    for reply in (
        unplug,
        lambda raw: None,
        lambda raw: b"",
        lambda raw: True,
        lambda raw: b"a" * 32,
    ):
        monkeypatch.setattr(operating_worker, "exchange", reply)
        with pytest.raises(DomainError):
            client.guard()


def test_pipe_rejects_untrusted_or_excessive_access_before_sending(monkeypatch):
    from app.validation_runner import worker_pipe as pipe

    sid = "S-1-5-21-11-22-33-1001"
    monkeypatch.setattr(pipe, "limited_worker_sid", lambda: sid)
    good = pipe._descriptor(sid)
    assert not pipe._ACCESS & 4  # FILE_CREATE_PIPE_INSTANCE
    for acl in (
        good.replace("O:SY", "O:BA"),
        good.replace(sid, "S-1-5-21-11-22-33-1002"),
        good.replace("0x120183", "0x120187"),
        good + "(A;;FA;;;WD)",
    ):
        monkeypatch.setattr(pipe, "_security", lambda handle, acl=acl: acl)
        with pytest.raises(OSError):
            pipe._authenticate(1)
    for invalid in ("SY", "S-1-5-18", "S-1-5-32-544", sid + ")(A;;FA;;;WD"):
        with pytest.raises(OSError):
            pipe._descriptor(invalid)


@pytest.mark.parametrize("workspace", ["scheduled_development"], indirect=True)
def test_untrusted_bindings_or_changed_installation_are_never_confirmed(enrolled, monkeypatch):
    from app import operating_worker
    from app.validation_journal import worker_verification as wire

    app = enrolled.app
    installed = operating_worker.installation(app)
    auth = app.state.operating_authorization
    report = enrolled.measure()
    profile = SimpleNamespace(
        database=wire.worker_database(app), operating_verifier_trust=enrolled.trust
    )
    verifier = ReceiptVerifier({("fixture", "key-1"): KEY})
    good = wire.Request(binding=installed.receipt_verifier.expected, nonce="1" * 64, receipt=None)
    raw = good.model_dump_json().encode()

    def respond(message):
        return wire.answer(enrolled, profile, verifier, report, message)

    for invalid in (
        b"",
        raw + b" ",
        raw.replace(b"{", b'{"receipt":null,', 1),
        raw.replace(b"null", b"NaN"),
        raw.replace(b"null", b'{"path":"untrusted"}'),
        raw.replace(good.binding.encode(), b"2" * 64),
        b"x" * (wire.MAX_REQUEST + 1),
    ):
        with pytest.raises((DomainError, ValueError)):
            respond(invalid)
    assert respond(raw) == wire.confirmation(raw)
    profile.database = profile.database.with_suffix(".different")
    with pytest.raises(DomainError):
        respond(raw)
    profile.database = wire.worker_database(app)
    monkeypatch.setattr(operating_worker, "exchange", respond)
    for fault in (
        "Release",
        "InertGuestTemplateSha256",
        "ControllerManifestSha256",
        "EnrollmentSha256",
    ):
        saved = report["result"][fault]
        report["result"][fault] = "9" * len(saved)
        with pytest.raises(DomainError):
            worker._install_worker(app, installed)
        assert auth.runtime_installation is None
        report["result"][fault] = saved
    enrolled.guard = lambda: True
    with pytest.raises(DomainError):
        worker._install_worker(app, installed)
    assert auth.runtime_installation is None
    enrolled.guard = lambda: None
    worker._install_worker(app, installed)
    app.state.settings.operating_verifier_trust_json = ""
    with pytest.raises(DomainError):
        app.state.standing_worker_guard()


@pytest.mark.parametrize("workspace", ["scheduled_development"], indirect=True)
def test_supervised_main_denies_missing_service_before_registration_and_stops_on_loss(
    enrolled, monkeypatch
):
    from app import operating_worker
    from app.validation_journal import worker_verification as wire

    app = enrolled.app
    profile = SimpleNamespace(
        database=wire.worker_database(app), operating_verifier_trust=enrolled.trust
    )
    verifier = ReceiptVerifier({("fixture", "key-1"): KEY})
    report = enrolled.measure()
    events = []
    available = False

    def exchange(raw):
        if not available:
            raise OSError
        return wire.answer(enrolled, profile, verifier, report, raw)

    def register(*args):
        assert app.state.operating_authorization.require_installation() == enrolled.trust
        events.append("registered")
        return SimpleNamespace(id="worker")

    async def poll(worker_id):
        nonlocal available
        events.append("polled")
        available = False
        return object()

    monkeypatch.setattr(operating_worker, "_require_context", lambda: None)
    monkeypatch.setattr(operating_worker, "exchange", exchange)
    monkeypatch.setattr(worker, "_create_worker_app", lambda: app)
    monkeypatch.setattr(worker, "_install_stop_handlers", lambda *args: None)
    monkeypatch.setattr(app.state.autonomous_worker_service, "validate_enabled", lambda: None)
    monkeypatch.setattr(app.state.autonomous_worker_service, "run_once", poll)
    monkeypatch.setattr(app.state.task_leases, "register_worker", register)
    monkeypatch.setattr(
        app.state.task_leases, "heartbeat_worker", lambda wid: events.append("heartbeat")
    )
    monkeypatch.setattr(app.state.task_leases, "stop_worker", lambda wid: events.append("stopped"))
    with pytest.raises(DomainError):
        operating_worker.main()
    assert not events
    available = True
    with pytest.raises(DomainError) as exc:
        operating_worker.main()
    assert exc.value.code == wire.UNAVAILABLE
    assert events == ["registered", "heartbeat", "polled", "stopped"]
    assert app.state.operating_authorization.runtime_installation is None


@pytest.mark.parametrize("workspace", ["scheduled_development"], indirect=True)
def test_signed_receipt_round_trip_over_windows_message_pipe(enrolled, monkeypatch):
    import os
    from concurrent.futures import ThreadPoolExecutor

    if os.name != "nt":
        pytest.skip("Windows kernel transport")

    import csv

    # Disposable pipe belonging to the test user. Never contact production.
    import subprocess

    from app import operating_worker
    from app.validation_journal import worker_verification as wire
    from app.validation_runner import worker_pipe as pipe

    sid = next(
        csv.reader(
            [subprocess.check_output(["whoami", "/user", "/fo", "csv", "/nh"], text=True).strip()]
        )
    )[1]
    monkeypatch.setattr(pipe, "_PIPE", r"\\.\pipe\JarvisTest-" + uuid4().hex)
    monkeypatch.setattr(pipe, "_SYSTEM", sid)
    monkeypatch.setattr(pipe, "limited_worker_sid", lambda: sid)
    monkeypatch.setattr(pipe, "_peer", lambda handle: os.getpid())
    client = operating_worker.installation(enrolled.app).receipt_verifier
    profile = SimpleNamespace(
        database=wire.worker_database(enrolled.app), operating_verifier_trust=enrolled.trust
    )
    verifier = ReceiptVerifier({("fixture", "key-1"): KEY})
    report = enrolled.measure()

    def respond(pid, raw):
        assert pid == os.getpid()
        return wire.answer(enrolled, profile, verifier, report, raw)

    exact = receipt(build_execution_plan(state()))
    with pipe.listen(sid) as handle, ThreadPoolExecutor(max_workers=1) as pool:
        with pytest.raises(OSError), pipe.listen(sid):
            pytest.fail("second pipe instance")
        first = pool.submit(pipe.serve_once, handle, respond)
        assert client.guard() is None
        first.result(timeout=5)
        second = pool.submit(pipe.serve_once, handle, respond)
        assert client.verify(exact) == exact.measurement
        second.result(timeout=5)
        bad = pool.submit(pipe.serve_once, handle, respond)
        with pytest.raises(DomainError):
            client.verify(exact.model_copy(update={"authentication_tag": "a" * 64}))
        with pytest.raises(ValueError):
            bad.result(timeout=5)
        last = pool.submit(pipe.serve_once, handle, respond)
        assert client.guard() is None
        last.result(timeout=5)


@pytest.mark.parametrize("workspace", ["scheduled_development"], indirect=True)
def test_live_controller_checks_registration_and_does_not_issue_authority(
    enrolled, tmp_path, monkeypatch
):
    from contextlib import nullcontext
    from pathlib import Path

    from app.development_agent.dispatch import policy_digest
    from app.validation_journal import worker_service as service
    from app.validation_journal import worker_verification as wire
    from app.validation_journal.maintenance_entry import MaintenanceProfile, ProtectedRuntimeProfile
    from tests.test_automatic_installation import GUID

    trust = enrolled.trust
    auth = enrolled.app.state.operating_authorization
    auth.runtime_installation = (trust, enrolled.guard)
    enrolled.root = tmp_path
    enrolled.signing_key = lambda: pytest.fail("verification must never use the signing key")
    database = wire.worker_database(enrolled.app)
    profile = MaintenanceProfile(
        database=database,
        database_owner="S-1-5-21-1-2-3-1001",
        operator_id=trust.standing.sponsor_id,
        repositories={
            "jarvis": dict(
                repository_identity="github.com/example/jarvis",
                primary_root=str(tmp_path / "source"),
                worktree_root=str(tmp_path / "tasks"),
            )
        },
        git_executable=tmp_path / "git.exe",
        git_sha256="2" * 64,
        collector_id="fixture",
        receipt_key_id="key-1",
        operating_verifier_trust=trust,
        system_root=tmp_path,
        registration_id="r1",
        enrollment_id="e1",
        storage_digest="5" * 64,
        enrollment_digest=trust.approved_artifacts.enrollment_sha256,
        activation_digest=trust.activation_digest,
        powershell_digest=trust.powershell_sha256,
        worker_verification={"launch_sha256": "7" * 64, "start_script_sha256": "8" * 64},
    )
    enrolled.profile = profile
    bound = SimpleNamespace(
        vm_id=trust.standing.hyper_v.vm_id,
        provisioning_digest=trust.standing.hyper_v.provisioning_sha256,
        host_machine_guid=GUID,
    )
    registered = SimpleNamespace(registration=SimpleNamespace(binding=bound))
    checks = []

    def storage(root, pin):
        assert root == tmp_path and pin == profile.storage_digest
        return nullcontext(registered)

    def check(*args, storage_digest):
        assert args == (
            tmp_path,
            profile.enrollment_digest,
            registered.registration,
            "e1",
            trust.activation_digest,
            "8" * 64,
        )
        assert storage_digest == profile.storage_digest
        checks.append("activation")

    monkeypatch.setattr(service, "pinned_storage_registration", storage)
    monkeypatch.setattr(service, "verify_protected_start", check)
    for fault in (dict(worker_verification=None), dict(activation_digest="1" * 64)):
        enrolled.profile = profile.model_copy(update=fault)
        with pytest.raises(DomainError):
            service._current(enrolled)
    enrolled.profile = profile
    bound.vm_id = uuid4()
    with pytest.raises(DomainError):
        service._current(enrolled)
    bound.vm_id = trust.standing.hyper_v.vm_id
    service._current(enrolled)
    assert checks == ["activation"]

    class End(Exception):
        pass

    def fake_listener(sid):
        assert sid == profile.database_owner
        return nullcontext(99)

    def once(handle, respond):
        assert handle == 99
        request = wire.Request(
            binding=wire.binding(trust, database),
            nonce="f" * 64,
            receipt=receipt(build_execution_plan(state())),
        )
        message = request.model_dump_json().encode()
        for pid in (1, 3):
            with pytest.raises(DomainError):
                respond(pid, message)
        assert respond(2, message) == wire.confirmation(message)
        # The service must have checked the VM binding before and after the request.
        assert len(checks) >= 5
        before = policy_digest(), build_execution_plan(state()).execution_plan_hash
        read = Path.read_text

        def changed(path, *args, **kwargs):
            body = read(path, *args, **kwargs)
            return body + "\n# changed worker adapter" if path.name == "worker_pipe.py" else body

        monkeypatch.setattr(Path, "read_text", changed)
        assert before[0] != policy_digest()
        assert before[1] != build_execution_plan(state()).execution_plan_hash
        with pytest.raises(DomainError):
            respond(2, message)
        raise End

    monkeypatch.setattr(service, "serve_once", once)
    monkeypatch.setattr(service, "listen", fake_listener)
    monkeypatch.setattr(service, "launch_digest", lambda pid: "7" * 64 if pid != 1 else "6" * 64)
    monkeypatch.setattr(
        service, "limited_worker_sid", lambda pid: profile.database_owner if pid != 3 else "wrong"
    )
    monkeypatch.setattr(
        service,
        "_protected_receipt_verifier",
        lambda p: ReceiptVerifier({("fixture", "key-1"): KEY}),
    )
    with pytest.raises(End):
        service.serve(enrolled)

    narrow = trust.model_dump(mode="json")
    narrow["standing"]["hyper_v"] = None
    narrow["activation_digest"] = None
    current = MachineInstallationTrust.model_validate(narrow)
    enrolled.trust = current
    auth.app.state.settings.operating_verifier_trust_json = current.model_dump_json()
    auth.runtime_installation = (current, enrolled.guard)
    enrolled.profile = ProtectedRuntimeProfile.model_validate(
        profile.model_dump(include=set(ProtectedRuntimeProfile.model_fields))
        | {"operating_verifier_trust": current, "worker_verification": {"launch_sha256": "7" * 64}}
    )
    previous = len(checks)
    service._current(enrolled)
    assert len(checks) == previous
    enrolled.profile = profile
    with pytest.raises(DomainError):
        service._current(enrolled)


def test_launcher_pins_include_the_supervisor_and_venv_redirector(monkeypatch):
    from app.validation_journal import worker_service as service

    observed = ["python.exe", "-I", "-B", "-X", "utf8", "-m", "app.operating_worker"]
    parent_args = ["python.exe", "supervise.py"]

    def process(args, parent):
        return SimpleNamespace(
            parent=lambda: parent,
            cmdline=lambda: args,
            exe=lambda: args[0],
            cwd=lambda: "fixture",
            is_running=lambda: True,
        )

    supervisor = process(parent_args, None)
    redirector = process(observed[:], supervisor)
    child = process(observed, redirector)
    monkeypatch.setattr(service.psutil, "Process", lambda pid: child)
    pin = service.launch_digest(5)
    parent_args[1] = "different.py"
    assert service.launch_digest(5) != pin
    parent_args[1] = "supervise.py"
    redirector.exe = lambda: "different.exe"
    assert service.launch_digest(5) != pin
    child.is_running = lambda: False
    with pytest.raises(DomainError):
        service.launch_digest(5)
    child.is_running = lambda: True
    observed.append("caller-selected-file")
    with pytest.raises(DomainError):
        service.launch_digest(5)


@pytest.mark.parametrize("workspace", ["scheduled_development"], indirect=True)
def test_failed_or_expired_refresh_denies_the_next_guard(enrolled, monkeypatch):
    from concurrent.futures import Future

    from app.validation_journal import worker_service as service

    tick = [0]
    monkeypatch.setattr(service, "monotonic", lambda: tick[0])
    pending = Future()
    facility = service._Readback(enrolled, SimpleNamespace(submit=lambda _: pending))
    tick[0] = 100
    assert facility.current() == enrolled.report
    pending.set_exception(OSError("reader unavailable"))
    with pytest.raises(OSError):
        facility.current()
    enrolled.report["result"]["ObservedAtUtc"] = datetime.now(UTC) - timedelta(minutes=6)
    with pytest.raises(ValueError):
        service._Readback(enrolled, None)


@pytest.mark.parametrize("workspace", ["scheduled_development"], indirect=True)
def test_installed_worker_rechecks_live_sponsor_without_operator_access(
    enrolled, candidate, monkeypatch
):
    from app import operating_worker
    from app.autonomous_worker.provisioning import _find_permission
    from app.models.identity import AssignPermissionRequest
    from app.models.operational_authorization import RevokeOperatingPolicy
    from app.operating_development import OperatingDevelopment
    from app.operating_installation import attest_pending
    from app.validation_journal.worker_verification import confirmation
    from tests.test_standing_authorization import attest_review, start

    c, auth = candidate, candidate.authorization
    state = c.app.state
    intent = start(c)
    c.trust = enrolled.trust
    state.remote_control_service = None
    state.settings.remote_control_enabled = False
    state.settings.remote_operator_token = None
    monkeypatch.setattr(operating_worker, "exchange", confirmation)
    worker._install_worker(c.app, operating_worker.installation(c.app))
    with pytest.raises(DomainError) as missing:
        auth.issue_standing(c.worker, intent)
    assert missing.value.code == "STANDING_REVIEW_SIGNATURE_REQUIRED"
    attest_review(c)
    with pytest.raises(DomainError):
        auth.issue_standing(c.operator, intent)
    approval = auth.issue_standing(c.worker, intent)
    assert approval.approved_by == c.operator.actor_id
    with pytest.raises(DomainError) as pending:
        auth.standing_receipt(c.worker, approval.policy_id)
    assert pending.value.code == "INSTALLATION_CHECK_PENDING"
    assert attest_pending(enrolled) == 1
    reservation, use = OperatingDevelopment(c.app).reserve(c.worker, intent)
    assert reservation.plan.task_id == c.policy.task_id
    assert use.policy_id == approval.policy_id

    from app.operating_sponsor import native_control, workspace_sponsor

    workspace_id = reservation.workspace_id
    with state.task_leases._write() as session:
        auth.system(session)
        sponsor = workspace_sponsor(
            c.app, session, workspace_id, approval.policy_id, c.operator.actor_id
        )
        assert native_control(c.app, session, workspace_id, c.operator) is None
        assert native_control(c.app, session, workspace_id, sponsor) == c.operator.actor_id
        with pytest.raises(DomainError):
            native_control(c.app, session, "another-workspace", sponsor)
        with pytest.raises(DomainError):
            auth.standing_sponsor(c.worker, session)
        with monkeypatch.context() as damaged:
            damaged.setattr(auth, "runtime_installation", None)
            with pytest.raises(DomainError):
                native_control(c.app, session, workspace_id, sponsor)
    with state.task_leases._write() as different_session:
        auth.system(different_session)
        with pytest.raises(DomainError):
            native_control(c.app, different_session, workspace_id, sponsor)
    body = RevokeOperatingPolicy(expected_policy_sha256=approval.policy_sha256)
    for actor in (c.worker, c.operator):
        with pytest.raises(DomainError) as manual:
            auth.revoke(actor, approval.policy_id, body)
        assert manual.value.code == "OPERATING_POLICY_OPERATOR_REQUIRED"
        with pytest.raises(DomainError) as direct:
            c.service.approve(actor, intent)
        assert direct.value.code == "SELF_BUILD_APPROVAL_UNAVAILABLE"

    identity = state.identity_service
    identity.assign_permission(
        c.operator.actor_id,
        AssignPermissionRequest(
            permission_id=_find_permission(identity, "remote.control").id,
            effect="deny",
            resource_type="administrative_function",
            resource_id="remote_control",
        ),
    )
    with pytest.raises(DomainError) as denied:
        auth.standing_receipt(c.worker, approval.policy_id)
    assert denied.value.code == "REMOTE_PERMISSION_DENIED"
    assert state.remote_control_service is None and state.settings.remote_operator_token is None


@pytest.mark.parametrize("workspace", ["scheduled_development"], indirect=True)
def test_supervisor_isolates_worker_from_operator_and_controller_settings(tmp_path, enrolled):
    from app.runtime_supervisor.supervisor import RuntimeSupervisor
    from tests.test_runtime_supervisor import FakeProcess, attach_logger

    config = make_config(
        tmp_path,
        JARVIS_AUTONOMOUS_WORKER_ENABLED="true",
        JARVIS_MODEL_EXECUTION_MODE="local_only",
        JARVIS_MODEL_OLLAMA_ENABLED="true",
        JARVIS_AUTONOMOUS_WORKER_ACTOR_ID=enrolled.trust.standing.runtime_actor_id,
        JARVIS_AUTONOMOUS_WORKER_INSTANCE_ID="limited",
        JARVIS_SUPERVISOR_IMMUTABLE_STARTUP="1",
        JARVIS_OPERATING_VERIFIER_TRUST_JSON=enrolled.trust.model_dump_json(),
        JARVIS_AUTO_MIGRATE="true",
        JARVIS_REMOTE_OPERATOR_TOKEN="x" * 48,
        JARVIS_PROTECTED_ENROLLMENT_ROOT="controller-only",
        JARVIS_PROTECTED_MAINTENANCE_SHA256="3" * 64,
    )
    calls = []

    def factory(args, **kwargs):
        calls.append((args, kwargs["env"]))
        return FakeProcess(args)

    supervisor = RuntimeSupervisor(config, process_factory=factory)
    attach_logger(supervisor)
    supervisor._start_process(supervisor.processes["autonomous_worker"])
    ((argv, env),) = calls
    assert argv[1:] == ["-I", "-B", "-X", "utf8", "-m", "app.operating_worker"]
    assert env["JARVIS_AUTO_MIGRATE"] == "false"
    assert env["JARVIS_REMOTE_CONTROL_ENABLED"] == "false"
    assert env["JARVIS_REMOTE_BROWSER_ENABLED"] == "false"
    assert not env["JARVIS_REMOTE_OPERATOR_TOKEN"]
    assert "JARVIS_PROTECTED_ENROLLMENT_ROOT" not in env
    assert "JARVIS_PROTECTED_MAINTENANCE_SHA256" not in env
    assert config.environment["JARVIS_AUTO_MIGRATE"] == "true"


@pytest.mark.parametrize("workspace", ["scheduled_development"], indirect=True)
def test_installed_worker_rejects_mixed_operator_context(enrolled):
    from pydantic import SecretStr

    from app.operating_worker import installation

    state = enrolled.app.state
    state.remote_control_service = object()
    with pytest.raises(DomainError):
        installation(enrolled.app)
    state.remote_control_service = None
    state.settings.remote_operator_token = SecretStr("x" * 48)
    with pytest.raises(DomainError):
        installation(enrolled.app)
    state.settings.remote_operator_token = None
    state.settings.remote_control_enabled = True
    with pytest.raises(DomainError):
        installation(enrolled.app)


def test_worker_requires_isolation_and_supervisor_overrides_before_opening_database(monkeypatch):
    from app import operating_worker

    env = {
        "JARVIS_SUPERVISOR_IMMUTABLE_STARTUP": "1",
        "JARVIS_AUTO_MIGRATE": "false",
        "JARVIS_REMOTE_CONTROL_ENABLED": "false",
        "JARVIS_REMOTE_OPERATOR_TOKEN": "",
    }
    flags = SimpleNamespace(isolated=1, dont_write_bytecode=1)
    process = SimpleNamespace(flags=flags, argv=["app.operating_worker"])
    monkeypatch.setattr(operating_worker, "sys", process)
    monkeypatch.setattr(operating_worker, "os", SimpleNamespace(name="nt", environ=env))
    calls = []
    monkeypatch.setattr(operating_worker, "limited_worker_sid", lambda: calls.append("checked"))
    for name in env:
        original = env[name]
        env[name] = "invalid"
        with pytest.raises(DomainError):
            operating_worker._require_context()
        env[name] = original
    for name in ("isolated", "dont_write_bytecode"):
        setattr(flags, name, 0)
        with pytest.raises(DomainError):
            operating_worker._require_context()
        setattr(flags, name, 1)
    process.argv.append("untrusted")
    with pytest.raises(DomainError):
        operating_worker._require_context()
    process.argv.pop()
    assert not calls
    operating_worker._require_context()
    assert calls == ["checked"]
