from __future__ import annotations

import http.client
import io
import json
import logging
import os
import socket
import sqlite3
import struct
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path, PureWindowsPath
from types import SimpleNamespace

import psutil
import pytest

from app.runtime_supervisor import api_child, autostart, cli, ownership
from app.runtime_supervisor.autostart import (
    AutostartStatus,
    task_arguments,
    task_xml,
)
from app.runtime_supervisor.autostart import (
    status as autostart_status,
)
from app.runtime_supervisor.backup import BackupCancelled, BackupError, create_backup, prune_backups
from app.runtime_supervisor.cli import restart, start, stop
from app.runtime_supervisor.config import (
    SupervisorConfig,
    SupervisorConfigurationError,
    _coordination_home,
    load_environment,
)
from app.runtime_supervisor.doctor import run_doctor
from app.runtime_supervisor.health import HealthResult, probe_http
from app.runtime_supervisor.io import (
    atomic_write_json,
    ensure_runtime_home,
    ensure_supervisor_homes,
    read_json,
)
from app.runtime_supervisor.logging_utils import child_output_logger
from app.runtime_supervisor.ownership import SingletonLock, process_identity, state_ownership
from app.runtime_supervisor.reliability import summarize
from app.runtime_supervisor.status import load_recorded_status, load_status
from app.runtime_supervisor.supervisor import (
    RuntimeSupervisor,
    build_process_registry,
    process_owns_port,
    shutdown_wait_seconds,
)
from app.runtime_supervisor.windows_console import ensure_hidden_console


def make_config(tmp_path: Path, **environment: str) -> SupervisorConfig:
    repository = tmp_path / "Repository With Spaces"
    (repository / "apps" / "api" / "app").mkdir(parents=True, exist_ok=True)
    (repository / "apps" / "api" / "app" / "main.py").write_text("", encoding="utf-8")
    (repository / "apps" / "web" / "node_modules" / "vite" / "bin").mkdir(
        parents=True, exist_ok=True
    )
    (repository / "apps" / "web" / "node_modules" / "vite" / "bin" / "vite.js").write_text(
        "", encoding="utf-8"
    )
    (repository / "apps" / "web" / "dist").mkdir(exist_ok=True)
    (repository / "apps" / "web" / "dist" / "index.html").write_text("ok", encoding="utf-8")
    values = {
        "LOCALAPPDATA": str(tmp_path / "local app data"),
        "JARVIS_SUPERVISOR_RUNTIME_HOME": str(tmp_path / "runtime home"),
        "JARVIS_SUPERVISOR_NODE_EXECUTABLE": sys.executable,
        "JARVIS_SUPERVISOR_PYTHON_EXECUTABLE": sys.executable,
        "JARVIS_DATABASE_URL": "sqlite:///./data/jarvis.db",
    }
    values.update(environment)
    api_host = values.get("API_HOST", "127.0.0.1")
    api_port = values.get("API_PORT", "8000")
    (repository / "apps" / "web" / "dist" / "runtime-supervisor.json").write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "apiBaseUrl": values.get("VITE_API_BASE_URL", f"http://{api_host}:{api_port}"),
                "webSocketUrl": values.get("VITE_WS_URL", f"ws://{api_host}:{api_port}/ws/events"),
            }
        ),
        encoding="utf-8",
    )
    return SupervisorConfig.load(repository, values)


def create_database(config: SupervisorConfig, value: str = "value") -> None:
    config.database_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(config.database_path) as connection:
        connection.execute("CREATE TABLE sample (value TEXT)")
        connection.execute("INSERT INTO sample VALUES (?)", (value,))
        connection.execute("CREATE TABLE alembic_version (version_num TEXT)")
        connection.execute("INSERT INTO alembic_version VALUES ('revision-test')")


class FakeProcess:
    def __init__(self, argv: list[str], **_: object) -> None:
        self.argv = argv
        self.pid = os.getpid()
        self.stdout = io.StringIO("")
        self.stderr = io.StringIO("")
        self.returncode: int | None = None
        self.signals: list[int] = []

    def poll(self) -> int | None:
        return self.returncode

    def wait(self, timeout: float | None = None) -> int:
        del timeout
        if self.returncode is None:
            self.returncode = 0
        return self.returncode

    def send_signal(self, value: int) -> None:
        self.signals.append(value)
        self.returncode = 0

    def terminate(self) -> None:
        self.returncode = 0

    def kill(self) -> None:
        self.returncode = -9


def attach_logger(supervisor: RuntimeSupervisor) -> None:
    logger = logging.getLogger(f"test-supervisor-{id(supervisor)}")
    logger.handlers = [logging.NullHandler()]
    supervisor.logger = logger


def test_configuration_resolves_repository_with_spaces_and_external_runtime(tmp_path: Path) -> None:
    config = make_config(tmp_path)
    assert "Repository With Spaces" in str(config.repository)
    assert config.runtime_home == (tmp_path / "runtime home").resolve()
    assert config.coordination_home.parent.name == "Supervisor"
    assert config.coordination_home != config.runtime_home
    assert config.database_path == (config.api_directory / "data" / "jarvis.db").resolve()


def test_configuration_parses_sqlite_query_parameters(tmp_path: Path) -> None:
    config = make_config(
        tmp_path,
        JARVIS_DATABASE_URL="sqlite:///./data/jarvis.db?timeout=30",
    )
    assert config.database_path == (config.api_directory / "data" / "jarvis.db").resolve()


def test_configuration_preserves_literal_sqlite_percent_sequences(tmp_path: Path) -> None:
    config = make_config(
        tmp_path,
        JARVIS_DATABASE_URL="sqlite:///./data/jarvis%20.db",
    )
    assert config.database_path == (config.api_directory / "data" / "jarvis%20.db").resolve()


def test_configuration_resolves_sqlite_file_uri_like_sqlalchemy(tmp_path: Path) -> None:
    config = make_config(
        tmp_path,
        JARVIS_DATABASE_URL="sqlite:///file:jarvis%20.db?mode=rwc&uri=true",
    )
    assert config.database_path == (config.api_directory / "jarvis .db").resolve()


@pytest.mark.parametrize(
    "database_url",
    [
        "sqlite:///file::memory:?cache=shared&uri=true",
        "sqlite:///file:memdb1?mode=memory&cache=shared&uri=true",
    ],
)
def test_configuration_rejects_sqlite_in_memory_uri_variants(
    tmp_path: Path, database_url: str
) -> None:
    with pytest.raises(SupervisorConfigurationError, match="file-backed SQLite"):
        make_config(tmp_path, JARVIS_DATABASE_URL=database_url)


def test_coordination_paths_are_stable_across_runtime_home_changes(tmp_path: Path) -> None:
    first = make_config(
        tmp_path,
        JARVIS_SUPERVISOR_RUNTIME_HOME=str(tmp_path / "runtime-a"),
    )
    second = make_config(
        tmp_path,
        JARVIS_SUPERVISOR_RUNTIME_HOME=str(tmp_path / "runtime-b"),
    )
    assert first.runtime_home != second.runtime_home
    assert first.coordination_home == second.coordination_home
    assert first.lock_path == second.lock_path
    assert first.state_path == second.state_path
    assert first.stop_request_path == second.stop_request_path


def test_coordination_paths_preserve_repository_case_on_case_sensitive_platforms(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("app.runtime_supervisor.config.os.path.normcase", lambda value: value)
    values = {"XDG_STATE_HOME": str(tmp_path / "state")}

    mixed_case = _coordination_home(tmp_path / "Jarvis", values)
    lower_case = _coordination_home(tmp_path / "jarvis", values)

    assert mixed_case != lower_case


def test_environment_files_use_application_dotenv_semantics(tmp_path: Path) -> None:
    repository = tmp_path / "repository"
    repository.mkdir()
    (repository / ".env").write_text(
        "JARVIS_AUTONOMOUS_WORKER_ENABLED=true # local\n"
        "JARVIS_TEST_ROOT=resolved\n"
        "JARVIS_TEST_PATH=${JARVIS_TEST_ROOT}/child\n"
        'JARVIS_TEST_LITERAL="value # retained"\n',
        encoding="utf-8",
    )

    values = load_environment(repository, {})

    assert values["JARVIS_AUTONOMOUS_WORKER_ENABLED"] == "true"
    assert values["JARVIS_TEST_PATH"] == "resolved/child"
    assert values["JARVIS_TEST_LITERAL"] == "value # retained"


def test_start_discovers_running_supervisor_after_runtime_home_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = make_config(
        tmp_path,
        JARVIS_SUPERVISOR_RUNTIME_HOME=str(tmp_path / "runtime-a"),
    )
    second = make_config(
        tmp_path,
        JARVIS_SUPERVISOR_RUNTIME_HOME=str(tmp_path / "runtime-b"),
    )
    ensure_runtime_home(first.coordination_home, first.repository)
    atomic_write_json(
        first.state_path,
        {
            "supervisorState": "running",
            "pid": 123,
            "processIdentity": "live-supervisor",
            "instanceId": "stable-instance",
        },
    )
    monkeypatch.setattr(
        "app.runtime_supervisor.ownership.process_identity",
        lambda _pid: "live-supervisor",
    )
    monkeypatch.setattr(
        "app.runtime_supervisor.cli._spawn_daemon",
        lambda _config: pytest.fail("must not spawn a duplicate supervisor"),
    )

    result = start(second)
    assert result["result"] == "already_running"
    assert result["instanceId"] == "stable-instance"
    assert not second.runtime_home.exists()


@pytest.mark.parametrize("metadata_state", ["missing", "mismatched"])
def test_start_preserves_running_supervisor_without_valid_replacement_build(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, metadata_state: str
) -> None:
    config = make_config(tmp_path)
    metadata = config.web_directory / "dist" / "runtime-supervisor.json"
    if metadata_state == "missing":
        metadata.unlink()
    else:
        metadata.write_text(
            json.dumps(
                {
                    "schemaVersion": 1,
                    "apiBaseUrl": "http://127.0.0.1:9000",
                    "webSocketUrl": "ws://127.0.0.1:9000/ws/events",
                }
            ),
            encoding="utf-8",
        )
    ensure_runtime_home(config.coordination_home, config.repository)
    atomic_write_json(
        config.state_path,
        {
            "supervisorState": "running",
            "pid": 123,
            "processIdentity": "live-supervisor",
            "instanceId": "stable-instance",
        },
    )
    monkeypatch.setattr(
        "app.runtime_supervisor.ownership.process_identity", lambda _pid: "live-supervisor"
    )
    monkeypatch.setattr(cli, "_spawn_daemon", lambda _: pytest.fail("must not spawn a duplicate"))

    result = start(config)

    assert result["result"] == "already_running"
    assert result["instanceId"] == "stable-instance"
    assert not config.runtime_home.exists()


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("JARVIS_SUPERVISOR_API_URL", "http://127.0.0.1:9000"),
        ("JARVIS_SUPERVISOR_API_URL", "http://127.0.0.1:8000/base"),
        ("JARVIS_SUPERVISOR_WEB_URL", "http://127.0.0.1:9000"),
        ("JARVIS_SUPERVISOR_WEB_URL", "http://127.0.0.1:5173/base"),
    ],
)
def test_configuration_rejects_probe_endpoint_not_owned_by_supervisor(
    tmp_path: Path, name: str, value: str
) -> None:
    with pytest.raises(SupervisorConfigurationError, match="launched host and port"):
        make_config(tmp_path, **{name: value})


@pytest.mark.parametrize("name", ["API_HOST", "JARVIS_SUPERVISOR_WEB_HOST"])
def test_configuration_rejects_public_bind(tmp_path: Path, name: str) -> None:
    with pytest.raises(SupervisorConfigurationError, match="loopback"):
        make_config(tmp_path, **{name: "0.0.0.0"})


