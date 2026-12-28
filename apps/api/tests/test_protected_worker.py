"""The real supervisor must reach an independently measured, keyless worker."""

import json
import os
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


def _verification_profile(enrolled):
    from pathlib import Path

    from app.validation_journal.worker_verification import worker_database

    settings = enrolled.app.state.settings
    return SimpleNamespace(
        database=worker_database(enrolled.app),
        operating_verifier_trust=enrolled.trust,
        git_executable=Path(settings.self_build_git_executable),
        git_sha256=settings.self_build_git_sha256,
    )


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
def enrolled(candidate, tmp_path):
    sensor = machine(candidate, attest=False)
    trust = candidate.trust.model_dump(mode="json")
    trust["standing"].update(
        draft_publication=None,
        hyper_v=dict(vm_id=str(uuid4()), provisioning_sha256="3" * 64, source_image_max_bytes=100),
    )
    trust["activation_digest"] = "4" * 64
    sensor.trust = MachineInstallationTrust.model_validate(trust)
    from hashlib import sha256

    git = tmp_path / "tools" / "mingw64" / "bin" / "git.exe"
    git.parent.mkdir(parents=True)
    git.write_bytes(b"identity test only")
    settings = sensor.app.state.settings
    settings.self_build_git_executable = str(git)
    settings.self_build_git_sha256 = sha256(git.read_bytes()).hexdigest()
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
    profile = _verification_profile(enrolled)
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

    settings = SimpleNamespace(self_build_git_executable="fixture", self_build_git_sha256="b" * 64)
    client = operating_worker._Client("a" * 64, ("fixture", "b" * 64), settings)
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
    if os.name != "nt":
        from contextlib import nullcontext

        monkeypatch.setattr(pipe, "_native_descriptor", lambda value: nullcontext((None, value)))
    for acl in (
        good.replace("O:SY", "O:BA"),
        good.replace(sid, "S-1-5-21-11-22-33-1002"),
        good.replace("0x120183", "0x120187"),
        good + "(A;;FA;;;WD)",
    ):
        with pipe._native_descriptor(acl) as (_, parts):
            monkeypatch.setattr(pipe, "_security", lambda handle, parts=parts: parts)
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
    profile = _verification_profile(enrolled)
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
    profile = _verification_profile(enrolled)
    verifier = ReceiptVerifier({("fixture", "key-1"): KEY})
    report = enrolled.measure()
    events = []
    available = False

    def exchange(raw):
        if not available:
            raise OSError
        return wire.answer(enrolled, profile, verifier, report, raw)

    def register(*args, **kwargs):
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
    monkeypatch.setattr(
        operating_worker, "_open_verified_worker", lambda: (app, operating_worker.installation(app))
    )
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
    observed_peer = pipe._peer

    def same_process(handle):
        import ctypes

        session = ctypes.c_ulong()
        assert ctypes.windll.kernel32.ProcessIdToSessionId(os.getpid(), ctypes.byref(session))
        if session.value:
            with pytest.raises(OSError):
                observed_peer(handle)
        else:
            assert observed_peer(handle) == os.getpid()
        return os.getpid()

    monkeypatch.setattr(pipe, "_peer", same_process)
    client = operating_worker.installation(enrolled.app).receipt_verifier
    profile = _verification_profile(enrolled)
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
        git_executable=Path(enrolled.app.state.settings.self_build_git_executable),
        git_sha256=enrolled.app.state.settings.self_build_git_sha256,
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
        worker_verification={
            "launch_sha256": "7" * 64,
            "start_script_sha256": "8" * 64,
            "startup": dict(
                repository=tmp_path / "release",
                runtime_home=tmp_path / "runtime",
                coordination_home=tmp_path / "locks",
                python_home=tmp_path / "python",
                python_executable=tmp_path / "python/python.exe",
                node_executable=tmp_path / "node/node.exe",
                wrapper=tmp_path / "task/launch.ps1",
                wrapper_sha256="2" * 64,
                task_sha256="1" * 64,
                startup_sha256="3" * 64,
                environment={"JARVIS_SUPERVISOR_IMMUTABLE_STARTUP": "1"},
                api_port=8000,
                web_port=5173,
            ),
        },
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
            binding=wire.binding(trust, database, profile.git_executable, profile.git_sha256),
            nonce="f" * 64,
            receipt=receipt(build_execution_plan(state())),
        )
        message = request.model_dump_json().encode()
        for pid in (1, 3, 4):
            with pytest.raises(DomainError):
                respond(pid, message)
        assert respond(2, message) == wire.confirmation(message)
        # The second live task read may span a stop or a failed measurement.
        from app.db.models import SystemStateRow

        for fault in ("stop", "stale"):
            with monkeypatch.context() as changes:
                reads = []

                def delayed(self, pid, reads=reads, fault=fault):
                    reads.append(pid)
                    if len(reads) == 2:
                        if fault == "stop":
                            with auth.leases._write() as session:
                                session.get(SystemStateRow, 1).emergency_stop = True
                        else:
                            changes.setitem(
                                enrolled.report["result"],
                                "ObservedAtUtc",
                                datetime.now(UTC) - timedelta(minutes=6),
                            )
                    return pid

                changes.setattr(service.RegisteredLaunch, "check", delayed)
                try:
                    with pytest.raises((DomainError, ValueError)):
                        respond(2, message)
                    assert reads == [2, 2]
                finally:
                    with auth.leases._write() as session:
                        session.get(SystemStateRow, 1).emergency_stop = False
        # The service must have checked the VM binding before and after the request.
        assert len(checks) >= 5
        before = policy_digest(), build_execution_plan(state()).execution_plan_hash
        read = Path.read_text

        # Both processes must agree on the actual launch, signed scope and
        # local/verified admission code before an old challenge can be confirmed.
        for module in (
            "autonomous_worker/service.py",
            "model_providers/ollama.py",
            "operating_cancellation.py",
            "model_evaluation/cases.py",
            "model_evaluation/expectations.py",
            "model_qualification/roles.py",
            "model_qualification/scoring.py",
            "model_providers/free_capacity.py",
            "model_providers/free_endpoints.py",
            "models/ai_capacity.py",
            "models/provider_configuration.py",
            "models/screening_benchmark.py",
            "provider_configuration/service.py",
            "provider_configuration/repository.py",
            "provider_configuration/protection.py",
            "core/config.py",
            "model_qualification/metrics.py",
            "model_qualification/profile.py",
            "model_qualification/ranking.py",
            "self_build/service.py",
            "model_qualification/scheduled_routing.py",
            "provider_configuration/bootstrap.py",
            "provider_configuration/runtime.py",
            "provider_configuration/proofs.py",
            "repositories/process_slots.py",
            "models/groq_capacity.py",
            "models/model_tools.py",
            "provider_configuration/metadata.py",
            "provider_configuration/quota_account.py",
            "provider_configuration/quota_observations.py",
            "provider_configuration/groq_repository.py",
            "model_providers/subscription.py",
            "model_providers/codex_transport.py",
            "provider_configuration/cloudflare_onboarding.py",
            "model_providers/base.py",
            "model_providers/errors.py",
            "model_providers/chatgpt_auth.py",
            "model_providers/groq_rate_limits.py",
            "model_providers/contracts.py",
            "model_providers/policy.py",
            "model_providers/factory.py",
            "model_providers/security.py",
            "model_providers/registry.py",
            "model_providers/retry.py",
            "model_providers/http.py",
            "model_providers/budget.py",
            "model_providers/inference_capacity.py",
            "model_providers/tool_calls.py",
            "models/inference_capacity.py",
            "models/host_resources.py",
            "services/host_resources.py",
            "model_providers/openai_compatible.py",
            "model_providers/router.py",
            "operating_runtime_grants.py",
            "provider_configuration/standing.py",
            "provider_configuration/owner_qualification.py",
            "model_qualification/policy.py",
            "self_build/commit_recovery_read.py",
            "self_improvement/backlog_repository.py",
            "models/operational_authorization.py",
            "models/development_dispatch.py",
            "development_agent/config.py",
            "development_agent/hosted.py",
            "validation_runner/worker_pipe.py",
        ):

            def changed(path, *args, module=module, **kwargs):
                body = read(path, *args, **kwargs)
                return (
                    body + "\n# changed installed source"
                    if path.as_posix().endswith("/" + module)
                    else body
                )

            with monkeypatch.context() as change:
                change.setattr(Path, "read_text", changed)
                assert before[0] != policy_digest(), module
                assert before[1] != build_execution_plan(state()).execution_plan_hash, module
                with pytest.raises(DomainError):
                    respond(2, message)
        raise End

    monkeypatch.setattr(service, "serve_once", once)
    monkeypatch.setattr(service, "listen", fake_listener)
    monkeypatch.setattr(service, "measured_task", lambda _: nullcontext((None, 0)))

    def registration(self, pid):
        assert self.profile == profile
        if pid in (1, 3):
            service.deny(wire.UNAVAILABLE)
        return object() if pid == 4 else pid

    monkeypatch.setattr(service.RegisteredLaunch, "check", registration)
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
        | {
            "operating_verifier_trust": current,
            "worker_verification": profile.worker_verification.model_copy(
                update={"start_script_sha256": None}
            ),
        }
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
        grant, _ = state.operating_runtime_grants.require(
            session, c.worker, use, use.grant_id, "workspace.develop"
        )
        sponsor = workspace_sponsor(
            c.app,
            session,
            workspace_id,
            approval.policy_id,
            c.operator.actor_id,
            expires_at=grant.record.expires_at,
        )
        assert native_control(c.app, session, workspace_id, c.operator) is None
        assert native_control(c.app, session, workspace_id, sponsor) == c.operator.actor_id
        with monkeypatch.context() as delayed:
            from app import operating_sponsor

            clock = [datetime.now(UTC)]

            def slow_reply(raw):
                clock[0] = grant.record.expires_at
                return confirmation(raw)

            delayed.setattr(operating_worker, "exchange", slow_reply)
            delayed.setattr(operating_sponsor, "datetime", SimpleNamespace(now=lambda tz: clock[0]))
            with pytest.raises(DomainError) as late:
                native_control(c.app, session, workspace_id, sponsor)
            assert late.value.code == "OPERATING_POLICY_OPERATOR_REQUIRED"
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

    config.environment["JARVIS_GITHUB_OBSERVATION_PROFILE_JSON"] = "api-only"
    config.environment["JARVIS_GITHUB_OBSERVATION_WATCH_JSON"] = '{"enabled":true}'
    supervisor = RuntimeSupervisor(config, process_factory=factory)
    attach_logger(supervisor)
    supervisor._start_process(supervisor.processes["autonomous_worker"])
    ((argv, env),) = calls
    assert argv[1:] == ["-I", "-B", "-X", "utf8", "-m", "app.operating_worker"]
    assert env["JARVIS_AUTO_MIGRATE"] == "false"
    assert env["JARVIS_REMOTE_CONTROL_ENABLED"] == "false"
    assert env["JARVIS_REMOTE_BROWSER_ENABLED"] == "false"
    assert not env["JARVIS_REMOTE_OPERATOR_TOKEN"]
    assert not env["JARVIS_GITHUB_OBSERVATION_PROFILE_JSON"]
    assert env["JARVIS_GITHUB_OBSERVATION_WATCH_JSON"] == "{}"
    assert config.environment["JARVIS_GITHUB_OBSERVATION_PROFILE_JSON"] == "api-only"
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


