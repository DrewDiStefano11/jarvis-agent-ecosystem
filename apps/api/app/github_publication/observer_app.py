"""Fixed read-only operations for a separately installed status App.

Only the observer process owns the assertion provider. Its authenticated
launcher must bind the complete request, enrollment and live authorization in
the guard. No transport, URL, credential or signing callback crosses into the
worker, release runner or publication service.
"""

from dataclasses import dataclass
from datetime import UTC, datetime
from time import monotonic
from typing import Literal

import httpx
from pydantic import Field

from app.core.errors import DomainError
from app.github_publication.collector import collect
from app.github_publication.current_observation import OBSERVATION_SECONDS
from app.github_publication.review_delivery import (
    ReviewEnrollment,
    SignedReview,
    _observed_approval,
    _require_authorized_review,
    _require_live_review,
    _verified_source,
)
from app.github_publication.transport import REVIEW_THREADS_QUERY, GitHubReader, RepositoryTarget
from app.github_publication.validation_consumer import require_guard
from app.models.development_validation import CodeState
from app.models.self_build import Commit, Contract, Digest
from app.routine_changes import Risk
from app.routine_integration import (
    ACTIONS,
    IntegrationScope,
    Result,
    RoutineIntegrator,
    _changes,
    _ci,
    _require_current_reviews,
    _require_fresh_reviews,
    require,
)
from app.routine_merge_authority import AppRegistration, PositiveID, installation_credential

HELD = "GITHUB_OBSERVER_HELD"


class ObserverEnrollment(Contract):
    roles: ReviewEnrollment
    observer: AppRegistration

    def check(self, target, scope):
        require(
            type(target) is RepositoryTarget
            and target.base_branch == "main"
            and target.branch_prefix == "codex/"
            and type(scope) is IntegrationScope
            and type(scope.workflow_id) is int
            and scope.workflow_id > 0,
            HELD,
        )
        self.roles.check(target, scope)
        reader = self.observer
        actors = [
            self.roles.publisher,
            self.roles.reviewer,
            self.roles.governance,
            self.roles.integrator,
        ]
        if scope.second_reviewer is not None:
            actors.append(scope.second_reviewer)
        require(
            reader.role == "observer"
            and reader.repository_id == target.repository_id
            and reader.owner_id == self.roles.reviewer.owner_id
            and reader.bot_id != reader.owner_id
            and reader.app_id != ACTIONS
            and all(
                getattr(reader, key) != getattr(actor, key)
                for actor in actors
                for key in ("app_id", "installation_id", "bot_id", "slug")
            )
            and (
                scope.automatic is None
                or reader.app_id not in scope.automatic.destination_bypass_app_ids
            ),
            HELD,
        )


@dataclass(frozen=True)
class ReadbackPass:
    enrollment: ObserverEnrollment
    scope: IntegrationScope
    purpose: Literal["publication-readback", "release-readback", "review-readback"]

    def authority(self, target, pins):
        require(
            type(self.enrollment) is ObserverEnrollment
            and pins == self.enrollment.observer
            and type(self.purpose) is str
            and self.purpose in ("publication-readback", "release-readback", "review-readback"),
            HELD,
        )
        self.enrollment.check(target, self.scope)
        permissions = {"contents": "read", "pull_requests": "read", "checks": "read"}
        permissions["statuses" if self.purpose == "publication-readback" else "actions"] = "read"
        return self.purpose, permissions


class DraftRead(Contract):
    repository_id: PositiveID
    publisher_id: PositiveID
    number: PositiveID
    branch: str = Field(min_length=1, max_length=200)
    base: Commit
    head: Commit

    def check(self, target, enrollment):
        target.branch(self.branch)
        require(
            target.repository_id == self.repository_id
            and self.publisher_id == enrollment.roles.publisher.bot_id
            and self.base != self.head,
            HELD,
        )


class MainRead(Contract):
    repository_id: PositiveID
    revision: Commit


class AutomaticMerge(Contract):
    app_id: PositiveID
    installation_id: PositiveID
    canary_sha256: Digest


class ReleaseRead(DraftRead):
    revision: Commit
    tree: Commit
    node_id: str = Field(min_length=1, max_length=256)
    integrator_id: PositiveID
    review_id: PositiveID
    code: CodeState
    automatic: AutomaticMerge | None

    def evidence(self, target, enrollment, scope):
        self.check(target, enrollment)
        pins = scope.automatic
        require(
            self.integrator_id == enrollment.roles.integrator.bot_id
            and self.revision not in (self.base, self.head)
            and self.code.base_sha == self.base
            and self.code.head_sha == self.head
            and self.code.repository_identity
            == f"github.com/{target.owner}/{target.name}".casefold()
            and (
                (self.automatic is None and pins is None)
                or (
                    self.automatic is not None
                    and pins is not None
                    and self.automatic.app_id == pins.app_id
                    and self.automatic.installation_id == pins.installation_id
                    and self.automatic.canary_sha256 == pins.canary_sha256
                )
            ),
            HELD,
        )
        evidence = dict(
            pr=self.number,
            node_id=self.node_id,
            repository_id=self.repository_id,
            integrator_id=self.integrator_id,
            base=self.base,
            head=self.head,
            tree=self.tree,
            risk=Risk.LOW.value,
            review_ids=[self.review_id],
        )
        if self.automatic is not None:
            evidence["automatic"] = self.automatic.model_dump(mode="json")
        return evidence


