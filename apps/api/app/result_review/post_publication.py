"""One fresh bounded operator metadata read after the original lease is released."""

from datetime import UTC, datetime
from threading import Lock
from time import monotonic

from sqlalchemy.exc import SQLAlchemyError

from app.core.errors import DomainError
from app.db.models import SystemStateRow
from app.github_publication.current_observation import OBSERVATION_SECONDS, collect_guarded
from app.github_publication.deployment import observation_profile
from app.github_publication.observation_profile import ReadOnlyObservationProfile
from app.github_publication.service import PublicationService
from app.github_publication.validation_consumer import require_guard
from app.models.github_publication import PullRequestObservation
from app.models.native_publication_observation import (
    GitHubObservationCapacityStatus,
    NativePublicationObservation,
    ObserveNativePublication,
)
from app.repositories.process_slots import CapacityUnavailable, DurableProcessSlots


def fail(code="NATIVE_PUBLICATION_OBSERVATION_UNAVAILABLE", status=409):
    raise DomainError(
        code, "Fresh PR metadata requires current operator authority and scope.", status
    )


class ObservationSlots(DurableProcessSlots):
    def __init__(self, sessions, *, maximum):
        super().__init__(
            sessions,
            command="github.observation.capacity",
            prefix="github-observation-slot-",
            maximum=maximum,
        )
        self._settled = set()
        self._cleanup_lock = Lock()

    def reconcile(self):
        with self._cleanup_lock:
            for claim in tuple(self._settled):
                self.release_settled(claim)
                self._settled.remove(claim)

    def finish(self, claim):
        with self._cleanup_lock:
            self._settled.add(claim)
        self.reconcile()


def capacity_status(app, *, database_ready):
    slots = app.state.github_observation_slots
    unavailable = GitHubObservationCapacityStatus(maximumConcurrentRequests=slots.maximum)
    configured = observation_profile(app)
    if (
        not database_ready
        or getattr(app.state, "remote_control_service", None) is None
        or type(configured) not in (PublicationService, ReadOnlyObservationProfile)
        or configured.broker is None
    ):
        return unavailable
    observed = slots.clock()
    try:
        count = slots.occupied(observed)
        return GitHubObservationCapacityStatus(
            status="waiting" if count >= slots.maximum else "available",
            maximumConcurrentRequests=slots.maximum,
            occupiedSlots=count,
            observedAt=observed,
        )
    except (CapacityUnavailable, SQLAlchemyError, ValueError, TypeError, KeyError, AttributeError):
        return unavailable


def authorize_observation(app, session, actor, workspace_id, publication_id, request, publication):
    reviews = app.state.native_publication_review_service
    item = reviews.position(session, actor, workspace_id, publication_id)[0]
    plan = item.publication.plan
    allowed = app.state.identity_service.check_permission_resource_access(
        actor.actor_id, "self_build.github.observe", "task", item.task_id, session=session
    ).allowed
    if not allowed:
        fail("NATIVE_PUBLICATION_OBSERVATION_PERMISSION_DENIED", 403)
    state = session.get(SystemStateRow, 1)
    if state is None or state.emergency_stop:
        fail("NATIVE_PUBLICATION_OBSERVATION_STOPPED", 423)
    if item.publication.digest != request.expected_delivery_digest:
        fail("NATIVE_PUBLICATION_OBSERVATION_DELIVERY_CHANGED")
    if (
        type(publication) not in (PublicationService, ReadOnlyObservationProfile)
        or observation_profile(app) is not publication
        or publication.broker is None
    ):
        fail()
    # New read authority, never reuse of an expired execution approval.
    require_guard(publication.configuration_guard, "NATIVE_PUBLICATION_OBSERVATION_PROFILE_CHANGED")
    target = publication.target
    target.branch(plan.branch)
    if (
        target.repository_id != plan.repository_id
        or f"github.com/{target.owner}/{target.name}".casefold()
        != plan.repository_identity.casefold()
        or target.base_branch != plan.base_branch
        or publication.publisher_ids != plan.publisher_ids
    ):
        fail("NATIVE_PUBLICATION_OBSERVATION_PROFILE_CHANGED")
    return item


def observe(app, actor, workspace_id, publication_id, request, *, authority_guard=None):
    request = ObserveNativePublication.model_validate_json(request.model_dump_json())
    reviews = app.state.native_publication_review_service
    publication = observation_profile(app)
    deadline = monotonic() + OBSERVATION_SECONDS

    def guard():
        if monotonic() >= deadline:
            fail("NATIVE_PUBLICATION_OBSERVATION_DEADLINE")
        with reviews.sessions() as session:
            item = authorize_observation(
                app, session, actor, workspace_id, publication_id, request, publication
            )
            if authority_guard is not None:
                authority_guard(session, item)
        if monotonic() >= deadline:
            fail("NATIVE_PUBLICATION_OBSERVATION_DEADLINE")
        return item

    item = guard()

    def require_current():
        # The collector's credential guard is a synchronous no-result fence.
        guard()

    plan = item.publication.plan
    slots = app.state.github_observation_slots
    try:
        slots.reconcile()
        claim = slots.try_acquire(OBSERVATION_SECONDS)
        if claim is None:
            fail("NATIVE_PUBLICATION_OBSERVATION_CAPACITY_BUSY", 429)
        try:
            slots.start(claim, OBSERVATION_SECONDS)
            proofs = []
            measured = collect_guarded(
                publication,
                item.publication.pr_number,
                plan.approved_base_sha,
                require_current,
                expected_branch=plan.branch,
                expected_head=plan.commit_sha,
                review_proofs=proofs,
            )
        finally:
            # Collection is synchronous. The HTTP context has exited before
            # releasing its slot, including on I/O failures.
            slots.finish(claim)
    except CapacityUnavailable:
        fail("NATIVE_PUBLICATION_OBSERVATION_CAPACITY_UNAVAILABLE", 503)
    except DomainError as error:
        if error.code == "GITHUB_PR_HEAD_CHANGED":
            fail("NATIVE_PUBLICATION_OBSERVATION_HEAD_CHANGED")
        raise
    guard()
    try:
        measured = PullRequestObservation.model_validate(measured)
        age = (datetime.now(UTC) - measured.observed_at).total_seconds()
        if (
            measured.repository_id != plan.repository_id
            or measured.pr_number != item.publication.pr_number
            or measured.approved_base_sha != plan.approved_base_sha
            or not -5 <= age <= OBSERVATION_SECONDS
        ):
            fail("NATIVE_PUBLICATION_OBSERVATION_INVALID")
    except (ValueError, TypeError, AttributeError):
        fail("NATIVE_PUBLICATION_OBSERVATION_INVALID")
    if (
        measured.head_sha != plan.commit_sha
        or measured.head_sha_after_collection != plan.commit_sha
    ):
        fail("NATIVE_PUBLICATION_OBSERVATION_HEAD_CHANGED")
    if proofs:
        from app.routine_integration import _require_current_reviews, _require_fresh_reviews

        # Slot release and native authorization can both wait. The exact
        # signed review still has to support this advisory observation.
        _require_current_reviews(proofs)
        guard()
        _require_fresh_reviews([p.issued_at for p in proofs])
    return NativePublicationObservation(
        workspace_id=workspace_id,
        publication_id=publication_id,
        delivery_digest=item.publication.digest,
        delivered_commit_sha=plan.commit_sha,
        observation=measured,
    )
