"""One fresh bounded operator metadata read after the original lease is released."""

from datetime import UTC, datetime
from time import monotonic

from app.core.errors import DomainError
from app.db.models import SystemStateRow
from app.github_publication.current_observation import collect_guarded
from app.github_publication.service import PublicationService
from app.github_publication.validation_consumer import require_guard
from app.models.github_publication import PullRequestObservation
from app.models.native_publication_observation import (
    NativePublicationObservation,
    ObserveNativePublication,
)


def fail(code="NATIVE_PUBLICATION_OBSERVATION_UNAVAILABLE", status=409):
    raise DomainError(
        code, "Fresh PR metadata requires current operator authority and scope.", status
    )


def observe(app, actor, workspace_id, publication_id, request):
    request = ObserveNativePublication.model_validate_json(request.model_dump_json())
    reviews = app.state.native_publication_review_service
    publication = getattr(app.state, "github_publication_service", None)
    deadline = monotonic() + 30

    def guard():
        if monotonic() >= deadline:
            fail("NATIVE_PUBLICATION_OBSERVATION_DEADLINE")
        item = reviews.preview(actor, workspace_id, publication_id)
        plan = item.publication.plan
        with reviews.sessions() as session:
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
            type(publication) is not PublicationService
            or app.state.github_publication_service is not publication
            or publication.broker is None
        ):
            fail()
        # New read authority, never reuse of an expired execution approval.
        require_guard(
            publication.configuration_guard, "NATIVE_PUBLICATION_OBSERVATION_PROFILE_CHANGED"
        )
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
        if monotonic() >= deadline:
            fail("NATIVE_PUBLICATION_OBSERVATION_DEADLINE")
        return item

    item = guard()
    plan = item.publication.plan
    measured = collect_guarded(
        publication,
        item.publication.pr_number,
        plan.approved_base_sha,
        guard,
        expected_branch=plan.branch,
    )
    guard()
    try:
        measured = PullRequestObservation.model_validate(measured)
        age = (datetime.now(UTC) - measured.observed_at).total_seconds()
        if (
            measured.repository_id != plan.repository_id
            or measured.pr_number != item.publication.pr_number
            or measured.approved_base_sha != plan.approved_base_sha
            or not -5 <= age <= 30
        ):
            fail("NATIVE_PUBLICATION_OBSERVATION_INVALID")
    except (ValueError, TypeError, AttributeError):
        fail("NATIVE_PUBLICATION_OBSERVATION_INVALID")
    if (
        measured.head_sha != plan.commit_sha
        or measured.head_sha_after_collection != plan.commit_sha
    ):
        fail("NATIVE_PUBLICATION_OBSERVATION_HEAD_CHANGED")
    return NativePublicationObservation(
        workspace_id=workspace_id,
        publication_id=publication_id,
        delivery_digest=item.publication.digest,
        delivered_commit_sha=plan.commit_sha,
        observation=measured,
    )