class ReviewRead(DraftRead):
    """One signed independent decision, optionally for an already merged release."""

    signed: SignedReview
    release: ReleaseRead | None

    def verify(self, target, scope, enrollment):
        self.check(target, enrollment)
        _require_authorized_review(target, scope, enrollment.roles, self.signed)
        report = self.signed.review
        subject = report.subject
        require(
            self.number == subject.pr
            and self.base == subject.base
            and self.head == subject.head
            and self.branch == report.branch,
            HELD,
        )
        release = self.release
        if release is not None:
            release.evidence(target, enrollment, scope)
            require(
                release.number == subject.pr
                and release.head == self.head
                and release.base == self.base
                and release.branch == self.branch
                and release.code == report.code
                and release.tree == subject.tree,
                HELD,
            )


class ReviewDecision(Contract):
    review_id: PositiveID | None
    submitted_at: float | None = Field(strict=True, gt=0, allow_inf_nan=False)


def _review_evidence(reader, scope, enrollment, subject):
    """Read-only. A postmerge check authenticates the original approval without using its expired proof."""
    target = reader.target
    subject.verify(target, scope, enrollment)
    report = subject.signed.review
    release = subject.release
    if release is None:
        _verified_source(reader, scope, report, enrollment.roles)
        require(
            _ci(reader, scope, subject.number, subject.branch, report.code)
            == (report.ci_run, report.ci_attempt),
            HELD,
        )
        approved = _observed_approval(reader, enrollment.roles, report)
    else:
        evidence = release.evidence(target, enrollment, scope)
        merged = Result("merged", release.tree, Risk.LOW, release.revision)
        integrator = RoutineIntegrator(reader, scope)
        require(integrator.reconcile(evidence, release.branch) == merged, HELD)
        _, tree, risk = _changes(reader, report.code, scope.allowed_paths)
        require(tree == release.tree and risk == Risk.LOW, HELD)
        _ci(reader, scope, None, "main", report.code, merged=release.revision)
        approved = _observed_approval(reader, enrollment.roles, report, merged=True)
        current = reader.pull_request(subject.number)
        merged_at = datetime.fromisoformat(current["merged_at"])
        actor = enrollment.roles.integrator
        require(
            approved is not None
            and approved[0] == release.review_id
            and current["state"] == "closed"
            and current["merged"] is True
            and current["draft"] is False
            and current["node_id"] == release.node_id
            and current["merge_commit_sha"] == release.revision
            and current["merged_by"]["type"] == "Bot"
            and current["merged_by"]["login"] == actor.slug + "[bot]"
            and type(current["merged_by"]["id"]) is int
            and current["merged_by"]["id"] == actor.bot_id
            and merged_at.tzinfo is not None
            and approved[1] <= merged_at.timestamp() <= datetime.now(UTC).timestamp(),
            HELD,
        )
        state = reader.base_details()
        require(state["protected"] is True and state["sha"] == release.revision, HELD)
    _require_live_review(report)
    if approved is None:
        return ReviewDecision(review_id=None, submitted_at=None)
    return ReviewDecision(review_id=approved[0], submitted_at=approved[1])


class ReleaseReceipt(Contract):
    run: PositiveID
    attempt: PositiveID
    oldest_review: PositiveID

    def current_ci(self):
        _require_fresh_reviews([self.oldest_review])
        return self.run, self.attempt


