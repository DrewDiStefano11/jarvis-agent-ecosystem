"""No network or operating identities. The observer and App readbacks are separate."""

import base64
import copy
import json
import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ed25519, padding, rsa

from app.core.errors import DomainError
from app.github_publication import review_delivery as bridge
from app.github_publication.review_delivery import (
    DOMAIN,
    IndependentReview,
    ReviewEnrollment,
    SignedReview,
    deliver_review,
)
from app.github_publication.reviewer_app import ReviewProofRequest
from app.operating_integration import integration_fingerprint
from app.routine_integration import governance_subject
from app.routine_merge_authority import AppRegistration, signature_message
from app.self_build.policy import digest
from tests.test_routine_changes import CODE
from tests.test_routine_integration import (
    BASE,
    BRANCH,
    HEAD,
    MERGED,
    T1,
    TRIAL,
    Provider,
    check_pins,
)
from tests.test_routine_merge_authority import fixture_assertion


@pytest.fixture(scope="module")
def signer_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def fixture(tmp_path, monkeypatch, signer_key):
    repo = Provider(tmp_path)
    original = repo.target.reviewer_app
    public = signer_key.public_key().public_numbers()
    app = replace(original, modulus=base64.b64encode(public.n.to_bytes(256, "big")).decode())
    repo.target = replace(repo.target, reviewer_app=app)
    repo.repository = lambda: {"owner": {"id": app.owner_id}}
    repo.bot_reviews = []
    repo.scope = replace(repo.scope, publisher_ids=(71,))
    repo.pr["user"] = dict(id=71, type="Bot", login="publisher[bot]")
    app.proof_path.unlink()
    (app.proof_path.parent / "review-claims").mkdir()
    state = SimpleNamespace(
        requests=[],
        posts=[],
        signs=[],
        finishes=[],
        purposes=[],
        observations=[],
        fault=None,
        repo=repo,
        app=app,
        cancelled=False,
        guard_seen=0,
        now=int(time.time()),
        installation_time="2024-01-01T00:00:00.123Z",
    )
    monkeypatch.setattr(bridge, "time", SimpleNamespace(time=lambda: state.now))
    decision = ed25519.Ed25519PrivateKey.generate()

    def role(name, bot_id):
        return AppRegistration(
            app_id=bot_id + 100,
            installation_id=bot_id + 200,
            bot_id=bot_id,
            owner_id=app.owner_id,
            repository_id=1,
            slug=name,
            role=name,
        )

    enrollment = ReviewEnrollment(
        reviewer=check_pins(repo, reviewer=True),
        publisher=role("publisher", 71),
        governance=role("governance", 72),
        integrator=role("integrator", 11),
        decision_key=decision.public_key().public_bytes_raw().hex(),
        scope_sha256=integration_fingerprint(repo.scope, repo.target),
    )
    state.enrollment = enrollment
    report = IndependentReview(
        subject=governance_subject(repo, 12),
        code=repo.code,
        branch=BRANCH,
        enrollment_sha256=digest(enrollment.model_dump(mode="json")),
        review_record_sha256="d" * 64,
        native_validation_sha256="c" * 64,
        ci_run=18,
        ci_attempt=1,
        review="fresh-independent-read-only-complete-diff",
        coverage="functional-and-security-low-risk-data-only",
        disposition="approve-no-findings",
        gaps="no-live-rollout-no-unrelated-behavior",
        issued_at=state.now - 1,
        expires_at=state.now + 1200,
    )

    def sign_record(record):
        return SignedReview(
            review=record, signature=decision.sign(signature_message(DOMAIN, record)).hex()
        )

    state.signed = sign_record(report)
    state.sign_record = sign_record

    def sign_review(request):
        assert type(request) is ReviewProofRequest
        assert request.installed_at == 1704067201
        assert state.finishes[-1] == "revoked"
        state.signs.append(request)
        if state.fault == "signer_lost":
            raise OSError("private signer diagnostic")
        if state.fault == "incorrect_signature":
            return bytes(256)
        if state.fault == "expires_signing":
            state.now += 61
        if state.fault == "cancel_signing":
            state.cancelled = True
        if state.fault == "dismiss_signing":
            repo.bot_reviews[0]["state"] = "DISMISSED"
        return signer_key.sign(request.message(), padding.PKCS1v15(), hashes.SHA256())

    def check(record):
        state.guard_seen += 1
        assert record == state.signed.review
        if state.cancelled:
            raise DomainError("CANCELLED", "Withdrawn.", 409)
        if state.fault == "false_guard":
            return False

    def begin(installation, repository, purpose):
        assert (installation, repository) == (app.installation_id, 1)
        assert purpose in ("review", "review-proof")
        state.purposes.append(purpose)
        return state.finishes.append

    provider = fixture_assertion(app.app_id, begin_issue=begin)

    def channel():
        from app.github_publication.observer_app import ObserverEnrollment, _review_evidence
        from app.github_publication.status_channel import (
            StatusClient,
            StatusReply,
            parse_request,
            request_wire,
        )

        enrolled = ObserverEnrollment(roles=state.enrollment, observer=role("observer", 73))

        def exchange(request):
            request = parse_request(request_wire(request))
            state.observations.append(request)
            result = _review_evidence(repo, repo.scope, enrolled, request.subject)
            return StatusReply(binding=request.binding(), evidence=result, proof=None)

        return StatusClient(
            repo.target, repo.scope, enrolled, exchange, lambda: None, "review-delivery"
        )

    def deliver():
        return deliver_review(
            channel(),
            repo.scope,
            state.enrollment,
            state.signed,
            provider=provider,
            sign_review=sign_review,
            guard=check,
        )

    def refresh(release):
        from app.github_publication.review_delivery import refresh_merged_review

        def current(record, observed):
            check(record)
            assert observed == release
            if state.fault == "revoke_release":
                return False

        return refresh_merged_review(
            channel(),
            repo.scope,
            state.enrollment,
            state.signed,
            release,
            provider=provider,
            sign_review=sign_review,
            guard=current,
        )

    state.refresh = refresh
    state.provider = provider
    state.channel = channel
    state.deliver = deliver
    token = "ghs_disposable_review"
    prefix = "/repos/operator/repository"
    permissions = enrollment.reviewer.permissions(review=True)

    def http(request):
        method, path = request.method, request.url.path
        state.requests.append((method, path))
        assert request.url.host == "api.github.com"
        assert not path.startswith(prefix + "/actions")
        if path == prefix + "/installation":
            assert request.headers["Authorization"].startswith("Bearer ey")
            if state.fault == "withdraw_before_mint":
                state.cancelled = True
            return httpx.Response(
                200,
                json={
                    "id": app.installation_id,
                    "app_id": app.app_id,
                    "app_slug": app.slug,
                    "target_id": app.owner_id,
                    "repository_selection": "selected",
                    "created_at": state.installation_time,
                    "suspended_at": None,
                    "permissions": {**permissions, "metadata": "read", "checks": "write"},
                },
            )
        if path == f"/app/installations/{app.installation_id}/access_tokens":
            assert method == "POST" and request.headers["Authorization"].startswith("Bearer ey")
            requested = permissions if state.purposes[-1] == "review" else {"contents": "read"}
            assert json.loads(request.content) == {
                "repository_ids": [1],
                "permissions": requested,
            }
            returned = dict(requested)
            if state.fault == "overprivileged":
                returned["pull_requests"] = "write"
            return httpx.Response(
                201,
                json={
                    "token": token,
                    "repositories": [{"id": 1}],
                    "permissions": {**returned, "metadata": "read"},
                    "expires_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
                },
            )
        assert request.headers["Authorization"] == "Bearer " + token
        bot = dict(id=app.bot_id, login=app.login, type="Bot")
        if path == f"/users/{app.login}":
            if state.fault == "moved_after_mint":
                repo.live = "f" * 40
            return httpx.Response(200, json=bot)
        if path == "/installation/token":
            assert method == "DELETE"
            if state.fault == "withdraw_at_revoke":
                state.cancelled = True
            if state.fault == "rerun_at_revoke":
                repo.run["run_attempt"] = 2
            if state.fault == "failed_push_on_close":
                repo.check_runs[0]["conclusion"] = "failure"
            return httpx.Response(503 if state.fault == "revoke" else 204)
        if path == "/graphql":
            assert method == "POST" and "mutation" not in request.content.decode()
            if state.fault == "expires_reading":
                state.now += 1201
            if state.fault == "late_thread":
                repo.threads.append({"isResolved": False})
            return httpx.Response(
                200,
                json={
                    "data": {
                        "repository": {
                            "databaseId": 1,
                            "pullRequest": {
                                "headRefOid": HEAD,
                                "baseRefName": "main",
                                "reviewThreads": {
                                    "pageInfo": {"hasNextPage": False},
                                    "nodes": repo.threads,
                                },
                            },
                        }
                    }
                },
            )
        assert path.startswith(prefix)
        suffix = path[len(prefix) :]
        if suffix == "/pulls/12/reviews":
            if method == "GET":
                if state.fault == "withdraw_before_post":
                    state.cancelled = True
                return httpx.Response(200, json=repo.bot_reviews)
            assert method == "POST"
            data = json.loads(request.content)
            assert data == {
                "body": report.report(enrollment),
                "commit_id": HEAD,
                "event": "APPROVE",
            }
            assert token not in data["body"]
            state.posts.append(data)
            item = dict(
                id=510,
                user=bot,
                state="APPROVED",
                commit_id=HEAD,
                body=data["body"],
                submitted_at=datetime.fromtimestamp(state.now, UTC).isoformat(),
            )
            repo.bot_reviews.append(item)
            if state.fault == "lost":
                raise httpx.ReadTimeout("private downstream diagnostic")
            if state.fault == "mismatch":
                return httpx.Response(200, json={**item, "id": 512})
            if state.fault == "changed_after_post":
                repo.pr["head"]["ref"] = "codex/jarvis-" + "4" * 32
            return httpx.Response(200, json=item)
        assert method == "GET"
        if suffix == "":
            return httpx.Response(200, json={"id": 1, "full_name": "operator/repository"})
        if suffix == "/pulls/12":
            return httpx.Response(200, json=repo.pr)
        if suffix == "/branches/main":
            return httpx.Response(
                200, json={"name": "main", "commit": {"sha": repo.live}, "protected": True}
            )
        assert suffix == "/git/commits/" + TRIAL
        return httpx.Response(200, json=repo._get(suffix))

    client = httpx.Client
    monkeypatch.setattr(
        httpx, "Client", lambda **kw: client(**{**kw, "transport": httpx.MockTransport(http)})
    )
    return state


