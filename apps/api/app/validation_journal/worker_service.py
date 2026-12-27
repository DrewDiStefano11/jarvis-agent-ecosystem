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
from app.self_build.policy import digest
from app.validation_journal.maintenance_entry import (
    MaintenanceProfile,
    _protected_receipt_verifier,
)
from app.validation_journal.worker_verification import UNAVAILABLE, answer
from app.validation_runner.guest_registry import pinned_storage_registration, verify_protected_start
from app.validation_runner.worker_pipe import limited_worker_sid, listen, serve_once


def launch_digest(pid):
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
    observed = [(p.exe(), p.cwd(), p.cmdline()) for p in chain]
    if not all(p.is_running() for p in chain):
        deny(UNAVAILABLE)
    return digest(["jarvis-worker-launch-v1", observed])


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
    with auth.leases.session_factory() as session:
        auth.system(session)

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
        with listen(profile.database_owner) as handle:

            def respond(pid, raw):
                if (
                    limited_worker_sid(pid) != profile.database_owner
                    or launch_digest(pid) != profile.worker_verification.launch_sha256
                ):
                    deny(UNAVAILABLE)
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
        with installed_controller(privileged=args.enrolled_hyperv) as protected:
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
