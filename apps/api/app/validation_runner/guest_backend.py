"""Deployment-only validation profiles for a single protected Linux invocation group."""

import os
import re
import sys
from pathlib import Path

from pydantic import Field

from app.development_validation.planner import FRONTEND
from app.models.development_validation import Contract, Digest
from app.models.guest_observation import GuestCommandBinding
from app.models.validation_isolation import IsolationProvisioning
from app.validation_runner.catalog import describe_invocations
from app.validation_runner.guest_command import refuse, verify_binding
from app.validation_runner.guest_systemd import (
    DEFAULT_RESERVE,
    OFFICE_ASSETS,
    NativeSystemdControl,
    ProtectedGuestExecutor,
    invocation_unit,
    unit_arguments,
    verify_frontend_inputs,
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


class PublicationProfile(BackendProfile):
    """Pinned separately by the protected image, never inferred from a command."""

    pnpm_sha256: Digest
    package_sha256: Digest
    lockfile_sha256: Digest


PNPM = "/opt/jarvis/pnpm/bin/pnpm.mjs"
MODULES = (("/srv/jarvis/modules", "/workspace/apps/web/node_modules"),)


class _BackendGate:
    """Deployment pins are independent of the command, optical bytes and model."""

    def __init__(self, profile, binding, guard, cleanup):
        if type(profile) not in (BackendProfile, PublicationProfile):
            refuse()
        self.profile = type(profile).model_validate(profile.model_dump(mode="json"))
        self.binding = GuestCommandBinding.model_validate(binding.model_dump(mode="json"))
        self.limits = self.profile.provisioning.limits
        publication = type(self.profile) is PublicationProfile
        gate = self.binding.gate
        allowed = {"backend_ruff", "backend_tests"}
        if publication:
            allowed.update((*FRONTEND, "migrations"))
        if (
            self.profile.provisioning.backend != "hyper_v_vm"
            or self.limits.concurrency != 1
            or gate not in allowed
            or not callable(guard)
            or not callable(cleanup)
        ):
            refuse()
        self.program = "python"
        self.executable = PYTHON
        self.image_hash = self.profile.python_sha256
        self.dependencies = ()
        self.outputs = (".local",) if gate == "migrations" else ()
        self.inputs = None
        if gate in FRONTEND:
            self.program = "pnpm"
            self.executable = PNPM
            self.image_hash = self.profile.pnpm_sha256
            self.dependencies = MODULES
            self.inputs = (self.profile.package_sha256, self.profile.lockfile_sha256)
            if gate in {"frontend_typecheck", "frontend_build"}:
                self.outputs = ("apps/web/node_modules/.tmp",)
            if gate in {"frontend_build", "frontend_tests"}:
                self.outputs += ("apps/web/node_modules/.vite-temp",)
            if gate == "frontend_tests":
                self.outputs += ("apps/web/node_modules/.vite",)
            if gate == "frontend_build":
                self.dependencies += (OFFICE_ASSETS,)
                self.outputs += ("apps/web/dist",)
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
        if self.inputs is not None:
            verify_frontend_inputs(capsule, self.inputs)
            if self.binding.gate == "frontend_build" and any(
                f.path == "apps/web/public/assets/office"
                or f.path.startswith("apps/web/public/assets/office/")
                for f in capsule.files
            ):
                refuse()  # Never mask candidate content with the image mount.
        selected = next(
            item for item in describe_invocations(plan) if item.gate == self.binding.gate
        )
        if (
            not selected.invocations
            or any(i.program != self.program for i in selected.invocations)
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
            executable=self.executable,
            output_paths=self.outputs,
            dependencies=self.dependencies,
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
            programs={self.program: (self.executable, self.image_hash)},
            output_paths=self.outputs,
            dependencies=self.dependencies,
            frontend_inputs=self.inputs,
            limits=self.limits,
            authority_check=self.guard,
            source_check=self.source,
            claim_execution=self.claim,
        )


def serve_backend_once(profile, *, authority_check, binding_check, cleanup_authority_check):
    if type(profile) is not BackendProfile:
        refuse()
    return _serve_profile(profile, authority_check, binding_check, cleanup_authority_check)


def serve_publication_once(profile, *, authority_check, binding_check, cleanup_authority_check):
    """One fixed gate on the separately provisioned publication image."""
    if type(profile) is not PublicationProfile:
        refuse()
    return _serve_profile(profile, authority_check, binding_check, cleanup_authority_check)


def _serve_profile(profile, authority_check, binding_check, cleanup_authority_check):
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