def test_exact_approval_yields_compatible_proof_and_restart_only_refreshes(fixture):
    f = fixture
    receipt = f.deliver()
    assert receipt.submitted and receipt.review_id == 510
    assert f.app.confirms(f.repo.target, 12, BASE, HEAD, f.repo.bot_reviews[0])
    assert not f.app.confirms(f.repo.target, 12, TRIAL, HEAD, f.repo.bot_reviews[0])
    assert f.finishes == ["revoked"]
    assert "ghs_" not in repr(receipt)
    assert len(f.posts) == 1
    assert "read-only" in f.posts[0]["body"]
    f.app.proof_path.unlink()
    renewed = f.deliver()
    assert not renewed.submitted and len(f.posts) == 1
    assert f.finishes == ["revoked", "revoked"]
    assert f.purposes == ["review", "review-proof"]
    assert f.app.confirms(f.repo.target, 12, BASE, HEAD, f.repo.bot_reviews[0])


@pytest.mark.parametrize(
    "field,bad",
    [
        ("base_branch", "release"),
        ("app_id", True),
        ("owner_id", 41),
        ("name", "repo:1"),
        ("issued_at", 1),
        ("review_id", False),
        ("installed_at", 1.2),
        ("pr", 0),
        ("head", BASE),
    ],
)
def test_proof_input_is_parsed_and_canonical(fixture, field, bad):
    fixture.deliver()
    with pytest.raises(ValueError):
        replace(fixture.signs[0], **{field: bad})


