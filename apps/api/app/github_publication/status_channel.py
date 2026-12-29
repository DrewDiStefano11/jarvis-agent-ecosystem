"""Fixed non-secret inputs and replies over an independently authenticated host channel.

The channel owner verifies the peer, process, deployment and one-use authority
for the exact request in both directions. A digest alone authenticates nothing.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from secrets import token_hex
from time import monotonic

from app.core.errors import DomainError
from app.github_publication.current_observation import OBSERVATION_SECONDS
from app.github_publication.observer_app import (
    HELD,
    AutomaticMerge,
    DraftRead,
    MainRead,
    ObserverEnrollment,
    ReleaseRead,
    ReleaseReceipt,
    ReviewDecision,
    ReviewRead,
    read_status,
)
from app.github_publication.review_delivery import SignedReview, _require_live_review
from app.github_publication.reviewer_app import VerifiedReviewProof
from app.github_publication.transport import RepositoryTarget
from app.github_publication.validation_consumer import require_guard
from app.models.github_publication import PullRequestObservation
from app.models.self_build import Contract, Digest
from app.routine_changes import Risk
from app.routine_integration import (
    IntegrationScope,
    Result,
    _require_current_reviews,
    _require_fresh_reviews,
    require,
)
from app.routine_merge_authority import PositiveID
from app.self_build.policy import digest


class StatusRequest(Contract):
    nonce: Digest
    enrollment_sha256: Digest
    subject: ReviewRead | ReleaseRead | DraftRead | MainRead

    def binding(self):
        return digest(["jarvis-status-read-v2", self.model_dump(mode="json")])


class ProofIdentity(Contract):
    """Only the identity of verified bytes. No path, signature or token on the wire."""

    issued_at: PositiveID
    sha256: Digest


class StatusReply(Contract):
    binding: Digest
    evidence: PullRequestObservation | ReleaseReceipt | MainRead | ReviewDecision
    proof: ProofIdentity | None


_REQUEST_MAX = 1 << 20
_REPLY_MAX = 8 << 20


def _frame(data, contract, limit):
    # Compare against the typed round trip. Duplicate fields, type
    # coercions, unknown fields and additional frames must all fail.
    require(type(data) is bytes and 0 < len(data) <= limit, HELD)
    try:
        value = contract.model_validate_json(data, strict=True)
        canonical = value.model_dump_json(warnings="error").encode("utf-8")
    except (TypeError, ValueError, RecursionError):
        raise DomainError(HELD, "Invalid observer frame.", 409) from None
    require(data == canonical, HELD)
    return value


def _wire(value, contract, limit):
    require(type(value) is contract, HELD)
    try:
        data = value.model_dump_json(warnings="error").encode("utf-8")
    except (TypeError, ValueError, RecursionError):
        raise DomainError(HELD, "Invalid observer frame.", 409) from None
    require(_frame(data, contract, limit) == value, HELD)
    return data


def request_wire(request: StatusRequest) -> bytes:
    return _wire(request, StatusRequest, _REQUEST_MAX)


def parse_request(data: bytes) -> StatusRequest:
    return _frame(data, StatusRequest, _REQUEST_MAX)


def reply_wire(reply: StatusReply) -> bytes:
    return _wire(reply, StatusReply, _REPLY_MAX)


def parse_reply(data: bytes) -> StatusReply:
    return _frame(data, StatusReply, _REPLY_MAX)


_CALLERS = {
    DraftRead: "publication-monitor",
    MainRead: "release-controller",
    ReleaseRead: "release-controller",
    ReviewRead: "review-delivery",
}


def _require_caller(caller, subject):
    # Host-supplied authenticated peer identity, never a wire field.
    require(type(caller) is str and caller == _CALLERS.get(type(subject)), HELD)


def answer_status(request, target, scope, enrollment, *, caller, provider, guard):
    """Observer-side only. The guard rederives the subject from the protected owner."""
    require(type(request) is StatusRequest and type(enrollment) is ObserverEnrollment, HELD)
    request = parse_request(request_wire(request))
    _require_caller(caller, request.subject)
    require(request.enrollment_sha256 == digest(enrollment.model_dump(mode="json")), HELD)
    proofs = []
    value = read_status(
        target,
        scope,
        enrollment,
        request.subject,
        provider=provider,
        guard=guard,
        review_proofs=proofs,
    )
    identity = None
    if proofs:
        identity = ProofIdentity(issued_at=proofs[0].issued_at, sha256=proofs[0].fingerprint.hex())
    return StatusReply(binding=request.binding(), evidence=value, proof=identity)


@dataclass(frozen=True)
class StatusClient:
    """Caller-side adapter. It has no resolve, token or arbitrary request method."""

    target: RepositoryTarget
    scope: IntegrationScope
    enrollment: ObserverEnrollment
    exchange: Callable[[StatusRequest], StatusReply] = field(repr=False)
    channel_guard: Callable[[], None] = field(repr=False)
    caller: str

    def __post_init__(self):
        require(
            type(self.enrollment) is ObserverEnrollment
            and type(self.caller) is str
            and self.caller in _CALLERS.values()
            and callable(self.exchange)
            and callable(self.channel_guard),
            HELD,
        )
        self.enrollment.check(self.target, self.scope)

    def _read(self, subject, guard, *, review_proofs=None):
        require(review_proofs is None or (type(review_proofs) is list and not review_proofs), HELD)
        _require_caller(self.caller, subject)
        deadline = monotonic() + OBSERVATION_SECONDS

        def check():
            require_guard(self.channel_guard, HELD)
            self.enrollment.check(self.target, self.scope)
            require_guard(guard, HELD)
            require(monotonic() < deadline, "GITHUB_OBSERVATION_DEADLINE")

        check()
        request = StatusRequest(
            subject=subject,
            nonce=token_hex(32),
            enrollment_sha256=digest(self.enrollment.model_dump(mode="json")),
        )
        binding = request.binding()
        try:
            reply = self.exchange(request)
            require(type(reply) is StatusReply, HELD)
            reply = parse_reply(reply_wire(reply))
            require(reply.binding == binding, HELD)
        except DomainError:
            raise
        except Exception:
            raise DomainError(HELD, "Observer receipt unavailable.", 409) from None
        check()
        # Reopen locally after both transport and caller-side guards. A
        # receipt cannot name a path or substitute a later proof for this pass.
        evidence, proof = reply.evidence, reply.proof
        needs_proof = type(evidence) is ReleaseReceipt or (
            type(evidence) is PullRequestObservation
            and any(
                review.independent and review.reviewer_id == self.enrollment.roles.reviewer.bot_id
                for review in evidence.reviews
            )
        )
        require(needs_proof == (proof is not None), HELD)
        if proof is not None:
            if type(evidence) is ReleaseReceipt:
                require(evidence.oldest_review == proof.issued_at, HELD)
            current = VerifiedReviewProof(
                proof.issued_at,
                self.target.reviewer_app.proof_path,
                bytes.fromhex(proof.sha256),
            )
            _require_current_reviews([current])
            check()
            _require_fresh_reviews([current.issued_at])
            if review_proofs is not None:
                review_proofs.append(current)
        return evidence

    def review(self, signed, guard, *, release=None):
        """Only the reviewer delivery caller may request this protected subject."""
        require(
            type(signed) is SignedReview and (release is None or type(release) is ReleaseRead), HELD
        )
        report = signed.review
        subject = ReviewRead(
            repository_id=self.target.repository_id,
            publisher_id=self.enrollment.roles.publisher.bot_id,
            branch=report.branch,
            number=report.subject.pr,
            base=report.subject.base,
            head=report.subject.head,
            signed=signed,
            release=release,
        )
        subject.verify(self.target, self.scope, self.enrollment)
        observed = self._read(subject, guard)
        _require_live_review(report)
        require(type(observed) is ReviewDecision, HELD)
        if observed.review_id is None:
            require(release is None and observed.submitted_at is None, HELD)
            return None
        require(
            observed.submitted_at is not None
            and observed.submitted_at <= datetime.now(UTC).timestamp()
            and (release is None or release.review_id == observed.review_id),
            HELD,
        )
        return observed.review_id, observed.submitted_at

    def publication(
        self, target, publisher_ids, number, base, branch, head, guard, *, review_proofs=None
    ):
        require(
            target == self.target
            and publisher_ids == self.scope.publisher_ids
            and type(branch) is str
            and type(head) is str,
            HELD,
        )
        subject = DraftRead(
            repository_id=self.target.repository_id,
            publisher_id=self.enrollment.roles.publisher.bot_id,
            number=number,
            base=base,
            branch=branch,
            head=head,
        )
        subject.check(target, self.enrollment)
        result = self._read(subject, guard, review_proofs=review_proofs)
        require(
            type(result) is PullRequestObservation
            and result.repository_id == subject.repository_id
            and result.pr_number == number
            and result.approved_base_sha == base
            and result.head_sha == result.head_sha_after_collection == head
            and -5
            <= (datetime.now(UTC) - result.observed_at).total_seconds()
            <= OBSERVATION_SECONDS,
            HELD,
        )
        return result

    def main(self, revision, guard):
        subject = MainRead(repository_id=self.target.repository_id, revision=revision)
        require(self._read(subject, guard) == subject, HELD)

    def release(self, branch, candidate, evidence, result, guard, *, review_proofs=None):
        require(
            type(result) is Result
            and result.state == "merged"
            and result.risk == Risk.LOW
            and evidence["risk"] == Risk.LOW
            and evidence["tree"] == result.tree
            and candidate.revision == result.commit
            and len(evidence["review_ids"]) == 1,
            HELD,
        )
        automatic = evidence.get("automatic")
        subject = ReleaseRead(
            repository_id=evidence["repository_id"],
            publisher_id=self.enrollment.roles.publisher.bot_id,
            revision=candidate.revision,
            number=evidence["pr"],
            branch=branch,
            node_id=evidence["node_id"],
            integrator_id=evidence["integrator_id"],
            base=evidence["base"],
            head=evidence["head"],
            tree=result.tree,
            code=candidate.code,
            review_id=evidence["review_ids"][0],
            automatic=None
            if automatic is None
            else AutomaticMerge(
                app_id=automatic["app_id"],
                installation_id=automatic["installation_id"],
                canary_sha256=automatic["canary_sha256"],
            ),
        )
        subject.evidence(self.target, self.enrollment, self.scope)
        receipt = self._read(subject, guard, review_proofs=review_proofs)
        require(type(receipt) is ReleaseReceipt, HELD)
        return receipt.current_ci()
