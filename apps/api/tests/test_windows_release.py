"""Exercises the installed supervisor adapter without modifying any scheduled task."""

from dataclasses import replace
from datetime import UTC, datetime
from hashlib import sha256

import pytest

from app.core.errors import DomainError
from app.runtime_supervisor import cli, startup_integrity
from app.runtime_supervisor import release_windows as rw
from app.runtime_supervisor.health import HealthResult
from app.runtime_supervisor.ownership import SingletonLock
from tests.test_release_checkout import installed as installed


def test_release_reader_refuses_write_permissions_or_incomplete_evidence():
    from types import SimpleNamespace

    from app.operating_rollout import require_read_only

    permissions = dict(admin=False, maintain=False, push=False, pull=True, triage=False)
    reader = SimpleNamespace(repository=lambda: {"permissions": permissions})
    require_read_only(reader)
    for key in tuple(permissions):
        original = permissions.pop(key)
        with pytest.raises(DomainError):
            require_read_only(reader)
        permissions[key] = not original
        with pytest.raises(DomainError):
            require_read_only(reader)
        permissions[key] = original


def status(config, sha):
    return dict(
        ownership="running",
        supervisorState="running",
        instanceId="owned-1",
        pid=101,
        processIdentity="windows-filetime:501",
        repository=str(config.repository),
        runtimeHome=str(config.runtime_home),
        updatedAt=datetime.now(UTC).isoformat(),
        gitSha=sha,
        currentGitSha=sha,
        emergencyStop=False,
        disk=dict(critical=False, warning=False),
        worker=dict(enabled=True, status="healthy"),
        apiHealth=dict(status="healthy"),
        webHealth=dict(status="healthy"),
        ollama=dict(status="healthy"),
        processes={k: dict(processState="running") for k in ("api", "web", "autonomous_worker")},
    )


@pytest.fixture
def service(installed, monkeypatch, tmp_path):
    config, repo, candidate, git, prior = installed
    home = tmp_path / "installed-tools"
    home.mkdir()
    python, node = home / "python.exe", home / "node.exe"
    python.write_bytes(b"verified interpreter")
    node.write_bytes(b"verified node")
    config = replace(
        config,
        python_executable=python,
        node_executable=node,
        environment={
            **config.environment,
            "PYTHONNOUSERSITE": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            "JARVIS_SUPERVISOR_IMMUTABLE_STARTUP": "1",
        },
    )
    monkeypatch.setattr(startup_integrity, "_directory", lambda *args: None)
    monkeypatch.setattr(startup_integrity, "private_acl", lambda *args: None)
    payload = status(config, candidate.code.base_sha)
    wrapper = tmp_path / "supervise.ps1"
    wrapper.write_bytes(b"# private wrapper")
    pins = rw.ServicePins(
        checkout=repo.pins,
        owner_sid="S-1-5-21-1-2-3-4",
        task_sha256="b" * 64,
        powershell_sha256="c" * 64,
        wrapper=wrapper,
        wrapper_sha256=sha256(wrapper.read_bytes()).hexdigest(),
        database=config.database_path,
        runtime_home=config.runtime_home,
        coordination_home=config.coordination_home,
        frontend_sha256=rw.frontend_digest(config),
        startup_sha256=startup_integrity.startup_digest(config, home, "S-1-5-21-1-2-3-4"),
        python_home=home,
    )
    monkeypatch.setattr(rw, "load_recorded_status", lambda _: dict(payload))
    monkeypatch.setattr(rw, "probe_http", lambda *a, **k: HealthResult(True, "healthy"))
    log = []

    def task(self, *, start=False, before_effect=None, inspect_pid=None):
        log.append(start)
        if start:
            before_effect()
        if start or inspect_pid:
            return (b"a" * 32, 100, "windows-filetime:500")

    monkeypatch.setattr(rw.WindowsServices, "task", task)
    monkeypatch.setattr(rw, "process_identity", lambda pid: f"windows-filetime:{pid + 400}")
    monkeypatch.setattr(rw, "sleep", lambda _: None)
    return rw.WindowsServices(config, pins), candidate, payload, log


@pytest.mark.parametrize("kind", ("python", "node", "vite", "configuration", "ignored", "env"))
def test_changed_startup_input_blocks_a_registered_launch(service, kind):
    server, candidate, payload, log = service
    base = candidate.code.base_sha
    server.health(base)
    server.stopped_owner = server.owned
    server.owned = None
    payload.update(ownership="not_running", supervisorState="stopped")
    if kind == "env":
        server.config = replace(
            server.config,
            environment={**server.config.environment, "PATH": str(server.config.repository)},
        )
    else:
        target = {
            "python": server.config.python_executable,
            "node": server.config.node_executable,
            "vite": server.config.web_directory / "node_modules/vite/bin/vite.js",
            "configuration": server.config.repository / ".env",
            "ignored": server.config.api_directory / "data/sitecustomize.py",
        }[kind]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"changed installed input")
    with pytest.raises(DomainError) as error:
        server.start(base, before_effect=lambda: pytest.fail("launch was authorized"))
    assert error.value.code == "ROUTINE_STARTUP_CHANGED"