@pytest.mark.parametrize(
    "fault",
    [
        "false_guard",
        "wrong_report",
        "wrong_enrollment",
        "untrusted",
        "expired",
        "future",
        "at_expiry",
        "branch",
        "publisher",
        "base",
        "commit",
        "code",
        "high",
        "ci",
        "attempt",
        "tree",
        "unresolved",
        "declined",
        "reviewer_overlap",
        "role_overlap",
        "scope",
        "draft",
        "wrong_repository",
        "withdraw_before_mint",
        "moved_after_mint",
        "withdraw_before_post",
        "late_thread",
        "expires_reading",
        "no_date",
        "future_install",
        "naive_install",
        "other_owner",
    ],
)
def test_no_review_outside_exact_signed_native_scope(fixture, fault):
    f = fixture
    repo = f.repo
    f.fault = fault
    report = f.signed.review
    if fault == "wrong_report":
        f.signed = f.signed.model_copy(update={"review": report.model_copy(update={"ci_run": 45})})
    if fault == "untrusted":
        f.signed = f.signed.model_copy(update={"signature": "b" * 128})
    if fault == "wrong_enrollment":
        f.signed = f.sign_record(report.model_copy(update={"enrollment_sha256": "d" * 64}))
    if fault == "expired":
        f.now += 1201
    if fault == "at_expiry":
        f.now += 1140
    if fault == "future":
        f.now -= 2
    if fault == "branch":
        repo.pr["head"]["ref"] = "codex/jarvis-" + "f" * 32
    if fault == "base":
        repo.pr["base"]["ref"] = "release"
    if fault == "draft":
        repo.pr["draft"] = True
    if fault == "commit":
        repo.pr["head"]["sha"] = "e" * 40
    if fault == "other_owner":
        repo.repository = lambda: {"owner": {"id": 90}}
    if fault == "wrong_repository":
        repo.pr["head"]["repo"]["id"] = 2
    if fault == "publisher":
        repo.pr["user"]["login"] = "another[bot]"
    if fault == "tree":
        f.signed = f.sign_record(
            report.model_copy(
                update={"subject": report.subject.model_copy(update={"tree": "f" * 40})}
            )
        )
    if fault == "code":
        repo.files(repo.code.changes[0].path, after=b"Other change\n")
    if fault == "high":
        repo.files(CODE, after=b"raise SystemExit\n")
        f.signed = f.sign_record(report.model_copy(update={"code": repo.code}))
    if fault == "ci":
        repo.check_runs[-1]["conclusion"] = "failure"
    if fault == "attempt":
        repo.run["run_attempt"] += 1
    if fault == "unresolved":
        repo.threads.append({"isResolved": False})
    if fault == "declined":
        repo.bot_reviews.append(
            {"user": {"id": 44}, "state": "CHANGES_REQUESTED", "commit_id": HEAD}
        )
    if fault == "scope":
        repo.scope = replace(repo.scope, workflow_id=5555)
    if fault in {"reviewer_overlap", "role_overlap"}:
        app_id = f.app.app_id if fault == "reviewer_overlap" else f.enrollment.publisher.app_id
        governance = f.enrollment.governance.model_copy(update={"app_id": app_id})
        f.enrollment = f.enrollment.model_copy(update={"governance": governance})
        f.signed = f.sign_record(
            report.model_copy(
                update={"enrollment_sha256": digest(f.enrollment.model_dump(mode="json"))}
            )
        )
    if fault == "no_date":
        f.installation_time = None
    if fault == "naive_install":
        f.installation_time = "2024-01-01T00:00:00"
    if fault == "future_install":
        f.installation_time = "2099-01-01T00:00:00Z"
    with pytest.raises(DomainError):
        f.deliver()
    assert not f.posts and not f.signs and not f.app.proof_path.exists()
    if fault in {"withdraw_before_mint", "no_date", "naive_install", "future_install"}:
        assert not any(method == "POST" for method, _ in f.requests)