@pytest.mark.parametrize("workspace", ["scheduled_development"], indirect=True)
def test_real_installed_factory_never_creates_or_repairs_state(enrolled, tmp_path, monkeypatch):
    import sqlite3
    from contextlib import closing
    from hashlib import sha256

    from app import operating_worker
    from app.validation_journal import worker_verification as wire

    monkeypatch.chdir(tmp_path)
    for key, value in {
        "AUTO_MIGRATE": "false",
        "SELF_BUILD_GIT_EXECUTABLE": enrolled.app.state.settings.self_build_git_executable,
        "SELF_BUILD_GIT_SHA256": enrolled.app.state.settings.self_build_git_sha256,
        "REMOTE_CONTROL_ENABLED": "false",
        "REMOTE_OPERATOR_TOKEN": "",
        "AUTONOMOUS_WORKER_ENABLED": "true",
        "AUTONOMOUS_WORKER_ACTOR_ID": enrolled.trust.standing.runtime_actor_id,
        "AUTONOMOUS_WORKER_INSTANCE_ID": "limited-worker",
        "MODEL_EXECUTION_MODE": "local_only",
        "MODEL_OLLAMA_ENABLED": "true",
        "OPERATING_VERIFIER_TRUST_JSON": enrolled.trust.model_dump_json(),
        "DATA_DIRECTORY": str(tmp_path),
    }.items():
        monkeypatch.setenv("JARVIS_" + key, value)

    database = wire.worker_database(enrolled.app)
    registered = []

    async def run(app, installed):
        try:
            installed.verified_boundary_guard()
            registered.append(app.state.engine.url)
            assert app.state.repository._require_initialized
            assert app.state.engine.url.query == {"mode": "rw", "uri": "true"}
            assert app.state.protected_maintenance_only
        finally:
            app.state.engine.dispose()

    allowed = None

    def exchange(raw):
        if not allowed or wire.Request.model_validate_json(raw).binding != allowed:
            raise OSError
        return wire.confirmation(raw)

    monkeypatch.setattr(operating_worker, "_require_context", lambda: None)
    monkeypatch.setattr(operating_worker, "exchange", exchange)
    monkeypatch.setattr(worker, "_run_app", run)
    for case, change in (
        ("missing", None),
        ("unseeded", "delete from departments"),
        ("no-state", "delete from system_state"),
        ("stopped", "update system_state set emergency_stop=1"),
        ("old", "update alembic_version set version_num='old'"),
        ("foreign", "pragma journal_mode=delete"),
        ("offline", "pragma journal_mode=delete"),
        ("valid", None),
    ):
        target = tmp_path / (case + " local.db")
        monkeypatch.setenv("JARVIS_DATABASE_URL", "sqlite:///" + target.as_posix())
        allowed = wire.binding(
            enrolled.trust,
            database if case == "foreign" else target.resolve(),
            enrolled.app.state.settings.self_build_git_executable,
            enrolled.app.state.settings.self_build_git_sha256,
        )
        if case == "offline":
            allowed = None
        if case != "missing":
            with (
                closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as src,
                closing(sqlite3.connect(target)) as conn,
            ):
                src.backup(conn)
                if change:
                    conn.execute(change)
                    conn.commit()

        def fingerprint(path=target):
            return sha256(path.read_bytes()).hexdigest() if path.exists() else None

        before = fingerprint()
        if case == "valid":
            operating_worker.main()
            assert len(registered) == 1
        else:
            with pytest.raises(DomainError) as error:
                operating_worker.main()
            assert error.value.code == wire.UNAVAILABLE
            assert not registered
            assert before == fingerprint(), case


