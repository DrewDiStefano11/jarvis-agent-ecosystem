"""Protected receipt service. Install separately from the limited supervisor and API."""

import argparse
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from hashlib import sha256
from time import monotonic

import psutil
from sqlalchemy.exc import SQLAlchemyError

from app.core.errors import DomainError
from app.github_publication.validation_consumer import require_guard
from app.installed_artifact_verifier import require_installed_measurement
from app.operating_installation import installed_controller
from app.operational_authorization import deny
from app.runtime_supervisor.ownership import process_identity
from app.runtime_supervisor.startup_integrity import LAUNCH_ENVIRONMENT
from app.runtime_supervisor.worker_task import measured_task
from app.self_build.policy import digest
from app.validation_journal.maintenance_entry import (
    MaintenanceProfile,
    _protected_receipt_verifier,
)
from app.validation_journal.worker_verification import UNAVAILABLE, answer
from app.validation_runner.guest_registry import pinned_storage_registration, verify_protected_start
from app.validation_runner.worker_pipe import limited_worker_sid, listen, serve_once


def _chain(pid):
    """Read OS process metadata only. Never open paths supplied by a client."""
    child = psutil.Process(pid)
    parent = child.parent()
    args = child.cmdline()
    if args[1:] != ["-I", "-B", "-X", "utf8", "-m", "app.operating_worker"] or not parent:
        deny(UNAVAILABLE)
    # Windows venv launchers keep a redirector process between supervisor and Python.
    chain = [child, parent]
    if parent.cmdline()[1:] == args[1:]:
        supervisor = parent.parent()
        if not supervisor:
            deny(UNAVAILABLE)
        chain.append(supervisor)
    return chain


def launch_digest(pid):
    return _digest(_chain(pid))


def _digest(chain):
    observed = [(p.exe(), p.cwd(), p.cmdline()) for p in chain]
    if not all(p.is_running() for p in chain):
        deny(UNAVAILABLE)
    return digest(["jarvis-worker-launch-v1", observed])


def _check_launch_environment(process, expected):
    # Only the public startup allowlist participates. No environment values are
    # returned, recorded, or accepted from the pipe client.
    observed = {}
    for key, value in process.environ().items():
        name = key.upper()
        if name in LAUNCH_ENVIRONMENT:
            if name in observed:
                deny(UNAVAILABLE)
            observed[name] = value
    if observed != expected or not process.is_running():
        deny(UNAVAILABLE)


class RegisteredLaunch:
    """Only the active measured task and its limited supervisor may own a worker."""

    def __init__(self, profile, inspect, earliest):
        self.profile = profile
        self.inspect = inspect
        self.earliest = earliest
        self.bound = None

    def check(self, pid):
        invocation = self.inspect()
        _, engine, engine_identity = invocation
        chain = _chain(pid)
        supervisor = chain[-1]
        python_processes = tuple(chain)
        if _digest(chain) != self.profile.worker_verification.launch_sha256:
            deny(UNAVAILABLE)
        if supervisor.pid != engine:
            parent = supervisor.parent()
            if not parent or parent.pid != engine:
                deny(UNAVAILABLE)
            chain.append(parent)
        observed = []
        previous = None
        for process in chain:
            identity = process_identity(process.pid)
            if (
                not identity
                or not identity.startswith("windows-filetime:")
                or limited_worker_sid(process.pid) != self.profile.database_owner
                or not process.is_running()
            ):
                deny(UNAVAILABLE)
            created = int(identity.split(":")[1])
            if created < self.earliest or (previous is not None and created > previous):
                deny(UNAVAILABLE)
            previous = created
            observed.append((process.pid, identity))
        if observed[-1] != (engine, engine_identity):
            deny(UNAVAILABLE)
        for process in python_processes:
            _check_launch_environment(process, self.profile.worker_verification.startup.environment)
        owner = (invocation, supervisor.pid, next(t for p, t in observed if p == supervisor.pid))
        if self.bound and owner != self.bound:
            old, past_pid, past_identity = self.bound
            if (
                old[0] == invocation[0]
                or process_identity(old[1]) == old[2]
                or process_identity(past_pid) == past_identity
            ):
                deny(UNAVAILABLE)
        self.bound = owner
        return owner, tuple(observed)


