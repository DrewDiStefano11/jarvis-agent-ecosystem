"""Single-effect bridge from a separately signed review to the enrolled reviewer App.

Install only in the reviewer role. The read-only reviewer has no App key,
publisher, integration, issue-comment, thread-resolution or repository write
interface. No decision is inferred from a successful job or model response.
"""

import base64
import os
import time
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Literal

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding
from pydantic import Field

from app.core.errors import DomainError
from app.github_publication.reviewer_app import ReviewProofRequest
from app.github_publication.transport import GitHubReader
from app.github_publication.validation_consumer import require_guard
from app.models.development_validation import CodeState
from app.models.self_build import Contract, Digest
from app.routine_integration import (
    ACTIONS,
    _changes,
    _ci,
    _governance_candidate,
    _latest_decisive_review,
    require,
)
from app.routine_merge_authority import (
    REVIEW_CHECK,
    AppRegistration,
    CheckAppPins,
    GovernanceSubject,
    PositiveID,
    PublicKey,
    Signature,
    _verify_signature,
    installation_credential,
)
from app.self_build.policy import digest

DOMAIN = b"jarvis-independent-low-risk-review-v1"
HELD = "ROUTINE_REVIEW_DELIVERY_HELD"


class ReviewEnrollment(Contract):
    """Protected configuration, never supplied by a developer or candidate."""

    reviewer: CheckAppPins
    publisher: AppRegistration
    governance: AppRegistration
    integrator: AppRegistration
    decision_key: PublicKey
    scope_sha256: Digest

    def check(self, target, scope):
        from app.operating_integration import integration_fingerprint

        self.reviewer.verify(target)
        roles = self.publisher, self.governance, self.integrator
        pins = self.reviewer, *roles
        require(
            self.reviewer.context == REVIEW_CHECK
            and [r.role for r in roles] == ["publisher", "governance", "integrator"]
            and all(
                r.repository_id == target.repository_id and r.owner_id == self.reviewer.owner_id
                for r in roles
            )
            and all(
                len({getattr(r, key) for r in pins}) == 4
                for key in ("app_id", "installation_id", "bot_id", "slug")
            )
            and all(r.bot_id != self.reviewer.owner_id and r.app_id != ACTIONS for r in pins)
            and (self.publisher.bot_id,) == scope.publisher_ids
            and self.integrator.bot_id == scope.integrator_id
            and self.scope_sha256 == integration_fingerprint(scope, target),
            HELD,
        )
        automatic = scope.automatic
        if automatic is not None:
            require(
                automatic.app_id == self.integrator.app_id
                and automatic.installation_id == self.integrator.installation_id
                and automatic.owner_id == self.integrator.owner_id
                and automatic.slug == self.integrator.slug
                and automatic.bot_id == self.integrator.bot_id
                and automatic.governance_app_id == self.governance.app_id
                and automatic.review_app_id in (None, self.reviewer.app_id)
                and self.decision_key
                not in (automatic.rules_verifier_key, automatic.denial_witness_key),
                HELD,
            )


class IndependentReview(Contract):
    """Positive-only disposition. Findings, partial coverage and higher risk stay manual."""

    subject: GovernanceSubject
    code: CodeState
    branch: str = Field(pattern=r"^codex/jarvis-[a-f0-9]{32}$")
    enrollment_sha256: Digest
    native_validation_sha256: Digest
    review_record_sha256: Digest
    ci_run: PositiveID
    ci_attempt: PositiveID
    review: Literal["fresh-independent-read-only-complete-diff"]
    coverage: Literal["functional-and-security-low-risk-data-only"]
    gaps: Literal["no-live-rollout-no-unrelated-behavior"]
    disposition: Literal["approve-no-findings"]
    issued_at: PositiveID
    expires_at: PositiveID

    def report(self, enrollment):
        # The only free text is installed here. No candidate, issue, reviewer,
        # provider or model text can become GitHub markup or a public diagnostic.
        subject = self.subject
        return (
            "Independent automated review by " + enrollment.reviewer.slug + "[bot]\n\n"
            "The reviewer inspected the complete diff and validation evidence in a fresh, "
            "read-only context separate from the developer and publisher. Only the isolated "
            "delivery role can post this approval.\n\n"
            f"Base `{subject.base}` · head `{subject.head}` · tree `{subject.tree}`\n\n"
            f"Prospective merge `{subject.merge_commit}` · CI run {self.ci_run}, attempt {self.ci_attempt}, "
            "all 11 required jobs passed.\n\n"
            f"Native validation digest `{self.native_validation_sha256}`\n\n"
            f"Signed review record digest `{self.review_record_sha256}`\n\n"
            "Functional and security review covered the ordinary data change, affected paths, "
            "content and modes, including unintended executable or authority changes. "
            "No findings. Coverage excludes live rollout and unrelated behavior."
        )


