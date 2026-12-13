"""Protected Linux Hyper-V guest service manager execution and kernel telemetry.

Candidate code runs as a dynamic UID in a separate root/mount/network namespace.
The root service reads systemd/cgroup observations independently of stdout. This
module is not deployed or registered and emits no authenticated host receipts.
It is never an alternative to the required Hyper-V VM/acceptance boundary.
"""

import base64
import json
import os
import re
import select
import sys
from contextlib import ExitStack
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from threading import Event, Lock, Thread
from time import monotonic

from app.core.errors import DomainError
from app.development_validation.planner import digest
from app.self_build.git_image import pinned_image
from app.self_build.git_process import limited_process
from app.tool_execution.filesystem import open_directory, open_file, read_bytes
from app.validation_runner.catalog import describe_invocations
from app.validation_runner.isolation import verify_capsule
from app.validation_runner.source_transfer import verify_linux_guest_source

UNIT = re.compile(r"jarvis-validation-[a-f0-9]{32}\.service")
SHOW_FIELDS = (
    "LoadState",
    "ActiveState",
    "SubState",
    "InvocationID",
    "ExecMainPID",
    "ExecMainCode",
    "ExecMainStatus",
    "ExecMainStartTimestampMonotonic",
    "ExecMainExitTimestampMonotonic",
    "Slice",
    "Result",
    "DynamicUser",
    "NoNewPrivileges",
    "PrivateNetwork",
    "PrivateDevices",
    "ProtectControlGroups",
    "RootDirectory",
    "RemainAfterExit",
    "User",
)


def refuse():
    raise DomainError(
        "GUEST_MEASUREMENT_UNAVAILABLE", "Protected guest execution requires reconciliation.", 409
    ) from None


def guest_path(value):
    if type(value) is not str or not re.fullmatch(r"/(?:[A-Za-z0-9_.-]+/)*[A-Za-z0-9_.-]+", value):
        refuse()
    if any(part in {".", ".."} for part in value.split("/")):
        refuse()
    return value


class _OutputBudget:
    def __init__(self, limit):
        self.remaining = limit

    def consume(self, content):
        if len(content) > self.remaining:
            refuse()
        self.remaining -= len(content)


