"""Process-bound admission at the registered Windows checkout entry point."""

from contextlib import contextmanager, suppress
from subprocess import TimeoutExpired
from threading import Lock

from app.core.errors import DomainError
from app.repositories.process_slots import CapacityUnavailable, DurableProcessSlots
from app.self_build import checkout_driver
from app.self_build.creation_service import WorkspaceCreationService

RESERVATION_SECONDS = 30


class WorkspaceCreationSlots(DurableProcessSlots):
    def __init__(self, sessions, *, maximum):
        super().__init__(
            sessions,
            command="self_build.git.creation.capacity",
            prefix="git-creation-slot-",
            maximum=maximum,
        )
        self._settled = set()
        self._cleanup_lock = Lock()

    def _reconcile(self):
        with self._cleanup_lock:
            for claim in tuple(self._settled):
                self.release_settled(claim)
                self._settled.remove(claim)

    def _finish(self, claim):
        with self._cleanup_lock:
            self._settled.add(claim)
        # Only claims whose work has settled are eligible for retry cleanup.
        with suppress(CapacityUnavailable):
            self._reconcile()

    @contextmanager
    def hold(self):
        claim, settled = None, True
        try:
            try:
                self._reconcile()
                claim = self.try_acquire(RESERVATION_SECONDS)
                if claim is None:
                    raise DomainError(
                        "SELF_BUILD_GIT_CREATION_CAPACITY_BUSY",
                        "Workspace checkout capacity is temporarily occupied.",
                        429,
                    )
                self.start(claim, RESERVATION_SECONDS)
            except CapacityUnavailable:
                raise DomainError(
                    "SELF_BUILD_GIT_CREATION_CAPACITY_UNAVAILABLE",
                    "Workspace checkout capacity is temporarily unavailable.",
                    503,
                ) from None
            yield
        except TimeoutExpired:
            # The Windows job has been closed but the Git process did not
            # acknowledge exit. Keep custody while the owning API process lives.
            settled = False
            raise
        finally:
            if claim is not None and settled:
                self._finish(claim)


class AdmittedWorkspaceCreationService(WorkspaceCreationService):
    """Add backpressure without changing the native producer or plan digests."""

    def __init__(self, app, *, checkpoint_interval="each_file"):
        super().__init__(app, checkpoint_interval=checkpoint_interval)
        self.slots = WorkspaceCreationSlots(
            self.repository.sessions,
            maximum=app.state.settings.self_build_git_creation_max_concurrency,
        )

    def create(self, actor, workspace_id, request):
        if not checkout_driver.supports_mutation():
            return super().create(actor, workspace_id, request)
        with self.repository.leases._write() as session:
            self.fence(actor, workspace_id, request, session)
        # Native work repeats its original transaction and per-effect fences.
        # The slot surrounds synchronous Git cleanup and durable acknowledgement.
        with self.slots.hold():
            return super().create(actor, workspace_id, request)