def test_configuration_rejects_remote_ollama(tmp_path: Path) -> None:
    with pytest.raises(SupervisorConfigurationError, match="loopback"):
        make_config(
            tmp_path,
            JARVIS_MODEL_OLLAMA_ENABLED="true",
            JARVIS_MODEL_OLLAMA_BASE_URL="https://models.example.com",
        )


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("WEB_ORIGIN", "http://192.168.1.5:5173"),
        ("VITE_API_BASE_URL", "https://api.example.com"),
        ("VITE_WS_URL", "wss://events.example.com/ws"),
    ],
)
def test_configuration_rejects_remote_frontend_endpoints(
    tmp_path: Path, name: str, value: str
) -> None:
    with pytest.raises(SupervisorConfigurationError, match="loopback"):
        make_config(tmp_path, **{name: value})


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("WEB_ORIGIN", "http://["),
        ("VITE_API_BASE_URL", "http://["),
        ("VITE_WS_URL", "ws://["),
    ],
)
def test_configuration_wraps_malformed_frontend_urls(tmp_path: Path, name: str, value: str) -> None:
    with pytest.raises(SupervisorConfigurationError, match=name):
        make_config(tmp_path, **{name: value})


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("WEB_ORIGIN", "http://localhost:5173"),
        ("WEB_ORIGIN", "http://127.0.0.1:5174"),
        ("VITE_API_BASE_URL", "http://127.0.0.1:8001"),
        ("VITE_API_BASE_URL", "http://127.0.0.1:8000/api"),
        ("VITE_WS_URL", "ws://127.0.0.1:8001/ws/events"),
        ("VITE_WS_URL", "ws://127.0.0.1:8000/ws/other"),
    ],
)
def test_configuration_rejects_frontend_endpoint_not_owned_by_supervisor(
    tmp_path: Path, name: str, value: str
) -> None:
    with pytest.raises(SupervisorConfigurationError, match="owned endpoint"):
        make_config(tmp_path, **{name: value})


def test_configuration_derives_frontend_endpoints_from_owned_binds(tmp_path: Path) -> None:
    config = make_config(
        tmp_path,
        API_HOST="localhost",
        API_PORT="8123",
        JARVIS_SUPERVISOR_WEB_HOST="localhost",
        JARVIS_SUPERVISOR_WEB_PORT="5234",
    )
    assert config.environment["WEB_ORIGIN"] == "http://localhost:5234"
    assert config.environment["VITE_API_BASE_URL"] == "http://localhost:8123"
    assert config.environment["VITE_WS_URL"] == "ws://localhost:8123/ws/events"


def test_start_refuses_frontend_built_for_different_api(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = make_config(tmp_path)
    (config.web_directory / "dist" / "runtime-supervisor.json").write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "apiBaseUrl": "http://127.0.0.1:9000",
                "webSocketUrl": "ws://127.0.0.1:9000/ws/events",
            }
        ),
        encoding="utf-8",
    )
    spawned = False

    def spawn(_config: SupervisorConfig) -> int:
        nonlocal spawned
        spawned = True
        return 123

    monkeypatch.setattr("app.runtime_supervisor.cli._spawn_daemon", spawn)
    with pytest.raises(SupervisorConfigurationError, match="frontend build endpoint mismatch"):
        start(config)
    assert spawned is False
    assert not config.runtime_home.exists()


def test_restart_validates_frontend_build_before_stopping(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = make_config(tmp_path)
    (config.web_directory / "dist" / "runtime-supervisor.json").unlink()
    stopped = False

    def unexpected_stop(_config: SupervisorConfig) -> dict[str, object]:
        nonlocal stopped
        stopped = True
        return {"result": "stopped"}

    monkeypatch.setattr("app.runtime_supervisor.cli.stop", unexpected_stop)
    with pytest.raises(SupervisorConfigurationError, match="missing.*build metadata"):
        restart(config)
    assert stopped is False


def test_stop_command_ignores_invalid_replacement_runtime_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = make_config(tmp_path)
    (config.repository / ".env").write_text(
        "this is not a dotenv assignment\nJARVIS_AUTONOMOUS_WORKER_ENABLED=not-a-boolean\n",
        encoding="utf-8",
    )
    captured: list[object] = []

    def fake_stop(coordination: object) -> dict[str, object]:
        captured.append(coordination)
        return {"result": "already_stopped"}

    monkeypatch.setattr(cli, "stop", fake_stop)
    assert cli.main(["--repository", str(config.repository), "--json", "stop"]) == 0
    assert len(captured) == 1
    assert captured[0].__class__.__name__ == "SupervisorCoordination"


def test_autostart_uninstall_ignores_invalid_runtime_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = make_config(tmp_path)
    (config.repository / ".env").write_text(
        "JARVIS_AUTONOMOUS_WORKER_ENABLED=not-a-boolean\n",
        encoding="utf-8",
    )
    captured: list[object] = []

    def fake_uninstall(coordination: object) -> AutostartStatus:
        captured.append(coordination)
        return AutostartStatus(
            supported=True,
            installed=False,
            task_name=coordination.task_name,  # type: ignore[attr-defined]
            detail="removed",
        )

    monkeypatch.setattr(cli.autostart, "uninstall", fake_uninstall)
    assert (
        cli.main(["--repository", str(config.repository), "--json", "autostart", "uninstall"]) == 0
    )
    assert len(captured) == 1
    assert captured[0].__class__.__name__ == "SupervisorCoordination"


def test_status_commands_ignore_invalid_replacement_runtime_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = make_config(tmp_path)
    (config.repository / ".env").write_text(
        "JARVIS_AUTONOMOUS_WORKER_ENABLED=not-a-boolean\n",
        encoding="utf-8",
    )
    runtime_status_calls: list[object] = []
    autostart_status_calls: list[object] = []

    def fake_runtime_status(coordination: object) -> dict[str, object]:
        runtime_status_calls.append(coordination)
        return {"supervisorState": "running", "ownership": "running"}

    def fake_autostart_status(coordination: object) -> AutostartStatus:
        autostart_status_calls.append(coordination)
        return AutostartStatus(
            supported=True,
            installed=True,
            task_name=coordination.task_name,  # type: ignore[attr-defined]
            detail="installed",
        )

    monkeypatch.setattr(cli, "load_recorded_status", fake_runtime_status)
    monkeypatch.setattr(cli.autostart, "status", fake_autostart_status)

    assert cli.main(["--repository", str(config.repository), "--json", "status"]) == 0
    assert cli.main(["--repository", str(config.repository), "--json", "autostart", "status"]) == 0
    assert runtime_status_calls[0].__class__.__name__ == "SupervisorCoordination"
    assert autostart_status_calls[0].__class__.__name__ == "SupervisorCoordination"


def test_windows_supervisor_allocates_and_hides_console_for_child_signals() -> None:
    class Kernel32:
        def __init__(self) -> None:
            self.window = 0
            self.allocated = False

        def GetConsoleCP(self) -> int:
            return 65001 if self.allocated else 0

        def GetConsoleWindow(self) -> int:
            return self.window

        def AllocConsole(self) -> int:
            self.allocated = True
            self.window = 123
            return 1

    class User32:
        hidden: list[tuple[int, int]] = []

        def ShowWindow(self, window: int, command: int) -> None:
            self.hidden.append((window, command))

    kernel32 = Kernel32()
    user32 = User32()
    ensure_hidden_console(platform="nt", kernel32=kernel32, user32=user32)
    assert kernel32.allocated is True
    assert user32.hidden == [(123, 0)]


def test_worker_remains_disabled_by_default(tmp_path: Path) -> None:
    definitions = {item.name: item for item in build_process_registry(make_config(tmp_path))}
    assert definitions["autonomous_worker"].enabled is False


def test_enabled_worker_requires_existing_local_only_configuration(tmp_path: Path) -> None:
    with pytest.raises(SupervisorConfigurationError, match="local_only"):
        make_config(tmp_path, JARVIS_AUTONOMOUS_WORKER_ENABLED="true")
    with pytest.raises(SupervisorConfigurationError, match="local model provider"):
        make_config(
            tmp_path,
            JARVIS_AUTONOMOUS_WORKER_ENABLED="true",
            JARVIS_MODEL_EXECUTION_MODE="local_only",
            JARVIS_AUTONOMOUS_WORKER_ACTOR_ID="worker-actor",
            JARVIS_AUTONOMOUS_WORKER_INSTANCE_ID="worker-instance",
        )
    config = make_config(
        tmp_path,
        JARVIS_AUTONOMOUS_WORKER_ENABLED="true",
        JARVIS_MODEL_EXECUTION_MODE="local_only",
        JARVIS_MODEL_OLLAMA_ENABLED="true",
        JARVIS_AUTONOMOUS_WORKER_ACTOR_ID="worker-actor",
        JARVIS_AUTONOMOUS_WORKER_INSTANCE_ID="worker-instance",
    )
    assert config.worker_enabled is True


@pytest.mark.parametrize("activate", [False, True])
def test_cloud_only_worker_configuration_needs_no_local_provider(
    tmp_path: Path, activate, monkeypatch
) -> None:
    from tests.test_free_ai_capacity import allowance

    config = make_config(
        tmp_path,
        JARVIS_AUTONOMOUS_WORKER_ENABLED="true",
        JARVIS_MODEL_EXECUTION_MODE="free_only",
        JARVIS_MODEL_VERIFIED_CLOUD_ENABLED=str(activate).lower(),
        JARVIS_MODEL_FREE_ALLOWANCES_JSON=json.dumps([allowance().model_dump(mode="json")]),
        JARVIS_AUTONOMOUS_WORKER_ACTOR_ID="worker-actor",
        JARVIS_AUTONOMOUS_WORKER_INSTANCE_ID="worker-instance",
    )
    assert config.worker_enabled is True
    assert config.ollama_relevant is False
    assert {item.name: item for item in build_process_registry(config)}["autonomous_worker"].enabled
    monkeypatch.setattr(
        "app.runtime_supervisor.doctor.probe_http",
        lambda *_args, **_kwargs: pytest.fail("disabled Ollama must not be probed"),
    )
    checks = {item["name"]: item for item in run_doctor(config)["checks"]}
    assert checks["ollama"]["detail"] == "not required by current configuration"
    assert checks["application_configuration"]["status"] == "pass"
    assert not config.runtime_home.exists()


def test_cloud_activation_still_requires_account_specific_allowance(tmp_path: Path) -> None:
    with pytest.raises(SupervisorConfigurationError, match="account-specific allowance"):
        make_config(
            tmp_path,
            JARVIS_AUTONOMOUS_WORKER_ENABLED="true",
            JARVIS_MODEL_EXECUTION_MODE="free_only",
            JARVIS_MODEL_VERIFIED_CLOUD_ENABLED="true",
            JARVIS_AUTONOMOUS_WORKER_ACTOR_ID="worker-actor",
            JARVIS_AUTONOMOUS_WORKER_INSTANCE_ID="worker-instance",
        )


def test_enabled_openai_compatible_provider_requires_complete_application_settings(
    tmp_path: Path,
) -> None:
    with pytest.raises(SupervisorConfigurationError, match="API_KEY is required"):
        make_config(
            tmp_path,
            JARVIS_AUTONOMOUS_WORKER_ENABLED="true",
            JARVIS_MODEL_EXECUTION_MODE="local_only",
            JARVIS_MODEL_OPENAI_COMPATIBLE_ENABLED="true",
            JARVIS_MODEL_OPENAI_COMPATIBLE_BASE_URL="http://127.0.0.1:1234/v1",
            JARVIS_AUTONOMOUS_WORKER_ACTOR_ID="worker-actor",
            JARVIS_AUTONOMOUS_WORKER_INSTANCE_ID="worker-instance",
        )


def test_runtime_home_rejects_repository_and_filesystem_root(tmp_path: Path) -> None:
    with pytest.raises(SupervisorConfigurationError, match="RUNTIME_HOME"):
        make_config(
            tmp_path, JARVIS_SUPERVISOR_RUNTIME_HOME=str(tmp_path / "Repository With Spaces")
        )
    with pytest.raises(SupervisorConfigurationError, match="filesystem root"):
        make_config(tmp_path, JARVIS_SUPERVISOR_RUNTIME_HOME=Path(tmp_path.anchor).as_posix())


@pytest.mark.parametrize(
    "runtime_home",
    [r"\\server\share\jarvis", r"\\?\C:\jarvis", r"\\.\C:\jarvis"],
)
def test_runtime_home_rejects_windows_remote_and_device_paths(
    tmp_path: Path, runtime_home: str
) -> None:
    with pytest.raises(SupervisorConfigurationError, match="must be local"):
        make_config(tmp_path, JARVIS_SUPERVISOR_RUNTIME_HOME=runtime_home)


def test_runtime_home_rejects_mapped_windows_network_drive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "app.runtime_supervisor.config._windows_drive_type",
        lambda path: 4 if PureWindowsPath(str(path)).drive == "Z:" else 3,
    )

    with pytest.raises(SupervisorConfigurationError, match="must be local"):
        make_config(tmp_path, JARVIS_SUPERVISOR_RUNTIME_HOME=r"Z:\Jarvis")


def test_runtime_home_refuses_nonempty_or_corrupt_unowned_directory(tmp_path: Path) -> None:
    config = make_config(tmp_path)
    config.runtime_home.mkdir()
    (config.runtime_home / "user-file.txt").write_text("keep", encoding="utf-8")
    with pytest.raises(RuntimeError, match="nonempty"):
        ensure_runtime_home(config.runtime_home, config.repository)
    (config.runtime_home / "user-file.txt").unlink()
    (config.runtime_home / ".jarvis-supervisor-runtime.json").write_text(
        "not json", encoding="utf-8"
    )
    with pytest.raises(RuntimeError, match="unreadable"):
        ensure_runtime_home(config.runtime_home, config.repository)


