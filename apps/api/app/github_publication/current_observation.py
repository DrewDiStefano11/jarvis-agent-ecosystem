"""Bounded read-only provider confirmation under current native/profile authority."""

from time import monotonic

import httpx

from app.github_publication.collector import collect
from app.github_publication.journal import PublicationJournal
from app.github_publication.publisher_app import PublisherBroker, PublisherSession
from app.github_publication.service import fail
from app.github_publication.transport import GitHubReader
from app.github_publication.validation_consumer import require_guard

OBSERVATION_SECONDS = 30


def collect_guarded(
    service,
    pr_number,
    approved_base_sha,
    guard,
    *,
    expected_branch=None,
    expected_head=None,
    review_proofs=None,
):
    from app.routine_integration import _require_current_reviews, _require_fresh_reviews

    deadline = monotonic() + OBSERVATION_SECONDS
    proofs = []

    def checked(value):
        if proofs:
            _require_current_reviews(proofs)
        require_guard(guard, "GITHUB_REQUEST_AUTHORITY_CHANGED")
        if proofs:
            _require_fresh_reviews([p.issued_at for p in proofs])
        if monotonic() >= deadline:
            fail("GITHUB_OBSERVATION_DEADLINE")
        if review_proofs is not None:
            review_proofs.extend(proofs)
        return value

    class Reader(GitHubReader):
        def pull_request(self, number):
            value = super().pull_request(number)
            if expected_branch is not None and value["head"]["ref"] != expected_branch:
                fail("GITHUB_PR_SCOPE_CHANGED")
            if expected_head is not None and value["head"]["sha"] != expected_head:
                fail("GITHUB_PR_HEAD_CHANGED")
            return value

        def _request(self, *args, **kwargs):
            previous = kwargs.pop("before_send", None)

            def current():
                require_guard(guard, "GITHUB_REQUEST_AUTHORITY_CHANGED")
                remaining = deadline - monotonic()
                if remaining <= 0:
                    fail("GITHUB_OBSERVATION_DEADLINE")
                self._client.timeout = httpx.Timeout(min(remaining, 20))

            def before_send():
                if previous is not None:
                    require_guard(previous, "GITHUB_REQUEST_AUTHORITY_CHANGED")
                current()

            current()
            # Credential resolution may wait. Recheck the observer and the
            # remaining request allowance at the transport boundary as well.
            value = super()._request(*args, before_send=before_send, **kwargs)
            current()
            return value

    require_guard(guard, "GITHUB_REQUEST_AUTHORITY_CHANGED")
    broker = service.broker
    from app.github_publication.status_channel import StatusClient

    if type(broker) is StatusClient:
        measured = broker.publication(
            service.target,
            service.publisher_ids,
            pr_number,
            approved_base_sha,
            expected_branch,
            expected_head,
            guard,
            review_proofs=proofs,
        )
        return checked(measured)
    if isinstance(broker, (PublisherBroker, PublisherSession)):
        fail("GITHUB_OBSERVATION_CREDENTIAL_REQUIRED", 403)
    if broker is None:
        fail("GITHUB_CREDENTIAL_UNAVAILABLE")
    reader = Reader(service.target, broker)
    try:
        measured = collect(
            reader,
            pr_number,
            approved_base_sha,
            publisher_ids=service.publisher_ids,
            review_proofs=proofs,
        )
    finally:
        reader.close()
    return checked(measured)


def read_current(service, actor, snapshot):
    from app.self_build.commit_recovery_read import inspect_recovery

    plan = snapshot.plan
    journal = PublicationJournal(service)

    def pinned(preview, history, program, source_guard):
        if (
            preview.position.branch != "exact_commit"
            or history.current.state != "checkpointed"
            or history.current.plan.plan_hash != plan.native_plan_hash
            or history.current.plan.snapshot_digest != plan.source_snapshot_digest
            or program.commit_sha != plan.commit_sha
        ):
            fail("GITHUB_NATIVE_COMMIT_CHANGED")

        def guard():
            source_guard()
            service.configured(plan)
            with service.native.repository.sessions() as session:
                row, attempt, *_ = service.native.preparation.live(
                    actor, plan.workspace_id, session
                )
                service.permission(actor, row, session)
                if (
                    row.task_id != plan.task_id
                    or row.actor_id != plan.actor_id
                    or row.runtime_run_id != plan.runtime_run_id
                    or attempt != plan.attempt_id
                ):
                    fail("GITHUB_PUBLICATION_OWNER_CHANGED")
            if journal.read(actor, plan.workspace_id, snapshot.operation_id) != snapshot:
                fail("GITHUB_PUBLICATION_PROGRESS_CONFLICT")
            if journal.checkpoint(actor, snapshot)[0] is None:
                fail("GITHUB_PUBLICATION_JOURNAL_INVALID")

        guard()
        measured = collect_guarded(
            service, snapshot.pr_number, plan.approved_base_sha, guard, expected_branch=plan.branch
        )
        service.validation.require(actor, plan)
        guard()
        return measured

    return inspect_recovery(
        service.native, actor, plan.workspace_id, plan.native_command_id, finalize=pinned
    )
