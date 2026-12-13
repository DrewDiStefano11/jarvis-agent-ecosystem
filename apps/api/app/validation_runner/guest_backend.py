"""Deployment-only backend profile for a single protected Linux invocation group."""

import os
import re
import sys
from pathlib import Path

from pydantic import Field

from app.models.development_validation import Contract, Digest
from app.models.guest_observation import GuestCommandBinding
from app.models.validation_isolation import IsolationProvisioning
from app.validation_runner.catalog import describe_invocations
from app.validation_runner.guest_command import refuse, verify_binding
from app.validation_runner.guest_systemd import (
    DEFAULT_RESERVE,
    NativeSystemdControl,
    ProtectedGuestExecutor,
    invocation_unit,
    unit_arguments,
)
from app.validation_runner.isolation import provisioning_digest

ROOT = "/srv/jarvis/root"
SOURCE = "/srv/jarvis/source"
SPOOL = "/srv/jarvis/spool"
PYTHON = "/opt/jarvis/bin/python"


class BackendProfile(Contract):
    provisioning: IsolationProvisioning
    systemd_run_sha256: Digest
    systemctl_sha256: Digest
    python_sha256: Digest
    optical_device_number: int = Field(strict=True, ge=1)


class _BackendGate:
    """Deployment pins are independent of the command, optical bytes and model."""

    def __init__(self, profile, binding, guard, cleanup):
        self.profile = BackendProfile.model_validate(profile.model_dump(mode="json"))
        self.binding = GuestCommandBinding.model_validate(binding.model_dump(mode="json"))
        self.limits = self.profile.provisioning.limits
        if (
            self.profile.provisioning.backend != "hyper_v_vm"
            or self.limits.concurrency != 1
            or self.binding.gate not in {"backend_ruff", "backend_tests"}
            or not callable(guard)
            or not callable(cleanup)
        ):
            refuse()
        self.guard = guard
        self.cleanup = cleanup
        self.selected = None
        self.claimed = False
        self.units = {}

    def source(self, root, capsule, plan):
        self.guard()
        if (
            root != Path(SOURCE)
            or capsule.owner != self.binding.owner
            or capsule.execution_plan != plan
        ):
            refuse()
        verify_binding(self.binding, plan, capsule)
        selected = next(
            item for item in describe_invocations(plan) if item.gate == self.binding.gate
        )
        if (
            not selected.invocations
            or any(i.program != "python" for i in selected.invocations)
            or (self.selected is not None and self.selected != selected)
        ):
            refuse()
        self.selected = selected
        self.guard()

    def claim(self, owner, run_id, selected):
        # Called after the executor's persistent exclusive claim, never instead of it.
        self.guard()
        if (
            self.claimed
            or self.selected is None
            or self.selected != selected
            or owner != self.binding.owner
            or run_id != self.binding.command_run_id
        ):
            refuse()
        self.units = {
            invocation_unit(owner, run_id, selected, index): inv
            for index, inv in enumerate(selected.invocations)
        }
        if len(self.units) != len(selected.invocations):
            refuse()
        self.claimed = True
        self.guard()

    def cleanup_unit(self, unit):
        if not self.claimed or unit not in self.units:
            refuse()
        self.cleanup(self.binding, unit)

    def command(self, args):
        self.guard()
        if not self.claimed or type(args) is not tuple or not all(type(arg) is str for arg in args):
            refuse()
        units = [arg.removeprefix("--unit=") for arg in args if arg.startswith("--unit=")]
        timings = [
            arg.removeprefix("--property=RuntimeMaxSec=")
            for arg in args
            if arg.startswith("--property=RuntimeMaxSec=")
        ]
        if (
            len(units) != 1
            or units[0] not in self.units
            or len(timings) != 1
            or not re.fullmatch("[1-9][0-9]{0,3}", timings[0])
        ):
            refuse()
        unit = units[0]
        limit = int(timings[0])
        command = self.selected.command
        if limit > min(self.limits.wall_seconds, command.timeout_seconds):
            refuse()
        expected = unit_arguments(
            unit,
            self.units[unit],
            executable=PYTHON,
            rootfs=ROOT,
            source=SOURCE,
            stdout=f"{SPOOL}/{unit}/stdout",
            stderr=f"{SPOOL}/{unit}/stderr",
            memory_bytes=min(
                command.memory_limit_bytes, self.limits.memory_bytes - DEFAULT_RESERVE
            ),
            process_count=self.limits.process_count,
            cpu_count=self.limits.cpu_count,
            timeout_seconds=limit,
            disk_bytes=self.limits.disk_bytes,
        )
        if args != tuple(expected):
            refuse()
        self.guard()

    def executor(self):
        control = NativeSystemdControl(
            systemd_run="/usr/bin/systemd-run",
            systemd_run_digest=self.profile.systemd_run_sha256,
            systemctl="/usr/bin/systemctl",
            systemctl_digest=self.profile.systemctl_sha256,
            authority_check=self.guard,
            cleanup_authority_check=self.cleanup_unit,
            command_authority_check=self.command,
        )
        return ProtectedGuestExecutor(
            control,
            rootfs=ROOT,
            source_root=SOURCE,
            spool_root=SPOOL,
            programs={"python": (PYTHON, self.profile.python_sha256)},
            limits=self.limits,
            authority_check=self.guard,
            source_check=self.source,
            claim_execution=self.claim,
        )


def serve_backend_once(profile, *, authority_check, binding_check, cleanup_authority_check):
    """Called by the reviewed image with its own protected profile and authority providers."""
    from app.validation_runner.guest_service import _load, _serve_optical

    if sys.platform != "linux" or os.geteuid() != 0 or not sys.flags.isolated:
        refuse()
    authority_check()
    enrolled = _load()
    assignment = enrolled.assignment
    binding = assignment.binding

    def guard():
        authority_check()
        binding_check(binding)

    guard()
    gate = _BackendGate(profile, binding, guard, cleanup_authority_check)
    if provisioning_digest(gate.profile.provisioning) != assignment.provisioning_digest:
        refuse()
    return _serve_optical(
        enrolled,
        device_number=gate.profile.optical_device_number,
        executor=gate.executor(),
        authority_check=guard,
        binding_check=binding_check,
    )
