"""Read-only independent registration and startup measurement for the worker pipe."""

import json
import os
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from pathlib import Path
from time import time_ns
from types import SimpleNamespace

from app.operational_authorization import deny
from app.runtime_supervisor.config import SupervisorCoordination, _is_remote_windows_path
from app.runtime_supervisor.release_windows import _invocation
from app.runtime_supervisor.startup_integrity import (
    LAUNCH_ENVIRONMENT,
    _layout,
    startup_digest,
    verify_startup_wrapper,
)
from app.self_build.git_image import pinned_image
from app.self_build.git_namespace_watch import namespace_watch
from app.tool_execution.filesystem import open_directory
from app.validation_journal.worker_verification import UNAVAILABLE

# Separate from the limited owner's release/start path. No task control methods.
# The controller writes the enrollment once, then only the literal CHECK. Nothing
# from a worker, including its PID, ever enters the interpreter.
INSPECT = r"""
$ErrorActionPreference='Stop'
if ([Security.Principal.WindowsIdentity]::GetCurrent().User.Value -cne 'S-1-5-18') {exit 10}
$pin=ConvertFrom-Json -InputObject ([Console]::In.ReadLine())
$service=New-Object -ComObject Schedule.Service
$service.Connect()
$folder=$service.GetFolder('\')
$definition=$folder.GetTask($pin.name).Xml
$task=Get-ScheduledTask -TaskPath '\' -TaskName $pin.name
$xml=Export-ScheduledTask -InputObject $task
$bytes=[Text.Encoding]::UTF8.GetBytes($xml.Replace([string][char]13,''))
$hash=[BitConverter]::ToString([Security.Cryptography.SHA256]::Create().ComputeHash($bytes)).Replace('-','')
if ($folder.GetTask($pin.name).Xml -cne $definition -or $hash -ne $pin.hash -or $task.State -eq 'Disabled' -or $task.Principal.RunLevel -ne 'Limited') {exit 11}
$actions=@($task.Actions)
if ($actions.Count -ne 1 -or $actions[0].Execute -ne $pin.action -or [string]$actions[0].Arguments -cne $pin.arguments -or $actions[0].WorkingDirectory -ne $pin.checkout) {exit 12}
$principal=$task.Principal.UserId
if ($principal -notmatch '^S-1-') {
    $principal=[Security.Principal.NTAccount]::new($principal).Translate([Security.Principal.SecurityIdentifier]).Value
}
if ($principal -cne $pin.owner) {exit 13}
[Console]::Out.WriteLine('READY')
[Console]::Out.Flush()
while ([Console]::In.ReadLine() -ceq 'CHECK') {
    $registered=$folder.GetTask($pin.name)
    if (!$registered.Enabled -or $registered.Xml -cne $definition) {exit 14}
    $live=$registered.GetInstances(0)
    if ($live.Count -ne 1) {
        [Console]::Out.WriteLine('UNAVAILABLE')
    } else {
        $instance=$live.Item(1)
        $guid=[guid]$instance.InstanceGuid
        $engine=$instance.EnginePID
        if ($instance.State -ne 4 -or $engine -le 0 -or $folder.GetTask($pin.name).Xml -cne $definition) {exit 15}
        [Console]::Out.WriteLine($guid.ToString('N') + ' ' + $engine)
    }
    [Console]::Out.Flush()
}
"""