class NativeSystemdControl:
    def __init__(
        self,
        *,
        systemd_run,
        systemd_run_digest,
        systemctl,
        systemctl_digest,
        authority_check,
        cleanup_authority_check,
        command_authority_check,
    ):
        self.programs = {
            "run": (Path(systemd_run), systemd_run_digest),
            "ctl": (Path(systemctl), systemctl_digest),
        }
        if any(not path.is_absolute() for path, _ in self.programs.values()):
            refuse()
        self.guard = authority_check
        self.cleanup_guard = cleanup_authority_check
        self.command_guard = command_authority_check

    def invoke(
        self,
        program,
        arguments,
        *,
        expected_return_codes=(0,),
        maintenance_unit=None,
        execution_deadline=None,
    ):
        if sys.platform != "linux" or os.geteuid() != 0:
            refuse()
        if program == "ctl":
            if maintenance_unit is None and not (
                len(arguments) == 4
                and arguments[:2] == ["--no-pager", "show"]
                and UNIT.fullmatch(arguments[2])
                and arguments[3] == "--property=" + ",".join(SHOW_FIELDS)
            ):
                refuse()
        elif program != "run" or maintenance_unit is not None:
            refuse()
        guard = self.guard
        process_started = False
        if maintenance_unit is not None:
            if (
                program != "ctl"
                or arguments != ["stop", maintenance_unit]
                or not UNIT.fullmatch(maintenance_unit)
            ):
                refuse()

            def guard():
                self.cleanup_guard(maintenance_unit)
        elif program == "run":
            runtimes = [
                value for value in arguments if value.startswith("--property=RuntimeMaxSec=")
            ]
            if len(runtimes) != 1 or not re.fullmatch(
                r"--property=RuntimeMaxSec=[1-9][0-9]{0,3}", runtimes[0]
            ):
                refuse()
            kernel_seconds = int(runtimes[0].split("=", 2)[2])
            if kernel_seconds > 3600:
                refuse()

            def budget():
                if (
                    type(execution_deadline) not in (int, float)
                    or not 0 < execution_deadline - monotonic() <= 3600
                ):
                    refuse()
                if not process_started and kernel_seconds > execution_deadline - monotonic():
                    refuse()  # Do not start a stale kernel timeout after setup delay.

            def guard():
                budget()
                self.guard()
                # Must compare the exact generated command against the original
                # authenticated host request; no model-selected root CLI exists.
                self.command_guard(tuple(arguments))
                budget()

        guard()
        path, image_digest = self.programs[program]
        env = {
            "PATH": "/usr/bin:/bin",
            "LANG": "C",
            "LC_ALL": "C",
            "SYSTEMD_PAGER": "cat",
            "SYSTEMD_COLORS": "0",
            "DBUS_SYSTEM_BUS_ADDRESS": "unix:path=/run/dbus/system_bus_socket",
        }
        chunks, count, error, lock = [], [0], Event(), Lock()

        def drain(pipe, retain):
            try:
                while chunk := pipe.read(4096):
                    with lock:
                        count[0] += len(chunk)
                        if count[0] > 65536:
                            error.set()
                            return
                        if retain:
                            chunks.append(chunk)
            except OSError:
                error.set()

        with pinned_image(path, image_digest) as launch:
            with limited_process(
                [str(path), *arguments], cwd="/", env=env, authority_check=guard, launch=launch
            ) as process:
                process_started = True
                threads = [
                    Thread(target=drain, args=(pipe, retain), daemon=True)
                    for pipe, retain in ((process.stdout, True), (process.stderr, False))
                ]
                for thread in threads:
                    thread.start()
                deadline = monotonic() + 10
                while process.poll() is None:
                    guard()
                    if error.is_set() or monotonic() > deadline:
                        refuse()
                    error.wait(0.05)
                for thread in threads:
                    thread.join(1)
                if (
                    process.returncode not in expected_return_codes
                    or error.is_set()
                    or any(t.is_alive() for t in threads)
                ):
                    refuse()
                guard()
                return b"".join(chunks)

    def show(self, unit):
        if not UNIT.fullmatch(unit):
            refuse()
        raw = self.invoke(
            "ctl",
            ["--no-pager", "show", unit, "--property=" + ",".join(SHOW_FIELDS)],
            expected_return_codes=(0, 4),
        )
        fields = {}
        for line in raw.decode("utf-8", errors="strict").splitlines():
            name, separator, value = line.partition("=")
            if not separator or name not in SHOW_FIELDS or name in fields:
                refuse()
            fields[name] = value
        if fields.get("LoadState") == "not-found":
            return {"LoadState": "not-found"}
        if fields.keys() != set(SHOW_FIELDS):
            refuse()
        return fields

    def stop(self, unit):
        if not UNIT.fullmatch(unit):
            refuse()
        self.invoke("ctl", ["stop", unit], maintenance_unit=unit)


def unit_user(unit: str) -> str:
    """Keep all 128 identity bits within systemd's strict 31-byte login limit."""
    if not UNIT.fullmatch(unit):
        refuse()
    token = unit.removeprefix("jarvis-validation-").removesuffix(".service")
    encoded = base64.b32encode(bytes.fromhex(token)).decode("ascii").rstrip("=")
    return "jv-" + encoded.lower()


def unit_slice(unit: str) -> str:
    """Top-level, invocation-specific accounting retained after service exit."""
    if not UNIT.fullmatch(unit):
        refuse()
    return "jv" + unit.removeprefix("jarvis-validation-").removesuffix(".service") + ".slice"


DEFAULT_RESERVE = 1073741824


def invocation_unit(owner, command_run_id, selected, index):
    token = digest(
        [owner.model_dump(mode="json"), command_run_id, selected.invocation_digest, index]
    )[:32]
    return "jarvis-validation-" + token + ".service"