@pytest.mark.parametrize("workspace", ["scheduled_development"], indirect=True)
def test_every_installed_grant_binding_has_one_fresh_review(enrolled, candidate, monkeypatch):
    from app import operating_standing, operating_worker
    from app.db.models import DevelopmentWorkspaceRow
    from app.operating_development import OperatingDevelopment, _bound
    from app.operating_installation import attest_pending
    from app.validation_journal.worker_verification import confirmation
    from tests.test_standing_authorization import attest_review, start

    c = candidate
    intent = start(c)
    c.trust = enrolled.trust
    state = c.app.state
    state.remote_control_service = None
    state.settings.remote_control_enabled = False
    state.settings.remote_operator_token = None
    monkeypatch.setattr(operating_worker, "exchange", confirmation)
    worker._install_worker(c.app, operating_worker.installation(c.app))
    attest_review(c)
    c.authorization.issue_standing(c.worker, intent)
    assert attest_pending(enrolled) == 1
    _, use = OperatingDevelopment(c.app).reserve(c.worker, intent)
    grants = state.operating_runtime_grants
    with state.task_leases._write() as session:
        grant, _ = grants.require(session, c.worker, use, use.grant_id, "workspace.develop")
        row = (
            session.query(DevelopmentWorkspaceRow)
            .filter_by(task_id=grant.record.plan.task_id)
            .one()
        )
        review = operating_standing.review_message
        calls = []

        def measure(*args):
            calls.append(args[2])
            return review(*args)

        monkeypatch.setattr(operating_standing, "review_message", measure)
        for index in (1, 2):
            resolved, approval, sponsor, scope = _bound(
                c.app, session, c.worker, row, use, original=grant.record.plan_sha256
            )
            assert (
                resolved == grant and approval.approved_by == sponsor.actor_id == scope.sponsor_id
            )
            assert calls == [row.task_id] * index
        with pytest.raises(DomainError):
            _bound(c.app, session, c.worker, row, use, original="0" * 64)
        c.authorization.runtime_installation = None
        with pytest.raises(DomainError):
            _bound(c.app, session, c.worker, row, use, original=grant.record.plan_sha256)