@pytest.mark.parametrize(
    "fault",
    [
        "lost",
        "mismatch",
        "changed_after_post",
        "revoke",
        "withdraw_at_revoke",
        "rerun_at_revoke",
        "cancel_signing",
        "dismiss_signing",
        "signer_lost",
        "incorrect_signature",
        "expires_signing",
    ],
)
def test_ambiguous_or_changed_result_cannot_publish_proof_or_repeat(fixture, fault):
    f = fixture
    f.fault = fault
    with pytest.raises(DomainError) as error:
        f.deliver()
    assert "private" not in str(error.value) and "ghs_" not in str(error.value)
    assert len(f.posts) == 1 and not f.app.proof_path.exists()
    if fault == "revoke":
        assert not f.finishes and not f.signs
    if fault == "lost":
        f.fault = None
        assert not f.deliver().submitted
        assert f.app.confirms(f.repo.target, 12, BASE, HEAD, f.repo.bot_reviews[0])
    f.repo.bot_reviews = []
    f.fault = None
    with pytest.raises(DomainError):
        f.deliver()
    assert len(f.posts) == 1


@pytest.mark.parametrize(
    "case",
    [
        "missing",
        "torn",
        "duplicate",
        "foreign",
        "edited",
        "other_submission",
        "dismissed",
        "late_denial",
    ],
)
def test_reconcile_only_one_exact_retained_approval(fixture, case):
    f = fixture
    f.deliver()
    f.app.proof_path.unlink()
    (marker,) = (f.app.proof_path.parent / "review-claims").glob("*.claim")
    item = f.repo.bot_reviews[0]
    if case == "missing":
        marker.unlink()
    if case == "torn":
        marker.write_bytes(b"x")
    if case == "duplicate":
        f.repo.bot_reviews.append(copy.deepcopy(item))
    if case == "foreign":
        item["user"]["login"] = "different[bot]"
    if case == "edited":
        item["body"] += "!"
    if case == "other_submission":
        item["id"] += 1
    if case == "dismissed":
        item["state"] = "DISMISSED"
    if case == "late_denial":
        f.repo.bot_reviews.append({**item, "state": "CHANGES_REQUESTED", "id": 511})
    with pytest.raises(DomainError):
        f.deliver()
    assert not f.app.proof_path.exists() and len(f.posts) == 1