class SignedReview(Contract):
    review: IndependentReview
    signature: Signature


@dataclass(frozen=True)
class ReviewReceipt:
    review_id: int
    issued_at: int
    submitted: bool


def _current(reader, report, enrollment):
    subject, pull = _governance_candidate(reader, report.subject.pr)
    publisher = enrollment.publisher
    require(
        subject == report.subject
        and pull["head"]["ref"] == reader.target.branch(report.branch)
        and pull["user"]["type"] == "Bot"
        and type(pull["user"]["id"]) is int
        and pull["user"]["id"] == publisher.bot_id
        and pull["user"]["login"] == publisher.slug + "[bot]"
        and pull["mergeable"] is True,
        HELD,
    )


def _verified_source(reader, scope, report, enrollment):
    _current(reader, report, enrollment)
    subject = report.subject
    code = report.code
    target = reader.target
    require(
        code.base_sha == subject.base
        and code.head_sha == subject.head
        and code.repository_identity == f"github.com/{target.owner}/{target.name}".lower()
        and reader.repository()["owner"]["id"] == enrollment.reviewer.owner_id,
        HELD,
    )
    # The same exact parent, tree, bytes, file modes, data allowlist and
    # low-risk-only ceiling as the protected integrator.
    _, tree, _ = _changes(reader, code, scope.allowed_paths)
    require(tree == subject.tree, HELD)


def _read_decision(reader, observer, scope, enrollment, report):
    subject = report.subject
    require(
        reader.target == observer.target
        and _ci(observer, scope, subject.pr, report.branch, report.code)
        == (report.ci_run, report.ci_attempt),
        HELD,
    )
    head, threads = reader.review_threads(subject.pr)
    require(head == subject.head and all(t["isResolved"] is True for t in threads), HELD)
    reviews = reader.reviews(subject.pr)
    app = reader.target.reviewer_app
    require(
        not any(
            r["state"] in {"CHANGES_REQUESTED", "PENDING"} and r.get("commit_id") == head
            for r in reviews
        ),
        HELD,
    )
    matches = [r for r in reviews if r["user"]["id"] == app.bot_id and r.get("commit_id") == head]
    _current(reader, report, enrollment)
    if not matches:
        return None
    require(len(matches) == 1 and matches[0] == _latest_decisive_review(app, reviews), HELD)
    return _approval(matches[0], enrollment, report)


def _approval(item, enrollment, report):
    reviewer = enrollment.reviewer
    user = item["user"]
    require(
        item["state"] == "APPROVED"
        and item["commit_id"] == report.subject.head
        and item["body"] == report.report(enrollment)
        and user["type"] == "Bot"
        and user["login"] == reviewer.slug + "[bot]"
        and type(user["id"]) is int
        and user["id"] == reviewer.bot_id
        and type(item["id"]) is int
        and item["id"] > 0,
        HELD,
    )
    submitted = datetime.fromisoformat(item["submitted_at"])
    require(submitted.tzinfo is not None and 0 < submitted.timestamp() <= time.time(), HELD)
    return item["id"], submitted.timestamp()


def _exclusive(path, raw):
    with path.open("xb") as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    if os.name == "posix":
        fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _claim(marker, report, *, create=False):
    """The marker survives exceptions, response loss, restarts and interrupted writes."""
    identity = digest(report.model_dump(mode="json", exclude={"issued_at", "expires_at"})).encode(
        "ascii"
    )
    if create:
        require(not marker.with_suffix(".observed").exists(), HELD)
        _exclusive(marker, identity)
    else:
        with marker.open("rb") as stream:
            require(stream.read(65) == identity, HELD)


def _bind_receipt(marker, approved, *, remember=False):
    path = marker.with_suffix(".observed")
    record = digest([marker.name, approved[0], str(approved[1])]).encode("ascii")
    if remember:
        try:
            _exclusive(path, record)
        except FileExistsError:
            pass
    with path.open("rb") as stream:
        require(stream.read(65) == record, HELD)