@pytest.mark.parametrize("workspace", ["scheduled_development"], indirect=True)
def test_slow_success_cannot_renew_or_spend_an_expired_grant(enrolled, candidate, monkeypatch):
    from app import operating_runtime_grants as grants_module
    from app import operating_worker
    from app.models.operational_authorization import RuntimeGrantRequest
    from app.operating_development import OperatingDevelopment
    from app.operating_installation import attest_pending
    from app.validation_journal.worker_verification import confirmation
    from tests.test_standing_authorization import attest_review, start

    c = candidate
    intent = start(c)
    c.trust = enrolled.trust
    state = c.app.state
    state.remote_control_service = None
    state.settings.remote_control_enabled = False
    state.settings.remote_operator_token = None
    monkeypatch.setattr(operating_worker, "exchange", confirmation)
    worker._install_worker(c.app, operating_worker.installation(c.app))
    attest_review(c)
    c.authorization.issue_standing(c.worker, intent)
    assert attest_pending(enrolled) == 1
    _, use = OperatingDevelopment(c.app).reserve(c.worker, intent)
    grants = state.operating_runtime_grants
    with state.task_leases._write() as session:
        grant, _ = grants.require(session, c.worker, use, use.grant_id, "workspace.develop")
    renew = RuntimeGrantRequest(
        **use.model_dump(exclude={"grant_id"}),
        expected_grant_plan_sha256=grant.record.plan_sha256,
        previous_grant_id=grant.grant_id,
    )
    clock = [datetime.now(UTC)]

    def slow_reply(raw):
        clock[0] = grant.record.expires_at
        return confirmation(raw)

    monkeypatch.setattr(operating_worker, "exchange", slow_reply)
    monkeypatch.setattr(grants_module, "datetime", SimpleNamespace(now=lambda tz: clock[0]))
    for operation in ("require", "current", "renew"):
        clock[0] = datetime.now(UTC)
        assert clock[0] < grant.record.expires_at
        with pytest.raises(DomainError) as refused:
            if operation == "renew":
                grants.issue(c.worker, renew)
            else:
                with state.task_leases._write() as session:
                    if operation == "require":
                        grants.require(session, c.worker, use, use.grant_id, "workspace.develop")
                    else:
                        grants.require_current_plan(
                            session, c.worker, use, grant.record.plan_sha256, "workspace.develop"
                        )
        assert refused.value.code == "OPERATING_RUNTIME_GRANT_EXPIRED"
    with state.repository.session_factory() as session:
        assert grants._latest(session, grant.record.plan).grant_id == grant.grant_id


def test_same_command_line_requires_one_live_registered_supervisor(monkeypatch):
    from app.validation_journal import worker_service as service

    sid = "S-1-5-21-1-2-3-1001"

    def process(pid, parent, *opts):
        return SimpleNamespace(
            pid=pid,
            parent=lambda: parent,
            environ=lambda: {"Path": "fixture", "UNRELATED": "ignored"},
            cmdline=lambda: ["python.exe", *opts],
            exe=lambda: "python.exe",
            cwd=lambda: "fixture",
            is_running=lambda: True,
        )

    engine = process(10, None, "wrapper")
    supervisor = process(20, engine, "supervise")
    child = process(30, supervisor, "-I", "-B", "-X", "utf8", "-m", "app.operating_worker")
    monkeypatch.setattr(service.psutil, "Process", lambda pid: child)
    times = {p.pid: "windows-filetime:" + str(p.pid) for p in (child, supervisor, engine)}
    monkeypatch.setattr(service, "process_identity", times.get)
    monkeypatch.setattr(service, "limited_worker_sid", lambda pid: sid)
    profile = SimpleNamespace(
        database_owner=sid,
        worker_verification=SimpleNamespace(
            launch_sha256=service.launch_digest(30),
            startup=SimpleNamespace(environment={"PATH": "fixture"}),
        ),
    )
    instance = [b"1" * 32, 10, times[10]]
    guard = service.RegisteredLaunch(profile, lambda: tuple(instance), earliest=9)
    first = guard.check(30)
    assert guard.check(30) == first
    # Identical process chain with a different effective launch environment.
    for process_under_test in (supervisor, child):
        for observed in (
            {},
            {"PATH": "different"},
            {"PATH": "fixture", "NODE_OPTIONS": "--changed"},
            {"PATH": "fixture", "path": "fixture"},
        ):
            with monkeypatch.context() as change:
                change.setattr(process_under_test, "environ", lambda observed=observed: observed)
                with pytest.raises(DomainError):
                    guard.check(30)
    # Identical command line and SID, different invocation or recycled PID.
    for index, replacement in [(0, b"2" * 32), (1, 11), (2, "windows-filetime:11")]:
        saved = instance[index]
        instance[index] = replacement
        with pytest.raises(DomainError):
            guard.check(30)
        instance[index] = saved
    for proc in (supervisor, engine):
        old = times[proc.pid]
        times[proc.pid] = "windows-filetime:" + str(proc.pid + 1)
        with pytest.raises(DomainError):
            guard.check(30)
        times[proc.pid] = old
    with pytest.raises(DomainError):
        service.RegisteredLaunch(profile, lambda: tuple(instance), earliest=11).check(30)
    supervisor.parent = lambda: process(99, None, "wrapper")
    with pytest.raises(DomainError):
        service.RegisteredLaunch(profile, lambda: tuple(instance), earliest=9).check(30)
    supervisor.parent = lambda: engine
    monkeypatch.setattr(service, "limited_worker_sid", lambda pid: "wrong" if pid == 20 else sid)
    with pytest.raises(DomainError):
        guard.check(30)


@pytest.mark.skipif(os.name != "nt", reason="ReadDirectoryChangesW requires Windows")
def test_measured_launch_detects_in_place_changes_even_if_restored(tmp_path):
    from app.self_build.git_namespace_watch import namespace_watch

    target = tmp_path / "runtime.py"
    target.write_bytes(b"first")
    with pytest.raises(DomainError):
        with namespace_watch(tmp_path, include_writes=True) as unchanged:
            unchanged()
            assert target.read_bytes() == b"first"
            unchanged()
            target.write_bytes(b"other")
            target.write_bytes(b"first")
            unchanged()