def accounting_units(owner, command_run_id, selected, limits):
    """Generate only root-owned configuration for the trusted service image."""
    from app.models.validation_isolation import IsolationLimits

    limits = IsolationLimits.model_validate(limits.model_dump(mode="json"))
    if limits.concurrency != 1 or not selected.invocations:
        refuse()
    memory = min(selected.command.memory_limit_bytes, limits.memory_bytes - DEFAULT_RESERVE)
    files = {}
    for index in range(len(selected.invocations)):
        name = unit_slice(invocation_unit(owner, command_run_id, selected, index))
        if name in files:
            refuse()
        files[name] = (
            "[Unit]\nDescription=Jarvis single invocation accounting\n"
            "[Slice]\nCPUAccounting=yes\nMemoryAccounting=yes\nTasksAccounting=yes\n"
            f"CPUQuota={limits.cpu_count * 100}%\nMemoryMax={memory}\nTasksMax={limits.process_count}\n"
        ).encode("ascii")
    required = " ".join(sorted(files))
    files["jarvis-validation.service.d/10-assignment.conf"] = (
        f"[Unit]\nRequires={required}\nAfter={required}\n"
        "[Service]\nRestart=no\n"
        "LoadCredential=assignment.json:/etc/jarvis-validation/assignment.json\n"
        "LoadCredential=command.key:/etc/jarvis-validation/command.key\n"
        "LoadCredential=observation.key:/etc/jarvis-validation/observation.key\n"
        "LoadCredential=boot.key:/etc/jarvis-validation/boot.key\n"
    ).encode("ascii")
    return files


OFFICE_ASSETS = ("/srv/jarvis/office", "/workspace/apps/web/public/assets/office")


