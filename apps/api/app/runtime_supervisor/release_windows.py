"""Service-owner execution only. Never runs the application under a privileged controller."""

import os
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from time import monotonic, sleep, time_ns

from pydantic import Field, model_validator

from app.models.self_build import Contract, Digest
from app.routine_deployment import _check
from app.runtime_supervisor import cli
from app.runtime_supervisor.frontend_build import inspect_frontend_build
from app.runtime_supervisor.health import probe_http
from app.runtime_supervisor.ownership import SingletonLock, process_identity
from app.runtime_supervisor.release_checkout import LocalCheckout, ReleasePins
from app.runtime_supervisor.startup_integrity import startup_digest, verify_startup_wrapper
from app.runtime_supervisor.status import load_recorded_status
from app.self_build.git_image import pinned_image
from app.self_build.policy import digest
from app.tool_execution.filesystem import check_stat


class ServicePins(Contract):
    checkout: ReleasePins
    allow_application_recovery: bool = Field(default=False, strict=True)
    owner_sid: str = Field(pattern=r"^S-1-5-21-(?:[0-9]+-){3}[0-9]+$")
    task_sha256: Digest
    powershell_sha256: Digest
    wrapper: Path
    wrapper_sha256: Digest
    database: Path
    runtime_home: Path
    coordination_home: Path
    frontend_sha256: Digest
    startup_sha256: Digest
    python_home: Path

    @model_validator(mode="after")
    def require_stable_installation(self):
        if any(
            not path.is_absolute() or path.drive.startswith("\\\\") or ".." in path.parts
            for path in (
                self.wrapper,
                self.database,
                self.runtime_home,
                self.coordination_home,
                self.python_home,
            )
        ):
            raise ValueError("an enrolled local installation is required")
        # The current CI contract does not export an authenticated built bundle.
        if any(path.startswith("apps/web/") for path in self.checkout.allowed_paths):
            raise ValueError("web source needs a separate authenticated build release")
        if self.wrapper.suffix.lower() not in {".exe", ".ps1"}:
            raise ValueError("the registered wrapper must be an executable or PowerShell script")
        return self


def frontend_digest(config):
    root = config.web_directory / "dist"

    def inventory(path):
        check_stat(path.lstat(), directory=True, internal=True)
        for item in path.iterdir():
            if item.is_dir():
                yield from inventory(item)
            else:
                check_stat(item.lstat(), internal=True)
                _check(item.stat().st_size <= 64 * 1024 * 1024)
                yield item.relative_to(root).as_posix(), sha256(item.read_bytes()).hexdigest()

    measured = dict(inventory(root))
    _check("index.html" in measured and inspect_frontend_build(config)[0])
    return digest(measured)


@contextmanager
def exclusive(path):
    lock = SingletonLock(path)
    _check(lock.acquire(), "ROUTINE_MAINTENANCE_BUSY")
    try:
        yield
    finally:
        lock.release()


def _invocation(output, *, earliest=0):
    match = re.fullmatch(rb"([0-9a-f]{32}) ([1-9][0-9]{0,9})\r?\n", output)
    _check(match and int(match[1], 16), "ROUTINE_INVOCATION_UNCONFIRMED")
    engine = int(match[2])
    identity = process_identity(engine)
    _check(
        identity
        and re.fullmatch(r"windows-filetime:[1-9][0-9]{0,18}", identity)
        and int(identity.split(":")[1]) >= earliest,
        "ROUTINE_INVOCATION_UNCONFIRMED",
    )
    return match[1], engine, identity


def _start_after_readback(command, options, before_effect):
    """Keep the verified task in the same PowerShell process until authorized."""
    _check(callable(before_effect), "ROUTINE_AUTHORITY_REQUIRED")
    with (
        subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            **options,
        ) as child,
        ThreadPoolExecutor(max_workers=1) as reader,
    ):
        try:
            ready = reader.submit(child.stdout.readline, 32).result(timeout=30)
            _check(ready in (b"READY\r\n", b"READY\n"), "ROUTINE_REGISTERED_TASK_CHANGED")
            before_effect()
            # A pre-existing engine (including IgnoreNew returning a prior
            # invocation) cannot attest this launch. Compare UTC FILETIME ticks.
            earliest = time_ns() // 100 + 116444736000000000
            child.stdin.write(b"START\n")
            child.stdin.flush()
            _check(child.wait(timeout=30) == 0, "ROUTINE_REGISTERED_TASK_CHANGED")
            return _invocation(child.stdout.read(128), earliest=earliest)
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=10)