def test_worker_task_reader_has_no_task_start_or_arbitrary_command_path():
    from app.runtime_supervisor.worker_task import INSPECT

    assert "S-1-5-18" in INSPECT
    assert "GetInstances(0)" in INSPECT
    assert "Export-ScheduledTask" in INSPECT
    assert "InstanceGuid" in INSPECT and "EnginePID" in INSPECT
    assert "Start-ScheduledTask" not in INSPECT and ".Run(" not in INSPECT
    assert "Invoke-Expression" not in INSPECT and "Register-ScheduledTask" not in INSPECT


@pytest.mark.skipif(os.name != "nt", reason="Windows Task Scheduler")
def test_limited_session_cannot_run_the_protected_task_reader():
    import csv
    import ctypes
    import subprocess
    from pathlib import Path

    from app.runtime_supervisor.worker_task import INSPECT
    from app.validation_runner.worker_pipe import limited_worker_sid

    sid = next(
        csv.reader(
            [subprocess.check_output(["whoami", "/user", "/fo", "csv", "/nh"], text=True).strip()]
        )
    )[1]
    if sid == "S-1-5-18":
        pytest.skip("Limited-account refusal requires a non-SYSTEM test process")
    root = Path(os.environ["SystemRoot"])
    powershell = root / "System32/WindowsPowerShell/v1.0/powershell.exe"
    result = subprocess.run(
        [str(powershell), "-NoProfile", "-NoLogo", "-NonInteractive", "-Command", INSPECT],
        creationflags=subprocess.CREATE_NO_WINDOW,
        stdin=subprocess.DEVNULL,
        cwd=root,
        capture_output=True,
        timeout=30,
    )
    assert result.returncode == 10 and not result.stdout
    session = ctypes.c_ulong()
    assert ctypes.windll.kernel32.ProcessIdToSessionId(os.getpid(), ctypes.byref(session))
    if session.value:
        with pytest.raises(OSError):
            limited_worker_sid(os.getpid())


@pytest.mark.skipif(os.name != "nt", reason="Windows startup handles")
def test_independent_startup_measurement_precedes_task_checks(tmp_path, monkeypatch):
    from contextlib import nullcontext
    from hashlib import sha256

    from app.runtime_supervisor import startup_integrity, worker_task
    from app.validation_journal.maintenance_entry import WorkerStartup

    release = tmp_path / "release"
    vite = release / "apps/web/node_modules/vite/bin/vite.js"
    vite.parent.mkdir(parents=True)
    vite.write_bytes(b"test bundle")
    (release / "apps/api").mkdir()
    home = tmp_path / "runtime-tools"
    home.mkdir()
    python = home / "python.exe"
    python.write_bytes(b"test runtime")
    node = home / "node.exe"
    node.write_bytes(b"test node")
    git = tmp_path / "git.exe"
    git.write_bytes(b"test git")
    wrapper = tmp_path / "wrapper.ps1"
    wrapper.write_bytes(b"# private script")
    p = WorkerStartup(
        repository=release,
        runtime_home=tmp_path / "state",
        coordination_home=tmp_path / "locks",
        python_home=home,
        python_executable=python,
        node_executable=node,
        wrapper=wrapper,
        wrapper_sha256=sha256(wrapper.read_bytes()).hexdigest(),
        task_sha256="e" * 64,
        startup_sha256="f" * 64,
        api_port=8000,
        web_port=5173,
        environment={
            "PYTHONNOUSERSITE": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            "JARVIS_SUPERVISOR_IMMUTABLE_STARTUP": "1",
        },
    )
    profile = SimpleNamespace(
        database=tmp_path / "worker.db",
        git_executable=git,
        git_sha256=sha256(git.read_bytes()).hexdigest(),
        database_owner="S-1-5-21-1-2-3-4",
        worker_verification=SimpleNamespace(startup=p),
        operating_verifier_trust=SimpleNamespace(
            model_dump_json=lambda: '{"mode":"installed-controller-v1"}'
        ),
    )
    # Private Windows ACL fixtures and scheduler instance are supplied separately.
    monkeypatch.setattr(startup_integrity, "_directory", lambda *_: None)
    monkeypatch.setattr(startup_integrity, "private_acl", lambda *_: None)
    instances = []

    def read(profile, config):
        instances.append(config.repository)
        return nullcontext(lambda: (b"1" * 32, 42, "windows-filetime:1"))

    monkeypatch.setattr(worker_task, "_reader", read)
    config = worker_task._configuration(profile)
    original = startup_integrity.startup_digest(config, home, profile.database_owner)
    with pytest.raises(DomainError), worker_task.measured_task(profile):
        pytest.fail("Mismatched startup must not reach task readback")
    assert instances == []
    profile.worker_verification.startup = p.model_copy(update={"startup_sha256": original})
    with worker_task.measured_task(profile) as (inspect, earliest):
        assert earliest > 0 and inspect()[1] == 42
        assert instances == [release]
        with pytest.raises(OSError):
            wrapper.write_bytes(b"changed while pinned")
        with pytest.raises(OSError):
            git.write_bytes(b"changed git while pinned")
    with pytest.raises(DomainError), worker_task.measured_task(profile) as (inspect, _):
        python.write_bytes(b"new runtime!")
        inspect()
        pytest.fail("Changed startup bytes must invalidate an active registration")
    python.write_bytes(b"test runtime")
    wrapper.write_bytes(b"changed before startup")
    with pytest.raises(DomainError), worker_task.measured_task(profile):
        pytest.fail("Changed wrapper cannot be adopted")