def test_health_probe_does_not_follow_redirects() -> None:
    class RedirectHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(302)
            self.send_header("Location", "https://example.com/")
            self.end_headers()

        def log_message(self, *_args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), RedirectHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        result = probe_http(f"http://127.0.0.1:{server.server_port}", timeout=1)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert result.available is False


def test_health_probe_treats_truncated_response_as_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class TruncatedResponse:
        status = 200

        def __enter__(self) -> TruncatedResponse:
            return self

        def __exit__(self, *_args: object) -> None:
            pass

        def read(self, _limit: int) -> bytes:
            raise http.client.IncompleteRead(b"partial", 10)

    class FakeOpener:
        def open(self, *_args: object, **_kwargs: object) -> TruncatedResponse:
            return TruncatedResponse()

    monkeypatch.setattr("urllib.request.build_opener", lambda *_args: FakeOpener())
    result = probe_http("http://127.0.0.1:8000/api/health")
    assert result == HealthResult(False, "unavailable", "IncompleteRead")


def test_process_registry_is_shell_free_loopback_and_stable(tmp_path: Path) -> None:
    definitions = build_process_registry(make_config(tmp_path))
    api = definitions[0]
    web = definitions[1]
    assert api.name == "api" and web.name == "web"
    assert "--reload" not in api.argv
    assert api.argv[api.argv.index("--host") + 1] == "127.0.0.1"
    assert web.argv[web.argv.index("--host") + 1] == "127.0.0.1"
    assert all("0.0.0.0" not in value for item in definitions for value in item.argv)


def test_process_port_ownership_identifies_current_listener() -> None:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = int(listener.getsockname()[1])
        assert process_owns_port(os.getpid(), port) is True
        assert process_owns_port(os.getpid(), port, "127.0.0.2") is False


def test_process_port_ownership_rejects_bound_socket_without_listener() -> None:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = int(listener.getsockname()[1])
        assert process_owns_port(os.getpid(), port) is False


@pytest.mark.parametrize("status", [psutil.CONN_LISTEN, psutil.CONN_NONE])
def test_process_port_ownership_checks_private_tls_without_connecting(
    monkeypatch: pytest.MonkeyPatch, status: str
) -> None:
    def unexpected_connection(*_args, **_kwargs):
        pytest.fail("the connected-socket fallback must stay loopback-only")

    listener = SimpleNamespace(
        status=status, laddr=SimpleNamespace(ip="192.168.1.20", port=8443), raddr=()
    )
    process = SimpleNamespace(
        is_running=lambda: True,
        children=lambda: [],
        net_connections=lambda *, kind: [listener],
    )
    monkeypatch.setattr("app.runtime_supervisor.supervisor.psutil.Process", lambda _: process)
    monkeypatch.setattr(
        "app.runtime_supervisor.supervisor._owns_connected_loopback", unexpected_connection
    )

    assert process_owns_port(123, 8443, "192.168.1.20") is (status == psutil.CONN_LISTEN)
    assert process_owns_port(123, 8443, "192.168.1.21") is False


@pytest.mark.parametrize("boundary", ["unchanged", "parent_reused", "child_reused", "reparented"])
def test_process_port_ownership_validates_launcher_child_identity(
    monkeypatch: pytest.MonkeyPatch, boundary: str
) -> None:
    class Process:
        def __init__(self, parent=None) -> None:
            self.owner = parent
            self.running = True

        def children(self):
            return [child]

        def parent(self):
            return self.owner

        def is_running(self):
            return self.running

        def net_connections(self, *, kind):
            assert kind == "tcp"
            if self is parent:
                return []
            if boundary == "parent_reused":
                parent.running = False
            elif boundary == "child_reused":
                self.running = False
            elif boundary == "reparented":
                self.owner = None
            return [
                SimpleNamespace(status="LISTEN", laddr=SimpleNamespace(ip="127.0.0.1", port=8123))
            ]

    parent = Process()
    child = Process(parent)
    monkeypatch.setattr("app.runtime_supervisor.supervisor.psutil.Process", lambda _: parent)

    assert process_owns_port(123, 8123) is (boundary == "unchanged")


@pytest.mark.parametrize("boundary", ["before_port_check", "during_port_check"])
def test_managed_health_rejects_reused_launcher_pid(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, boundary: str
) -> None:
    identity = ["original"]

    def port_owner(_pid: int, _port: int, _host: str) -> bool:
        identity[0] = "replacement"
        return True

    supervisor = RuntimeSupervisor(
        make_config(tmp_path),
        probe=lambda *_args, **_kwargs: HealthResult(True, "healthy"),
        port_owner=port_owner,
    )
    managed = supervisor.processes["api"]
    managed.process = FakeProcess([])
    managed.process_identity = "original"
    monkeypatch.setattr("app.runtime_supervisor.supervisor.process_identity", lambda _: identity[0])
    if boundary == "before_port_check":
        identity[0] = "replacement"

    assert supervisor._probe_managed(managed).available is False


def test_api_child_converts_sigbreak_to_graceful_uvicorn_exit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Server:
        should_exit = False

    calls: list[tuple[int, object]] = []
    previous = object()

    def register(signum: int, handler: object) -> object:
        calls.append((signum, handler))
        return previous

    monkeypatch.setattr(api_child.signal, "SIGBREAK", 21, raising=False)
    monkeypatch.setattr(api_child.signal, "signal", register)
    server = Server()
    registration = api_child._install_break_handler(server)  # type: ignore[arg-type]
    assert registration == (21, previous)
    handler = calls[0][1]
    assert callable(handler)
    handler(21, None)
    assert server.should_exit is True
    api_child._restore_break_handler(registration)
    assert calls[-1] == (21, previous)


def test_singleton_lock_allows_only_one_owner(tmp_path: Path) -> None:
    first = SingletonLock(tmp_path / "owner.lock")
    second = SingletonLock(tmp_path / "owner.lock")
    assert first.acquire() is True
    try:
        assert second.acquire() is False
    finally:
        first.release()
    assert second.acquire() is True
    second.release()


def test_state_ownership_rejects_pid_reuse(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.runtime_supervisor.ownership.process_identity", lambda _pid: "new")
    assert state_ownership({"pid": 123, "processIdentity": "old"}) == "stale"
    assert state_ownership({"pid": 123, "processIdentity": "new"}) == "running"


def test_stopped_state_remains_owned_until_supervisor_process_exits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = make_config(tmp_path)
    ensure_runtime_home(config.coordination_home, config.repository)
    atomic_write_json(
        config.state_path,
        {
            "supervisorState": "stopped",
            "pid": 123,
            "processIdentity": "terminating-supervisor",
            "instanceId": "terminating-instance",
        },
    )
    identity = "terminating-supervisor"
    monkeypatch.setattr("app.runtime_supervisor.ownership.process_identity", lambda _pid: identity)

    terminating = load_recorded_status(config)
    assert terminating["supervisorState"] == "stopping"
    assert terminating["ownership"] == "running"

    identity = None
    stopped = load_recorded_status(config)
    assert stopped["supervisorState"] == "stopped"
    assert stopped["ownership"] == "not_running"


def _performance_snapshot(*rows: tuple[int, int, int]) -> bytes:
    # The same image name can occur more than once. Counter offsets need
    # to come from definitions, not from an assumed process name or order.
    blob = bytearray(88 + 64 + 3 * 40 + len(rows) * 56)
    struct.pack_into("<8s6I", blob, 0, "PERF".encode("utf-16le"), 1, 1, 1, len(blob), 88, 1)
    struct.pack_into(
        "<4I16xI4xi4xqq", blob, 88, len(blob) - 88, 184, 64, 230, 3, len(rows), 10**18, 10**7
    )
    pos = 88 + 64
    for definition in ((784, 65536, 4, 4), (680, 65536, 4, 16), (684, 0x30240500, 8, 8)):
        struct.pack_into("<II20xIII", blob, pos, 40, *definition)
        pos += 40
    for pid, threads, created in rows:
        struct.pack_into("<I12xII8s", blob, pos, 32, 24, 8, "app".encode("utf-16le"))
        struct.pack_into("<IIqI", blob, pos + 32, 24, pid, created, threads)
        pos += 56
    return bytes(blob)


def test_windows_snapshot_requires_live_unique_identity_and_exact_caller_time():
    caller = (1, 3, 111)
    service = (2, 4, 123456789012345677)

    def start(data):
        return ownership._snapshot_start(data, 2, 1, "windows-filetime:111")

    blob = _performance_snapshot(caller, service)
    assert start(blob) == f"windows-filetime:{service[2]}"
    for rows in [
        (caller,),
        (service,),
        (caller, service, service),
        (caller, caller, service),
        ((1, 3, 112), service),
        (caller, (2, 0, 222)),
        (caller, (2, 4, 0)),
        (caller, (2, 4, 10**18 + 1)),
    ]:
        assert start(_performance_snapshot(*rows)) is None
    assert start(blob[:-1]) is None
    for offset in (0, 20, 88 + 56, 152 + 4, 152 + 36, 272, 272 + 32):
        malformed = bytearray(blob)
        struct.pack_into("<I", malformed, offset, 0)
        assert start(bytes(malformed)) is None


@pytest.mark.skipif(os.name != "nt", reason="Windows process performance counters")
def test_windows_snapshot_only_for_denied_handle_and_rejects_exit(monkeypatch):
    import ctypes

    with subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE) as child:
        direct = process_identity(child.pid)
        assert direct is not None
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        original = kernel.OpenProcess
        original.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
        original.restype = ctypes.c_void_p
        last_error = 5

        def denied(access, inherit, pid):
            if pid != child.pid:
                return original(access, inherit, pid)
            ctypes.set_last_error(last_error)
            return None

        with monkeypatch.context() as patch:
            patch.setattr(kernel, "OpenProcess", denied)
            patch.setattr(ctypes, "WinDLL", lambda *args, **kwargs: kernel)
            assert process_identity(child.pid) == direct
            last_error = 87  # ERROR_INVALID_PARAMETER is not an access denial.
            assert process_identity(child.pid) is None
            child.communicate(b"\n", timeout=10)
            last_error = 5
            assert process_identity(child.pid) is None


@pytest.mark.skipif(os.name != "nt", reason="Windows process identity behavior")
def test_windows_process_identity_rejects_exited_process_with_open_handle() -> None:
    process = subprocess.Popen([sys.executable, "-c", "pass"])
    process.wait(timeout=10)
    assert process_identity(process.pid) is None


def test_stop_does_not_signal_process_from_stale_state(tmp_path: Path) -> None:
    config = make_config(tmp_path)
    ensure_runtime_home(config.runtime_home, config.repository)
    atomic_write_json(
        config.state_path,
        {
            "supervisorState": "running",
            "pid": os.getpid(),
            "processIdentity": "wrong-creation-time",
            "instanceId": "stale",
        },
    )
    result = stop(config)
    assert result["result"] == "already_stopped"
    assert not config.stop_request_path.exists()


def test_stop_wait_budget_covers_every_enabled_child(tmp_path: Path) -> None:
    config = make_config(
        tmp_path,
        JARVIS_SUPERVISOR_GRACEFUL_SHUTDOWN_SECONDS="7",
        JARVIS_SUPERVISOR_HEALTH_INTERVAL_SECONDS="3",
    )
    assert shutdown_wait_seconds(config) == 3 + 2 * (7 + 5) + 10

    worker_config = make_config(
        tmp_path / "worker",
        JARVIS_SUPERVISOR_GRACEFUL_SHUTDOWN_SECONDS="7",
        JARVIS_SUPERVISOR_HEALTH_INTERVAL_SECONDS="3",
        JARVIS_AUTONOMOUS_WORKER_ENABLED="true",
        JARVIS_MODEL_EXECUTION_MODE="local_only",
        JARVIS_MODEL_OLLAMA_ENABLED="true",
        JARVIS_AUTONOMOUS_WORKER_ACTOR_ID="operator",
        JARVIS_AUTONOMOUS_WORKER_INSTANCE_ID="runtime-worker",
    )
    assert shutdown_wait_seconds(worker_config) == 3 + 3 * (7 + 5) + 10


def test_atomic_json_never_leaves_partial_target(tmp_path: Path) -> None:
    target = tmp_path / "state.json"
    atomic_write_json(target, {"value": 1})
    assert read_json(target) == {"value": 1}
    assert list(tmp_path.glob("*.tmp")) == []