def _current(controller):
    require_guard(controller.guard, UNAVAILABLE)
    profile = controller.profile
    trust = controller.trust
    auth = controller.app.state.operating_authorization
    if (
        profile is None
        or profile.worker_verification is None
        or profile.operating_verifier_trust != trust
        or auth.require_installation() != trust
        or trust.standing.draft_publication is not None
    ):
        deny(UNAVAILABLE)
    _require_running(auth)

    scope = trust.standing.hyper_v
    start = profile.worker_verification.start_script_sha256
    if scope is None:
        if isinstance(profile, MaintenanceProfile) or start is not None:
            deny(UNAVAILABLE)
        return
    if (
        type(profile) is not MaintenanceProfile
        or profile.activation_digest != trust.activation_digest
        or not start
    ):
        deny(UNAVAILABLE)
    with pinned_storage_registration(controller.root, profile.storage_digest) as record:
        bound = record.registration.binding
        if (
            bound.vm_id != scope.vm_id
            or bound.provisioning_digest != scope.provisioning_sha256
            or sha256(str(bound.host_machine_guid).encode("ascii")).hexdigest()
            != trust.approved_artifacts.host_id
        ):
            deny(UNAVAILABLE)
        verify_protected_start(
            controller.root,
            profile.enrollment_digest,
            record.registration,
            profile.enrollment_id,
            profile.activation_digest,
            start,
            storage_digest=profile.storage_digest,
        )


def _require_running(auth):
    with auth.leases.session_factory() as session:
        auth.system(session)


class _Readback:
    """Refresh before expiry without blocking the worker's lease heartbeat."""

    def __init__(self, controller, pool):
        self.controller = controller
        self.pool = pool
        self.future = None
        self.report = controller.measure()
        self.refresh_at = monotonic() + 90
        self.current()

    def current(self):
        if self.future is not None and self.future.done():
            self.report = self.future.result()
            self.future = None
            self.refresh_at = monotonic() + 90
        require_installed_measurement(self.controller.trust, self.report, now=datetime.now(UTC))
        if self.future is None and monotonic() >= self.refresh_at:
            self.future = self.pool.submit(self.controller.measure)
        return self.report


def serve(controller):
    _current(controller)
    profile = controller.profile
    _protected_receipt_verifier(profile)
    with ThreadPoolExecutor(max_workers=1) as pool:
        reports = _Readback(controller, pool)
        with (
            measured_task(profile) as (inspect, earliest),
            listen(profile.database_owner) as handle,
        ):
            registration = RegisteredLaunch(profile, inspect, earliest)

            def respond(pid, raw):
                owner = registration.check(pid)
                _current(controller)
                result = answer(
                    controller,
                    profile,
                    _protected_receipt_verifier(profile),
                    reports.current(),
                    raw,
                )
                _current(controller)
                reports.current()
                if registration.check(pid) != owner:
                    deny(UNAVAILABLE)
                # The last task read can cross a stop or a failed background refresh.
                _require_running(controller.app.state.operating_authorization)
                reports.current()
                return result

            while True:
                _current(controller)
                reports.current()
                try:
                    serve_once(handle, respond)
                except (OSError, DomainError, ValueError, RecursionError, psutil.Error):
                    # A failed challenge gets no confirmation. Recheck the controller
                    # outside this handler before taking any subsequent request.
                    continue


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--enrolled-hyperv", action="store_true")
    args = parser.parse_args()
    if os.name != "nt" or not sys.flags.isolated:
        parser.exit(1, "Isolated Windows controller required.\n")
    try:
        with installed_controller(
            privileged=args.enrolled_hyperv, verification_only=True
        ) as protected:
            serve(protected)
    except (
        OSError,
        DomainError,
        ValueError,
        subprocess.SubprocessError,
        SQLAlchemyError,
        psutil.Error,
    ):
        parser.exit(1, "Protected worker verification unavailable.\n")


if __name__ == "__main__":
    main()