def test_pipe_accepts_exact_binary_sid_with_alias_but_never_a_different_acl(monkeypatch):
    """Windows can return LA for a machine-local numeric SID ending in RID 500."""
    import csv
    import os
    import subprocess

    if os.name != "nt":
        pytest.skip("Windows kernel transport")

    from app.validation_runner import worker_pipe as pipe

    current = next(
        csv.reader(
            [subprocess.check_output(["whoami", "/user", "/fo", "csv", "/nh"], text=True).strip()]
        )
    )[1]
    local_admin = current.rsplit("-", 1)[0] + "-500"
    monkeypatch.setattr(pipe, "_PIPE", r"\\.\pipe\JarvisTest-" + uuid4().hex)
    monkeypatch.setattr(pipe, "_SYSTEM", current)
    monkeypatch.setattr(pipe, "limited_worker_sid", lambda: local_admin)
    with pipe.listen(local_admin) as handle:
        pipe._authenticate(handle)
        with monkeypatch.context() as other:
            # Same RID on a different machine is not the same user.
            other.setattr(pipe, "limited_worker_sid", lambda: "S-1-5-21-11-22-33-500")
            with pytest.raises(OSError):
                pipe._authenticate(handle)
        with monkeypatch.context() as altered:
            altered.setattr(pipe, "_ACCESS", pipe._ACCESS | 4)
            with pytest.raises(OSError):
                pipe._authenticate(handle)
        with monkeypatch.context() as owner:
            owner.setattr(pipe, "_SYSTEM", "SY")
            with pytest.raises(OSError):
                pipe._authenticate(handle)


@pytest.mark.parametrize("workspace", ["scheduled_development"], indirect=True)
@pytest.mark.parametrize("privileged", [False, True])
def test_receipt_service_opens_only_current_read_only_wal(
    enrolled, tmp_path, monkeypatch, privileged
):
    """Exercise both service launch branches and the real protected application factory."""
    import sqlite3
    from contextlib import closing, nullcontext
    from hashlib import sha256

    from sqlalchemy.exc import OperationalError

    from app import operating_installation
    from app.validation_journal import maintenance_entry as entry
    from app.validation_journal import worker_service as service
    from app.validation_journal.worker_verification import worker_database

    trust = enrolled.trust
    options = {}
    if privileged:
        options.update(
            system_root=tmp_path,
            registration_id="registration",
            enrollment_id="enrollment",
            storage_digest="5" * 64,
            enrollment_digest=trust.approved_artifacts.enrollment_sha256,
            activation_digest=trust.activation_digest,
            powershell_digest=trust.powershell_sha256,
        )
    else:
        trust = trust.model_copy(
            update={
                "standing": trust.standing.model_copy(update={"hyper_v": None}),
                "activation_digest": None,
            }
        )
    kind = entry.MaintenanceProfile if privileged else entry.ProtectedRuntimeProfile
    profile = kind(
        database=tmp_path / "test.db",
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
        **options,
    )
    # Stub only the Windows enrollment/ACL and collector/VM adapters.
    for module in (entry, service):
        monkeypatch.setattr(
            module, "os", SimpleNamespace(name="nt", environ={}, O_RDONLY=os.O_RDONLY)
        )
        monkeypatch.setattr(module, "sys", SimpleNamespace(flags=SimpleNamespace(isolated=True)))
    monkeypatch.setattr(entry, "windows_directory", lambda *a, **kw: nullcontext(1))
    monkeypatch.setattr(entry, "private_windows_acl", lambda *a: None)
    monkeypatch.setattr(entry, "private_acl", lambda *a: None)
    monkeypatch.setattr(entry, "_protected_receipt_verifier", lambda profile: ReceiptVerifier({}))
    monkeypatch.setattr(
        entry,
        "pinned_maintenance_watch",
        lambda journal, pins, authority_check: nullcontext(
            SimpleNamespace(
                containment=SimpleNamespace(journal=journal),
                authority_check=authority_check,
                activation_digest=pins.activation_digest,
            )
        ),
    )
    for module in (entry, operating_installation):
        monkeypatch.setattr(
            module, "_configured_profile", lambda **kw: nullcontext((tmp_path, profile))
        )
    monkeypatch.setattr(
        "sys.argv", ["worker_service", *(["--enrolled-hyperv"] if privileged else [])]
    )
    served = []

    def inspect(controller):
        served.append(controller.profile.database)
        engine = controller.app.state.engine
        assert case == "valid", "verifier accepted an uninitialized or invalid database"
        assert engine.url.query == {"mode": "ro", "uri": "true"}
        with engine.connect() as connection:
            assert connection.exec_driver_sql("PRAGMA query_only").scalar_one() == 1
            with pytest.raises(OperationalError):
                connection.exec_driver_sql("UPDATE system_state SET emergency_stop=1")
        assert controller.app.state.development_model_router is None

    monkeypatch.setattr(service, "serve", inspect)
    source = worker_database(enrolled.app)
    for case, sql in (
        ("delete", "pragma journal_mode=delete"),
        ("unseeded", "delete from departments"),
        ("missing-stop", "delete from system_state"),
        ("stopped", "update system_state set emergency_stop=1"),
        ("old", "update alembic_version set version_num='obsolete'"),
        ("valid", None),
    ):
        path = tmp_path / (case + " verifier.db")
        profile = profile.model_copy(update={"database": path})
        with (
            closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as src,
            closing(sqlite3.connect(path)) as target,
        ):
            src.backup(target)
            if sql:
                target.execute(sql)
                target.commit()
        before = sha256(path.read_bytes()).digest()
        try:
            if case == "valid":
                service.main()
                assert served == [path]
            else:
                with pytest.raises(SystemExit) as denied:
                    service.main()
                assert denied.value.code == 1
                assert not served
        finally:
            assert before == sha256(path.read_bytes()).digest(), case