def test_online_backup_is_consistent_and_records_metadata(tmp_path: Path) -> None:
    config = make_config(tmp_path)
    ensure_runtime_home(config.runtime_home, config.repository)
    create_database(config)
    manifest = create_backup(config)
    backup_path = config.backups_directory / str(manifest["backupFile"])
    assert manifest["alembicRevision"] == "revision-test"
    assert len(str(manifest["sha256"])) == 64
    with sqlite3.connect(backup_path) as connection:
        assert connection.execute("SELECT value FROM sample").fetchone() == ("value",)
        assert connection.execute("PRAGMA quick_check").fetchone() == ("ok",)


def test_backup_integrity_check_encodes_runtime_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = make_config(
        tmp_path,
        JARVIS_SUPERVISOR_RUNTIME_HOME=str(tmp_path / "runtime # production"),
    )
    ensure_runtime_home(config.runtime_home, config.repository)
    create_database(config)
    connect = sqlite3.connect
    integrity_uris: list[str] = []

    def recording_connect(database: object, *args: object, **kwargs: object) -> sqlite3.Connection:
        if kwargs.get("uri") is True:
            integrity_uris.append(str(database))
        return connect(database, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr("app.runtime_supervisor.backup.sqlite3.connect", recording_connect)
    create_backup(config)

    assert len(integrity_uris) == 1
    assert "%23" in integrity_uris[0]
    assert integrity_uris[0].endswith(".partial?mode=ro")


def test_backup_singleton_prevents_overlapping_operations(tmp_path: Path) -> None:
    config = make_config(tmp_path)
    ensure_runtime_home(config.runtime_home, config.repository)
    create_database(config)
    lock = SingletonLock(config.runtime_home / "backup.lock")
    assert lock.acquire()
    try:
        with pytest.raises(BackupError, match="already running"):
            create_backup(config)
    finally:
        lock.release()


def test_backup_retention_deletes_only_owned_artifacts(tmp_path: Path) -> None:
    config = make_config(tmp_path, JARVIS_SUPERVISOR_BACKUP_RETENTION_COUNT="2")
    ensure_runtime_home(config.runtime_home, config.repository)
    config.backups_directory.mkdir()
    for index in range(4):
        (config.backups_directory / f"jarvis-20260101T00000{index}.sqlite3").write_bytes(b"db")
    unrelated = config.backups_directory / "important-user-file.txt"
    unrelated.write_text("keep", encoding="utf-8")
    removed = prune_backups(config)
    assert len(removed) == 2
    assert unrelated.read_text(encoding="utf-8") == "keep"


def test_backup_cleanup_requires_runtime_ownership_marker(tmp_path: Path) -> None:
    config = make_config(tmp_path)
    config.backups_directory.mkdir(parents=True)
    with pytest.raises(BackupError, match="verified"):
        prune_backups(config)


def test_backup_refuses_dangerously_low_disk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = make_config(tmp_path)
    ensure_runtime_home(config.runtime_home, config.repository)
    create_database(config)
    monkeypatch.setattr(
        "app.runtime_supervisor.backup.shutil.disk_usage",
        lambda _path: SimpleNamespace(total=100, used=99, free=1),
    )
    with pytest.raises(BackupError, match="insufficient"):
        create_backup(config)
    assert list(config.backups_directory.glob("*.sqlite3")) == []


def test_backup_space_check_includes_uncheckpointed_wal_pages(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = make_config(
        tmp_path,
        JARVIS_SUPERVISOR_DISK_WARNING_BYTES=str(2 * 1024 * 1024),
        JARVIS_SUPERVISOR_DISK_CRITICAL_BYTES=str(1024 * 1024),
    )
    ensure_runtime_home(config.runtime_home, config.repository)
    config.database_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(config.database_path) as writer:
        assert writer.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
        writer.execute("PRAGMA wal_autocheckpoint=0")
        writer.execute("CREATE TABLE sample (payload BLOB)")
        writer.execute("INSERT INTO sample VALUES (zeroblob(2097152))")
        writer.commit()
        logical_size = int(writer.execute("PRAGMA page_count").fetchone()[0]) * int(
            writer.execute("PRAGMA page_size").fetchone()[0]
        )
        main_file_estimate = config.database_path.stat().st_size * 2 + 16 * 1024 * 1024
        logical_estimate = logical_size * 2 + 16 * 1024 * 1024
        assert main_file_estimate < logical_estimate
        monkeypatch.setattr(
            "app.runtime_supervisor.backup.shutil.disk_usage",
            lambda _path: SimpleNamespace(
                total=logical_estimate,
                used=logical_estimate - main_file_estimate,
                free=main_file_estimate,
            ),
        )
        with pytest.raises(BackupError, match="insufficient"):
            create_backup(config)
    assert list(config.backups_directory.glob("*.sqlite3")) == []


def test_periodic_backup_failure_retries_at_bounded_hourly_cadence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = make_config(tmp_path, JARVIS_SUPERVISOR_BACKUP_INTERVAL_HOURS="1")
    ensure_runtime_home(config.runtime_home, config.repository)
    now = [100.0]
    attempts: list[float] = []

    def fail_backup(_config: SupervisorConfig, *, cancel_requested: object) -> None:
        assert callable(cancel_requested)
        attempts.append(now[0])
        raise BackupError("low disk")

    monkeypatch.setattr("app.runtime_supervisor.supervisor.create_backup", fail_backup)
    supervisor = RuntimeSupervisor(config, clock=lambda: now[0])
    attach_logger(supervisor)
    supervisor._periodic_backup()
    assert supervisor.backup_thread is not None
    supervisor.backup_thread.join(timeout=2)
    now[0] = 200
    supervisor._periodic_backup()
    now[0] = 3700
    supervisor._periodic_backup()
    assert supervisor.backup_thread is not None
    supervisor.backup_thread.join(timeout=2)
    assert attempts == [100, 3700]


def test_periodic_backup_does_not_block_supervision_loop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = make_config(tmp_path, JARVIS_SUPERVISOR_BACKUP_INTERVAL_HOURS="1")
    ensure_runtime_home(config.runtime_home, config.repository)
    started = threading.Event()
    release = threading.Event()

    def blocked_backup(_config: SupervisorConfig, *, cancel_requested: object) -> None:
        assert callable(cancel_requested)
        started.set()
        assert release.wait(timeout=2)

    monkeypatch.setattr("app.runtime_supervisor.supervisor.create_backup", blocked_backup)
    supervisor = RuntimeSupervisor(config)
    attach_logger(supervisor)

    before = time.monotonic()
    supervisor._periodic_backup()
    elapsed = time.monotonic() - before
    assert elapsed < 0.5
    assert started.wait(timeout=1)
    assert supervisor.backup_thread is not None
    assert supervisor.backup_thread.is_alive()

    release.set()
    supervisor.backup_thread.join(timeout=2)
    supervisor._periodic_backup()
    assert supervisor.backup_thread is None


def test_supervisor_cancels_and_drains_periodic_backup_before_stopping(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = make_config(tmp_path, JARVIS_SUPERVISOR_BACKUP_INTERVAL_HOURS="1")
    ensure_runtime_home(config.runtime_home, config.repository)
    started = threading.Event()
    cancelled = threading.Event()

    def cancellable_backup(_config: SupervisorConfig, *, cancel_requested: object) -> None:
        assert callable(cancel_requested)
        started.set()
        deadline = time.monotonic() + 2
        while not cancel_requested() and time.monotonic() < deadline:
            time.sleep(0.01)
        if cancel_requested():
            cancelled.set()
            raise BackupCancelled("cancelled")

    monkeypatch.setattr("app.runtime_supervisor.supervisor.create_backup", cancellable_backup)
    supervisor = RuntimeSupervisor(config)
    attach_logger(supervisor)
    supervisor._periodic_backup()
    assert started.wait(timeout=1)

    class FakeJob:
        def close(self) -> None:
            pass

    states: list[tuple[str, bool]] = []
    supervisor.stop_requested = True
    monkeypatch.setattr("app.runtime_supervisor.supervisor.WindowsJob", FakeJob)
    monkeypatch.setattr(supervisor, "_install_signal_handlers", lambda: None)
    monkeypatch.setattr(supervisor, "_probe_dependencies", lambda: None)
    monkeypatch.setattr(supervisor, "_start_ordered", lambda: None)
    monkeypatch.setattr(supervisor, "_shutdown_all", lambda: None)
    monkeypatch.setattr(supervisor, "_refresh_application_shutdown_metadata", lambda: None)
    monkeypatch.setattr(
        supervisor,
        "_write_state",
        lambda state, **_extra: states.append((state, cancelled.is_set())),
    )

    assert supervisor.run() == 0

    assert cancelled.is_set()
    assert supervisor.backup_thread is None
    assert supervisor.last_backup_failure is None
    assert states[-1] == ("stopped", True)


def test_cancelled_backup_removes_partial_artifact(tmp_path: Path) -> None:
    config = make_config(tmp_path)
    ensure_runtime_home(config.runtime_home, config.repository)
    create_database(config)
    checks = 0

    def cancel_after_start() -> bool:
        nonlocal checks
        checks += 1
        return checks > 1

    with pytest.raises(BackupCancelled, match="cancelled"):
        create_backup(config, cancel_requested=cancel_after_start)
    assert list(config.backups_directory.glob("*.partial")) == []
    assert list(config.backups_directory.glob("*.sqlite3")) == []


def test_interrupted_backup_never_publishes_valid_artifact(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = make_config(tmp_path)
    ensure_runtime_home(config.runtime_home, config.repository)
    create_database(config)
    monkeypatch.setattr(
        "app.runtime_supervisor.backup.os.replace",
        lambda _source, _target: (_ for _ in ()).throw(OSError("interrupted")),
    )
    with pytest.raises(OSError, match="interrupted"):
        create_backup(config)
    assert list(config.backups_directory.glob("*.sqlite3")) == []
    assert list(config.backups_directory.glob("*.partial")) == []
    assert list(config.backups_directory.glob("*.json")) == []


def test_task_scheduler_xml_quotes_paths_and_contains_no_password(tmp_path: Path) -> None:
    config = make_config(tmp_path)
    xml = task_xml(config, "S-1-5-21-123")
    assert str(config.repository) in xml
    assert str(config.python_executable) in xml
    assert "InteractiveToken" in xml
    assert "LeastPrivilege" in xml
    assert "password" not in xml.lower()
    assert f'"{config.repository}"' in task_arguments(config)


@pytest.mark.skipif(os.name != "nt", reason="Windows Task Scheduler behavior")
def test_task_scheduler_query_timeout_becomes_bounded_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = make_config(tmp_path)
    monkeypatch.setattr("app.runtime_supervisor.autostart._schtasks", lambda: "schtasks.exe")
    monkeypatch.setattr(
        "app.runtime_supervisor.autostart.subprocess.run",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(subprocess.TimeoutExpired("schtasks", 15)),
    )
    result = autostart_status(config)
    assert result.supported is False
    assert result.installed is False
    assert result.detail == "Task Scheduler query failed"
    assert result.query_failed is True


def test_autostart_uninstall_rejects_failed_scheduler_query(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = make_config(tmp_path)
    monkeypatch.setattr(
        autostart,
        "status",
        lambda _config: AutostartStatus(
            supported=False,
            installed=False,
            task_name=config.task_name,
            detail="Task Scheduler query failed",
            query_failed=True,
        ),
    )
    monkeypatch.setattr(
        autostart.subprocess,
        "run",
        lambda *_args, **_kwargs: pytest.fail("uninstall must not run after a failed query"),
    )

    with pytest.raises(RuntimeError, match="confirm Task Scheduler task state"):
        autostart.uninstall(config)


@pytest.mark.parametrize("query_failed", [True, False])
def test_autostart_install_rejects_unconfirmed_registration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, query_failed: bool
) -> None:
    config = make_config(tmp_path)
    monkeypatch.setattr(autostart, "os", SimpleNamespace(name="nt", fdopen=os.fdopen))
    monkeypatch.setattr(autostart, "_schtasks", lambda: "schtasks.exe")
    monkeypatch.setattr(autostart, "_current_user_sid", lambda: "S-1-5-21-123")
    registrations: list[list[str]] = []

    def register(command: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        registrations.append(command)
        return subprocess.CompletedProcess(command, 0, "created", "")

    monkeypatch.setattr(autostart.subprocess, "run", register)
    monkeypatch.setattr(
        autostart,
        "status",
        lambda _: AutostartStatus(
            supported=not query_failed,
            installed=False,
            task_name=config.task_name,
            detail="Task Scheduler query failed" if query_failed else "not installed",
            query_failed=query_failed,
        ),
    )
    monkeypatch.setattr(cli.SupervisorConfig, "load", lambda _: config)

    assert cli.main(["--repository", str(config.repository), "--json", "autostart", "install"]) == 2
    assert len(registrations) == 1
    assert registrations[0][1] == "/Create"


@pytest.mark.parametrize("query_failed", [True, False])
def test_autostart_status_reports_scheduler_query_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    query_failed: bool,
) -> None:
    config = make_config(tmp_path)
    monkeypatch.setattr(
        autostart,
        "status",
        lambda _: AutostartStatus(
            supported=False,
            installed=False,
            task_name=config.task_name,
            detail="Task Scheduler query failed"
            if query_failed
            else "Windows Task Scheduler unavailable",
            query_failed=query_failed,
        ),
    )

    exit_code = cli.main(["--repository", str(config.repository), "--json", "autostart", "status"])
    payload = json.loads(capsys.readouterr().out)

    assert exit_code == (1 if query_failed else 0)
    assert payload["queryFailed"] is query_failed
    assert payload["installed"] is False


def test_doctor_is_read_only_and_reports_prerequisites(tmp_path: Path) -> None:
    config = make_config(tmp_path)
    assert not config.runtime_home.exists()
    report = run_doctor(config)
    assert not config.runtime_home.exists()
    names = {item["name"] for item in report["checks"]}
    assert {
        "python",
        "node",
        "frontend_build",
        "frontend_build_endpoints",
        "disk_space",
        "autostart",
    } <= names


def test_doctor_attributes_occupied_ports_to_each_managed_child(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = make_config(tmp_path)
    monkeypatch.setattr("app.runtime_supervisor.doctor._port_available", lambda *_args: False)
    monkeypatch.setattr(
        "app.runtime_supervisor.doctor.load_status",
        lambda _config: {
            "ownership": "running",
            "processes": {
                "api": {
                    "processState": "failed",
                    "pid": None,
                    "processIdentity": None,
                },
                "web": {
                    "processState": "running",
                    "pid": 222,
                    "processIdentity": "web-child",
                },
            },
        },
    )
    monkeypatch.setattr(
        "app.runtime_supervisor.doctor.process_identity",
        lambda pid: "web-child" if pid == 222 else None,
    )
    monkeypatch.setattr(
        "app.runtime_supervisor.doctor.process_owns_port",
        lambda pid, port, host: pid == 222 and port == config.web_port and host == config.web_host,
    )

    checks = {item["name"]: item for item in run_doctor(config)["checks"]}
    assert checks["api_port"]["status"] == "fail"
    assert checks["api_port"]["detail"].endswith("in use")
    assert checks["web_port"]["status"] == "pass"
    assert checks["web_port"]["detail"].endswith("owned by running supervisor child web")


def test_doctor_rejects_live_child_that_does_not_own_occupied_port(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = make_config(tmp_path)
    monkeypatch.setattr("app.runtime_supervisor.doctor._port_available", lambda *_args: False)
    monkeypatch.setattr(
        "app.runtime_supervisor.doctor.load_status",
        lambda _config: {
            "ownership": "running",
            "processes": {
                "web": {
                    "processState": "running",
                    "pid": 222,
                    "processIdentity": "web-child",
                }
            },
        },
    )
    monkeypatch.setattr("app.runtime_supervisor.doctor.process_identity", lambda _pid: "web-child")
    monkeypatch.setattr(
        "app.runtime_supervisor.doctor.process_owns_port", lambda _pid, _port, _host: False
    )

    checks = {item["name"]: item for item in run_doctor(config)["checks"]}
    assert checks["web_port"]["status"] == "fail"
    assert checks["web_port"]["detail"].endswith("in use")


def test_manual_backup_returns_bounded_sqlite_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config = make_config(tmp_path)
    monkeypatch.setenv("JARVIS_SUPERVISOR_RUNTIME_HOME", str(config.runtime_home))
    monkeypatch.setattr(
        cli,
        "create_backup",
        lambda _config: (_ for _ in ()).throw(sqlite3.DatabaseError("corrupt database")),
    )

    assert cli.main(["--repository", str(config.repository), "--json", "backup"]) == 2
    payload = json.loads(capsys.readouterr().out)
    assert payload == {"error": "DatabaseError", "detail": "corrupt database"}


def test_ordered_start_waits_for_api_before_web(tmp_path: Path) -> None:
    config = make_config(tmp_path)
    calls: list[str] = []

    def factory(argv: list[str], **kwargs: object) -> FakeProcess:
        del kwargs
        calls.append("api" if "app.runtime_supervisor.api_child" in argv else "web")
        return FakeProcess(argv)

    supervisor = RuntimeSupervisor(
        config,
        process_factory=factory,
        probe=lambda *_args, **_kwargs: HealthResult(True, "healthy"),
        port_owner=lambda *_args: True,
        sleep=lambda _value: None,
    )
    attach_logger(supervisor)
    supervisor._start_ordered()
    assert calls == ["api", "web"]


def test_failed_api_prevents_web_and_worker_start(tmp_path: Path) -> None:
    config = make_config(tmp_path)
    calls: list[list[str]] = []

    def factory(argv: list[str], **kwargs: object) -> FakeProcess:
        del kwargs
        calls.append(argv)
        process = FakeProcess(argv)
        process.returncode = 1
        return process

    supervisor = RuntimeSupervisor(config, process_factory=factory, sleep=lambda _value: None)
    attach_logger(supervisor)
    supervisor._start_ordered()
    assert len(calls) == 1
    assert "app.runtime_supervisor.api_child" in calls[0]


def test_initial_spawn_failure_is_counted_once(tmp_path: Path) -> None:
    config = make_config(
        tmp_path,
        JARVIS_SUPERVISOR_RESTART_INITIAL_SECONDS="2",
    )

    def failing_factory(_argv: list[str], **_kwargs: object) -> FakeProcess:
        raise OSError("spawn failed")

    supervisor = RuntimeSupervisor(
        config,
        process_factory=failing_factory,
        clock=lambda: 10,
    )
    attach_logger(supervisor)
    managed = supervisor.processes["api"]

    supervisor._start_process(managed)
    assert managed.restart_count == 1
    assert managed.consecutive_failures == 1
    assert managed.next_restart_at == 12

    assert supervisor._wait_available(managed) is False
    assert managed.restart_count == 1
    assert managed.consecutive_failures == 1
    assert managed.next_restart_at == 12


def test_explicitly_enabled_worker_starts_last_and_recovers_crash(tmp_path: Path) -> None:
    config = make_config(
        tmp_path,
        JARVIS_AUTONOMOUS_WORKER_ENABLED="true",
        JARVIS_MODEL_EXECUTION_MODE="local_only",
        JARVIS_MODEL_OLLAMA_ENABLED="true",
        JARVIS_AUTONOMOUS_WORKER_ACTOR_ID="worker-actor",
        JARVIS_AUTONOMOUS_WORKER_INSTANCE_ID="worker-instance",
        JARVIS_SUPERVISOR_RESTART_INITIAL_SECONDS="0.1",
    )
    now = [0.0]
    labels: list[str] = []

    def factory(argv: list[str], **_kwargs: object) -> FakeProcess:
        label = (
            "api"
            if "app.runtime_supervisor.api_child" in argv
            else "worker"
            if "app.autonomous_worker" in argv
            else "web"
        )
        labels.append(label)
        return FakeProcess(argv)

    supervisor = RuntimeSupervisor(
        config,
        process_factory=factory,
        clock=lambda: now[0],
        probe=lambda *_args, **_kwargs: HealthResult(True, "healthy"),
        port_owner=lambda *_args: True,
        sleep=lambda value: now.__setitem__(0, now[0] + value),
    )
    attach_logger(supervisor)
    supervisor._start_ordered()
    assert labels == ["api", "web", "worker"]
    worker = supervisor.processes["autonomous_worker"]
    assert worker.process is not None
    worker.process.returncode = 1  # type: ignore[attr-defined]
    supervisor._monitor_once()
    now[0] += 0.1
    supervisor._monitor_once()
    assert labels == ["api", "web", "worker", "worker"]
    assert worker.restart_count == 1


def test_unrelated_healthy_endpoint_does_not_satisfy_child_startup(tmp_path: Path) -> None:
    config = make_config(
        tmp_path,
        JARVIS_AUTONOMOUS_WORKER_ENABLED="true",
        JARVIS_MODEL_EXECUTION_MODE="local_only",
        JARVIS_MODEL_OLLAMA_ENABLED="true",
        JARVIS_AUTONOMOUS_WORKER_ACTOR_ID="worker-actor",
        JARVIS_AUTONOMOUS_WORKER_INSTANCE_ID="worker-instance",
    )
    now = [0.0]
    labels: list[str] = []
    api_process: FakeProcess | None = None

    def factory(argv: list[str], **_kwargs: object) -> FakeProcess:
        nonlocal api_process
        label = "api" if "app.runtime_supervisor.api_child" in argv else "other"
        labels.append(label)
        process = FakeProcess(argv)
        if label == "api":
            api_process = process
        return process

    def advance(value: float) -> None:
        now[0] += value
        assert api_process is not None
        api_process.returncode = 1

    supervisor = RuntimeSupervisor(
        config,
        process_factory=factory,
        clock=lambda: now[0],
        sleep=advance,
        probe=lambda *_args, **_kwargs: HealthResult(True, "healthy"),
        port_owner=lambda *_args: False,
    )
    attach_logger(supervisor)

    supervisor._start_ordered()

    assert labels == ["api"]
    assert supervisor.processes["api"].restart_count == 1
    assert supervisor.processes["web"].process is None
    assert supervisor.processes["autonomous_worker"].process is None


def test_startup_health_timeout_stops_child_and_counts_once(tmp_path: Path) -> None:
    config = make_config(tmp_path, JARVIS_SUPERVISOR_STARTUP_TIMEOUT_SECONDS="1")
    now = [0.0]

    def advance(value: float) -> None:
        now[0] += value

    supervisor = RuntimeSupervisor(
        config,
        clock=lambda: now[0],
        sleep=advance,
        probe=lambda *_args, **_kwargs: HealthResult(False, "unavailable"),
    )
    attach_logger(supervisor)
    managed = supervisor.processes["api"]
    managed.process = FakeProcess([])
    assert supervisor._wait_available(managed) is False
    assert managed.process is None
    assert managed.restart_count == 1


def test_worker_dependency_requires_healthy_web(tmp_path: Path) -> None:
    supervisor = RuntimeSupervisor(make_config(tmp_path))
    api = supervisor.processes["api"]
    web = supervisor.processes["web"]
    api.process = FakeProcess([])
    api.health = "healthy"
    web.process = FakeProcess([])
    web.health = "starting"
    assert supervisor._dependencies_ready("autonomous_worker") is False
    web.health = "healthy"
    assert supervisor._dependencies_ready("autonomous_worker") is True


def test_restart_backoff_is_bounded_and_resets_after_health_window(tmp_path: Path) -> None:
    config = make_config(
        tmp_path,
        JARVIS_SUPERVISOR_RESTART_INITIAL_SECONDS="1",
        JARVIS_SUPERVISOR_RESTART_MAXIMUM_SECONDS="4",
        JARVIS_SUPERVISOR_BACKOFF_RESET_SECONDS="10",
    )
    now = [0.0]
    supervisor = RuntimeSupervisor(config, clock=lambda: now[0])
    attach_logger(supervisor)
    managed = supervisor.processes["api"]
    delays = []
    for _ in range(5):
        supervisor._record_failure(managed, "crash")
        delays.append(managed.next_restart_at - now[0])
    assert delays == [1, 2, 4, 4, 4]
    managed.process = FakeProcess([])
    managed.started_at = 0
    now[0] = 11
    supervisor._monitor_once()
    assert managed.consecutive_failures == 0


def test_graceful_shutdown_is_idempotent(tmp_path: Path) -> None:
    supervisor = RuntimeSupervisor(make_config(tmp_path))
    attach_logger(supervisor)
    process = FakeProcess([])
    managed = supervisor.processes["api"]
    managed.process = process
    supervisor._terminate(managed, reason="test")
    supervisor._terminate(managed, reason="test again")
    assert process.returncode == 0
    assert managed.state == "stopped"


def test_status_contains_disabled_worker_and_paths(tmp_path: Path) -> None:
    config = make_config(tmp_path)
    status = load_status(config)
    assert status["supervisorState"] == "not_running"
    assert status["processes"]["autonomous_worker"]["enabled"] is False
    assert status["logsDirectory"] == str(config.logs_directory)
    assert "currentGitSha" in status


def test_persisted_status_never_contains_environment_secrets(tmp_path: Path) -> None:
    config = make_config(tmp_path, JARVIS_TEST_SECRET="do-not-leak")
    ensure_runtime_home(config.runtime_home, config.repository)
    supervisor = RuntimeSupervisor(config)
    supervisor._write_state("starting")
    raw = config.state_path.read_text(encoding="utf-8")
    assert "do-not-leak" not in raw
    assert "JARVIS_TEST_SECRET" not in raw


def test_child_output_redacts_configured_secrets_and_rotates(tmp_path: Path) -> None:
    config = make_config(tmp_path, JARVIS_TEST_SECRET="top-secret-value")
    config.logs_directory.mkdir(parents=True)
    supervisor = RuntimeSupervisor(config)
    supervisor._forward_output(
        "api", "stderr", io.StringIO("token top-secret-value\n" + "x" * 200 + "\n")
    )
    content = (config.logs_directory / "api.log").read_text(encoding="utf-8")
    assert "top-secret-value" not in content
    assert "[REDACTED]" in content
    logger = child_output_logger(config.logs_directory, "rotation", 100, 2)
    for _ in range(20):
        logger.info("bounded output line")
    assert (config.logs_directory / "rotation.log.1").is_file()


def test_child_output_redacts_overlapping_secrets_longest_first(tmp_path: Path) -> None:
    config = make_config(
        tmp_path,
        JARVIS_SHORT_SECRET="pass",
        JARVIS_LONG_SECRET="password123",
    )
    config.logs_directory.mkdir(parents=True)
    supervisor = RuntimeSupervisor(config)
    assert supervisor.secret_values[:2] == ("password123", "pass")

    supervisor._forward_output("api", "stderr", io.StringIO("password123 pass\n"))
    content = (config.logs_directory / "api.log").read_text(encoding="utf-8")
    assert "password123" not in content
    assert "word123" not in content
    assert content.count("[REDACTED]") == 2


def test_supervisor_failure_remains_terminal_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = make_config(tmp_path)
    supervisor = RuntimeSupervisor(config)

    class FakeJob:
        def close(self) -> None:
            pass

    monkeypatch.setattr("app.runtime_supervisor.supervisor.WindowsJob", FakeJob)
    monkeypatch.setattr(supervisor, "_install_signal_handlers", lambda: None)
    monkeypatch.setattr(
        supervisor,
        "_probe_dependencies",
        lambda: (_ for _ in ()).throw(RuntimeError("dependency probe failed")),
    )
    monkeypatch.setattr(supervisor, "_shutdown_all", lambda: None)

    assert supervisor.run() == 1
    state = read_json(config.state_path)
    assert state is not None
    assert state["supervisorState"] == "failed"
    assert state["supervisor_failure"] == "dependency probe failed"
    assert state["lastCleanSupervisorShutdown"] is None


def test_normal_stop_refreshes_application_shutdown_metadata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = make_config(tmp_path)
    config.database_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(config.database_path) as connection:
        connection.execute(
            "CREATE TABLE system_state (id INTEGER PRIMARY KEY, last_clean_shutdown TEXT)"
        )
        connection.execute("INSERT INTO system_state VALUES (1, NULL)")
    supervisor = RuntimeSupervisor(config)
    supervisor.stop_requested = True

    class FakeJob:
        def close(self) -> None:
            pass

    def shutdown() -> None:
        with sqlite3.connect(config.database_path) as connection:
            connection.execute(
                "UPDATE system_state SET last_clean_shutdown = ? WHERE id = 1",
                ("2026-08-18 12:34:56.000000",),
            )

    monkeypatch.setattr("app.runtime_supervisor.supervisor.WindowsJob", FakeJob)
    monkeypatch.setattr(supervisor, "_install_signal_handlers", lambda: None)
    monkeypatch.setattr(supervisor, "_probe_dependencies", lambda: None)
    monkeypatch.setattr(supervisor, "_start_ordered", lambda: None)
    monkeypatch.setattr(supervisor, "_shutdown_all", shutdown)

    assert supervisor.run() == 0
    state = read_json(config.state_path)
    assert state is not None
    assert state["lastApplicationCleanShutdown"] == "2026-08-18T12:34:56Z"


def test_known_good_metadata_records_healthy_sha_state(tmp_path: Path) -> None:
    config = make_config(tmp_path)
    ensure_runtime_home(config.runtime_home, config.repository)
    supervisor = RuntimeSupervisor(config)
    for name in ("api", "web"):
        managed = supervisor.processes[name]
        managed.process = FakeProcess([])
        managed.health = "healthy"
    supervisor.git_sha = "a" * 40
    supervisor._record_known_good()
    metadata = read_json(config.runtime_home / "known-good.json")
    assert metadata is not None
    assert metadata["lastKnownHealthySha"] == "a" * 40


def test_known_good_metadata_rejects_degraded_application_health(tmp_path: Path) -> None:
    config = make_config(tmp_path)
    ensure_runtime_home(config.runtime_home, config.repository)
    supervisor = RuntimeSupervisor(config)
    for name in ("api", "web"):
        managed = supervisor.processes[name]
        managed.process = FakeProcess([])
        managed.health = "healthy"
    supervisor.processes["api"].health = "degraded"
    supervisor._record_known_good()
    assert not (config.runtime_home / "known-good.json").exists()


def test_previous_clean_supervisor_shutdown_survives_next_start_state(tmp_path: Path) -> None:
    config = make_config(tmp_path)
    ensure_runtime_home(config.runtime_home, config.repository)
    atomic_write_json(config.state_path, {"lastCleanSupervisorShutdown": "2026-01-01T00:00:00Z"})
    supervisor = RuntimeSupervisor(config)
    supervisor._write_state("starting")
    state = read_json(config.state_path)
    assert state is not None
    assert state["lastCleanSupervisorShutdown"] == "2026-01-01T00:00:00Z"


def test_process_start_uses_argument_list_without_shell(tmp_path: Path) -> None:
    config = make_config(tmp_path)
    captured: dict[str, object] = {}

    def factory(argv: list[str], **kwargs: object) -> FakeProcess:
        captured.update(kwargs)
        captured["argv"] = argv
        return FakeProcess(argv)

    supervisor = RuntimeSupervisor(config, process_factory=factory)
    attach_logger(supervisor)
    supervisor._start_process(supervisor.processes["api"])
    assert isinstance(captured["argv"], list)
    assert captured["shell"] is False
    assert captured["cwd"] == config.api_directory


def test_windows_job_assignment_failure_terminates_uncontained_child(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    process = FakeProcess([])
    process._handle = object()  # type: ignore[attr-defined]

    class FailingJob:
        def assign(self, _handle: object) -> None:
            raise OSError("assignment refused")

    supervisor = RuntimeSupervisor(make_config(tmp_path), process_factory=lambda *_a, **_k: process)
    attach_logger(supervisor)
    supervisor.job = FailingJob()  # type: ignore[assignment]
    monkeypatch.setattr("app.runtime_supervisor.supervisor.os", SimpleNamespace(name="nt"))

    managed = supervisor.processes["api"]
    supervisor._start_process(managed)

    assert process.returncode == 0
    assert managed.process is None
    assert managed.state == "failed"
    assert managed.restart_count == 1
    assert "could not assign Windows Job Object" in (managed.last_failure or "")


def test_crashed_child_is_scheduled_for_restart(tmp_path: Path) -> None:
    now = [0.0]
    supervisor = RuntimeSupervisor(make_config(tmp_path), clock=lambda: now[0])
    attach_logger(supervisor)
    managed = supervisor.processes["api"]
    process = FakeProcess([])
    process.returncode = 7
    managed.process = process
    supervisor._monitor_once()
    assert managed.process is None
    assert managed.restart_count == 1
    assert managed.next_restart_at > now[0]


@pytest.mark.parametrize("component", ["api", "web"])
def test_replacement_has_startup_window_after_crash(tmp_path: Path, component: str) -> None:
    config = make_config(
        tmp_path,
        JARVIS_SUPERVISOR_STARTUP_TIMEOUT_SECONDS="60",
        JARVIS_SUPERVISOR_HEALTH_FAILURE_LIMIT="2",
    )
    now = [0.0]
    ready = True

    def probe(url: str, **_kwargs: object) -> HealthResult:
        target = supervisor.processes[component].definition.health_url
        if url == target and not ready:
            return HealthResult(False, "unavailable")
        return HealthResult(True, "healthy")

    supervisor = RuntimeSupervisor(
        config,
        process_factory=lambda argv, **_kwargs: FakeProcess(argv),
        probe=probe,
        port_owner=lambda *_args: True,
        clock=lambda: now[0],
    )
    attach_logger(supervisor)
    ensure_supervisor_homes(config.runtime_home, config.coordination_home, config.repository)
    supervisor._start_ordered()
    managed = supervisor.processes[component]
    assert managed.process is not None
    managed.process.returncode = 1
    supervisor._monitor_once()
    ready = False

    if component == "api":
        supervisor._write_state(supervisor._aggregate_state())
        assert read_json(config.state_path)["apiHealth"]["available"] is False

    now[0] = managed.next_restart_at
    supervisor._monitor_once()
    replacement = managed.process
    assert replacement is not None
    assert managed.state == "starting"
    for _ in range(4):
        now[0] += 5
        supervisor._monitor_once()
        assert managed.process is replacement
        assert managed.state == "starting"
        assert supervisor._aggregate_state() == "starting"

    ready = True
    supervisor._monitor_once()
    assert managed.state == "running"
    assert managed.health == "healthy"
    assert managed.restart_count == 1

    ready = False
    supervisor._monitor_once()
    assert managed.process is replacement
    supervisor._monitor_once()
    assert managed.process is None
    assert managed.restart_count == 2


def test_unready_replacement_times_out_without_resetting_backoff(tmp_path: Path) -> None:
    config = make_config(
        tmp_path,
        JARVIS_SUPERVISOR_STARTUP_TIMEOUT_SECONDS="20",
        JARVIS_SUPERVISOR_BACKOFF_RESET_SECONDS="10",
    )
    now = [0.0]
    supervisor = RuntimeSupervisor(
        config,
        process_factory=lambda argv, **_kwargs: FakeProcess(argv),
        probe=lambda *_args, **_kwargs: HealthResult(False, "unavailable"),
        clock=lambda: now[0],
    )
    attach_logger(supervisor)
    ensure_runtime_home(config.runtime_home, config.repository)
    managed = supervisor.processes["api"]
    supervisor._record_failure(managed, "previous crash")
    now[0] = started = managed.next_restart_at
    supervisor._monitor_once()

    now[0] = started + 11
    supervisor._monitor_once()
    assert managed.consecutive_failures == 1
    now[0] = started + 20
    supervisor._monitor_once()
    assert managed.process is None
    assert managed.consecutive_failures == 2
    assert summarize(config.runtime_home)["startupTimeouts"]["api"] == 1


def test_health_failure_restarts_only_after_threshold(tmp_path: Path) -> None:
    config = make_config(tmp_path, JARVIS_SUPERVISOR_HEALTH_FAILURE_LIMIT="2")
    supervisor = RuntimeSupervisor(
        config,
        probe=lambda *_args, **_kwargs: HealthResult(False, "unavailable"),
    )
    attach_logger(supervisor)
    managed = supervisor.processes["api"]
    managed.process = FakeProcess([])
    supervisor._monitor_once()
    assert managed.process is not None
    supervisor._monitor_once()
    assert managed.process is None
    assert managed.restart_count == 1


def test_health_failure_retains_child_that_survives_forced_termination(tmp_path: Path) -> None:
    class UnkillableProcess(FakeProcess):
        def send_signal(self, _value: int) -> None:
            raise OSError("signal failed")

        def terminate(self) -> None:
            raise OSError("terminate failed")

        def kill(self) -> None:
            raise OSError("kill failed")

    config = make_config(tmp_path, JARVIS_SUPERVISOR_HEALTH_FAILURE_LIMIT="1")
    probe_calls = 0

    def unavailable(*_args: object, **_kwargs: object) -> HealthResult:
        nonlocal probe_calls
        probe_calls += 1
        return HealthResult(False, "unavailable")

    supervisor = RuntimeSupervisor(config, probe=unavailable)
    attach_logger(supervisor)
    managed = supervisor.processes["api"]
    process = UnkillableProcess([])
    managed.process = process

    supervisor._monitor_once()
    supervisor._monitor_once()

    assert managed.process is process
    assert managed.state == "failed"
    assert managed.health == "failed"
    assert managed.termination_failed is True
    assert managed.restart_count == 1
    assert probe_calls == 3


def test_scheduled_task_owns_daemon_and_bounds_failure_restarts(tmp_path: Path) -> None:
    import xml.etree.ElementTree as ET

    config = make_config(tmp_path)
    document = ET.fromstring(task_xml(config, "S-1-5-21-123"))
    ns = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
    arguments = document.findtext("t:Actions/t:Exec/t:Arguments", namespaces=ns)
    assert arguments.endswith(" daemon")
    assert str(config.repository) in arguments
    assert document.findtext("t:Settings/t:RestartOnFailure/t:Interval", namespaces=ns) == "PT1M"
    assert document.findtext("t:Settings/t:RestartOnFailure/t:Count", namespaces=ns) == "3"
    assert document.findtext("t:Settings/t:MultipleInstancesPolicy", namespaces=ns) == "IgnoreNew"
    assert (
        document.findtext("t:Principals/t:Principal/t:RunLevel", namespaces=ns) == "LeastPrivilege"
    )


@pytest.mark.parametrize("daemon_exit", [0, 1, 2])
def test_foreground_daemon_exit_reaches_scheduler(
    tmp_path: Path, monkeypatch, daemon_exit: int
) -> None:
    config = make_config(tmp_path)
    monkeypatch.setattr(cli.SupervisorConfig, "load", lambda *_: config)
    monkeypatch.setattr(
        cli, "RuntimeSupervisor", lambda *_: SimpleNamespace(run=lambda: daemon_exit)
    )
    monkeypatch.setattr(
        cli, "_spawn_daemon", lambda *_: pytest.fail("scheduled daemon must not detach")
    )
    assert cli.main(["--repository", str(config.repository), "daemon"]) == daemon_exit


def enabled_worker_config(tmp_path: Path, **environment: str) -> SupervisorConfig:
    return make_config(
        tmp_path,
        JARVIS_AUTONOMOUS_WORKER_ENABLED="true",
        JARVIS_MODEL_EXECUTION_MODE="local_only",
        JARVIS_MODEL_OLLAMA_ENABLED="true",
        JARVIS_AUTONOMOUS_WORKER_ACTOR_ID="worker-actor",
        JARVIS_AUTONOMOUS_WORKER_INSTANCE_ID="worker-instance",
        **environment,
    )


def test_worker_liveness_failure_restarts_worker_after_threshold(tmp_path: Path) -> None:
    config = enabled_worker_config(
        tmp_path,
        JARVIS_SUPERVISOR_WORKER_LIVENESS_FAILURE_LIMIT="2",
        JARVIS_SUPERVISOR_RESTART_INITIAL_SECONDS="0.1",
    )
    ensure_runtime_home(config.runtime_home, config.repository)
    labels: list[str] = []

    def factory(argv: list[str], **_kwargs: object) -> FakeProcess:
        labels.append(
            "api"
            if "app.runtime_supervisor.api_child" in argv
            else "worker"
            if "app.autonomous_worker" in argv
            else "web"
        )
        return FakeProcess(argv)

    def probe(url: str, **_kwargs: object) -> HealthResult:
        if url.endswith("/api/system/status"):
            return HealthResult(
                True,
                "healthy",
                payload={
                    "autonomousWorker": {
                        "status": "degraded",
                        "reasonCode": "autonomous_worker_unavailable",
                    }
                },
            )
        return HealthResult(True, "healthy")

    supervisor = RuntimeSupervisor(
        config,
        process_factory=factory,
        probe=probe,
        port_owner=lambda *_args: True,
        sleep=lambda _value: None,
    )
    attach_logger(supervisor)
    supervisor._start_ordered()
    worker = supervisor.processes["autonomous_worker"]
    assert labels == ["api", "web", "worker"]
    assert worker.process is not None
    assert worker.liveness_failures == 1
    assert worker.health == "degraded"

    supervisor._monitor_once()

    assert worker.process is None
    assert worker.termination_failed is False
    assert worker.state == "failed"
    assert worker.health == "failed"
    assert worker.restart_count == 1
    assert worker.liveness_failures == 2
    summary = summarize(config.runtime_home)
    assert summary["workerLivenessRecoveries"] == 1
    assert summary["processFailures"]["autonomous_worker"] == 1
    assert summary["processStarts"]["autonomous_worker"] == 1


def test_worker_liveness_counter_resets_for_healthy_or_non_liveness_status(tmp_path: Path) -> None:
    config = enabled_worker_config(tmp_path, JARVIS_SUPERVISOR_WORKER_LIVENESS_FAILURE_LIMIT="2")
    payload: dict[str, object] = {
        "autonomousWorker": {
            "status": "degraded",
            "reasonCode": "autonomous_worker_unavailable",
        }
    }
    supervisor = RuntimeSupervisor(
        config,
        probe=lambda *_args, **_kwargs: HealthResult(True, "healthy", payload=payload),
    )
    attach_logger(supervisor)
    worker = supervisor.processes["autonomous_worker"]
    process = FakeProcess([])
    worker.process = process

    supervisor._load_system_status()
    assert worker.liveness_failures == 1
    assert worker.health == "degraded"
    payload["autonomousWorker"] = {
        "status": "degraded",
        "reasonCode": "free_capacity_unavailable",
    }
    supervisor._load_system_status()
    assert worker.liveness_failures == 0
    assert worker.health == "degraded"
    assert worker.health_detail == "free_capacity_unavailable"
    assert worker.process is process
    assert worker.restart_count == 0

    supervisor._load_system_status()
    assert worker.process is process
    assert worker.restart_count == 0
    payload["autonomousWorker"] = {
        "status": "degraded",
        "reasonCode": "autonomous_worker_unavailable",
    }
    supervisor._load_system_status()
    assert worker.liveness_failures == 1
    payload["autonomousWorker"] = {"status": "healthy"}
    supervisor._load_system_status()
    assert worker.liveness_failures == 0
    assert worker.health == "healthy"
    assert worker.health_detail is None
    assert worker.process is process


@pytest.mark.parametrize("alive", [True, False])
def test_worker_liveness_ignores_missing_heartbeat_when_process_not_running(
    tmp_path: Path, alive: bool
) -> None:
    config = enabled_worker_config(tmp_path, JARVIS_SUPERVISOR_WORKER_LIVENESS_FAILURE_LIMIT="1")
    supervisor = RuntimeSupervisor(
        config,
        probe=lambda *_args, **_kwargs: HealthResult(
            True,
            "healthy",
            payload={
                "autonomousWorker": {
                    "status": "degraded",
                    "reasonCode": "autonomous_worker_unavailable",
                }
            },
        ),
    )
    attach_logger(supervisor)
    worker = supervisor.processes["autonomous_worker"]
    if alive:
        worker.process = FakeProcess([])
        worker.process.returncode = 3  # type: ignore[attr-defined]
    supervisor._load_system_status()
    assert worker.liveness_failures == 0
    assert worker.restart_count == 0
    assert worker.process is None or worker.process.returncode == 3


class FakeDescendant:
    def __init__(self, *, killable: bool = True) -> None:
        self.pid = 987654
        self.running = True
        self.killed = False
        self.killable = killable

    def is_running(self) -> bool:
        return self.running

    def status(self) -> str:
        return psutil.STATUS_RUNNING if self.running else psutil.STATUS_ZOMBIE

    def kill(self) -> None:
        self.killed = True
        if self.killable:
            self.running = False

    def wait(self, timeout: float | None = None) -> int:
        del timeout
        if self.running:
            raise psutil.TimeoutExpired(5)
        return 0


def test_terminate_kills_managed_descendants_after_parent_exits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = enabled_worker_config(tmp_path)
    descendant = FakeDescendant()
    monkeypatch.setattr(
        "app.runtime_supervisor.supervisor._descendant_processes",
        lambda _pid: [descendant],
    )
    supervisor = RuntimeSupervisor(config)
    attach_logger(supervisor)
    worker = supervisor.processes["autonomous_worker"]
    worker.process = FakeProcess([])

    assert supervisor._terminate(worker, reason="test") is True

    assert descendant.killed is True
    assert descendant.running is False
    assert worker.state == "stopped"
    assert worker.termination_failed is False


def test_terminate_reports_failure_when_managed_descendant_survives(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = enabled_worker_config(tmp_path)
    ensure_runtime_home(config.runtime_home, config.repository)
    descendant = FakeDescendant(killable=False)
    monkeypatch.setattr(
        "app.runtime_supervisor.supervisor._descendant_processes",
        lambda _pid: [descendant],
    )
    supervisor = RuntimeSupervisor(config)
    attach_logger(supervisor)
    worker = supervisor.processes["autonomous_worker"]
    processed = FakeProcess([])
    worker.process = processed

    assert supervisor._terminate(worker, reason="test") is False

    assert processed.returncode == 0
    assert descendant.killed is True
    assert descendant.running is True
    assert worker.termination_failed is True
    assert worker.state == "failed"
    assert worker.health == "failed"
    assert worker.process is processed
    summary = summarize(config.runtime_home)
    assert summary["terminationFailures"] == 1
    assert summary["status"] == "fail"


def test_supervisor_run_treats_unconfirmed_shutdown_as_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = make_config(tmp_path)
    ensure_supervisor_homes(config.runtime_home, config.coordination_home, config.repository)
    supervisor = RuntimeSupervisor(config)

    class FakeJob:
        def close(self) -> None:
            pass

    monkeypatch.setattr("app.runtime_supervisor.supervisor.WindowsJob", FakeJob)
    monkeypatch.setattr(supervisor, "_install_signal_handlers", lambda: None)
    monkeypatch.setattr(supervisor, "_probe_dependencies", lambda: None)
    monkeypatch.setattr(supervisor, "_start_ordered", lambda: None)
    monkeypatch.setattr(supervisor, "_shutdown_all", lambda: False)
    supervisor.stop_requested = True

    assert supervisor.run() == 1
    state = read_json(config.state_path)
    assert state is not None
    assert state["supervisorState"] == "failed"
    assert "not confirmed terminated" in str(state["supervisor_failure"])
    assert state["lastCleanSupervisorShutdown"] is None
    summary = summarize(config.runtime_home)
    assert summary["supervisorFailures"] == 1
    assert summary["cleanShutdowns"] == 0


def test_supervisor_run_releases_lock_when_job_close_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = make_config(tmp_path)
    ensure_supervisor_homes(config.runtime_home, config.coordination_home, config.repository)
    supervisor = RuntimeSupervisor(config)
    released: list[Path] = []
    original_release = SingletonLock.release

    def track_release(self: SingletonLock) -> None:
        released.append(self.path)
        original_release(self)

    class FailingJob:
        def close(self) -> None:
            raise OSError("job handle stuck")

    monkeypatch.setattr(SingletonLock, "release", track_release)
    monkeypatch.setattr("app.runtime_supervisor.supervisor.WindowsJob", FailingJob)
    monkeypatch.setattr(supervisor, "_install_signal_handlers", lambda: None)
    monkeypatch.setattr(supervisor, "_probe_dependencies", lambda: None)
    monkeypatch.setattr(supervisor, "_start_ordered", lambda: None)
    supervisor.stop_requested = True

    assert supervisor.run() == 1
    assert released == [config.runtime_home / "supervisor.lock", config.lock_path]
    state = read_json(config.state_path)
    assert state is not None
    assert state["supervisorState"] == "failed"
    assert state["lastCleanSupervisorShutdown"] is None
    assert state["reliability"]["cleanShutdowns"] == 0
    assert state["reliability"]["supervisorFailures"] == 1


def test_supervisor_run_records_reliability_and_detects_unclean_previous_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = make_config(tmp_path, JARVIS_TEST_SECRET="do-not-leak")
    ensure_supervisor_homes(config.runtime_home, config.coordination_home, config.repository)
    atomic_write_json(config.state_path, {"supervisorState": "running", "pid": 999})
    supervisor = RuntimeSupervisor(config)

    class FakeJob:
        def close(self) -> None:
            pass

    monkeypatch.setattr("app.runtime_supervisor.supervisor.WindowsJob", FakeJob)
    monkeypatch.setattr(supervisor, "_install_signal_handlers", lambda: None)
    monkeypatch.setattr(supervisor, "_probe_dependencies", lambda: None)
    monkeypatch.setattr(supervisor, "_start_ordered", lambda: None)
    supervisor.stop_requested = True

    assert supervisor.run() == 0
    summary = summarize(config.runtime_home)
    assert summary["supervisorStarts"] == 1
    assert summary["cleanShutdowns"] == 1
    assert summary["uncleanShutdownsDetected"] == 1
    assert summary["activeDays"] >= 1
    assert summary["observedDays"] >= 1
    assert summary["status"] == "blocked"
    state = read_json(config.state_path)
    assert state is not None
    assert isinstance(state["reliability"], dict)
    assert state["reliability"]["supervisorStarts"] == 1
    raw_ledger = (config.runtime_home / "reliability.json").read_text(encoding="utf-8")
    raw_state = config.state_path.read_text(encoding="utf-8")
    assert "do-not-leak" not in raw_ledger
    assert "do-not-leak" not in raw_state


def test_supervisor_reliability_detail_is_redacted_and_bounded(tmp_path: Path) -> None:
    config = make_config(tmp_path, JARVIS_TEST_SECRET="do-not-leak")
    ensure_runtime_home(config.runtime_home, config.repository)
    supervisor = RuntimeSupervisor(config)
    supervisor._record_reliability(
        "supervisor.failed",
        detail="failed do-not-leak\n" + "x" * 500,
    )
    summary = summarize(config.runtime_home)
    event = summary["recentEvents"][-1]
    assert "do-not-leak" not in (event["detail"] or "")
    assert "\n" not in (event["detail"] or "")
    assert len(event["detail"] or "") <= 240
    assert "[REDACTED]" in (event["detail"] or "")
    assert summary["supervisorFailures"] == 1
    assert summary["status"] == "fail"


def test_doctor_reports_uninstalled_or_unqueryable_autostart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = make_config(tmp_path)
    statuses = {
        "not_installed": AutostartStatus(
            supported=True, installed=False, task_name=config.task_name, detail="not installed"
        ),
        "installed": AutostartStatus(
            supported=True,
            installed=True,
            task_name=config.task_name,
            detail="installed for current-user logon",
        ),
        "query_failed": AutostartStatus(
            supported=False,
            installed=False,
            task_name=config.task_name,
            detail="Task Scheduler query failed",
            query_failed=True,
        ),
    }
    for case, status in statuses.items():
        monkeypatch.setattr(
            "app.runtime_supervisor.doctor.autostart.status", lambda _c, s=status: s
        )
        checks = {item["name"]: item for item in run_doctor(config)["checks"]}
        autostart_check = checks["autostart"]
        if case == "installed":
            assert autostart_check["status"] == "pass"
            assert config.task_name in autostart_check["detail"]
        elif case == "not_installed":
            assert autostart_check["status"] == "warning"
            assert "not installed" in autostart_check["detail"]
            assert "autostart install" in autostart_check["detail"]
        else:
            assert autostart_check["status"] == "warning"
            assert "could not verify" in autostart_check["detail"]


@pytest.mark.parametrize("damage", ["recursion", "surrogate", "oversize", "huge_totals"])
def test_supervisor_state_survives_unreadable_reliability_data(tmp_path, monkeypatch, damage):
    config = make_config(tmp_path)
    ensure_supervisor_homes(config.runtime_home, config.coordination_home, config.repository)
    path = config.runtime_home / "reliability.json"
    raw = b'{"recentEvents": [{"at":"", "kind":"backup.success", "detail":"\\ud800"}]}'
    if damage == "recursion":
        raw = b'{"days":' + b"[" * 5000 + b"]" * 5000 + b"}"
    if damage == "oversize":
        raw = b"{}" + b" " * 1048576
    if damage == "huge_totals":
        from datetime import UTC, datetime, timedelta

        today = datetime.now(UTC).date()
        counter = b'{"event.supervisor.started":' + b"9" * 4300 + b"}"
        raw = (
            b'{"days":{'
            + b",".join(
                b'"' + (today - timedelta(days=day)).isoformat().encode() + b'":' + counter
                for day in (0, 1)
            )
            + b"}}"
        )
    path.write_bytes(raw)
    supervisor = RuntimeSupervisor(config)

    class FakeJob:
        def close(self):
            pass

    monkeypatch.setattr("app.runtime_supervisor.supervisor.WindowsJob", FakeJob)
    monkeypatch.setattr(supervisor, "_install_signal_handlers", lambda: None)
    monkeypatch.setattr(supervisor, "_probe_dependencies", lambda: None)
    monkeypatch.setattr(supervisor, "_start_ordered", lambda: None)
    supervisor.stop_requested = True
    assert supervisor.run() == 0
    state = read_json(config.state_path)
    assert state["supervisorState"] == "stopped"
    assert state["reliability"]["status"] == "blocked"
    assert not state["reliability"]["recentEvents"]
    assert path.read_bytes() == raw


def test_runtime_home_lock_prevents_conflicting_supervisors(tmp_path, monkeypatch):
    config = make_config(tmp_path)
    assert config.coordination_home != config.runtime_home
    ensure_supervisor_homes(config.runtime_home, config.coordination_home, config.repository)
    supervisor = RuntimeSupervisor(config)
    monkeypatch.setattr(
        "app.runtime_supervisor.supervisor.WindowsJob", lambda: pytest.fail("child launch")
    )
    with SingletonLock(config.runtime_home / "supervisor.lock"):
        assert supervisor.run() == 2
        assert not config.state_path.exists()
        assert not (config.runtime_home / "reliability.json").exists()
        with SingletonLock(config.lock_path):
            pass


def _idle_supervisor(config, monkeypatch):
    supervisor = RuntimeSupervisor(config)
    monkeypatch.setattr("app.runtime_supervisor.supervisor.WindowsJob", lambda: None)
    monkeypatch.setattr(supervisor, "_install_signal_handlers", lambda: None)
    monkeypatch.setattr(supervisor, "_probe_dependencies", lambda: None)
    monkeypatch.setattr(supervisor, "_start_ordered", lambda: None)
    supervisor.stop_requested = True
    return supervisor


@pytest.mark.parametrize(
    ("prior", "last", "expected"), [("running", "stopped", 0), ("stopped", "running", 1)]
)
def test_previous_shutdown_is_measured_under_lifetime_locks(
    tmp_path, monkeypatch, prior, last, expected
):
    config = make_config(tmp_path)
    ensure_supervisor_homes(config.runtime_home, config.coordination_home, config.repository)
    atomic_write_json(config.state_path, {"supervisorState": prior})
    supervisor = _idle_supervisor(config, monkeypatch)
    with SingletonLock(config.lock_path):
        atomic_write_json(
            config.state_path,
            {"supervisorState": last, "lastCleanSupervisorShutdown": "2026-10-01T00:00:00Z"},
        )
    assert supervisor.run() == 0
    assert summarize(config.runtime_home)["uncleanShutdownsDetected"] == expected


def test_final_state_failure_prevents_clean_shutdown(tmp_path, monkeypatch):
    config = make_config(tmp_path)
    supervisor = _idle_supervisor(config, monkeypatch)
    save = supervisor._write_state

    def reject(state, **extra):
        if state == "stopped":
            raise OSError("simulated failure")
        return save(state, **extra)

    monkeypatch.setattr(supervisor, "_write_state", reject)
    assert supervisor.run() == 1
    summary = summarize(config.runtime_home)
    assert summary["supervisorFailures"] == 1 and summary["cleanShutdowns"] == 0
    assert read_json(config.state_path)["supervisorState"] == "failed"
    with SingletonLock(config.lock_path), SingletonLock(config.runtime_home / "supervisor.lock"):
        pass


@pytest.mark.parametrize("fault", ["ownership", "ledger_and_marker"])
def test_runtime_gap_survives_ownership_or_marker_outage(tmp_path, monkeypatch, fault):
    from datetime import UTC, datetime, timedelta

    from app.runtime_supervisor import reliability
    from app.runtime_supervisor import supervisor as module
    from tests.test_host_acceptance import _write_reliability_window, host

    config = make_config(tmp_path)
    home = config.runtime_home
    ensure_supervisor_homes(home, config.coordination_home, config.repository)
    _write_reliability_window(home, days=8)
    start = datetime.now(UTC) - timedelta(days=7)
    assert host.evaluate_reliability(home, 8, start=start)["status"] == "PASS"
    supervisor = _idle_supervisor(config, monkeypatch)
    original = module.record_event
    marker = Path.open

    def restricted(path, *args, **kwargs):
        if path.name.startswith("reliability-gap-"):
            raise PermissionError("no new marker")
        return marker(path, *args, **kwargs)

    def outage():
        with monkeypatch.context() as faults:
            if fault == "ownership":
                faults.setattr(module, "verified_runtime_home", lambda *args: False)
                faults.setattr(
                    module,
                    "record_event",
                    lambda *a, **k: pytest.fail("reopened an unverified path"),
                )
            else:

                def fail_write(*args, **kwargs):
                    raise OSError("write failed")

                faults.setattr(reliability, "atomic_write_json", fail_write)
                faults.setattr(Path, "open", restricted)
            assert not supervisor._record_reliability(
                "process.failure", component="api", detail="redacted"
            )
            assert supervisor._reliability_summary()["status"] == "blocked"
            assert host.evaluate_reliability(home, 8, start=start)["ledgerEvidence"] == "write_gap"
        assert module.record_event is original

    monkeypatch.setattr(supervisor, "_start_ordered", outage)
    assert supervisor.run() == 0
    assert read_json(config.state_path)["reliability"]["status"] == "blocked"
    assert next(home.glob("reliability-gap-*.flag")).is_file()
    assert _idle_supervisor(config, monkeypatch).run() == 0
    monkeypatch.setattr(host, "run_check", lambda *a, **kw: pytest.fail("live dispatch"))
    code = host.main(
        [
            "--out",
            str(tmp_path / "out"),
            "--reliability-runtime-home",
            str(home),
            "--campaign-start",
            start.isoformat(),
            "--local-model",
            "--model",
            "fixture",
        ]
    )
    report = json.loads(next((tmp_path / "out").glob("*/acceptance.json")).read_bytes())
    assert code == 2 and report["checks"][0]["ledgerEvidence"] == "write_gap"
    assert report["checks"][1]["reason"] == "requested_preflight_not_passing"


@pytest.mark.parametrize(
    "bad",
    [b"\xff", b"[" * 5000 + b"]" * 5000, b'{"n":' + b"1" * 5000 + b"}"],
    ids=["invalid-utf8", "nested", "oversized-number"],
)
def test_corrupt_ownership_cannot_hide_missed_event(tmp_path, monkeypatch, bad):
    from datetime import UTC, datetime, timedelta

    from app.runtime_supervisor import supervisor as module
    from tests.test_host_acceptance import _write_reliability_window, host

    config = make_config(tmp_path)
    home = config.runtime_home
    ensure_supervisor_homes(home, config.coordination_home, config.repository)
    _write_reliability_window(home, days=8)
    start = datetime.now(UTC) - timedelta(days=7)
    assert host.evaluate_reliability(home, 8, start=start)["status"] == "PASS"
    marker = home / ".jarvis-supervisor-runtime.json"
    original = marker.read_bytes()
    supervisor = _idle_supervisor(config, monkeypatch)

    def corrupt_marker():
        marker.write_bytes(bad)
        try:
            with monkeypatch.context() as faults:

                def untrusted_write(*args, **kwargs):
                    pytest.fail("ordinary write under unknown ownership")

                faults.setattr(module, "record_event", untrusted_write)
                faults.setattr(module, "mark_write_gap", untrusted_write)
                assert not supervisor._record_reliability("process.failure", component="api")
                supervisor._retry_gap_markers()
                assert not supervisor._record_reliability("supervisor.failed")
                assert (
                    host.evaluate_reliability(home, 8, start=start)["ledgerEvidence"] == "write_gap"
                )
        finally:
            marker.write_bytes(original)

    monkeypatch.setattr(supervisor, "_start_ordered", corrupt_marker)
    assert supervisor.run() == 0
    assert _idle_supervisor(config, monkeypatch).run() == 0
    assert host.evaluate_reliability(home, 8, start=start)["ledgerEvidence"] == "write_gap"


@pytest.mark.parametrize("native", [0, 1])
def test_real_windows_job_close_status_controls_shutdown(tmp_path, monkeypatch, native):
    from types import SimpleNamespace

    from app.runtime_supervisor import windows_job

    config = make_config(tmp_path)
    supervisor = _idle_supervisor(config, monkeypatch)
    job = object.__new__(windows_job.WindowsJob)
    job.handle = 123
    monkeypatch.setattr("app.runtime_supervisor.supervisor.WindowsJob", lambda: job)
    calls = []

    def close(handle):
        calls.append(handle)
        return native

    def dll(name, *, use_last_error):
        assert name == "kernel32" and use_last_error
        return SimpleNamespace(CloseHandle=close)

    monkeypatch.setattr(windows_job, "ctypes", SimpleNamespace(WinDLL=dll))
    assert supervisor.run() == (0 if native else 1)
    assert calls == [123]
    assert job.handle is None
    state = read_json(config.state_path)
    assert state["supervisorState"] == ("stopped" if native else "failed")
    summary = summarize(config.runtime_home)
    assert summary["supervisorFailures"] == 1 - native
    assert summary["cleanShutdowns"] == native
    with SingletonLock(config.lock_path), SingletonLock(config.runtime_home / "supervisor.lock"):
        pass
