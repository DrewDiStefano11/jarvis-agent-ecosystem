from __future__ import annotations

import asyncio
import signal
import sys
from dataclasses import dataclass
from hashlib import sha256

from sqlalchemy.exc import OperationalError

from app.autonomous_worker.errors import AutonomousWorkerError
from app.core.errors import DomainError
from app.db.session import sqlite_writer_busy
from app.main import create_app

EXPECTED_RUN_ERRORS = {
    "DEVELOPMENT_WORKER_DISABLED",
    "DEVELOPMENT_WORKER_RESOURCE_BUSY",
    "DEVELOPMENT_CODING_QUALIFICATION_REQUIRED",
    "DEVELOPMENT_PROVIDER_FAILED",
    "DEVELOPMENT_BUDGET_EXHAUSTED",
    "DEVELOPMENT_DISPATCH_OUTCOME_UNKNOWN",
    "SELF_BUILD_APPROVAL_REQUIRED",
    "SELF_BUILD_CREATION_PERMISSION_DENIED",
    "GOAL_PLANNING_CONSENT_UNAVAILABLE",
    "SCHEDULED_PLANNING_UNAVAILABLE",
    "VERIFICATION_IN_PROGRESS",
    "EXECUTION_CANCELLED",
    "EXECUTION_EMERGENCY_STOPPED",
    "EXECUTION_LEASE_LOST",
    "EXECUTION_AUTHORIZATION_REVOKED",
}


def _create_worker_app():
    """Compose worker dependencies without declaring an API process restart."""

    return create_app(recover_interrupted_workflow=False)


async def _run_once_resilient(service, worker_id: str):
    try:
        return await service.run_once(worker_id)
    except DomainError as exc:
        # Operator consent can change at any fenced write, including recovery
        # and post-provider writes. Stop only that poll; never bypass its fence
        # or tear down other execution slots. All unlisted errors still escape.
        if exc.code not in EXPECTED_RUN_ERRORS:
            raise
        return None


async def _run_once_or_stop(service, worker_id: str, stop: asyncio.Event):
    run_task = asyncio.create_task(_run_once_resilient(service, worker_id))
    stop_task = asyncio.create_task(stop.wait())
    try:
        done, _pending = await asyncio.wait(
            {run_task, stop_task}, return_when=asyncio.FIRST_COMPLETED
        )
        if stop_task in done:
            run_task.cancel()
            try:
                await run_task
            except asyncio.CancelledError:
                pass
            return None, True
        return await run_task, False
    finally:
        # Outer cancellation (including another slot failing) must not leave an
        # inference or stop waiter running after native leases are released.
        run_task.cancel()
        stop_task.cancel()
        await asyncio.gather(run_task, stop_task, return_exceptions=True)


def _install_stop_handlers(loop, stop: asyncio.Event) -> None:
    signal_names = [signal.SIGINT, signal.SIGTERM]
    sigbreak = getattr(signal, "SIGBREAK", None)
    if sigbreak is not None:
        signal_names.append(sigbreak)

    def request_stop(_signum, _frame) -> None:
        loop.call_soon_threadsafe(stop.set)

    for signal_name in signal_names:
        try:
            loop.add_signal_handler(signal_name, stop.set)
        except NotImplementedError:
            try:
                signal.signal(signal_name, request_stop)
            except (OSError, ValueError):
                pass


async def _worker_loop(app, service, worker, stop):
    settings = app.state.settings
    while not stop.is_set():
        guard = getattr(app.state, "standing_worker_guard", None)
        if guard is not None:
            guard()
        try:
            app.state.task_leases.heartbeat_worker(worker.id)
        except OperationalError as exc:
            if not sqlite_writer_busy(exc):
                raise
            # The failed heartbeat has no committed work to reconcile. Poll
            # again after the normal idle delay before admitting any task.
            result = None
        else:
            result, stopping = await _run_once_or_stop(service, worker.id, stop)
            if stopping:
                return
        if result is None:
            try:
                await asyncio.wait_for(
                    stop.wait(), timeout=settings.autonomous_worker_poll_interval_ms / 1000
                )
            except TimeoutError:
                pass


def _slot_instance(instance, index):
    if index == 0:
        return instance
    # Bounded, restart-stable additional native registrations; preserve slot zero.
    return "autonomous-slot-" + sha256(f"{instance}:{index}".encode()).hexdigest()


@dataclass(frozen=True)
class InstalledWorker:
    """Process-local dependencies from the trusted launcher, never user settings."""

    receipt_verifier: object
    verified_boundary_guard: object
    target: object | None = None
    publisher_ids: tuple[int, ...] = ()
    hosted_ci_guard: object | None = None
    publisher_session: object | None = None