@pytest.mark.parametrize("workspace", ["scheduled_development"], indirect=True)
def test_protected_queue_reader_requires_unchanged_installation_and_acknowledged_commit(
    enrolled, monkeypatch
):
    from app.development_agent import native_queue
    from app.operational_authorization import DECISION_ISSUER

    app = enrolled.app
    state = app.state
    auth = state.operating_authorization
    executor = state.development_executor
    actor = state.agent_runtime_service.authenticate_actor(enrolled.trust.standing.runtime_actor_id)

    def guard():
        return None

    auth.runtime_installation = (enrolled.trust, guard)
    state.protected_maintenance_only = True
    state.settings.remote_operator_id = enrolled.trust.standing.sponsor_id
    state.settings.model_execution_mode = "disabled"
    state.settings.autonomous_worker_enabled = False
    state.development_model_router = executor.router = None
    authority, session = object(), object()
    root = SimpleNamespace(
        approved_by=DECISION_ISSUER,
        plan=SimpleNamespace(limits=SimpleNamespace(queued_for_worker=True)),
    )
    value = SimpleNamespace(
        kind="commit",
        queued_by=DECISION_ISSUER,
        editing_record_id="record",
        editing_plan_hash="plan",
    )
    record = SimpleNamespace(editing_binding=value, response=object())
    verified = []

    def check(a, workspace_id, lease, dispatch_id, tx, *, advancing):
        assert (a, workspace_id, lease, dispatch_id, tx, advancing) == (
            actor,
            "workspace",
            authority,
            "dispatch",
            session,
            False,
        )
        return root, record

    monkeypatch.setattr(executor.dispatches, "check_in_session", check)
    monkeypatch.setattr(executor.dispatches.repository, "lookup", lambda tx, key: "row")
    monkeypatch.setattr(native_queue, "history", lambda *a: {"commit": value})
    monkeypatch.setattr(
        native_queue, "require_queue_authority", lambda *a, **kw: verified.append(a[3:])
    )
    monkeypatch.setattr(native_queue, "checkpoint", lambda *a: (object(), "id"))

    def read(verify=guard):
        return native_queue.protected_commit_selection(
            executor, actor, "workspace", authority, "dispatch", session, verify
        )

    assert read() is value
    assert verified == [(value, "row", session)]
    with pytest.raises(DomainError):
        native_queue.selected(executor, actor, "workspace", authority, "dispatch", "commit")
    with pytest.raises(DomainError):
        read(lambda: None)
    for target, field, changed in (
        (executor, "router", object()),
        (state, "protected_maintenance_only", False),
        (state.settings, "autonomous_worker_enabled", True),
        (state.settings, "model_execution_mode", "local_only"),
        (state.settings, "remote_operator_id", actor.actor_id),
        (auth, "runtime_installation", None),
        (root, "approved_by", "manual"),
        (root.plan.limits, "queued_for_worker", False),
        (record, "response", None),
        (value, "queued_by", "manual"),
        (value, "kind", "publication"),
    ):
        with monkeypatch.context() as change:
            change.setattr(target, field, changed)
            with pytest.raises(DomainError):
                read()
    monkeypatch.setattr(native_queue, "checkpoint", lambda *a: (None, "id"))
    with pytest.raises(DomainError):
        read()


@pytest.mark.parametrize("workspace", ["scheduled_development"], indirect=True)
def test_installed_registration_refuses_stop_after_last_positive_challenge(enrolled, monkeypatch):
    import asyncio

    from app import operating_worker
    from app.db.models import SystemStateRow
    from app.validation_journal.worker_verification import confirmation

    app = enrolled.app
    leases = app.state.task_leases
    before = leases.list_workers()

    def stop_after_installation(loop, stop):
        with leases._write() as session:
            session.get(SystemStateRow, 1).emergency_stop = True
        stop.set()

    monkeypatch.setattr(operating_worker, "exchange", confirmation)
    monkeypatch.setattr(worker, "_install_stop_handlers", stop_after_installation)
    monkeypatch.setattr(app.state.autonomous_worker_service, "validate_enabled", lambda: None)
    with pytest.raises(DomainError) as error:
        asyncio.run(worker._run_app(app, operating_worker.installation(app)))
    assert error.value.code == "OPERATING_POLICY_STOPPED"
    assert leases.list_workers() == before


@pytest.mark.parametrize("workspace", ["scheduled_development"], indirect=True)
def test_verifier_binds_effective_git_and_refuses_drift_during_exchange(
    enrolled, tmp_path, monkeypatch
):
    from pathlib import Path

    from app import operating_worker
    from app.validation_journal import worker_verification as wire

    settings = enrolled.app.state.settings
    git = Path(settings.self_build_git_executable)
    other = tmp_path / "other" / "mingw64" / "bin" / "git.exe"
    other.parent.mkdir(parents=True)
    other.write_bytes(git.read_bytes())
    profile = SimpleNamespace(
        database=wire.worker_database(enrolled.app),
        git_executable=git,
        git_sha256=settings.self_build_git_sha256,
        operating_verifier_trust=enrolled.trust,
    )
    client = operating_worker.installation(enrolled.app).receipt_verifier
    verifier = ReceiptVerifier({})

    def exchange(raw):
        assert str(git).encode() not in raw
        return wire.answer(enrolled, profile, verifier, enrolled.measure(), raw)

    monkeypatch.setattr(operating_worker, "exchange", exchange)
    client.guard()
    for target, name, changed in (
        (profile, "git_sha256", "a" * 64),
        (profile, "git_executable", other),
        (settings, "self_build_git_sha256", "b" * 64),
        (settings, "self_build_git_executable", str(other)),
    ):
        with monkeypatch.context() as change:
            change.setattr(target, name, changed)
            with pytest.raises(DomainError):
                client.guard()

    def drift(raw):
        reply = exchange(raw)
        settings.self_build_git_sha256 = "0" * 64
        return reply

    monkeypatch.setattr(operating_worker, "exchange", drift)
    with pytest.raises(DomainError):
        client.guard()