def test_registered_wrapper_and_fresh_ownership_checked_for_each_switch(service, monkeypatch):
    server, candidate, payload, log = service
    base = candidate.code.base_sha
    server.health(base)

    def stop(config, *, expected_instance, before_effect):
        before_effect()
        assert expected_instance == payload["instanceId"]
        payload.update(ownership="not_running", supervisorState="stopped")
        return {"result": "stopped"}

    monkeypatch.setattr(cli, "stop", stop)
    server.stop(candidate, before_effect=lambda: None)
    server.switch(candidate, candidate.revision, before_effect=lambda: None)
    server.start(candidate.revision, before_effect=lambda: None)
    assert log.count(True) == 1
    payload.update(status(server.config, candidate.revision))
    payload["instanceId"] = "owned-2"
    server.health(candidate.revision)
    server.stop(candidate, before_effect=lambda: None)
    server.switch(candidate, base, before_effect=lambda: None)
    server.start(base, before_effect=lambda: None)
    assert log.count(True) == 2


@pytest.mark.parametrize(
    "fault",
    [
        "worker",
        "apiHealth",
        "webHealth",
        "ollama",
        "owner",
        "runtime",
        "git",
        "stale",
        "running",
        "emergency",
        "disk",
        "frontend",
        "wrapper",
        "unhealthy_api",
        "unhealthy_web",
    ],
)
def test_bad_health_or_installation_rejects_release_without_restart(service, fault, monkeypatch):
    server, candidate, payload, log = service
    base = candidate.code.base_sha
    if fault in ("worker", "apiHealth", "webHealth", "ollama"):
        payload[fault]["status"] = "unknown"
    elif fault == "owner":
        payload["ownership"] = "stale"
    elif fault == "runtime":
        payload["runtimeHome"] = "other"
    elif fault == "git":
        payload["currentGitSha"] = "2" * 40
    elif fault == "stale":
        payload["updatedAt"] = "2001-01-01T00:00:00Z"
    elif fault == "running":
        payload["processes"]["api"]["processState"] = "stopping"
    elif fault == "emergency":
        payload["emergencyStop"] = True
    elif fault == "disk":
        payload["disk"]["critical"] = True
    elif fault == "frontend":
        (server.config.web_directory / "dist" / "index.html").write_bytes(b"modified")
    elif fault == "wrapper":
        server.pins.wrapper.write_bytes(b"other")
    elif fault.startswith("unhealthy"):

        def probe(url, **kw):
            ok = (url.startswith(server.config.api_url)) != (fault == "unhealthy_api")
            return HealthResult(ok, "healthy" if ok else "failed")

        monkeypatch.setattr(rw, "probe_http", probe)
    with pytest.raises(DomainError):
        server.health(base)
    assert True not in log


def test_switch_needs_stopped_supervisor_and_exclusive_ownership(service):
    server, candidate, payload, log = service
    with pytest.raises(DomainError):
        server.switch(candidate, candidate.revision, before_effect=lambda: None)
    payload.update(ownership="not_running", supervisorState="stopped")
    lock = SingletonLock(server.config.lock_path)
    assert lock.acquire()
    try:
        with pytest.raises(DomainError):
            server.switch(candidate, candidate.revision, before_effect=lambda: None)
    finally:
        lock.release()


def test_stop_never_targets_a_replacement_instance(service, monkeypatch):
    server, candidate, payload, log = service
    server.health(candidate.code.base_sha)
    payload["instanceId"] = "other"
    monkeypatch.setattr(cli, "load_recorded_status", lambda cfg: payload)
    with pytest.raises(DomainError):
        server.stop(candidate, before_effect=lambda: None)
    assert not server.config.stop_request_path.exists()


def test_stop_command_rejects_ownership_handoff(service, monkeypatch):
    server, _, payload, _ = service
    monkeypatch.setattr(cli, "load_recorded_status", lambda cfg: payload)
    assert cli.stop(server.config, expected_instance="other")["result"] == "refused"
    assert not server.config.stop_request_path.exists()