class WindowsServices:
    def __init__(self, config, pins):
        self.config = config
        self.pins = pins
        self.checkout = LocalCheckout(pins.checkout)
        self.owned = None
        self.stopped_owner = None
        self.starting = None
        self.invocation = None
        self.supervisor = None
        _check(
            config.repository == pins.checkout.repository
            and config.runtime_home == pins.runtime_home
            and config.coordination_home == pins.coordination_home
            and config.database_path == pins.database,
            "ROUTINE_HOST_CHANGED",
        )

    def task(self, *, start=False, before_effect=None, inspect_pid=None):
        """Check the exact existing task, principal and wrapper in the owner's Windows session."""
        _check(
            os.name == "nt" and re.fullmatch("JarvisSupervisor-[0-9a-f]{12}", self.config.task_name)
        )
        root = Path(os.environ["SystemRoot"])
        powershell = root / "System32/WindowsPowerShell/v1.0/powershell.exe"
        if self.pins.wrapper.suffix.lower() == ".ps1":
            action = powershell
            arguments = f'-NoProfile -NonInteractive -File "{self.pins.wrapper}"'
        else:
            action, arguments = self.pins.wrapper, ""
        action, arguments, checkout = (
            str(value).replace("'", "''") for value in (action, arguments, self.config.repository)
        )
        script = rf"""
$ErrorActionPreference='Stop'
$id=[Security.Principal.WindowsIdentity]::GetCurrent()
$p=[Security.Principal.WindowsPrincipal]::new($id)
if ($id.User.Value -ne '{self.pins.owner_sid}' -or $p.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {{exit 10}}
$service=New-Object -ComObject Schedule.Service
$service.Connect()
$folder=$service.GetFolder('\')
$registered=$folder.GetTask('{self.config.task_name}')
$definition=$registered.Xml
$task=Get-ScheduledTask -TaskPath '\' -TaskName '{self.config.task_name}'
$xml=Export-ScheduledTask -InputObject $task
$bytes=[Text.Encoding]::UTF8.GetBytes($xml.Replace([string][char]13,''))
$hash=[BitConverter]::ToString([Security.Cryptography.SHA256]::Create().ComputeHash($bytes)).Replace('-','')
if ($folder.GetTask($task.TaskName).Xml -cne $definition -or $hash -ne '{self.pins.task_sha256}' -or $task.State -eq 'Disabled' -or $task.Principal.RunLevel -ne 'Limited') {{exit 11}}
$actions=@($task.Actions)
if ($actions.Count -ne 1 -or $actions[0].Execute -ne '{action}' -or [string]$actions[0].Arguments -cne '{arguments}' -or $actions[0].WorkingDirectory -ne '{checkout}') {{exit 24}}
$principal=$task.Principal.UserId
if ($principal -notmatch '^S-1-') {{
    $principal=[Security.Principal.NTAccount]::new($principal).Translate([Security.Principal.SecurityIdentifier]).Value
}}
if ($principal -cne '{self.pins.owner_sid}') {{exit 25}}
"""
        if start or inspect_pid is not None:
            if start:
                script += """
if ($task.State -ne 'Ready' -or $registered.GetInstances(0).Count -ne 0) {exit 12}
[Console]::Out.WriteLine('READY')
[Console]::Out.Flush()
if ([Console]::In.ReadLine() -cne 'START') {exit 13}
$registered=$folder.GetTask($task.TaskName)
if ($registered.Xml -cne $definition -or $registered.State -ne 3 -or $registered.GetInstances(0).Count -ne 0) {exit 14}
$started=$registered.Run($null)
$expected=[guid]$started.InstanceGuid
$deadline=[DateTime]::UtcNow.AddSeconds(10)
while ($started.State -ne 4 -or $started.EnginePID -le 0) {
    if ([DateTime]::UtcNow -ge $deadline) {exit 15}
    Start-Sleep -Milliseconds 100
    $started.Refresh()
}
"""
            else:
                _check(type(inspect_pid) is int and 0 < inspect_pid <= 0xFFFFFFFF)
                script += f"$supervisor={inspect_pid}\n"
            script += """
$instances=$registered.GetInstances(0)
if ($instances.Count -ne 1) {exit 16}
$instance=$instances.Item(1)
$guid=[guid]$instance.InstanceGuid
$engine=$instance.EnginePID
if ($instance.State -ne 4 -or $engine -le 0) {exit 17}
"""
            if start:
                script += """
if ($guid -ne $expected -or $engine -ne $started.EnginePID) {exit 18}
"""
            else:
                script += """
$processes=@(Get-CimInstance Win32_Process -Filter "ProcessId=$supervisor OR ProcessId=$engine" -Property ProcessId,ParentProcessId,SessionId)
foreach ($process in $processes) {
    if ($null -eq $process.SessionId -or $process.SessionId -ne 0) {exit 19}
}
if ($processes.ProcessId -notcontains $engine -or $processes.ProcessId -notcontains $supervisor) {exit 20}
if ($supervisor -ne $engine -and ($processes | Where-Object ProcessId -eq $supervisor).ParentProcessId -ne $engine) {exit 21}
"""
            script += """
$registered=$folder.GetTask($task.TaskName)
$instances=$registered.GetInstances(0)
if ($registered.Xml -cne $definition -or $instances.Count -ne 1) {exit 22}
$last=$instances.Item(1)
if ($last.State -ne 4 -or [guid]$last.InstanceGuid -ne $guid -or $last.EnginePID -ne $engine) {exit 23}
[Console]::Out.WriteLine($guid.ToString('N') + ' ' + $engine)
"""
        with (
            pinned_image(self.pins.wrapper, self.pins.wrapper_sha256),
            pinned_image(powershell, self.pins.powershell_sha256) as launch,
        ):
            command = [
                str(powershell),
                "-NoProfile",
                "-NoLogo",
                "-NonInteractive",
                "-Command",
                script,
            ]
            options = dict(
                **launch,
                cwd=root,
                env={
                    "SystemRoot": str(root),
                    "WINDIR": str(root),
                    "PATH": str(root / "System32"),
                    "PSModulePath": str(powershell.parent / "Modules"),
                },
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            if start:
                return _start_after_readback(command, options, before_effect)
            result = subprocess.run(
                command, **options, stdin=subprocess.DEVNULL, capture_output=True, timeout=30
            )
        _check(result.returncode == 0, "ROUTINE_REGISTERED_TASK_CHANGED")
        if inspect_pid is not None:
            return _invocation(result.stdout)

    def _verify_owner(self, status, *, bind=False, inspect=True):
        """Never treat a matching CLI daemon as the registered task's process."""
        pid = status.get("pid")
        changed = "ROUTINE_SUPERVISOR_CHANGED"
        _check(type(pid) is int and 0 < pid <= 0xFFFFFFFF, changed)
        observed = self.task(inspect_pid=pid) if inspect else self.invocation
        identity = process_identity(pid)
        _check(
            observed
            and (
                observed == self.invocation
                or (bind and self.starting is None and self.invocation is None)
            )
            and identity
            and identity == status.get("processIdentity")
            and int(identity.split(":")[1]) >= int(observed[2].split(":")[1])
            and (inspect or process_identity(observed[1]) == observed[2])
            and (bind or self.supervisor == (pid, identity)),
            changed,
        )
        if bind:
            self.invocation = observed
            self.supervisor = pid, identity
            self.owned = status["instanceId"]

    def files(self):
        with pinned_image(self.pins.wrapper, self.pins.wrapper_sha256):
            verify_startup_wrapper(self.pins.wrapper, self.pins.wrapper_sha256, self.pins.owner_sid)
            _check(
                frontend_digest(self.config) == self.pins.frontend_sha256, "ROUTINE_ASSETS_CHANGED"
            )

    def startup(self):
        try:
            measured = startup_digest(self.config, self.pins.python_home, self.pins.owner_sid)
        except (OSError, ValueError):
            _check(False, "ROUTINE_STARTUP_CHANGED")
        _check(measured == self.pins.startup_sha256, "ROUTINE_STARTUP_CHANGED")

    def _live(self, record, revision):
        return (
            record.get("ownership") == "running"
            and record.get("instanceId")
            and record.get("repository") == str(self.config.repository)
            and record.get("runtimeHome") == str(self.config.runtime_home)
            and record.get("gitSha") == record.get("currentGitSha") == revision
        )

    def _healthy(self, record, revision, *, probe=True):
        try:
            age = (datetime.now(UTC) - datetime.fromisoformat(record["updatedAt"])).total_seconds()
            return (
                self._live(record, revision)
                and 0 <= age <= max(30, self.config.health_interval_seconds * 3)
                and record["supervisorState"] == "running"
                and record["emergencyStop"] is False
                and record["disk"]["critical"] is False
                and record["disk"]["warning"] is False
                and record["worker"]["enabled"] is True
                and all(
                    record[k]["status"] == "healthy"
                    for k in ("worker", "apiHealth", "webHealth", "ollama")
                )
                and all(
                    record["processes"][k]["processState"] == "running"
                    for k in ("api", "web", "autonomous_worker")
                )
                and (
                    not probe
                    or (
                        probe_http(self.config.api_url + "/api/health", expect_json=True).status
                        == "healthy"
                        and probe_http(self.config.web_url + "/").status == "healthy"
                    )
                )
            )
        except (KeyError, ValueError, TypeError):
            return False

    def reconcile(self, candidate, owner):
        """Only a persisted instance may be resumed by a new rollout process."""
        revision = self.checkout.require_position(candidate.code.base_sha, candidate.revision)
        record = load_recorded_status(self.config)
        running = self._live(record, revision)
        _check(
            owner
            and record.get("instanceId") == owner
            and self.owned in (None, owner)
            and (
                running
                or (
                    record.get("ownership") == "not_running"
                    and record.get("supervisorState") == "stopped"
                    and record.get("currentGitSha") == revision
                    and record.get("repository") == str(self.config.repository)
                    and record.get("runtimeHome") == str(self.config.runtime_home)
                )
            ),
            "ROUTINE_SUPERVISOR_CHANGED",
        )
        if running:
            self._verify_owner(record, bind=self.owned is None)
        else:
            self.owned = self.supervisor = self.invocation = None
        self.stopped_owner = None if running else owner
        return revision, running

    def confirm(self, revision, *, probe=True):
        """Never learn ownership during final acceptance or after an interruption."""
        if probe:
            self.startup()
            self.checkout.require_position(revision)
        record = load_recorded_status(self.config)
        _check(
            self.owned
            and self.owned == record.get("instanceId")
            and self._healthy(record, revision, probe=probe),
            "ROUTINE_SERVICE_UNHEALTHY",
        )
        self._verify_owner(record, inspect=probe)

    def health(self, revision, *, observed=None):
        self.files()
        self.startup()
        self.task()
        self.checkout.require_position(revision)
        _check(self.starting in (None, revision))
        deadline = monotonic() + min(300, self.config.startup_timeout_seconds)
        first = None
        while True:
            status = load_recorded_status(self.config)
            if self.starting and self._live(status, revision):
                if self.owned is None:
                    self._verify_owner(status, bind=True)
                    if observed is not None:
                        observed(self.owned)
                _check(self.owned == status["instanceId"], "ROUTINE_SUPERVISOR_CHANGED")
            if self._healthy(status, revision):
                identity = status["instanceId"]
                _check(self.owned in (None, identity), "ROUTINE_SUPERVISOR_CHANGED")
                if self.starting is None or first == identity:
                    if self.owned is None:
                        self._verify_owner(status, bind=True)
                    else:
                        self._verify_owner(status)
                    self.starting = None
                    return
                first = identity
            else:
                first = None
            _check(
                self.starting is not None
                and monotonic() < deadline
                and status.get("emergencyStop") is not True,
                "ROUTINE_SERVICE_UNHEALTHY",
            )
            sleep(min(self.config.health_interval_seconds, 5))

    def stop(self, candidate, *, before_effect):
        _check(callable(before_effect), "ROUTINE_AUTHORITY_REQUIRED")
        self.task()
        record = load_recorded_status(self.config)
        revision = self.checkout.require_position(candidate.code.base_sha, candidate.revision)
        _check(
            self._live(record, revision) and self.owned == record["instanceId"],
            "ROUTINE_SUPERVISOR_CHANGED",
        )

        self._verify_owner(record)

        def authorize():
            before_effect()
            current = load_recorded_status(self.config)
            _check(
                self._live(current, revision) and current["instanceId"] == self.owned,
                "ROUTINE_SUPERVISOR_CHANGED",
            )

            self._verify_owner(current, inspect=False)

        result = cli.stop(
            self.config, expected_instance=record["instanceId"], before_effect=authorize
        )
        settled = load_recorded_status(self.config)
        _check(
            result["result"] == "stopped"
            and settled.get("ownership") == "not_running"
            and settled.get("supervisorState") == "stopped"
            and settled.get("instanceId") == self.owned,
            "ROUTINE_STOP_UNCONFIRMED",
        )
        self.stopped_owner = self.owned
        self.owned = self.supervisor = self.invocation = None
        self.starting = None

    def _require_stopped(self):
        record = load_recorded_status(self.config)
        _check(
            self.owned is None
            and self.stopped_owner
            and record.get("ownership") == "not_running"
            and record.get("instanceId") == self.stopped_owner
            and record.get("supervisorState") == "stopped",
            "ROUTINE_STOP_UNCONFIRMED",
        )

    def switch(self, candidate, revision, *, before_effect):
        _check(callable(before_effect), "ROUTINE_AUTHORITY_REQUIRED")
        with exclusive(self.config.lock_path):
            self._require_stopped()
            self.checkout.switch(candidate, revision, before_effect=before_effect)

    def start(self, revision, *, before_effect):
        _check(callable(before_effect), "ROUTINE_AUTHORITY_REQUIRED")
        self.files()
        self.checkout.require_position(revision)
        self._require_stopped()

        def authorize():
            self.startup()
            before_effect()
            self._require_stopped()

        self.invocation = self.task(start=True, before_effect=authorize)
        self.starting = revision