def _after_merge(f):
    from app.github_publication.observer_app import ReleaseRead

    receipt = f.deliver()
    repo = f.repo
    f.app.proof_path.unlink()
    repo.protected_merge()
    repo.pr.update(
        merged_at=datetime.fromtimestamp(f.now, UTC).isoformat(),
        merged_by={"type": "Bot", "id": 11, "login": "integrator[bot]"},
    )
    repo.run.update(id=19, head_branch="main", head_sha=MERGED, event="push", pull_requests=[])
    for check in repo.check_runs:
        check["head_sha"] = MERGED
    return ReleaseRead(
        repository_id=1,
        publisher_id=71,
        number=12,
        branch=BRANCH,
        base=BASE,
        head=HEAD,
        revision=MERGED,
        tree=T1,
        node_id=repo.pr["node_id"],
        integrator_id=11,
        review_id=receipt.review_id,
        code=repo.code,
        automatic=None,
    )


def test_separate_merged_refresh_never_resubmits_and_verifies_exact_approval(fixture):
    f = fixture
    release = _after_merge(f)
    f.requests.clear()
    f.observations.clear()
    # The signed record may be renewed by its independent author. Only
    # the time window can differ from the original immutable claim.
    old = f.signed.review
    f.signed = f.sign_record(old.model_copy(update={"issued_at": f.now, "expires_at": f.now + 600}))
    with pytest.raises(DomainError):
        f.deliver()
    assert not f.requests
    renewal = f.refresh(release)
    assert not renewal.submitted and renewal.review_id == 510
    assert f.purposes == ["review", "review-proof"]
    assert f.finishes == ["revoked", "revoked"]
    assert len(f.posts) == 1 and len(f.signs) == 2
    assert f.app.confirms(f.repo.target, 12, BASE, HEAD, f.repo.bot_reviews[0])
    assert f.observations[-1].subject.release == release
    assert f.requests == [
        ("GET", "/repos/operator/repository/installation"),
        ("POST", f"/app/installations/{f.app.installation_id}/access_tokens"),
        ("GET", f"/users/{f.app.login}"),
        ("DELETE", "/installation/token"),
    ]