def test_revocation_after_readback_prevents_stop_and_checkout(service, monkeypatch):
    server, candidate, payload, _ = service
    monkeypatch.setattr(cli, "load_recorded_status", lambda cfg: payload)
    checks = []
    server.health(candidate.code.base_sha)

    def revoked():
        checks.append("revoked")
        raise DomainError("REVOKED", "revoked", 409)

    with pytest.raises(DomainError, match="revoked"):
        server.stop(candidate, before_effect=revoked)
    assert not server.config.stop_request_path.exists()
    payload.update(ownership="not_running", supervisorState="stopped")
    server.reconcile(candidate, payload["instanceId"])
    with pytest.raises(DomainError, match="revoked"):
        server.switch(candidate, candidate.revision, before_effect=revoked)
    assert checks == ["revoked", "revoked"]
    assert server.checkout.require_position(candidate.code.base_sha) == candidate.code.base_sha


@pytest.mark.parametrize("allowed", [True, False])
def test_registered_start_needs_live_permission_after_task_readback(tmp_path, allowed, monkeypatch):
    import sys

    ready = tmp_path / "checked"
    started = tmp_path / "started"
    command = [
        sys.executable,
        "-I",
        "-c",
        "import sys\nfrom pathlib import Path\n"
        "Path(sys.argv[1]).touch()\nprint('READY', flush=True)\n"
        "if sys.stdin.readline().strip() == 'START': Path(sys.argv[2]).touch()\n"
        "print('a'*32, 100)",
        str(ready),
        str(started),
    ]

    def guard():
        assert ready.is_file() and not started.exists()
        if not allowed:
            raise DomainError("REVOKED", "revoked", 409)

    if allowed:
        monkeypatch.setattr(
            rw, "process_identity", lambda pid: "windows-filetime:234567890123456789"
        )
        assert rw._start_after_readback(command, {}, guard) == (
            b"a" * 32,
            100,
            "windows-filetime:234567890123456789",
        )
    else:
        with pytest.raises(DomainError, match="revoked"):
            rw._start_after_readback(command, {}, guard)
    assert started.exists() is allowed


def test_restart_cannot_adopt_matching_replacement_or_stop_without_owner(service, monkeypatch):
    server, candidate, payload, _ = service
    monkeypatch.setattr(cli, "load_recorded_status", lambda cfg: payload)
    with pytest.raises(DomainError):
        server.reconcile(candidate, "different")
    with pytest.raises(DomainError):
        server.stop(candidate, before_effect=lambda: None)
    assert not server.config.stop_request_path.exists()
    assert server.reconcile(candidate, payload["instanceId"]) == (candidate.code.base_sha, True)
    payload["instanceId"] = "replacement"
    with pytest.raises(DomainError):
        server.confirm(candidate.code.base_sha, probe=False)


def test_service_replacement_during_final_probe_is_rejected_by_last_read(service, monkeypatch):
    server, candidate, payload, _ = service
    server.health(candidate.code.base_sha)

    def replace(*args, **kw):
        payload["instanceId"] = "replacement"
        return HealthResult(True, "healthy")

    monkeypatch.setattr(rw, "probe_http", replace)
    server.confirm(candidate.code.base_sha)
    with pytest.raises(DomainError):
        server.confirm(candidate.code.base_sha, probe=False)


@pytest.mark.parametrize(
    "receipt",
    [b"", b"0" * 32 + b" 3\n", b"a" * 32 + b" 0\n", b"a" * 32 + b" 2\nextra", b"a" * 32 + b" 2\n"],
)
def test_rejects_missing_malformed_and_preexisting_invocations(receipt, monkeypatch):
    monkeypatch.setattr(rw, "process_identity", lambda pid: "windows-filetime:499")
    with pytest.raises(DomainError):
        rw._invocation(receipt, earliest=500)


def test_cli_daemon_cannot_be_first_or_replacement_owner(service, monkeypatch):
    server, candidate, payload, _ = service
    base = candidate.code.base_sha
    readback = None

    def task(*, start=False, before_effect=None, inspect_pid=None):
        return readback if inspect_pid else None

    monkeypatch.setattr(server, "task", task)
    with pytest.raises(DomainError):
        server.health(base)
    assert server.owned is None
    server.starting = base
    server.invocation = (b"a" * 32, 100, "windows-filetime:500")
    observed = []
    for invalid in [
        None,
        (b"b" * 32, 100, "windows-filetime:500"),
        (b"a" * 32, 100, "windows-filetime:501"),
        (b"a" * 32, 99, "windows-filetime:499"),
    ]:
        readback = invalid
        with pytest.raises(DomainError):
            server.health(base, observed=observed.append)
        assert observed == [] and server.owned is None
    readback = server.invocation
    server.health(base, observed=observed.append)
    assert observed == ["owned-1"]
    readback = None
    with pytest.raises(DomainError):
        server.confirm(base)
    with pytest.raises(DomainError):
        server.stop(candidate, before_effect=lambda: pytest.fail("foreign process"))
    assert not server.config.stop_request_path.exists()
    payload.update(pid=102, processIdentity="windows-filetime:502")
    with pytest.raises(DomainError):
        server.confirm(base, probe=False)