def _read_status(target, scope, enrollment, subject, provider, guard, review_proofs):
    require(type(enrollment) is ObserverEnrollment, HELD)
    enrollment = ObserverEnrollment.model_validate_json(enrollment.model_dump_json())
    enrollment.check(target, scope)
    kind = type(subject)
    require(kind in (DraftRead, ReleaseRead, MainRead, ReviewRead), HELD)
    subject = kind.model_validate_json(subject.model_dump_json())
    require(subject.repository_id == target.repository_id, HELD)
    proofs = []
    publication = kind is DraftRead
    if publication:
        subject.check(target, enrollment)
    if kind is ReleaseRead:
        evidence = subject.evidence(target, enrollment, scope)

    purpose = "publication-readback" if publication else "release-readback"
    if kind is ReviewRead:
        subject.verify(target, scope, enrollment)
        purpose = "review-readback"
    readback = ReadbackPass(enrollment, scope, purpose)
    deadline = monotonic() + OBSERVATION_SECONDS

    def current():
        require_guard(guard, HELD)
        if kind is ReviewRead:
            _require_live_review(subject.signed.review)
        require(monotonic() < deadline, "GITHUB_OBSERVATION_DEADLINE")

    class Reader(GitHubReader):
        def _request(self, method, path, *, params=None, body=None):
            require(
                (
                    method == "GET"
                    and body is None
                    and (path == self._prefix or path.startswith(self._prefix + "/"))
                )
                or (
                    (publication or kind is ReviewRead)
                    and method == "POST"
                    and path == "/graphql"
                    and body["query"] == REVIEW_THREADS_QUERY
                    and body["variables"]["number"] == subject.number
                ),
                HELD,
            )

            def before_send():
                current()
                remaining = deadline - monotonic()
                require(remaining > 0, "GITHUB_OBSERVATION_DEADLINE")
                self._client.timeout = httpx.Timeout(min(remaining, 20))

            current()
            try:
                return super()._request(
                    method, path, params=params, body=body, before_send=before_send
                )
            finally:
                current()

        def repository(self):
            row = super().repository()
            require(
                type(row["owner"]["id"]) is int
                and row["owner"]["id"] == enrollment.observer.owner_id
                and row["full_name"] == f"{target.owner}/{target.name}"
                and row["default_branch"] == target.base_branch,
                HELD,
            )
            # Installation and per-pass permission maps are checked at issuance.
            # When GitHub also provides collaborator flags they cannot conflict.
            if "permissions" in row:
                flags = row["permissions"]
                require(
                    isinstance(flags, dict)
                    and flags.get("pull") is True
                    and all(flags.get(k) is False for k in ("admin", "push", "triage", "maintain")),
                    HELD,
                )
            return row

        def pull_request(self, number):
            require(number == subject.number, HELD)
            row = super().pull_request(number)
            publisher = enrollment.roles.publisher
            require(
                type(row["number"]) is int
                and row["number"] == number
                and type(row["user"]["id"]) is int
                and row["user"]["id"] == subject.publisher_id
                and row["user"]["type"] == "Bot"
                and row["user"]["login"] == publisher.slug + "[bot]"
                and row["base"]["ref"] == target.base_branch
                and all(
                    type(row[side]["repo"]["id"]) is int
                    and row[side]["repo"]["id"] == target.repository_id
                    for side in ("base", "head")
                ),
                HELD,
            )
            require(row["head"]["ref"] == subject.branch, "GITHUB_PR_SCOPE_CHANGED")
            require(row["head"]["sha"] == subject.head, "GITHUB_PR_HEAD_CHANGED")
            return row

    current()
    with installation_credential(
        target,
        enrollment.observer,
        provider,
        guard=current,
        observation=True,
        readback=readback,
    ) as grant:
        reader = Reader(target, grant)
        try:
            if kind is ReviewRead:
                receipt = _review_evidence(reader, scope, enrollment, subject)
            elif publication:
                receipt = collect(
                    reader,
                    subject.number,
                    subject.base,
                    publisher_ids=scope.publisher_ids,
                    review_proofs=proofs,
                )
            else:
                reader.repository()
                if kind is ReleaseRead:
                    result = Result("merged", subject.tree, Risk.LOW, subject.revision)
                    run, attempt = RoutineIntegrator(reader, scope).validate_release(
                        evidence,
                        subject.branch,
                        subject.code,
                        result,
                        review_proofs=proofs,
                    )
                    receipt = ReleaseReceipt(
                        run=run, attempt=attempt, oldest_review=min(p.issued_at for p in proofs)
                    )
                else:
                    receipt = subject
                state = reader.base_details()
                require(
                    state["protected"] is True and state["sha"] == subject.revision,
                    "ROUTINE_MAIN_MOVED",
                )
            current()
        finally:
            reader.close()
    current()
    if proofs:
        # Both the independent draft verdict and the release rely on the
        # original signed bytes, including across token revocation.
        _require_current_reviews(proofs)
        # A proof reopen is filesystem I/O. Observe independent withdrawal
        # after it, then check elapsed time without replacing the proof.
        current()
        _require_fresh_reviews([p.issued_at for p in proofs])
        require(len(set(proofs)) == 1, HELD)
        if review_proofs is not None:
            review_proofs.append(proofs[0])
    if kind is ReleaseRead:
        require(proofs, HELD)
        receipt.current_ci()
    require(monotonic() < deadline, "GITHUB_OBSERVATION_DEADLINE")
    return receipt


def read_status(target, scope, enrollment, subject, *, provider, guard, review_proofs=None):
    """Run in the protected reader. Return evidence only after confirmed token deletion."""
    try:
        require(review_proofs is None or (type(review_proofs) is list and not review_proofs), HELD)
        return _read_status(target, scope, enrollment, subject, provider, guard, review_proofs)
    except DomainError:
        raise
    except (KeyError, TypeError, ValueError, AttributeError, IndexError, RecursionError):
        raise DomainError(HELD, "Status readback could not be verified.", 409) from None