def _configuration(profile):
    """Derive the same fixed registry without loading user .env or operator credentials."""
    p = profile.worker_verification.startup
    for path in (
        p.repository,
        p.runtime_home,
        p.coordination_home,
        p.python_home,
        p.python_executable,
        p.node_executable,
        p.wrapper,
        profile.database,
    ):
        if not path.is_absolute() or ".." in path.parts or _is_remote_windows_path(path):
            deny(UNAVAILABLE)
    if (
        p.wrapper.suffix.lower() not in {".ps1", ".exe"}
        or not re.fullmatch(r"S-1-5-21-(?:[0-9]+-){3}[0-9]+", profile.database_owner)
        or set(p.environment) - LAUNCH_ENVIRONMENT
        or p.api_port == p.web_port
    ):
        deny(UNAVAILABLE)
    return SimpleNamespace(
        repository=p.repository,
        api_directory=p.repository / "apps/api",
        web_directory=p.repository / "apps/web",
        api_host="127.0.0.1",
        api_port=p.api_port,
        api_url=f"http://127.0.0.1:{p.api_port}",
        web_host="127.0.0.1",
        web_port=p.web_port,
        web_url=f"http://127.0.0.1:{p.web_port}",
        runtime_home=p.runtime_home,
        coordination_home=p.coordination_home,
        database_path=profile.database,
        python_executable=p.python_executable,
        node_executable=p.node_executable,
        worker_enabled=True,
        environment={
            **p.environment,
            "JARVIS_OPERATING_VERIFIER_TRUST_JSON": profile.operating_verifier_trust.model_dump_json(),
        },
    )


@contextmanager
def _reader(profile, config):
    p = profile.worker_verification.startup
    system = Path(os.environ["SystemRoot"])
    shell = system / "System32/WindowsPowerShell/v1.0/powershell.exe"
    script = p.wrapper.suffix.lower() == ".ps1"
    registration = dict(
        name=SupervisorCoordination(config.repository, config.coordination_home).task_name,
        hash=p.task_sha256,
        owner=profile.database_owner,
        action=str(shell if script else p.wrapper),
        arguments=f'-NoProfile -NonInteractive -File "{p.wrapper}"' if script else "",
        checkout=str(config.repository),
    )
    with (
        pinned_image(shell, profile.operating_verifier_trust.powershell_sha256) as launch,
        ThreadPoolExecutor(max_workers=1) as io,
        subprocess.Popen(
            [str(shell), "-NoProfile", "-NoLogo", "-NonInteractive", "-Command", INSPECT],
            **launch,
            creationflags=subprocess.CREATE_NO_WINDOW,
            cwd=system,
            env={
                "SystemRoot": str(system),
                "WINDIR": str(system),
                "PATH": str(system / "System32"),
                "PSModulePath": str(shell.parent / "Modules"),
            },
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        ) as proc,
    ):

        def line(value):
            proc.stdin.write(value + b"\r\n")
            proc.stdin.flush()
            return proc.stdout.readline(64)

        def read():
            if proc.poll() is not None:
                raise subprocess.SubprocessError("task reader exited")
            try:
                return _invocation(io.submit(line, b"CHECK").result(timeout=1))
            except TimeoutError:
                # Never accept a delayed reply to a previous challenge.
                raise subprocess.TimeoutExpired("task readback", 1) from None

        try:
            ready = io.submit(line, json.dumps(registration, ensure_ascii=True).encode("ascii"))
            if ready.result(timeout=30) != b"READY\r\n":
                deny(UNAVAILABLE)
            yield read
        finally:
            if proc.poll() is None:
                proc.kill()


@contextmanager
def measured_task(profile):
    if os.name != "nt":
        deny(UNAVAILABLE)
    config = _configuration(profile)
    pins = profile.worker_verification.startup
    owner = profile.database_owner
    with ExitStack() as stack:
        stack.enter_context(pinned_image(pins.wrapper, pins.wrapper_sha256))
        stack.enter_context(pinned_image(profile.git_executable, profile.git_sha256))
        verify_startup_wrapper(pins.wrapper, pins.wrapper_sha256, owner)
        watches = []
        for root in _layout(config, pins.python_home):
            for parent in reversed(root.parents):
                open_directory(stack, parent, internal=True)
            watches.append(stack.enter_context(namespace_watch(root, include_writes=True)))
        if startup_digest(config, pins.python_home, owner) != pins.startup_sha256:
            deny(UNAVAILABLE)
        read = stack.enter_context(_reader(profile, config))

        def inspect():
            result = read()
            for check in watches:
                check()
            return result

        # An existing process could have loaded bytes from before the measurement.
        yield inspect, time_ns() // 100 + 116444736000000000
