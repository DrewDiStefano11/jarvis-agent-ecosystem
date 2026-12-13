"""Durable active publication reservations, separate from metadata reads."""

from contextlib import contextmanager, suppress
from threading import Lock

from sqlalchemy.exc import SQLAlchemyError

from app.core.errors import DomainError
from app.models.github_publication import GitHubRequestCapacityStatus
from app.repositories.process_slots import CapacityUnavailable, DurableProcessSlots

RESERVATION_SECONDS = 30


def publication_capacity_status(app, *, database_ready):
    configured = getattr(app.state, "github_publication_service", None)
    slots = getattr(configured, "slots", None)
    validation = getattr(configured, "validation", None)
    configured_limit = app.state.settings.github_publication_max_concurrency
    unavailable = GitHubRequestCapacityStatus(maximumConcurrentRequests=configured_limit)
    if (
        not database_ready
        or type(slots) is not PublicationSlots
        or getattr(configured, "broker", None) is None
        or not callable(getattr(configured, "hosted_ci_guard", None))
        or getattr(validation, "service", None) is None
        or not callable(getattr(validation, "boundary_guard", None))
    ):
        return unavailable
    observed_at = slots.clock()
    try:
        count = slots.occupied(observed_at)
        return GitHubRequestCapacityStatus(
            status="waiting" if count >= slots.maximum else "available",
            maximumConcurrentRequests=slots.maximum,
            occupiedSlots=count,
            observedAt=observed_at,
        )
    except (CapacityUnavailable, SQLAlchemyError, ValueError, TypeError, KeyError, AttributeError):
        return unavailable


class PublicationSlots(DurableProcessSlots):
    def __init__(self, sessions, *, maximum=1, clock=None):
        super().__init__(
            sessions,
            command="github.publication.capacity",
            prefix="github-publication-slot-",
            maximum=maximum,
            clock=clock,
        )
        self._settled = set()
        self._cleanup_lock = Lock()

    def _rows(self, session):
        rows = super()._rows(session)
        if any(
            row.response_body["phase"] != "released" and "scope" not in row.response_body
            for row in rows
        ):
            self._refuse()
        return rows

    def _reconcile(self):
        with self._cleanup_lock:
            for claim in tuple(self._settled):
                self.release_settled(claim)
                self._settled.remove(claim)

    def _finish(self, claim):
        with self._cleanup_lock:
            self._settled.add(claim)
        # Keep the exact finished claim for the next acquisition after a transient
        # SQLite failure. A failed release must not discard a durable result.
        with suppress(CapacityUnavailable):
            self._reconcile()

    @contextmanager
    def hold(self, scope):
        claim = None
        try:
            try:
                self._reconcile()
                claim = self.try_acquire(RESERVATION_SECONDS, scope=scope)
                if claim is None:
                    raise DomainError(
                        "GITHUB_PUBLICATION_CAPACITY_BUSY",
                        "Publication capacity is temporarily occupied.",
                        429,
                    )
                self.start(claim, RESERVATION_SECONDS)
            except CapacityUnavailable:
                raise DomainError(
                    "GITHUB_PUBLICATION_CAPACITY_UNAVAILABLE",
                    "Publication capacity is temporarily unavailable.",
                    503,
                ) from None
            yield
        finally:
            # A failed start never runs the body. Once work starts, only its
            # synchronous exit can settle the reservation.
            if claim is not None:
                self._finish(claim)