@pytest.mark.parametrize(
    "case",
    [
        "missing_claim",
        "missing_observed",
        "wrong_record",
        "revalidated",
        "review_id",
        "base",
        "tree",
        "commit",
        "removed",
        "dismissed",
        "edited",
        "changed_at",
        "late_denial",
        "wrong_actor",
        "wrong_merge_time",
        "expired",
        "unprotected",
        "moved",
        "unresolved",
        "ci",
        "failed_push_on_close",
        "overprivileged",
        "revoke_release",
        "revoke",
        "cancel_signing",
        "dismiss_signing",
        "none",
        "changed_node",
        "other_commit",
    ],
)
def test_merged_refresh_holds_on_any_drift_without_effect_or_new_claim(fixture, case):
    f = fixture
    release = _after_merge(f)
    repo = f.repo
    original = f.signed.review
    item = repo.bot_reviews[0]
    directory = f.app.proof_path.parent / "review-claims"
    (marker,) = directory.glob("*.claim")
    f.fault = case
    if case == "missing_claim":
        marker.unlink()
    if case == "missing_observed":
        marker.with_suffix(".observed").unlink()
    if case == "wrong_record":
        f.signed = f.sign_record(original.model_copy(update={"review_record_sha256": "f" * 64}))
    if case == "revalidated":
        f.signed = f.sign_record(original.model_copy(update={"native_validation_sha256": "f" * 64}))
    if case == "review_id":
        release = release.model_copy(update={"review_id": 333})
    if case in ("base", "tree"):
        release = release.model_copy(update={case: "e" * 40})
    if case == "commit":
        release = release.model_copy(update={"revision": TRIAL})
    if case == "removed":
        repo.bot_reviews.clear()
    if case == "dismissed":
        item["state"] = "DISMISSED"
    if case == "edited":
        item["body"] += "!"
    if case == "changed_at":
        item["submitted_at"] = datetime.fromtimestamp(f.now - 1, UTC).isoformat()
    if case == "late_denial":
        repo.bot_reviews.append({**item, "user": {"id": 44}, "state": "CHANGES_REQUESTED"})
    if case == "wrong_actor":
        repo.pr["merged_by"]["login"] = "other[bot]"
    if case == "wrong_merge_time":
        repo.pr["merged_at"] = datetime.fromtimestamp(f.now - 2, UTC).isoformat()
    if case == "expired":
        f.now += 1140
    if case == "unprotected":
        repo.protected = False
    if case == "moved":
        repo.live = BASE
    if case == "unresolved":
        repo.threads.append({"isResolved": False})
    if case == "ci":
        repo.run["conclusion"] = "failure"
    if case == "none":
        release = None
    if case == "changed_node":
        repo.pr["node_id"] = "another-pr"
    if case == "other_commit":
        repo.files(repo.code.changes[0].path, after=b"Another file content")
    before = {p.name: p.read_bytes() for p in directory.iterdir()}
    f.requests.clear()
    with pytest.raises(DomainError):
        f.refresh(release)
    assert len(f.posts) == 1 and not f.app.proof_path.exists()
    assert before == {p.name: p.read_bytes() for p in directory.iterdir()}
    assert not any("/pulls/" in path or path == "/graphql" for _, path in f.requests)
    if case in {"missing_claim", "missing_observed", "revoke_release", "none", "expired"}:
        assert not f.requests
    if case not in {"cancel_signing", "dismiss_signing"}:
        assert len(f.signs) == 1


def test_unrestricted_reader_cannot_be_used_for_review_delivery(fixture):
    f = fixture
    with pytest.raises(DomainError):
        deliver_review(
            f.repo,
            f.repo.scope,
            f.enrollment,
            f.signed,
            provider=f.provider,
            sign_review=lambda _: b"unused",
            guard=lambda _: None,
        )
    assert not f.requests and not f.posts
