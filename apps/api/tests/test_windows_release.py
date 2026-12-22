"""Exercises the installed supervisor adapter without modifying any scheduled task."""

from datetime import UTC, datetime
from hashlib import sha256

import pytest

from app.core.errors import DomainError
from app.runtime_supervisor import cli
from app.runtime_supervisor import release_windows as rw
from app.runtime_supervisor.health import HealthResult
from app.runtime_supervisor.ownership import SingletonLock
from tests.test_release_checkout import installed as installed


def status(config, sha):
    return dict(
        ownership="running",
        supervisorState="running",
        instanceId="owned-1",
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
    payload = status(config, candidate.code.base_sha)
    wrapper = tmp_path / "supervise.py"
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
    )
    monkeypatch.setattr(rw, "load_recorded_status", lambda _: dict(payload))
    monkeypatch.setattr(rw, "probe_http", lambda *a, **k: HealthResult(True, "healthy"))
    log = []
    monkeypatch.setattr(rw.WindowsServices, "task", lambda self, *, start=False: log.append(start))
    monkeypatch.setattr(rw, "sleep", lambda _: None)
    return rw.WindowsServices(config, pins), candidate, payload, log


def test_registered_wrapper_and_fresh_ownership_checked_for_each_switch(service, monkeypatch):
    server, candidate, payload, log = service
    base = candidate.code.base_sha
    server.health(base)

    def stop(config, *, expected_instance):
        assert expected_instance == payload["instanceId"]
        payload.update(ownership="not_running", supervisorState="stopped")
        return {"result": "stopped"}

    monkeypatch.setattr(cli, "stop", stop)
    server.stop(candidate)
    server.switch(candidate, candidate.revision)
    server.start(candidate.revision)
    assert log.count(True) == 1
    payload.update(status(server.config, candidate.revision))
    payload["instanceId"] = "owned-2"
    server.health(candidate.revision)
    server.stop(candidate)
    server.switch(candidate, base)
    server.start(base)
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
        server.switch(candidate, candidate.revision)
    payload.update(ownership="not_running", supervisorState="stopped")
    lock = SingletonLock(server.config.lock_path)
    assert lock.acquire()
    try:
        with pytest.raises(DomainError):
            server.switch(candidate, candidate.revision)
    finally:
        lock.release()


def test_stop_never_targets_a_replacement_instance(service, monkeypatch):
    server, candidate, payload, log = service
    server.health(candidate.code.base_sha)
    payload["instanceId"] = "other"
    monkeypatch.setattr(cli, "load_recorded_status", lambda cfg: payload)
    with pytest.raises(DomainError):
        server.stop(candidate)
    assert not server.config.stop_request_path.exists()


def test_stop_command_rejects_ownership_handoff(service, monkeypatch):
    server, _, payload, _ = service
    monkeypatch.setattr(cli, "load_recorded_status", lambda cfg: payload)
    assert cli.stop(server.config, expected_instance="other")["result"] == "refused"
    assert not server.config.stop_request_path.exists()