@pytest.mark.skipif(os.name != "nt", reason="Windows process environment")
def test_launch_environment_is_measured_from_the_running_process():
    import subprocess
    import sys
    from pathlib import Path

    import psutil

    from app.validation_journal import worker_service as service

    expected = {
        "SYSTEMROOT": os.environ["SYSTEMROOT"],
        "PYTHONNOUSERSITE": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "JARVIS_SUPERVISOR_IMMUTABLE_STARTUP": "1",
    }
    with subprocess.Popen(
        [
            str(Path(sys.base_prefix) / "python.exe"),
            "-I",
            "-B",
            "-S",
            "-c",
            "import sys; print('ready', flush=True); sys.stdin.read()",
        ],
        env={**expected, "EXCLUDED_FIXTURE": "synthetic"},
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        creationflags=subprocess.CREATE_NO_WINDOW,
    ) as child:
        try:
            assert child.stdout.readline().strip() == b"ready"
            process = psutil.Process(child.pid)
            service._check_launch_environment(process, expected)
            with pytest.raises(DomainError):
                service._check_launch_environment(process, {**expected, "PYTHONNOUSERSITE": "0"})
        finally:
            child.communicate(timeout=10)


@pytest.mark.parametrize("workspace", ["scheduled_development"], indirect=True)
@pytest.mark.parametrize("action", ["issue", "current"])
def test_reviewer_denial_during_last_policy_challenge(enrolled, candidate, monkeypatch, action):
    from sqlalchemy import select

    from app import operating_worker
    from app.autonomous_worker.provisioning import _find_permission
    from app.db.models import AuditEventRow, IdentityAgentRow, TaskRow
    from app.identity import service as identity
    from app.models.identity import AssignPermissionRequest
    from app.operational_authorization import POLICY_APPROVED
    from app.validation_journal.worker_verification import confirmation
    from tests.test_standing_authorization import attest_review, start

    c, app = candidate, candidate.app
    intent = start(c)
    c.trust = enrolled.trust
    monkeypatch.setattr(operating_worker, "exchange", confirmation)
    worker._install_worker(app, operating_worker.installation(app))
    attest_review(c)
    with app.state.repository.session_factory() as session:
        reviewer = session.scalar(
            select(IdentityAgentRow.id).where(
                IdentityAgentRow.stable_key == "local-result-reviewer"
            )
        )
        parent = session.get(TaskRow, c.policy.task_id).parent_task_id
    assert reviewer and parent
    permissions = app.state.identity_service
    blocked = datetime.now(UTC) + timedelta(minutes=2)
    permissions.assign_permission(
        reviewer,
        AssignPermissionRequest(
            permission_id=_find_permission(
                permissions, "results.review" if action == "issue" else "results.read"
            ).id,
            effect="deny",
            resource_type="task",
            resource_id=parent,
            starts_at=blocked,
        ),
    )
    if action == "current":
        approval = c.authorization.issue_standing(c.worker, intent)
    authorize = c.authorization.standing_sponsor
    replies = []

    def delayed(*args):
        authorize(*args)
        replies.append(True)
        if action == "current" or len(replies) == 2:
            monkeypatch.setattr(identity, "now", lambda: blocked)

    monkeypatch.setattr(c.authorization, "standing_sponsor", delayed)
    with pytest.raises(DomainError) as failure:
        if action == "issue":
            c.authorization.issue_standing(c.worker, intent)
        else:
            with app.state.repository.session_factory() as session:
                c.authorization.current(session, approval.policy_id, datetime.now(UTC))
    assert replies and failure.value.code == "RESULT_REVIEW_PERMISSION_DENIED"
    with app.state.repository.session_factory() as session:
        issued = session.scalars(
            select(AuditEventRow.id).where(
                AuditEventRow.event_type == POLICY_APPROVED,
                AuditEventRow.task_id == c.policy.task_id,
            )
        ).all()
        assert issued == ([approval.policy_id] if action == "current" else [])


@pytest.mark.parametrize("workspace", ["scheduled_development"], indirect=True)
@pytest.mark.parametrize("role", ["sponsor", "executor", "control"])
def test_no_policy_if_authority_lapses_during_the_final_scope_check(
    enrolled, candidate, monkeypatch, role
):
    from sqlalchemy import select

    from app import operating_standing, operating_worker
    from app.autonomous_worker.provisioning import _find_permission
    from app.db.models import AuditEventRow
    from app.identity import service as identity
    from app.models.identity import AssignPermissionRequest
    from app.operational_authorization import POLICY_APPROVED
    from app.validation_journal.worker_verification import confirmation
    from tests.test_standing_authorization import attest_review, start

    c, app = candidate, candidate.app
    intent = start(c)
    c.trust = enrolled.trust
    monkeypatch.setattr(operating_worker, "exchange", confirmation)
    worker._install_worker(app, operating_worker.installation(app))
    attest_review(c)
    permissions = app.state.identity_service
    control = role == "control"
    key = "remote.control" if control else "self_build.workspace"
    blocked = datetime.now(UTC) + timedelta(minutes=2)
    permissions.assign_permission(
        (c.worker if role == "executor" else c.operator).actor_id,
        AssignPermissionRequest(
            permission_id=_find_permission(permissions, key).id,
            effect="deny",
            resource_type="administrative_function" if control else "task",
            resource_id="remote_control" if control else c.policy.task_id,
            starts_at=blocked,
        ),
    )
    check = operating_standing.require_scope
    delayed = []

    def slow_scope(*args):
        check(*args)
        delayed.append(True)
        monkeypatch.setattr(identity, "now", lambda: blocked)

    monkeypatch.setattr(operating_standing, "require_scope", slow_scope)
    with pytest.raises(DomainError) as failure:
        c.authorization.issue_standing(c.worker, intent)
    assert delayed and failure.value.code in {
        "REMOTE_PERMISSION_DENIED",
        "SELF_BUILD_PERMISSION_DENIED",
    }
    with app.state.repository.session_factory() as session:
        assert (
            session.scalar(
                select(AuditEventRow.id).where(
                    AuditEventRow.event_type == POLICY_APPROVED,
                    AuditEventRow.task_id == c.policy.task_id,
                )
            )
            is None
        )