def _publish_proof(target, report, observed, installed, sign_review, verify_current):
    app = target.reviewer_app
    subject = report.subject
    review_id, submitted = observed
    issued = int(time.time())
    require(installed <= submitted <= issued and issued + 60 < report.expires_at, HELD)
    request = ReviewProofRequest(
        app.app_id,
        app.installation_id,
        app.owner_id,
        app.bot_id,
        app.slug,
        target.repository_id,
        target.owner,
        target.name,
        target.base_branch,
        subject.pr,
        subject.base,
        subject.head,
        review_id,
        issued,
        installed,
    )
    try:
        signature = sign_review(request)
    except Exception:
        raise DomainError(HELD, "Review signer unavailable.", 409) from None
    require(type(signature) is bytes, HELD)
    app.public_key().verify(signature, request.message(), padding.PKCS1v15(), hashes.SHA256())
    raw = f"{issued}:{installed}:".encode("ascii") + base64.b64encode(signature)
    path = app.proof_path
    with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
            stream.close()
            verify_current()
            require(0 <= time.time() - issued <= 60, HELD)
            os.replace(temporary, path)
        finally:
            stream.close()
            temporary.unlink(missing_ok=True)
    return issued


def deliver_review(observer, scope, enrollment, signed, *, provider, sign_review, guard):
    """Deliver once or renew after independent readback, never retry an uncertain POST.

    The privileged composition supplies protected pins, a read-only Actions
    observer, fresh native evidence and revocation checks via guard(report),
    exclusive issuer custody, an operation-specific signer, and pre-provisioned
    reviewer-only storage. The App token has no Actions permission.
    """
    try:
        return _deliver(observer, scope, enrollment, signed, provider, sign_review, guard)
    except DomainError:
        raise
    except (
        InvalidSignature,
        OSError,
        ValueError,
        OverflowError,
        TypeError,
        KeyError,
        AttributeError,
    ):
        raise DomainError(HELD, "Independent review requires reconciliation.", 409) from None


def _deliver(observer, scope, enrollment, signed, provider, sign_review, guard):
    target = observer.target
    require(type(enrollment) is ReviewEnrollment and type(signed) is SignedReview, HELD)
    enrollment = ReviewEnrollment.model_validate_json(enrollment.model_dump_json())
    signed = SignedReview.model_validate_json(signed.model_dump_json())
    report = signed.review
    subject = report.subject
    _verify_signature(enrollment.decision_key, signed.signature, DOMAIN, report, HELD)
    require(
        report.enrollment_sha256 == digest(enrollment.model_dump(mode="json"))
        and callable(guard)
        and callable(sign_review)
        and 60 < report.expires_at - report.issued_at <= 3600,
        HELD,
    )

    def active():
        enrollment.check(target, scope)
        require(observer.target == target, HELD)
        require_guard(lambda: guard(report), HELD)
        now = time.time()
        require(report.issued_at <= now and now + 60 < report.expires_at, HELD)

    active()
    _verified_source(observer, scope, report, enrollment)
    prior = _read_decision(observer, observer, scope, enrollment, report)
    active()
    directory = target.reviewer_app.proof_path.parent / "review-claims"
    key = digest([subject.repository_id, enrollment.reviewer.app_id, subject.pr, subject.head])
    marker = directory / (key + ".claim")
    if prior is None:
        require(
            directory.is_dir()
            and not marker.exists()
            and not marker.with_suffix(".observed").exists(),
            HELD,
        )
    else:
        _claim(marker, report)
        if marker.with_suffix(".observed").exists():
            _bind_receipt(marker, prior)
    with (
        installation_credential(
            target,
            enrollment.reviewer,
            provider,
            guard=active,
            review=True,
        ) as grant,
        closing(GitHubReader(target, grant)) as reader,
    ):
        installed = grant.require_review(target)
        if prior is None:

            def before_send():
                require(
                    _read_decision(reader, observer, scope, enrollment, report) is None,
                    HELD,
                )
                _claim(marker, report, create=True)
                require(grant.require_review(target) == installed, HELD)
                active()

            result = reader._request(
                "POST",
                f"/repos/{target.owner}/{target.name}/pulls/{subject.pr}/reviews",
                body={
                    "event": "APPROVE",
                    "commit_id": subject.head,
                    "body": report.report(enrollment),
                },
                before_send=before_send,
                expected_status=200,
            )
            approved = _approval(result, enrollment, report)
            _bind_receipt(marker, approved, remember=True)
        else:
            approved = prior
        require(
            _read_decision(reader, observer, scope, enrollment, report) == approved,
            HELD,
        )
        _bind_receipt(marker, approved, remember=prior is not None)
        active()

    # Revocation must succeed before the proof can be signed. An interrupted
    # or rejected DELETE leaves the issuer hold in force.
    def verify_current():
        _claim(marker, report)
        _bind_receipt(marker, approved)
        require(
            _read_decision(observer, observer, scope, enrollment, report) == approved,
            HELD,
        )
        active()

    verify_current()
    issued = _publish_proof(target, report, approved, installed, sign_review, verify_current)
    return ReviewReceipt(approved[0], issued, prior is None)