def _install_worker(app, installation):
    from app.development_agent.native_validation import configure_commit_validation
    from app.development_validation.evidence import ReceiptVerifier
    from app.github_publication.deployment import configure
    from app.github_publication.transport import RepositoryTarget
    from app.github_publication.validation_consumer import require_guard
    from app.operational_authorization import deny

    unavailable = "STANDING_WORKER_INSTALLATION_REQUIRED"
    if not getattr(app.state.settings, "operating_verifier_trust_json", None):
        if installation is not None:
            deny(unavailable)
        return
    auth = app.state.operating_authorization
    trust = auth.trust()
    if trust.standing is None and installation is None:
        return
    if (
        trust.standing is None
        or type(installation) is not InstalledWorker
        or isinstance(installation.receipt_verifier, ReceiptVerifier)
        or not callable(getattr(installation.receipt_verifier, "verify", None))
        or app.state.settings.autonomous_worker_max_concurrency != 1
    ):
        deny(unavailable)

    def current():
        require_guard(installation.verified_boundary_guard, unavailable)
        if auth.trust() != trust:
            deny(unavailable)

    current()
    journal = configure_commit_validation(
        app, receipt_verifier=installation.receipt_verifier, verified_boundary_guard=current
    )
    draft = trust.standing.draft_publication
    target = installation.target
    if draft is None:
        if (
            target is not None
            or installation.publisher_ids
            or installation.hosted_ci_guard is not None
            or installation.publisher_session is not None
        ):
            deny(unavailable)
    else:
        if (
            type(target) is not RepositoryTarget
            or target.repository_id != draft.repository_id
            or target.base_branch != draft.base_branch
            or not draft.branch_prefix.startswith(target.branch_prefix)
            or not callable(installation.hosted_ci_guard)
        ):
            deny(unavailable)
        publisher = installation.publisher_session
        if publisher is not None:
            from app.github_publication.publisher_app import PublisherBroker

            if type(publisher) is not PublisherBroker or publisher.target != target:
                deny(unavailable)
            publisher.pins.check(target, installation.publisher_ids)
        service = configure(
            app,
            target=target,
            publisher_ids=installation.publisher_ids,
            credential_target="Jarvis/GitHub/standing-draft" if publisher is None else None,
            publisher_app=publisher.pins if publisher is not None else None,
            publisher_session=publisher,
            validation_service=journal,
            verified_boundary_guard=current,
            hosted_ci_guard=installation.hosted_ci_guard,
            native_commit_validation_consumer=app.state.native_commit_validation_consumer,
        )
        if service.policy_digest != draft.publisher_policy_sha256:
            deny(unavailable)
    current()
    auth.runtime_installation = (trust, installation.verified_boundary_guard)
    app.state.standing_worker_guard = current


async def run(*, installation: InstalledWorker | None = None) -> None:
    # The sidecar shares durable services with the API, but it is not an API
    # restart and must never run simulator crash-recovery initialization.
    await _run_app(_create_worker_app(), installation)


async def _run_app(app, installation):
    settings = app.state.settings
    service = app.state.autonomous_worker_service
    workers, jobs = [], []
    try:
        service.validate_enabled()
        _install_worker(app, installation)
        concurrency = settings.autonomous_worker_max_concurrency
        if type(concurrency) is not int or not 1 <= concurrency <= 4:
            raise AutonomousWorkerError("AUTONOMOUS_WORKER_CONCURRENCY_INVALID")
        stop = asyncio.Event()
        _install_stop_handlers(asyncio.get_running_loop(), stop)
        for index in range(concurrency):
            registration = {}
            if installation is not None:
                app.state.standing_worker_guard()
                registration["commit_guard"] = app.state.operating_authorization.system
            workers.append(
                app.state.task_leases.register_worker(
                    "autonomous-planning-worker",
                    _slot_instance(settings.autonomous_worker_instance_id, index),
                    settings.autonomous_worker_lease_seconds,
                    {
                        "kind": "autonomous_planning_review",
                        "maximumConcurrency": 1,
                        "poolConcurrency": concurrency,
                        "poolSlot": index + 1,
                    },
                    **registration,
                )
            )
        jobs = [asyncio.create_task(_worker_loop(app, service, worker, stop)) for worker in workers]
        await asyncio.gather(*jobs)
    finally:
        failing = sys.exc_info()[0] is not None
        for job in jobs:
            job.cancel()
        if jobs:
            await asyncio.gather(*jobs, return_exceptions=True)
        cleanup_errors = []
        try:
            for worker in workers:
                try:
                    app.state.task_leases.stop_worker(worker.id)
                except Exception as exc:
                    cleanup_errors.append(exc)
        finally:
            if installation is not None:
                app.state.operating_authorization.runtime_installation = None
            app.state.engine.dispose()
        if cleanup_errors and not failing:
            raise cleanup_errors[0]


def main() -> None:
    asyncio.run(run())


if __name__ == "__main__":
    main()