def unit_arguments(
    unit,
    invocation,
    *,
    executable,
    rootfs,
    source,
    stdout,
    stderr,
    memory_bytes,
    process_count,
    cpu_count,
    timeout_seconds,
    disk_bytes,
    output_paths=(),
    dependencies=(),
):
    """Fixed security properties; no request-selected property/command passthrough."""
    if not UNIT.fullmatch(unit):
        refuse()
    for path in (executable, rootfs, source, stdout, stderr):
        guest_path(path)
    if not (
        type(memory_bytes) is int
        and 1 <= memory_bytes <= 8589934592
        and type(process_count) is int
        and 1 <= process_count <= 256
        and type(cpu_count) is int
        and 1 <= cpu_count <= 4
        and type(timeout_seconds) is int
        and 1 <= timeout_seconds <= 3600
        and type(disk_bytes) is int
        and 1 <= disk_bytes <= 68719476736
    ):
        refuse()
    if len(output_paths) > 8 or len(dependencies) > 4:
        refuse()
    cwd = "/workspace" + (
        "" if invocation.working_directory == "." else "/" + invocation.working_directory
    )
    guest_path(cwd)
    writable = []
    for relative in output_paths:
        from app.development_validation.planner import ignored_output
        from app.models.development_validation import checked_path

        checked_path(relative)
        if relative in {"apps/web/node_modules/.vite-temp", "apps/web/node_modules/.vite"}:
            if invocation.program != "pnpm" or invocation.arguments not in (("test",), ("build",)):
                refuse()
            if relative.endswith("/.vite") and invocation.arguments != ("test",):
                refuse()
        if relative not in {
            ".local",
            ".pytest_cache",
            "apps/api/.pytest_cache",
            "apps/web/dist",
            "apps/web/node_modules/.tmp",
            "apps/web/node_modules/.vite-temp",
            "apps/web/node_modules/.vite",
        } or not ignored_output(relative + "/__jarvis_output__"):
            refuse()
        writable.append("/workspace/" + relative)
    readonly = [source + ":/workspace"]
    # The build can read preverified artwork only from the fixed image location.
    artwork = (
        invocation.program == "pnpm"
        and invocation.arguments == ("build",)
        and len(dependencies) == 2
        and dependencies[1] == OFFICE_ASSETS
    )
    for source_path, destination in dependencies:
        guest_path(source_path)
        guest_path(destination)
        if destination != "/workspace/apps/web/node_modules" and not (
            artwork and len(readonly) == 2 and (source_path, destination) == OFFICE_ASSETS
        ):
            refuse()
        readonly.append(source_path + ":" + destination)
    quota = max(1, disk_bytes // (len(writable) + 1))
    temporary = [
        f"{path}:rw,nosuid,nodev,mode=1777,size={quota}" for path in ("/scratch", *writable)
    ]
    properties = {
        "User": unit_user(unit),
        "DynamicUser": "yes",
        "NoNewPrivileges": "yes",
        "CapabilityBoundingSet": "",
        "AmbientCapabilities": "",
        "PrivateNetwork": "yes",
        "PrivateDevices": "yes",
        "ProtectSystem": "strict",
        "ProtectHome": "yes",
        "ProtectControlGroups": "yes",
        "ProtectKernelTunables": "yes",
        "ProtectKernelModules": "yes",
        "ProtectClock": "yes",
        "ProtectProc": "invisible",
        "ProcSubset": "pid",
        "RestrictSUIDSGID": "yes",
        "RestrictNamespaces": "yes",
        "SystemCallArchitectures": "native",
        "RestrictAddressFamilies": "AF_UNIX AF_INET AF_INET6",
        "RootDirectory": rootfs,
        "BindReadOnlyPaths": " ".join(readonly),
        "TemporaryFileSystem": " ".join(temporary),
        "StandardInput": "null",
        "StandardOutput": "file:" + stdout,
        "StandardError": "file:" + stderr,
        "CPUAccounting": "yes",
        "MemoryAccounting": "yes",
        "TasksAccounting": "yes",
        "MemoryMax": str(memory_bytes),
        "TasksMax": str(process_count),
        "CPUQuota": str(cpu_count * 100) + "%",
        "RuntimeMaxSec": str(timeout_seconds),
        "Restart": "no",
        "KillMode": "control-group",
        "KillSignal": "SIGKILL",
        "TimeoutStopSec": "1",
    }
    args = [
        "--slice=" + unit_slice(unit),
        "--property=InaccessiblePaths=/tmp /var/tmp",
        "--no-block",
        "--remain-after-exit",
        "--service-type=exec",
        "--expand-environment=no",
        "--unit=" + unit,
        "--working-directory=" + cwd,
    ]
    args += ["--property=" + key + "=" + value for key, value in properties.items()]
    env = {
        "PATH": "/opt/jarvis/bin:/usr/bin:/bin",
        "HOME": "/scratch",
        "TMPDIR": "/scratch",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONNOUSERSITE": "1",
        **dict(invocation.environment),
    }
    if invocation.program == "pnpm":
        # The sealed image supplies dependencies. pnpm 11 otherwise runs an
        # implicit install in the immutable source directory before scripts.
        if len(readonly) != (3 if artwork else 2):
            refuse()
        env["pnpm_config_verify_deps_before_run"] = "false"
        env["pnpm_config_offline"] = "true"
    args += ["--setenv=" + key + "=" + value for key, value in env.items()]
    # systemd expands percent specifiers separately from environment expansion.
    # Doubling them preserves literal catalog arguments containing percent signs.
    return [*args, "--", executable, *(value.replace("%", "%%") for value in invocation.arguments)]


def kernel_cgroup_metrics(unit, *, memory_bytes, process_count, cpu_count):
    """Read native cgroup-v2 state outside the candidate namespace, through FDs."""
    if not UNIT.fullmatch(unit):
        refuse()
    root = Path("/sys/fs/cgroup") / unit_slice(unit)
    with ExitStack() as stack:
        parent = None
        for path in (*reversed(root.parents), root):
            parent = open_directory(
                stack, path, parent=parent, leaf=path.name if parent else None, internal=True
            )

        identity = os.fstat(parent.fd)

        def read(name):
            with open_file(parent, name, os.O_RDONLY, internal=True) as fd:
                return read_bytes(fd, 4096).decode("ascii", errors="strict").strip()

        def number(value):
            if not re.fullmatch(r"[0-9]{1,20}", value):
                refuse()
            return int(value)

        def pairs(value):
            result = {}
            for line in value.splitlines():
                name, separator, count = line.partition(" ")
                if not separator or name in result:
                    refuse()
                result[name] = number(count)
            return result

        actual_memory, actual_pids = number(read("memory.max")), number(read("pids.max"))
        quota, period = [number(value) for value in read("cpu.max").split()]
        if (
            actual_memory > memory_bytes
            or actual_pids > process_count
            or not period
            or quota > period * cpu_count
        ):
            refuse()
        cpu = pairs(read("cpu.stat"))
        events = pairs(read("cgroup.events"))
        memory_events = pairs(read("memory.events"))
        pid_events = pairs(read("pids.events"))
        return (identity.st_dev, identity.st_ino), {
            "cpu_time_ms": number(str(cpu["usage_usec"])) // 1000,
            "peak_memory_bytes": number(read("memory.peak")),
            "populated": events["populated"],
            "oom_kill": memory_events["oom_kill"],
            "process_limit_events": pid_events["max"],
        }


def _persist_execution_claim(directory, name, content, guard):
    """Exclusive native file + parent fsync. Existing/partial records never resume."""
    if (
        directory.fd is None
        or not re.fullmatch(r"\.jarvis-command-[a-f0-9]{64}", name)
        or type(content) is not bytes
        or not 1 <= len(content) <= 8192
    ):
        refuse()
    guard()
    try:
        with open_file(directory, name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, internal=True) as fd:
            remaining = memoryview(content)
            while remaining:
                guard()
                count = os.write(fd, remaining)
                if count <= 0:
                    refuse()
                remaining = remaining[count:]
            guard()
            os.fsync(fd)
            guard()
            os.fsync(directory.fd)
            guard()
    except OSError:
        # Never unlink an uncertain claim, including disk/sync/acknowledgment loss.
        refuse()


def claim_execution_once(spool, owner, command_run_id, selected, *, authority_check):
    """Concrete guest-local replay fence, not an approval or execution receipt."""
    from app.models.validation_journal import JournalOwner
    from app.models.validation_runner import GateInvocation

    if sys.platform != "linux" or os.geteuid() != 0:
        refuse()
    authority_check()
    try:
        owner = JournalOwner.model_validate(owner.model_dump(mode="json"))
        selected = GateInvocation.model_validate(selected.model_dump(mode="json"))
        if (
            type(command_run_id) is not str
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,119}", command_run_id)
            or selected.gate == "repository_integrity"
            or selected.gate != selected.command.gate
            or digest(selected.model_dump(mode="json", exclude={"invocation_digest"}))
            != selected.invocation_digest
        ):
            refuse()
        spool = Path(spool)
        guest_path(str(spool))
        if not spool.is_absolute() or spool == Path("/"):
            refuse()
        # Filename excludes mutable plan/gate/boot so none can hide a prior claim.
        identity = {"owner": owner.model_dump(mode="json"), "command_run_id": command_run_id}
        name = ".jarvis-command-" + digest(identity)
        content = json.dumps(
            {
                "version": "1.0",
                "state": "claimed",
                **identity,
                "execution_plan_hash": selected.execution_plan_hash,
                "invocation_digest": selected.invocation_digest,
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
        with ExitStack() as stack:
            parent = None
            for path in (*reversed(spool.parents), spool):
                parent = open_directory(
                    stack, path, parent=parent, leaf=path.name if parent else None, internal=True
                )
                info = os.fstat(parent.fd)
                if info.st_uid != 0 or info.st_mode & 0o022:
                    refuse()
            _persist_execution_claim(parent, name, content, authority_check)
    except (OSError, ValueError, TypeError, AttributeError):
        refuse()


def execution_budget_deadline(execution_deadline, maximum_seconds):
    """A signed UTC bound becomes a conservative monotonic whole-command cap."""
    start = monotonic()
    try:
        if (
            execution_deadline is None
            or execution_deadline.tzinfo is None
            or execution_deadline.utcoffset() is None
        ):
            refuse()
        remaining = (execution_deadline - datetime.now(UTC)).total_seconds()
        if (
            not 0 < remaining <= 3600
            or type(maximum_seconds) is not int
            or not 1 <= maximum_seconds <= 3600
        ):
            refuse()
        return start + min(remaining, maximum_seconds)
    except (TypeError, AttributeError, ValueError):
        refuse()


def verify_frontend_inputs(capsule, pins):
    """Compare the authenticated source inventory to independent image build pins."""
    names = ("apps/web/package.json", "apps/web/pnpm-lock.yaml")
    files = {item.path: item.content_digest for item in capsule.files}
    if (
        not isinstance(pins, tuple)
        or len(pins) != 2
        or any(not isinstance(pin, str) or not re.fullmatch("[0-9a-f]{64}", pin) for pin in pins)
        or tuple(files.get(name) for name in names) != pins
        or any(
            prefix + config in files
            for prefix in ("", "apps/", "apps/web/")
            for config in (
                ".npmrc",
                "pnpm-workspace.yaml",
                "pnpm-workspace.yml",
                ".pnpmfile.cjs",
                ".pnpmfile.mjs",
            )
        )
    ):
        refuse()


class ProtectedGuestExecutor:
    def __init__(
        self,
        control,
        *,
        rootfs,
        source_root,
        spool_root,
        programs,
        limits,
        authority_check,
        source_check,
        claim_execution,
        output_paths=(),
        dependencies=(),
        frontend_inputs=None,
        reserve_guest_memory_bytes=DEFAULT_RESERVE,
    ):
        self.control = control
        self.rootfs, self.source, self.spool = map(Path, (rootfs, source_root, spool_root))
        self.programs, self.limits = programs, limits
        self.guard, self.source_check, self.claim = authority_check, source_check, claim_execution
        self.output_paths, self.dependencies = output_paths, dependencies
        self.frontend_inputs = frontend_inputs
        from app.models.validation_isolation import IsolationLimits

        self.limits = IsolationLimits.model_validate(limits.model_dump(mode="json"))
        if (
            type(reserve_guest_memory_bytes) is not int
            or not 1 <= reserve_guest_memory_bytes < self.limits.memory_bytes
        ):
            refuse()
        self.command_memory = self.limits.memory_bytes - reserve_guest_memory_bytes

    def execute_authenticated(
        self,
        plan,
        capsule,
        owner,
        command_run_id,
        gate,
        *,
        binding,
        key_id,
        key_provider,
        binding_check,
        execution_deadline=None,
    ):
        from app.models.guest_observation import GuestCommandBinding
        from app.validation_runner.guest_evidence import seal_observations

        expected = GuestCommandBinding.model_validate(binding)
        selected = next((item for item in describe_invocations(plan) if item.gate == gate), None)
        if (
            selected is None
            or gate == "repository_integrity"
            or expected.owner != owner
            or expected.capsule_digest != capsule.capsule_digest
            or expected.execution_plan_hash != plan.execution_plan_hash
            or expected.command_run_id != command_run_id
            or expected.gate != gate
            or expected.invocation_digest != selected.invocation_digest
        ):
            refuse()

        def guard():
            self.guard()
            # Protected enrollment/boot/channel and original host command only.
            # This guard must not accept candidate-supplied enrollment assertions.
            binding_check(expected)

        guard()
        execution_budget_deadline(execution_deadline, selected.command.timeout_seconds)
        measured = self.execute(
            plan, capsule, owner, command_run_id, gate, execution_deadline=execution_deadline
        )
        guard()
        return seal_observations(
            expected,
            measured["observations"],
            key_id=key_id,
            key_provider=key_provider,
            authority_check=guard,
        )

    def execute(self, plan, capsule, owner, command_run_id, gate, *, execution_deadline=None):
        if sys.platform != "linux" or os.geteuid() != 0:
            refuse()
        # This guard must authenticate the real guest/boot/enrollment and current
        # host-issued command/lease. A guest-provided boolean is not sufficient.
        self.guard()
        roots = (self.rootfs, self.source, self.spool)
        for root in roots:
            guest_path(str(root))
        if any(a == b or a.is_relative_to(b) for a in roots for b in roots if a is not b):
            refuse()
        verify_capsule(
            capsule,
            plan,
            owner=owner,
            journal_digest=capsule.journal_digest,
            native_inventory_digest=capsule.inventory_digest,
        )
        groups = describe_invocations(plan)
        selected = next((item for item in groups if item.gate == gate), None)
        if selected is None or gate == "repository_integrity":
            refuse()  # Host-native source integrity needs its separate trusted gate.
        if gate.startswith("frontend_"):
            verify_frontend_inputs(capsule, self.frontend_inputs)
        maximum = min(self.limits.wall_seconds, selected.command.timeout_seconds)
        deadline = execution_budget_deadline(execution_deadline, maximum)

        def execution_guard():
            self.guard()
            if monotonic() >= deadline or datetime.now(UTC) >= execution_deadline:
                refuse()

        verify_linux_guest_source(self.source, capsule, authority_check=execution_guard)
        self.source_check(self.source, capsule, plan)
        execution_guard()
        claim_execution_once(
            self.spool, owner, command_run_id, selected, authority_check=execution_guard
        )
        execution_guard()
        self.claim(owner, command_run_id, selected)
        execution_guard()
        observations = []
        deadline = min(deadline, execution_budget_deadline(execution_deadline, maximum))
        # Both pipes and every invocation share this command/run budget.
        output = _OutputBudget(min(self.limits.output_bytes, selected.command.output_limit_bytes))
        for index, invocation in enumerate(selected.invocations):
            execution_guard()
            unit = invocation_unit(owner, command_run_id, selected, index)
            observations.append(self._run(unit, invocation, selected.command, deadline, output))
        verify_linux_guest_source(self.source, capsule, authority_check=execution_guard)
        self.source_check(self.source, capsule, plan)
        execution_guard()
        # These are native observations only. The separately authenticated host
        # collector must verify provenance before creating any qualifying receipt.
        return {
            "capsule_digest": capsule.capsule_digest,
            "execution_plan_hash": plan.execution_plan_hash,
            "invocation_digest": selected.invocation_digest,
            "observations": tuple(observations),
            "outcome": "unmeasured",
            "execution_authorized": False,
        }

    def _run(self, unit, invocation, command, deadline, output):
        program = self.programs.get(invocation.program)
        if type(program) is not tuple or len(program) != 2:
            refuse()
        executable, executable_digest = program
        guest_path(executable)
        import pwd

        try:
            pwd.getpwnam(unit_user(unit))
        except KeyError:
            pass
        else:
            refuse()  # A preexisting static user must never replace the dynamic UID.
        with ExitStack() as stack:
            physical = self.rootfs / executable.removeprefix("/")
            ancestor = None
            for path in (*reversed(physical.parent.parents), physical.parent):
                ancestor = open_directory(
                    stack,
                    path,
                    parent=ancestor,
                    leaf=path.name if ancestor else None,
                    internal=True,
                )
                info = os.stat(path, follow_symlinks=False)
                if info.st_uid != 0 or info.st_mode & 0o022:
                    refuse()
            with open_file(ancestor, physical.name, os.O_RDONLY, internal=True) as fd:
                info = os.fstat(fd)
                if info.st_uid != 0 or info.st_mode & 0o022 or not info.st_mode & 0o001:
                    refuse()
                if sha256(read_bytes(fd, 67108864)).hexdigest() != executable_digest:
                    refuse()
            for path in (*reversed(self.spool.parents), self.spool):
                open_directory(stack, path, internal=True)
                info = os.stat(path, follow_symlinks=False)
                if info.st_uid != 0 or info.st_mode & 0o022:
                    refuse()
            spool = self.spool / unit
            os.mkdir(spool, mode=0o700)  # Existing claim/artifacts never get reused.
            pipes, keepers, hashes, retained = [], [], [sha256(), sha256()], 0
            for name in ("stdout", "stderr"):
                path = spool / name
                os.mkfifo(path, mode=0o600)
                fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
                stack.callback(os.close, fd)
                pipes.append(fd)
                keepers.append(os.open(path, os.O_WRONLY | os.O_NONBLOCK | os.O_NOFOLLOW))

            def close_keeper(fd):
                if fd in keepers:
                    keepers.remove(fd)
                    os.close(fd)

            for fd in keepers:
                stack.callback(close_keeper, fd)
            # Leave dispatch slack; native launch guard independently refuses
            # any longer delay instead of starting a stale kernel runtime bound.
            remaining = int(deadline - monotonic()) - 1
            if remaining < 1:
                refuse()
            args = unit_arguments(
                unit,
                invocation,
                executable=executable,
                rootfs=str(self.rootfs),
                source=str(self.source),
                stdout=str(spool / "stdout"),
                stderr=str(spool / "stderr"),
                memory_bytes=min(command.memory_limit_bytes, self.command_memory),
                process_count=self.limits.process_count,
                cpu_count=self.limits.cpu_count,
                timeout_seconds=remaining,
                disk_bytes=self.limits.disk_bytes,
                output_paths=self.output_paths,
                dependencies=self.dependencies,
            )
            if self.control.show(unit)["LoadState"] != "not-found":
                refuse()

            def read_accounting():
                return kernel_cgroup_metrics(
                    unit,
                    memory_bytes=min(command.memory_limit_bytes, self.command_memory),
                    process_count=self.limits.process_count,
                    cpu_count=self.limits.cpu_count,
                )

            # Only a fresh, preprovisioned slice may own this invocation.
            original, baseline = read_accounting()
            if any(baseline.values()):
                refuse()
            launched = False
            try:
                self.guard()
                launched = True  # Even lost launch acknowledgments need native stop/reconciliation.
                self.control.invoke("run", args, execution_deadline=deadline)
                eof = set()
                while True:
                    self.guard()
                    if monotonic() > deadline:
                        refuse()
                    ready, _, _ = select.select([fd for fd in pipes if fd not in eof], [], [], 0.05)
                    for fd in ready:
                        content = os.read(fd, 65536)
                        if not content:
                            eof.add(fd)
                        else:
                            output.consume(content)
                            retained += len(content)
                            hashes[pipes.index(fd)].update(content)
                    data = self.control.show(unit)
                    if data["ExecMainExitTimestampMonotonic"] not in {"", "0"}:
                        final, metrics = read_accounting()
                        if (
                            data["Slice"] != unit_slice(unit)
                            or original != final
                            or metrics["populated"] != 0
                            or metrics["peak_memory_bytes"] <= 0
                        ):
                            refuse()
                        if any(
                            data[key] != "yes"
                            for key in (
                                "DynamicUser",
                                "NoNewPrivileges",
                                "PrivateNetwork",
                                "PrivateDevices",
                                "ProtectControlGroups",
                                "RemainAfterExit",
                            )
                        ) or data["RootDirectory"] != str(self.rootfs):
                            refuse()
                        if data["User"] != unit_user(unit):
                            refuse()
                        if (
                            not re.fullmatch("[a-f0-9]{32}", data["InvocationID"])
                            or not data["ExecMainPID"].isdigit()
                            or int(data["ExecMainPID"]) <= 0
                        ):
                            refuse()
                        # The service cgroup may already be gone. The owned slice
                        # retains the kernel counters independently of stdout.
                        self.control.stop(unit)
                        launched = False
                        # Manager-held FIFO writers close when the unit is freed.
                        for keeper in tuple(keepers):
                            close_keeper(keeper)
                        break
                while len(eof) < len(pipes):
                    self.guard()
                    if monotonic() > deadline:
                        refuse()
                    ready, _, _ = select.select([fd for fd in pipes if fd not in eof], [], [], 0.05)
                    for fd in ready:
                        content = os.read(fd, 65536)
                        if not content:
                            eof.add(fd)
                        else:
                            output.consume(content)
                            retained += len(content)
                            hashes[pipes.index(fd)].update(content)
                return {
                    "unit": unit,
                    "invocation_id": data["InvocationID"],
                    "pid": int(data["ExecMainPID"]),
                    "exit_code": int(data["ExecMainStatus"])
                    if data["ExecMainCode"] == "1"
                    else None,
                    "native_result": data["Result"],
                    **metrics,
                    "stdout_digest": hashes[0].hexdigest(),
                    "stderr_digest": hashes[1].hexdigest(),
                    "output_bytes": retained,
                }
            finally:
                if launched:
                    # Protected supervisor cleanup authority must survive execution
                    # revocation. If it cannot stop, the host must stop the VM and
                    # keep its capacity quarantined. No fabricated success returns.
                    self.control.stop(unit)
