"""Exercise ordinary PR integration with independent signed reviews and Git object evidence."""

import base64
import copy
import json
import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from hashlib import sha1, sha256
from types import SimpleNamespace

import httpx
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from pydantic import SecretStr

from app.core.errors import DomainError
from app.github_publication.reviewer_app import ReviewerApp
from app.github_publication.transport import GitHubReader, RepositoryTarget
from app.models.development_validation import CodeState, FileChange
from app.routine_integration import (
    CI_JOBS,
    IntegrationScope,
    RoutineIntegrator,
    _review_check,
    governance_subject,
    prepare_canary_independent_review_check,
    prepare_canary_routine_check,
    prepare_independent_review_check,
    prepare_routine_check,
    readiness_identity,
    reconcile_independent_review_check,
    verify_main_rules,
)
from tests.test_routine_changes import CODE, DOC

BASE, HEAD, TRIAL, MERGED = (token * 40 for token in "abcd")
T0, T1 = "1" * 40, "2" * 40
BRANCH = "codex/jarvis-" + "0" * 32


@pytest.mark.parametrize(
    "review_app_id, review_source, governance_source, approval_count, error",
    [
        (None, None, 210, 1, None),
        (None, None, 210, 0, "ROUTINE_STRICT_BASE_REQUIRED"),
        (211, None, 210, 1, "ROUTINE_AUTOMATED_REVIEW_REQUIRED"),
        (211, 210, 210, 1, "ROUTINE_AUTOMATED_REVIEW_REQUIRED"),
        (211, 211, None, 1, "ROUTINE_GOVERNANCE_CHECK_REQUIRED"),
        (211, 211, 211, 1, "ROUTINE_GOVERNANCE_CHECK_REQUIRED"),
        (211, 211, 210, 1, None),
        (211, 211, 210, 0, "ROUTINE_STRICT_BASE_REQUIRED"),
    ],
)
def test_automatic_review_rules_require_independent_sources_and_counted_approval(
    repo, review_app_id, review_source, governance_source, approval_count, error
):
    rules = repo.rules()
    rules[0]["parameters"]["required_approving_review_count"] = approval_count
    checks = rules[1]["parameters"]["required_status_checks"]
    if governance_source is not None:
        checks.append(
            {"context": "jarvis/integration-authority", "integration_id": governance_source}
        )
    if review_source is not None:
        checks.append({"context": "jarvis/independent-review", "integration_id": review_source})
    rules.extend({"type": name} for name in ("deletion", "non_fast_forward"))
    if error is None:
        verify_main_rules(rules, governance_app_id=210, review_app_id=review_app_id)
    else:
        with pytest.raises(DomainError) as refused:
            verify_main_rules(rules, governance_app_id=210, review_app_id=review_app_id)
        assert refused.value.code == error


@pytest.mark.parametrize(
    "fault",
    [None, "revoked", "expired", "same_repository", "wrong_candidate", "wrong_key", "same_app"],
)
def test_first_canary_uses_only_exact_owner_authority_for_checks(repo, fault, monkeypatch):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    from app.routine_merge_authority import CanaryCheckAcceptance
    from app.self_build.policy import digest

    owner = Ed25519PrivateKey.generate()
    scope = replace(repo.scope, automatic=None)
    subject = governance_subject(repo, 12)
    now = datetime.now(UTC)
    reviewer = repo.target.reviewer_app
    approval = CanaryCheckAcceptance(
        subject=subject if fault != "wrong_candidate" else subject.model_copy(update={"tree": T0}),
        production_repository_id=1 if fault == "same_repository" else 2,
        app_id=210 if fault == "same_app" else 203,
        integrator_bot_id=scope.integrator_id,
        governance_app_id=210,
        review_app_id=reviewer.app_id,
        issued_at=now - timedelta(minutes=3),
        expires_at=now + timedelta(minutes=-1 if fault == "expired" else 5),
        signature="0" * 128,
    )
    payload = approval.model_dump(mode="json", exclude={"signature"})
    signature = owner.sign(b"jarvis-owner-canary-checks-v1\0" + digest(payload).encode("ascii"))
    approval = approval.model_copy(update={"signature": signature.hex()})
    if fault == "wrong_key":
        owner = Ed25519PrivateKey.generate()
    key = owner.public_key().public_bytes_raw().hex()

    withdrawn = False

    def revoked(_):
        return fault == "revoked" or withdrawn

    def review():
        return prepare_canary_independent_review_check(
            repo, scope, 12, approval, key, revoked=revoked
        )

    def governance():
        return prepare_canary_routine_check(
            repo, scope, subject, repo.code, approval, key, revoked=revoked
        )

    if fault:
        for issue in (review, governance):
            with pytest.raises(DomainError) as refused:
                issue()
            assert refused.value.code == "ROUTINE_OWNER_ACCEPTANCE_REQUIRED"
        return
    checks = repo.checks

    def revoke_during_read(*args, **kwargs):
        nonlocal withdrawn
        withdrawn = True
        return checks(*args, **kwargs)

    repo.checks = revoke_during_read
    with pytest.raises(DomainError) as rejected:
        review()
    assert rejected.value.code == "ROUTINE_OWNER_ACCEPTANCE_REQUIRED"
    withdrawn = False
    repo.checks = checks
    review_payload = review()
    assert review_payload["head_sha"] == subject.merge_commit
    repo.check_runs.append(
        dict(review_payload, id=630, app={"id": reviewer.app_id}, check_suite={"id": 9000})
    )
    assert governance()["external_id"] == subject.external_id("routine-low")
    assert scope.automatic is None
    # The second revocation lookup may outlast the independently signed
    # review even when owner authority is still good for several minutes.
    with monkeypatch.context() as clock:
        lookups = []

        def slow_revocation(digest):
            lookups.append(digest)
            if len(lookups) == 2:
                issued = int(reviewer.proof_path.read_text().split(":")[0])
                clock.setattr(time, "time", lambda: issued + 61)
            return False

        with pytest.raises(DomainError) as expired:
            prepare_canary_routine_check(
                repo, scope, subject, repo.code, approval, key, revoked=slow_revocation
            )
        assert len(lookups) == 2
        assert expired.value.code == "ROUTINE_AUTOMATED_REVIEW_REQUIRED"
    repo.checks = revoke_during_read
    with pytest.raises(DomainError) as rejected:
        governance()
    assert rejected.value.code == "ROUTINE_OWNER_ACCEPTANCE_REQUIRED"
    withdrawn = False
    repo.checks = checks
    repo.bot_reviews[0]["state"] = "DISMISSED"
    from app.routine_integration import reconcile_canary_independent_review_check

    def invalidate(identifier, app_id, before_send, *, expected, final_veto):
        original = repo.reviews

        def final_read(number):
            nonlocal withdrawn
            withdrawn = True
            return original(number)

        repo.reviews = final_read
        before_send()
        pytest.fail("revoked canary attempted an update")

    repo.invalidate_independent_review_check = invalidate
    with pytest.raises(DomainError) as rejected:
        reconcile_canary_independent_review_check(
            repo,
            scope,
            subject,
            1,
            630,
            approval,
            key,
            revoked=revoked,
            installation_guard=lambda: None,
        )
    assert withdrawn and rejected.value.code == "ROUTINE_OWNER_ACCEPTANCE_REQUIRED"

    class Expired(datetime):
        @classmethod
        def now(cls, tz=None):
            return approval.expires_at

    def delayed_revocation(_):
        monkeypatch.setattr("app.routine_merge_authority.datetime", Expired)
        return False

    with pytest.raises(DomainError) as expired:
        prepare_canary_routine_check(
            repo, scope, subject, repo.code, approval, key, revoked=delayed_revocation
        )
    assert expired.value.code == "ROUTINE_OWNER_ACCEPTANCE_REQUIRED"


@pytest.mark.parametrize(
    "fault", [None, "missing", "source", "neutral", "head", "review", "duplicate"]
)
def test_independent_review_check_requires_exact_success_from_the_enrolled_app(repo, fault):
    reviewer = repo.target.reviewer_app
    scope = replace(
        repo.scope,
        automatic=SimpleNamespace(review_app_id=reviewer.app_id, governance_app_id=210, app_id=203),
    )
    subject = governance_subject(repo, 12)
    expected = prepare_independent_review_check(repo, scope, 12)
    check = dict(expected, id=630, app={"id": reviewer.app_id})
    if fault == "source":
        check["app"] = {"id": 210}
    elif fault == "neutral":
        check["conclusion"] = "neutral"
    elif fault == "head":
        check["head_sha"] = BASE
    elif fault == "review":
        check["external_id"] = subject.external_id("independent-review-2")
    repo.check_runs = [check, check] if fault == "duplicate" else [check]
    if fault == "missing":
        repo.check_runs.clear()
    if fault is None:
        _review_check(repo, scope.automatic, subject, 1)
    else:
        with pytest.raises(DomainError) as refused:
            _review_check(repo, scope.automatic, subject, 1)
        assert refused.value.code == "ROUTINE_AUTOMATED_REVIEW_REQUIRED"


@pytest.mark.parametrize("bound", [True, False])
def test_latest_review_success_cannot_hide_same_review_withdrawal(repo, bound):
    reviewer = repo.target.reviewer_app
    pins = SimpleNamespace(review_app_id=reviewer.app_id, governance_app_id=210, app_id=203)
    subject = governance_subject(repo, 12)
    payload = prepare_independent_review_check(repo, replace(repo.scope, automatic=pins), 12)
    latest = dict(payload, id=93, app={"id": reviewer.app_id})
    earlier = dict(latest, id=92, conclusion="failure")
    if not bound:
        earlier["external_id"] = subject.external_id("independent-review-8")
    repo.checks = lambda sha, include_history=False: (
        [earlier, latest] if include_history else [latest]
    )
    if bound:
        with pytest.raises(DomainError):
            _review_check(repo, pins, subject, 1)
    else:
        _review_check(repo, pins, subject, 1)


@pytest.mark.parametrize("role", ["author", "publisher", "integrator"])
def test_independent_reviewer_app_cannot_share_a_candidate_role(repo, role):
    reviewer = repo.target.reviewer_app
    scope = replace(
        repo.scope,
        automatic=SimpleNamespace(review_app_id=reviewer.app_id, governance_app_id=210, app_id=203),
    )
    if role == "author":
        repo.pr["user"] = {"id": reviewer.bot_id}
    elif role == "publisher":
        scope = replace(scope, publisher_ids=(*scope.publisher_ids, reviewer.bot_id))
    elif role == "integrator":
        scope = replace(scope, integrator_id=reviewer.bot_id)
    with pytest.raises(DomainError) as refused:
        prepare_independent_review_check(repo, scope, 12)
    assert refused.value.code == "ROUTINE_AUTOMATED_REVIEW_REQUIRED"


def test_independent_review_withdraws_bound_duplicates_and_cannot_republish(repo, monkeypatch):
    app = repo.target.reviewer_app
    scope = replace(
        repo.scope,
        automatic=SimpleNamespace(review_app_id=app.app_id, governance_app_id=210, app_id=203),
    )
    subject = governance_subject(repo, 12)
    payload = prepare_independent_review_check(repo, scope, 12)
    check = dict(payload, id=630, app={"id": app.app_id})
    duplicate = dict(check, id=632)
    unrelated = dict(check, id=633, external_id="another-review")
    repo.check_runs = [check, duplicate, unrelated]
    attempts = []

    def invalidate(identifier, app_id, before_send, *, expected, final_veto):
        before_send()
        assert app_id == app.app_id
        assert expected == payload
        attempts.append(identifier)
        for item in repo.check_runs:
            if item["id"] == identifier:
                item["conclusion"] = "failure"

    repo.invalidate_independent_review_check = invalidate
    options = {"installation_guard": lambda: None}
    assert not reconcile_independent_review_check(repo, scope, subject, 1, 630, **options)
    with monkeypatch.context() as probe:
        probe.setattr(ReviewerApp, "confirms", lambda *_args: False)
        assert not reconcile_independent_review_check(repo, scope, subject, 1, 630, **options)
    repo.bot_reviews[0]["state"] = "DISMISSED"
    with pytest.raises(DomainError):
        reconcile_independent_review_check(repo, scope, subject, 1, 631, **options)
    assert reconcile_independent_review_check(repo, scope, subject, 1, 630, **options)
    assert not reconcile_independent_review_check(repo, scope, subject, 1, 630, **options)
    assert attempts == [630, 632]
    assert unrelated["conclusion"] == "success"
    repo.bot_reviews[0]["state"] = "APPROVED"
    with pytest.raises(DomainError) as refused:
        prepare_independent_review_check(repo, scope, 12)
    assert refused.value.code == "ROUTINE_AUTOMATED_REVIEW_CHECK_ALREADY_RECORDED"


@pytest.mark.parametrize(
    "change", ["closed", "draft", "retarget", "merge-preview", "newer-dismissed"]
)
def test_independent_review_withdraws_when_the_original_pr_subject_becomes_ineligible(repo, change):
    app = repo.target.reviewer_app
    scope = replace(
        repo.scope,
        automatic=SimpleNamespace(review_app_id=app.app_id, governance_app_id=210, app_id=203),
    )
    subject = governance_subject(repo, 12)
    payload = prepare_independent_review_check(repo, scope, 12)
    repo.check_runs = [dict(payload, id=630, app={"id": app.app_id})]
    attempts = []

    def invalidate(identifier, app_id, before_send, *, expected, final_veto):
        before_send()
        assert expected == payload
        attempts.append((identifier, app_id))

    repo.invalidate_independent_review_check = invalidate
    if change == "closed":
        repo.pr["state"] = "closed"
    elif change == "draft":
        repo.pr["draft"] = True
    elif change == "retarget":
        repo.pr["base"]["ref"] = "canary/alternate"
    elif change == "merge-preview":
        repo.pr["merge_commit_sha"] = MERGED
    else:
        repo.bot_reviews.append(
            dict(
                repo.bot_reviews[0],
                id=3,
                state="DISMISSED",
                submitted_at=datetime.now(UTC).isoformat(),
            )
        )
    assert reconcile_independent_review_check(
        repo, scope, subject, 1, 630, installation_guard=lambda: None
    )
    assert attempts == [(630, app.app_id)]


@pytest.mark.parametrize("order", ["later", "equal", "naive", "earlier"])
def test_review_decisions_follow_submission_time_instead_of_id(repo, order):
    app = repo.scope.second_reviewer
    repo.target = replace(repo.target, reviewer_app=app)
    scope = replace(
        repo.scope,
        automatic=SimpleNamespace(review_app_id=app.app_id, governance_app_id=210, app_id=203),
    )
    approval = repo.bot_reviews[1]
    repo.bot_reviews = [approval]
    payload = prepare_independent_review_check(repo, scope, 12)
    stamp = datetime.fromisoformat(approval["submitted_at"])
    if order == "naive":
        stamp = stamp.replace(tzinfo=None)
    elif order != "equal":
        stamp += timedelta(seconds=1 if order == "later" else -1)
    repo.bot_reviews.append(
        dict(approval, id=1, state="CHANGES_REQUESTED", submitted_at=stamp.isoformat())
    )
    if order == "earlier":
        assert prepare_independent_review_check(repo, scope, 12) == payload
    else:
        with pytest.raises(DomainError):
            prepare_independent_review_check(repo, scope, 12)
    repo.check_runs = [dict(payload, id=631, app={"id": app.app_id})]
    calls = []

    def invalidate(identifier, app_id, before_send, *, expected, final_veto):
        before_send()
        calls.append(identifier)

    repo.invalidate_independent_review_check = invalidate

    def withdraw():
        return reconcile_independent_review_check(
            repo, scope, governance_subject(repo, 12), 2, 631, installation_guard=lambda: None
        )

    if order in ("equal", "naive"):
        with pytest.raises(DomainError):
            withdraw()
        assert not calls
    else:
        assert withdraw() is (order == "later")
        assert calls == ([631] if order == "later" else [])


@pytest.mark.parametrize(
    "fault", [None, "duplicate", "missing", "size", "short", "bool", "drift", "id"]
)
def test_github_history_requires_consistent_distinct_complete_pages(repo, fault):
    pages = []

    def transport(request):
        assert request.method == "GET" and request.url.params["filter"] == "all"
        page = int(request.url.params["page"])
        pages.append(page)
        rows = [{"id": i} for i in (range(1, 101) if page == 1 else [101])]
        data = {"total_count": 101, "check_runs": rows}
        if fault == "short" and page == 1:
            rows.pop()
        if page == 2:
            if fault == "duplicate":
                rows[0]["id"] = 1
            elif fault == "id":
                rows[0]["id"] = True
            elif fault == "missing":
                del data["total_count"]
            elif fault == "size":
                rows.clear()
            elif fault == "drift":
                data["total_count"] = 102
            elif fault == "bool":
                data["total_count"] = True
        return httpx.Response(200, json=data)

    reader = GitHubReader(
        repo.target,
        SimpleNamespace(resolve=lambda: SecretStr("fixture")),
        transport=httpx.MockTransport(transport),
    )
    try:
        if fault:
            with pytest.raises(DomainError):
                reader.checks(TRIAL, include_history=True)
        else:
            assert len(reader.checks(TRIAL, include_history=True)) == 101
        assert pages == ([1] if fault == "short" else [1, 2])
    finally:
        reader.close()


@pytest.mark.parametrize("fault", [None, "wrong_commit", "unchanged_after_patch", "issuer_revoked"])
def test_independent_review_transport_reads_exact_history_and_verifies_withdrawal(repo, fault):
    reviewer = repo.target.reviewer_app
    subject = governance_subject(repo, 12)
    scope = replace(
        repo.scope,
        automatic=SimpleNamespace(review_app_id=reviewer.app_id, governance_app_id=210, app_id=203),
    )
    payload = prepare_independent_review_check(repo, scope, 12)
    check = dict(payload, id=630, app={"id": reviewer.app_id})
    if fault == "wrong_commit":
        check["head_sha"] = subject.head
    calls = []

    def transport(request):
        calls.append(request.method)
        if request.url.path.endswith("/commits/" + subject.merge_commit + "/check-runs"):
            assert request.url.params["filter"] == "all"
            return httpx.Response(200, json={"total_count": 1, "check_runs": [check]})
        assert request.url.path.endswith("/check-runs/630")
        if request.method == "PATCH":
            update = json.loads(request.content)
            assert update == {"status": "completed", "conclusion": "failure"}
            if fault != "unchanged_after_patch":
                check.update(update)
        return httpx.Response(200, json=check)

    active = True

    def guard():
        if not active:
            raise DomainError("REVOKED", "Issuer revoked", 409)

    def before_patch():
        nonlocal active
        active = fault != "issuer_revoked"

    reader = GitHubReader(
        repo.target,
        check_grant(repo, reviewer=True, guard=guard),
        transport=httpx.MockTransport(transport),
    )
    assert reader.checks(subject.merge_commit, include_history=True) == [check]
    if fault is None:
        reader.invalidate_independent_review_check(
            630, reviewer.app_id, before_patch, expected=payload
        )
    else:
        with pytest.raises(DomainError):
            reader.invalidate_independent_review_check(
                630, reviewer.app_id, before_patch, expected=payload
            )
    assert calls == (
        ["GET", "GET"]
        if fault in {"wrong_commit", "issuer_revoked"}
        else ["GET", "GET", "PATCH", "GET"]
    )


def check_pins(repo, *, reviewer=False):
    from app.routine_merge_authority import GOVERNANCE_CHECK, REVIEW_CHECK, CheckAppPins

    app = repo.target.reviewer_app
    return CheckAppPins(
        app_id=app.app_id if reviewer else 210,
        owner_id=app.owner_id,
        bot_id=app.bot_id if reviewer else 211,
        installation_id=app.installation_id if reviewer else 212,
        slug=app.slug if reviewer else "governance",
        context=REVIEW_CHECK if reviewer else GOVERNANCE_CHECK,
    )


@pytest.mark.parametrize("reviewer,review", [(True, False), (False, False), (True, True)])
@pytest.mark.parametrize(
    "case",
    [
        "ok",
        "key_unavailable",
        "wrong_app",
        "wrong_slug",
        "wrong_owner",
        "all",
        "suspended",
        "installation_scope",
        "token_scope",
        "second_repo",
        "bad_bot",
        "revoked",
        "exit_error",
    ],
)
def test_check_issuance_is_role_bound_and_revoked(repo, reviewer, review, case, monkeypatch):
    from app import routine_merge_authority as authority

    target = repo.target
    pins = check_pins(repo, reviewer=reviewer)
    permissions = {
        "contents": "read",
        "checks": "write",
        "pull_requests": "read",
        ("statuses" if reviewer else "actions"): "read",
    }
    installed = {
        **permissions,
        "metadata": "read",
        "pull_requests": "write" if reviewer else "read",
    }
    if review:
        permissions.update(checks="read", pull_requests="write")
    requests = []
    cancelled = False

    def guard():
        if cancelled:
            raise DomainError("STOPPED", "Stopped", 409)

    def key():
        if case == "key_unavailable":
            raise OSError("untrusted-key-provider-diagnostic")
        return SecretStr("fixture")

    def handler(request):
        nonlocal cancelled
        path = request.url.path
        requests.append((request.method, path))
        if path == f"/repos/{target.owner}/{target.name}/installation":
            assert request.headers["Authorization"].startswith("Bearer ey")
            if case == "installation_scope":
                installed["administration"] = "write"
            return httpx.Response(
                200,
                json={
                    "id": pins.installation_id,
                    "app_id": pins.app_id + int(case == "wrong_app"),
                    "created_at": "2024-01-01T00:00:00.123Z",
                    "app_slug": "other" if case == "wrong_slug" else pins.slug,
                    "target_id": pins.owner_id + int(case == "wrong_owner"),
                    "suspended_at": "now" if case == "suspended" else None,
                    "repository_selection": "all" if case == "all" else "selected",
                    "permissions": installed,
                },
            )
        if path == f"/app/installations/{pins.installation_id}/access_tokens":
            assert request.method == "POST" and request.headers["Authorization"].startswith(
                "Bearer ey"
            )
            assert json.loads(request.content) == {
                "repository_ids": [target.repository_id],
                "permissions": permissions,
            }
            result = {**permissions, "metadata": "read"}
            if case == "token_scope":
                result["contents"] = "write"
            repos = [{"id": target.repository_id}]
            if case == "second_repo":
                repos.append({"id": target.repository_id + 1})
            return httpx.Response(
                201,
                json={
                    "token": "ghs_fixture",
                    "permissions": result,
                    "repositories": repos,
                    "expires_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
                },
            )
        assert request.headers["Authorization"] == "Bearer ghs_fixture"
        if path == f"/users/{pins.slug}[bot]":
            cancelled = case == "revoked"
            return httpx.Response(
                200,
                json={
                    "id": pins.bot_id + int(case == "bad_bot"),
                    "login": pins.slug + "[bot]",
                    "type": "Bot",
                },
            )
        assert request.method == "DELETE" and path == "/installation/token"
        return httpx.Response(204)

    client = httpx.Client
    monkeypatch.setattr(
        authority.httpx,
        "Client",
        lambda **kw: client(**kw, transport=httpx.MockTransport(handler)),
    )
    from tests.test_routine_merge_authority import fixture_assertion

    provider = fixture_assertion(pins.app_id)
    if case == "key_unavailable":
        provider = replace(provider, issue=key)
    mint = authority.installation_credential(target, pins, provider, guard=guard, review=review)
    if case == "ok":
        with mint as grant:
            if review:
                assert grant.require_review(target) == 1704067201
                with pytest.raises(DomainError):
                    grant.require_check(target, pins.app_id, pins.context)
            else:
                grant.require_check(target, pins.app_id, pins.context)
                with pytest.raises(DomainError):
                    grant.require_review(target)
            with pytest.raises(DomainError):
                grant.require_check(
                    replace(target, repository_id=target.repository_id + 1),
                    pins.app_id,
                    pins.context,
                )
            with pytest.raises(DomainError):
                grant.require_check(target, pins.app_id + 1, pins.context)
            cancelled = True
            with pytest.raises(DomainError, match="Stopped"):
                grant.resolve()
        cancelled = False
        with pytest.raises(DomainError):
            grant.resolve()
    elif case == "exit_error":
        with pytest.raises(RuntimeError, match="interrupted"):
            with mint as grant:
                raise RuntimeError("interrupted")
        with pytest.raises(DomainError):
            grant.resolve()
    else:
        with pytest.raises(DomainError) as error:
            with mint:
                pytest.fail("invalid credential must not reach the producer")
        assert "untrusted-key-provider-diagnostic" not in str(error.value)
    if case in ("ok", "token_scope", "second_repo", "bad_bot", "revoked", "exit_error"):
        assert requests[-1] == ("DELETE", "/installation/token")
        assert [method for method, _ in requests].count("DELETE") == 1
    else:
        assert [method for method, _ in requests] == ([] if case == "key_unavailable" else ["GET"])


def check_grant(repo, *, reviewer=False, guard=lambda: None):
    from app.routine_merge_authority import InstallationCredential

    return InstallationCredential(
        SecretStr("fixture"),
        datetime.now(UTC) + timedelta(minutes=4),
        check_target=repo.target,
        check_pins=check_pins(repo, reviewer=reviewer),
        guard=guard,
    )


def reviewer(tmp_path, number, index):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    modulus = key.public_key().public_numbers().n.to_bytes(256, "big")
    proof = tmp_path / f"verifier-{index}.proof"
    app = ReviewerApp(
        20 + index,
        30 + index,
        10,
        40 + index,
        f"review-{index}",
        base64.b64encode(modulus).decode(),
        proof,
    )
    now = int(time.time())
    message = (
        f"jarvis-review-v1:{app.app_id}:{app.installation_id}:10:{app.bot_id}:{app.slug}:"
        f"1:operator/repository:main:{number}:{BASE}:{HEAD}:{index}:{now}:1"
    )
    signature = key.sign(message.encode(), padding.PKCS1v15(), hashes.SHA256())
    proof.write_text(f"{now}:1:" + base64.b64encode(signature).decode())
    record = dict(
        id=index,
        user=dict(id=app.bot_id, login=app.login, type="Bot"),
        state="APPROVED",
        commit_id=HEAD,
        submitted_at=datetime.fromtimestamp(now - 1, UTC).isoformat(),
    )
    return app, record


class Provider:
    def __init__(self, tmp_path):
        first, review = reviewer(tmp_path, 12, 1)
        second, other = reviewer(tmp_path, 12, 2)
        self.target = RepositoryTarget(
            1, "operator", "repository", "main", "codex/", reviewer_app=first
        )
        self.scope = IntegrationScope(
            allowed_paths=(DOC, CODE),
            publisher_ids=(10,),
            workflow_id=300,
            integrator_id=11,
            second_reviewer=second,
        )
        self.pr = dict(
            number=12,
            node_id="PR_12",
            auto_merge=None,
            user={"id": 10},
            state="open",
            draft=False,
            merged=False,
            mergeable=True,
            mergeable_state="clean",
            merge_commit_sha=TRIAL,
            base=dict(repo=dict(id=1), ref="main", sha=BASE),
            head=dict(repo=dict(id=1), ref=BRANCH, sha=HEAD),
        )
        self.live = BASE
        self.protected = True
        self.ruleset_only = False
        self.strict = True
        self.events = []
        self.claims = []
        self.check_runs = [
            dict(
                id=i + 1,
                app=dict(id=15368),
                name=name,
                head_sha=HEAD,
                check_suite={"id": 20},
                status="completed",
                conclusion="success",
            )
            for i, name in enumerate(sorted(CI_JOBS))
        ]
        self.run = dict(
            workflow_id=300,
            id=18,
            path=".github/workflows/ci.yml",
            repository={"id": 1},
            head_repository={"id": 1},
            head_sha=HEAD,
            head_branch=BRANCH,
            check_suite_id=20,
            run_attempt=1,
            event="pull_request",
            pull_requests=[{"number": 12, "base": {"sha": BASE}, "head": {"sha": HEAD}}],
            status="completed",
            conclusion="success",
        )
        self.bot_reviews = [review, other]
        self.threads = []
        self.files(DOC)

    def files(self, path, before=b"Old description\n", after=b"Updated description\n"):
        self.trees = {}
        self.blobs = {}
        for tree, raw in ((T0, before), (T1, after)):
            oid = sha1(f"blob {len(raw)}\0".encode() + raw).hexdigest()
            self.trees[tree] = dict(
                sha=tree,
                truncated=False,
                tree=[dict(path=path, type="blob", sha=oid, mode="100644")],
            )
            self.blobs[oid] = dict(
                encoding="base64", content=base64.b64encode(raw).decode(), sha=oid, size=len(raw)
            )
        self.code = CodeState(
            repository_identity="github.com/operator/repository",
            head_sha=HEAD,
            base_sha=BASE,
            changes=(
                FileChange(
                    path=path,
                    before_mode="100644",
                    after_mode="100644",
                    before_hash=sha256(before).hexdigest(),
                    after_hash=sha256(after).hexdigest(),
                ),
            ),
        )

    def repository(self):
        return dict(
            id=1,
            full_name="operator/repository",
            fork=False,
            owner={"id": 201},
            allow_merge_commit=True,
            allow_auto_merge=False,
            delete_branch_on_merge=False,
            permissions={"admin": False, "push": True},
        )

    def base_details(self):
        return dict(protected=self.protected, sha=self.live, classic_disabled=True)

    def base_ref(self):
        return self.live

    def pull_request(self, number):
        assert number == 12
        return self.pr

    def rules(self):
        return [
            {
                "ruleset_id": 42,
                "type": "pull_request",
                "parameters": {
                    "required_approving_review_count": 1,
                    "dismiss_stale_reviews_on_push": True,
                    "required_review_thread_resolution": True,
                },
            },
            {
                "ruleset_id": 42,
                "type": "required_status_checks",
                "parameters": {
                    "strict_required_status_checks_policy": self.strict,
                    "required_status_checks": [
                        {"context": name, "integration_id": 15368} for name in sorted(CI_JOBS)
                    ],
                },
            },
        ]

    def ruleset(self, identifier):
        assert identifier == 42
        return dict(id=42, target="branch", enforcement="active", bypass_actors=[])

    def protection(self):
        if self.ruleset_only:
            raise DomainError("GITHUB_ACCESS_DENIED", "GitHub repository access denied.", 403)
        return {}

    def checks(self, sha, *, include_history=False):
        # Actions reports the PR head. The two App checks are published on
        # the prospective merge commit and cannot satisfy a head query.
        return [row for row in self.check_runs if row["head_sha"] == sha]

    def statuses(self, sha):
        return []

    def reviews(self, number):
        return self.bot_reviews

    def review_threads(self, number):
        return HEAD, self.threads

    def _get(self, suffix, *, params=None):
        ref = suffix.split("/")[-1]
        if suffix.startswith("/git/commits/"):
            parents = {BASE: [], HEAD: [BASE], TRIAL: [BASE, HEAD], MERGED: [BASE, HEAD]}
            return dict(
                sha=ref,
                tree={"sha": T0 if ref == BASE else T1},
                parents=[{"sha": p} for p in parents[ref]],
            )
        if suffix.startswith("/git/trees/"):
            assert params == {"recursive": "1"}
            return self.trees[ref]
        if suffix.startswith("/git/blobs/"):
            return self.blobs[ref]
        if suffix == "/actions/workflows/300/runs":
            return {"total_count": 1, "workflow_runs": [self.run]}
        raise AssertionError(suffix)

    def _request(self, method, path, **kwargs):
        if method == "GET" and path == "/user":
            return {"id": 11}
        kwargs.pop("before_send")()
        self.events.append((method, path, kwargs))
        if method == "POST":
            assert path == "/graphql"
            self.pr["draft"] = False
            return {
                "data": {
                    "markPullRequestReadyForReview": {
                        "clientMutationId": kwargs["body"]["variables"]["request"],
                        "pullRequest": {
                            "id": "PR_12",
                            "number": 12,
                            "isDraft": False,
                            "headRefOid": HEAD,
                            "baseRefOid": BASE,
                        },
                    }
                }
            }
        raise AssertionError("Unexpected write")

    def protected_merge(self):
        """Observe a fixture representing an ordinary merge by the enrolled user."""
        self.pr.update(merged=True, state="closed", merge_commit_sha=MERGED, merged_by={"id": 11})
        self.live = MERGED

    def advance(self):
        def claim(phase, evidence, *, reviews=(), before_send=False):
            if before_send:
                return
            self.claims.append((phase, evidence))
            return "ready-id" if phase == "ready" else readiness_identity(evidence)

        return RoutineIntegrator(self, self.scope).advance(
            12,
            BRANCH,
            self.code,
            revalidate=lambda: self.code,
            claim=claim,
        )


@pytest.fixture
def repo(tmp_path):
    return Provider(tmp_path)


@pytest.mark.parametrize("draft", [False, True])
def test_ordinary_handoff_cannot_bootstrap_preview_only_app_checks(repo, draft):
    from app.routine_merge_authority import GOVERNANCE_CHECK, REVIEW_CHECK

    original = repo.rules
    contexts = [(GOVERNANCE_CHECK, 210), (REVIEW_CHECK, repo.target.reviewer_app.app_id)]

    def rules():
        items = original()
        items[1]["parameters"]["required_status_checks"].extend(
            {"context": name, "integration_id": app} for name, app in contexts
        )
        return items

    repo.rules = rules
    repo.pr.update(draft=draft, mergeable_state="draft" if draft else "clean")
    for i, (name, app) in enumerate(contexts, 101):
        repo.check_runs.append(
            dict(
                id=i,
                name=name,
                app={"id": app},
                head_sha=TRIAL,
                check_suite={"id": i + 1},
                conclusion="success",
                status="completed",
            )
        )
    assert {r["name"] for r in repo.checks(HEAD)} == CI_JOBS
    assert {r["name"] for r in repo.checks(TRIAL)} == {GOVERNANCE_CHECK, REVIEW_CHECK}
    with pytest.raises(DomainError) as refused:
        repo.advance()
    assert refused.value.code == "ROUTINE_PR_NOT_READY"
    assert not repo.events and not repo.claims


@pytest.fixture
def protected(tmp_path, repo, monkeypatch):
    from types import SimpleNamespace as NS

    from app import operating_integration as integration
    from app.main import create_app
    from app.routine_integration import require
    from tests.test_task_leases import database_url

    app = create_app(database_url=database_url(tmp_path / "readiness.db"))
    try:
        auth = app.state.operating_authorization
        task = "task-demo"
        ref = integration.DraftReference("policy", BRANCH.removeprefix("codex/"), "publication")
        approval = NS(
            policy_id=ref.policy_id,
            policy_sha256="f" * 64,
            policy=NS(runtime_actor_id="actor", task_id=task, base_sha=BASE),
        )
        snapshot = NS(
            operation_id=ref.operation_id,
            pr_number=12,
            plan=NS(
                branch=BRANCH,
                repository_id=1,
                commit_sha=HEAD,
                approved_base_sha=BASE,
                validation_journal_digest="e" * 64,
            ),
        )
        service = NS(
            native=NS(
                app=app,
                preparation=NS(runtime=app.state.agent_runtime_service),
                repository=NS(lookup=lambda session, workspace: NS(task_id=task)),
            ),
            target=repo.target,
            hosted_ci_guard=lambda: None,
            validation=NS(boundary_guard=lambda: None),
        )
        host = integration.ProtectedIntegration(
            service, repo.scope, installation_guard=lambda: None
        )
        host.authorized = lambda session, reference: approval
        measurement = NS(finished_at=datetime.now(UTC))
        validation = NS(
            digest=snapshot.plan.validation_journal_digest,
            intent=NS(plan=NS(code_state=repo.code)),
            steps=(NS(receipt=NS(measurement=measurement)),),
        )
        host._publication = lambda reference, reader: (snapshot, validation)
        monkeypatch.setattr(
            app.state.agent_runtime_service, "authenticate_actor", lambda actor: actor
        )
        monkeypatch.setattr(integration, "GitHubReader", lambda *args: repo)
        monkeypatch.setattr(integration, "WindowsCredentialBroker", lambda name: None)
        repo.close = lambda: None

        def handoff(session, actor, row, current):
            assert row.task_id == task and current == snapshot and actor == "actor"
            require(
                auth.linked_event(session, approval, "task.cancelled") is None,
                "ROUTINE_HANDOFF_REQUIRED",
            )

        host._handoff = handoff

        def cancel():
            with auth.leases._write() as session:
                auth.emit(session, "task.cancelled", task, "operator", {"policy_id": ref.policy_id})

        def event(kind):
            with auth.leases.session_factory() as session:
                return auth.linked_event(session, approval, kind)

        yield NS(
            host=host,
            ref=ref,
            approval=approval,
            event=event,
            cancel=cancel,
            integration=integration,
            measurement=measurement,
        )
    finally:
        app.state.engine.dispose()


@pytest.mark.parametrize("defect", ["none", "publisher", "node", "scope", "policy", "tree"])
def test_only_durable_exact_integrator_readiness_allows_merge(protected, repo, defect):
    p = protected
    if defect != "publisher":
        repo.pr.update(draft=True, mergeable_state="draft")
        assert p.host.advance(p.ref).state == "ready_for_review"
        assert p.event(p.integration.READY_CONFIRMED)
        repo.pr.update(mergeable_state="clean")
    if defect == "node":
        repo.pr["node_id"] = "foreign"
    elif defect == "scope":
        p.host.scope = replace(repo.scope, allowed_paths=(DOC,))
    elif defect == "policy":
        p.approval.policy_sha256 = "1" * 64
    elif defect == "tree":
        original = repo._get

        def changed(path, **kwargs):
            if path == "/git/trees/" + "7" * 40:
                return {**original("/git/trees/" + T1, **kwargs), "sha": "7" * 40}
            data = original(path, **kwargs)
            if path in {"/git/commits/" + HEAD, "/git/commits/" + TRIAL}:
                data["tree"]["sha"] = "7" * 40
            return data

        repo._get = changed
    if defect == "none":
        assert p.host.advance(p.ref).state == "awaiting_protected_merge"
        repo.protected_merge()
        assert p.host.advance(p.ref).state == "merged"
        assert [e[0] for e in repo.events] == ["POST"]
        assert p.event(p.integration.MERGE_CLAIM)
    else:
        with pytest.raises(DomainError) as held:
            p.host.advance(p.ref)
        assert held.value.code == (
            "ROUTINE_READINESS_REQUIRED" if defect == "publisher" else "ROUTINE_READINESS_CHANGED"
        )
        assert not p.event(p.integration.MERGE_CLAIM)
        assert all(e[0] != "PUT" for e in repo.events)


@pytest.mark.parametrize("defect", ["lost", "id", "number", "mutation"])
def test_ambiguous_post_cannot_be_replayed_or_treated_as_success(protected, repo, defect):
    p = protected
    repo.pr.update(draft=True, mergeable_state="draft")
    original = repo._request

    def altered(method, path, **kwargs):
        response = original(method, path, **kwargs)
        if method == "POST":
            data = response["data"]["markPullRequestReadyForReview"]
            if defect == "lost":
                raise DomainError("AMBIGUOUS", "lost response", 409)
            if defect == "mutation":
                data["clientMutationId"] = "foreign"
            else:
                data["pullRequest"][defect] = "foreign"
        return response

    repo._request = altered
    with pytest.raises(DomainError):
        p.host.advance(p.ref)
    assert p.event(p.integration.READY_CLAIM)
    assert p.event(p.integration.READY_CONFIRMED) is None
    p.host._due = lambda *args: 1
    for draft in (False, True):
        repo.pr.update(draft=draft, mergeable_state="draft" if draft else "clean")
        with pytest.raises(DomainError):
            p.host.advance(p.ref)
    assert [e[0] for e in repo.events] == ["POST"]


@pytest.mark.parametrize("phase", ["ready", "merge"])
def test_rejection_during_final_remote_checks_blocks_write(protected, repo, phase):
    p = protected
    repo.pr.update(draft=True, mergeable_state="draft")
    if phase == "merge":
        p.host.advance(p.ref)
        repo.pr.update(mergeable_state="clean")
    remote = repo._request
    checks = []

    def reject(method, path, **kwargs):
        if path == "/user":
            checks.append(method)
            if len(checks) == 2:
                p.cancel()
        return remote(method, path, **kwargs)

    repo._request = reject
    with pytest.raises(DomainError) as held:
        p.host.advance(p.ref)
    assert held.value.code == "ROUTINE_HANDOFF_REQUIRED"
    assert len(checks) == 2
    assert (
        p.event(p.integration.READY_CLAIM if phase == "ready" else p.integration.MERGE_CLAIM)
        is None
    )
    assert len(repo.events) == (0 if phase == "ready" else 1)


@pytest.mark.parametrize("phase", ["ready", "merge"])
@pytest.mark.parametrize("veto", ["owner", "isolation"])
def test_local_rejection_during_post_claim_reads_prevents_write(request, repo, phase, veto):
    protected = request.getfixturevalue("unattended" if phase == "merge" else "protected")
    if phase == "ready":
        repo.pr.update(draft=True, mergeable_state="draft")
    event = protected.host._event
    pull = repo.pull_request
    claimed = cancelled = False

    def capture(*args, **kwargs):
        nonlocal claimed
        result = event(*args, **kwargs)
        claimed = kwargs.get("before_send", False)
        return result

    def cancel(number):
        nonlocal cancelled
        if claimed and not cancelled:
            if veto == "isolation":
                protected.host.service.validation.boundary_guard = lambda: False
            else:
                protected.cancel()
            cancelled = True
        return pull(number)

    protected.host._event = capture
    repo.pull_request = cancel
    with pytest.raises(DomainError) as held:
        protected.host.advance(protected.ref)
    assert (
        claimed
        and cancelled
        and held.value.code
        == ("ROUTINE_VALIDATION_CHANGED" if veto == "isolation" else "ROUTINE_HANDOFF_REQUIRED")
    )
    assert len(repo.events) == (0 if phase == "ready" else 1)


def _advance_clock(monkeypatch, protected, fault):
    from types import SimpleNamespace

    from app.github_publication import reviewer_app

    seconds = 61 if fault == "review" else 15
    later = datetime.now(UTC) + timedelta(seconds=seconds)
    monkeypatch.setattr(
        protected.integration, "datetime", SimpleNamespace(now=lambda zone: later.astimezone(zone))
    )
    monkeypatch.setattr(reviewer_app, "time", SimpleNamespace(time=later.timestamp))


@pytest.mark.parametrize(
    "phase,fault", [("ready", "receipt"), ("merge", "receipt"), ("merge", "review")]
)
def test_expiry_on_final_provider_read_blocks_claim(protected, repo, phase, fault, monkeypatch):
    p = protected
    repo.pr.update(draft=True, mergeable_state="draft")
    if phase == "merge":
        p.host.advance(p.ref)
        repo.pr.update(mergeable_state="clean")
    if fault == "receipt":
        p.measurement.finished_at -= timedelta(seconds=3590)
    remote = repo._request
    users = []

    def read(method, path, **kwargs):
        if path == "/user":
            users.append(method)
        return remote(method, path, **kwargs)

    pull = repo.pull_request

    def final_pull(number):
        result = pull(number)
        if len(users) == 2:
            _advance_clock(monkeypatch, p, fault)
        return result

    repo._request = read
    repo.pull_request = final_pull
    with pytest.raises(DomainError) as held:
        p.host.advance(p.ref)
    assert held.value.code == (
        "ROUTINE_VALIDATION_EXPIRED" if fault == "receipt" else "ROUTINE_AUTOMATED_REVIEW_REQUIRED"
    )
    assert len(users) == 2
    assert (
        p.event(p.integration.READY_CLAIM if phase == "ready" else p.integration.MERGE_CLAIM)
        is None
    )
    assert len(repo.events) == (0 if phase == "ready" else 1)


@pytest.mark.parametrize(
    "phase,fault",
    [
        ("ready", "cancel"),
        ("ready", "receipt"),
    ],
)
def test_credential_resolution_after_claim_cannot_outlive_authority(
    protected, repo, phase, fault, monkeypatch
):
    import httpx
    from pydantic import SecretStr

    from app.github_publication.transport import GitHubReader

    p = protected
    repo.pr.update(draft=True, mergeable_state="draft")
    if phase == "merge":
        p.host.advance(p.ref)
        repo.pr.update(mergeable_state="clean")
    if fault == "receipt":
        p.measurement.finished_at -= timedelta(seconds=3590)
    claim = p.integration.READY_CLAIM if phase == "ready" else p.integration.MERGE_CLAIM
    resolved, sent = [], []

    def revoked(session, ref):
        raise DomainError("ROUTINE_AUTHORITY_CHANGED", "revoked", 409)

    class Store:
        def resolve(self):
            resolved.append(p.event(claim))
            if fault == "cancel":
                p.cancel()
            elif fault == "revoke":
                p.host.authorized = revoked
            else:
                _advance_clock(monkeypatch, p, fault)
            return SecretStr("fixture")

    def transport(request):
        sent.append(request.method)
        return httpx.Response(200, json={})

    reader = GitHubReader(repo.target, Store(), transport=httpx.MockTransport(transport))
    original = repo._request

    def request(method, path, **kwargs):
        if method == "GET":
            return original(method, path, **kwargs)
        return reader._request(method, path, **kwargs)

    repo._request = request
    try:
        with pytest.raises(DomainError) as held:
            p.host.advance(p.ref)
        assert (
            held.value.code
            == {
                "cancel": "ROUTINE_HANDOFF_REQUIRED",
                "revoke": "ROUTINE_AUTHORITY_CHANGED",
                "receipt": "ROUTINE_VALIDATION_EXPIRED",
                "review": "ROUTINE_AUTOMATED_REVIEW_REQUIRED",
            }[fault]
        )
        assert len(resolved) == 1 and resolved[0] is not None
        assert not sent
    finally:
        reader.close()


@pytest.mark.parametrize("ruleset_only", [False, True])
def test_exact_low_risk_pr_uses_one_review_normal_merge_and_postmerge_tree(repo, ruleset_only):
    repo.ruleset_only = ruleset_only
    repo.bot_reviews.pop()
    result = repo.advance()
    assert (
        result.state == "awaiting_protected_merge" and result.commit is None and result.tree == T1
    )
    assert [entry[0] for entry in repo.claims] == ["merge"]
    assert not repo.events


@pytest.mark.parametrize("phase", ["claim", "release_ci", "governance_final", "review_final"])
def test_signed_review_must_still_be_fresh_when_returning_a_decision(repo, monkeypatch, phase):
    app = repo.target.reviewer_app
    issued = int(app.proof_path.read_text().split(":")[0])
    monkeypatch.setattr(time, "time", lambda: issued + 59)

    def expire():
        monkeypatch.setattr(time, "time", lambda: issued + 61)

    if phase == "claim":

        def delayed(*args, **kwargs):
            expire()
            return readiness_identity(args[1])

        def decide():
            return RoutineIntegrator(repo, repo.scope).advance(
                12, BRANCH, repo.code, revalidate=lambda: repo.code, claim=delayed
            )

    elif phase == "release_ci":
        repo.advance()
        _, claim = repo.claims[0]
        repo.protected_merge()
        engine = RoutineIntegrator(repo, repo.scope)
        result = engine.reconcile(claim, BRANCH)
        repo.run.update(event="push", id=19, head_branch="main", head_sha=MERGED, pull_requests=[])
        for check in repo.check_runs:
            check["head_sha"] = MERGED
        original = repo.checks

        def delayed_checks(sha, **kwargs):
            expire()
            return original(sha, **kwargs)

        repo.checks = delayed_checks

        def decide():
            return engine.validate_release(claim, BRANCH, repo.code, result)

    else:
        scope = replace(
            repo.scope,
            automatic=SimpleNamespace(review_app_id=app.app_id, governance_app_id=210, app_id=203),
        )
        subject = governance_subject(repo, 12)
        if phase == "governance_final":
            payload = prepare_independent_review_check(repo, scope, 12)
            repo.check_runs.append(
                dict(payload, id=630, app={"id": app.app_id}, check_suite={"id": 9000})
            )
        original_get = repo._get
        previews = []

        def delayed_tree(path, **kwargs):
            if path == "/git/commits/" + TRIAL:
                previews.append(True)
                if len(previews) == 2:
                    expire()
            return original_get(path, **kwargs)

        repo._get = delayed_tree

        def decide():
            if phase == "review_final":
                return prepare_independent_review_check(repo, scope, 12)
            return prepare_routine_check(repo, scope, subject, repo.code)

    with pytest.raises(DomainError) as refused:
        decide()
    assert refused.value.code == "ROUTINE_AUTOMATED_REVIEW_REQUIRED"
    assert not repo.events


def test_pr_retargeted_at_claim_cannot_trigger_a_remote_write_or_release(protected, repo):
    p = protected
    repo.pr.update(draft=True, mergeable_state="draft")
    p.host.advance(p.ref)
    repo.pr.update(mergeable_state="clean")
    original = p.host._event

    def retarget(ref, kind, evidence, **kwargs):
        result = original(ref, kind, evidence, **kwargs)
        if kind == p.integration.MERGE_CLAIM:
            repo.pr["base"]["ref"] = "different-branch"
        return result

    p.host._event = retarget
    assert p.host.advance(p.ref).state == "awaiting_protected_merge"
    repo.protected_merge()
    with pytest.raises(DomainError):
        p.host.advance(p.ref)
    assert p.event(p.integration.MERGED) is None
    assert [e[0] for e in repo.events] == ["POST"]


@pytest.fixture
def unattended(protected, repo, monkeypatch):
    from contextlib import contextmanager
    from types import SimpleNamespace

    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    from app.routine_merge_authority import (
        CANARY_CASES,
        GOVERNANCE_CHECK,
        GitHubCanary,
        GovernanceSubject,
        MergeAdapters,
        MergeAppPins,
        certify_github_canary,
        seal_ruleset_readback,
    )
    from app.self_build.policy import digest

    key = Ed25519PrivateKey.generate()
    repo.witness_key = Ed25519PrivateKey.generate()
    canary = GitHubCanary(
        repository_id=2,
        app_id=203,
        destination_ruleset_id=43,
        pr=2,
        approved_head=HEAD,
        denied_head=HEAD,
        denied_destination="refs/heads/codex/future",
        main_before_denial=BASE,
        main_after_denial=BASE,
        alternate_before_denial=BASE,
        alternate_after_denial=BASE,
        final_main=MERGED,
        merge_commit=MERGED,
        github_evidence={case: str(i) for i, case in enumerate(sorted(CANARY_CASES), 1)},
        destination_updated_at=datetime(2026, 12, 27, tzinfo=UTC),
        destination_version_id=1,
    )
    pins = MergeAppPins(
        app_id=203,
        installation_id=204,
        bot_id=repo.scope.integrator_id,
        owner_id=201,
        slug="routine-integration",
        destination_ruleset_id=43,
        governance_app_id=210,
        denial_witness_key=repo.witness_key.public_key().public_bytes_raw().hex(),
        rules_verifier_key=key.public_key().public_bytes_raw().hex(),
        canary_sha256=digest(canary.model_dump(mode="json")),
    )
    repo.scope = replace(repo.scope, automatic=pins)
    protected.host.scope = repo.scope
    original_rules = repo.rules

    def rules():
        items = original_rules()
        items[1]["parameters"]["required_status_checks"].append(
            {"context": GOVERNANCE_CHECK, "integration_id": pins.governance_app_id}
        )
        items.extend({"type": name, "ruleset_id": 42} for name in ("deletion", "non_fast_forward"))
        return items

    repo.rules = rules
    repo.ruleset = lambda identifier: dict(
        id=identifier,
        target="branch",
        enforcement="active",
        bypass_actors=[],
        updated_at="2026-12-27T00:00:00Z",
        version_id=1,
        conditions={
            "ref_name": {
                "include": ["~ALL" if identifier == 43 else "refs/heads/main"],
                "exclude": ["refs/heads/main"] if identifier == 43 else [],
            }
        },
        rules=(
            [{"type": "update", "parameters": {"update_allows_fetch_and_merge": False}}]
            if identifier == 43
            else [
                {key: val for key, val in rule.items() if key != "ruleset_id"} for rule in rules()
            ]
        ),
    )
    canary_pr = dict(
        number=2,
        merged_at="2026-12-28T00:00:00Z",
        merged=True,
        merge_commit_sha=MERGED,
        merged_by={"id": 11, "type": "Bot", "login": "routine-integration[bot]"},
        base={"ref": "main", "repo": {"id": 2}, "sha": BASE},
        head={"sha": HEAD, "repo": {"id": 2}},
    )
    denial = dict(
        id=int(canary.github_evidence["retarget_denied_with_both_refs_unchanged"]),
        repository_id=2,
        actor_id=11,
        ref=canary.denied_destination,
        before_sha=BASE,
        after_sha=TRIAL,
        pushed_at="2026-12-27T23:00:00Z",
        result="fail",
        rule_evaluations=[
            dict(
                rule_source={"id": 43, "type": "ruleset"},
                rule_type="update",
                enforcement="active",
                result="fail",
            )
        ],
    )
    check_denial = dict(
        id=int(canary.github_evidence["required_check_denied"]),
        repository_id=2,
        actor_id=11,
        ref="refs/heads/main",
        before_sha=BASE,
        after_sha=TRIAL,
        pushed_at="2026-12-27T23:00:00Z",
        result="fail",
        rule_evaluations=[
            dict(
                rule_source={"id": 42, "type": "ruleset"},
                rule_type="required_status_checks",
                details='Required status check "frontend" is expected.',
                enforcement="active",
                result="fail",
            )
        ],
    )
    review_denial = dict(
        id=int(canary.github_evidence["required_review_denied"]),
        repository_id=2,
        actor_id=11,
        ref="refs/heads/main",
        before_sha=BASE,
        after_sha=TRIAL,
        pushed_at="2026-12-27T23:00:00Z",
        result="fail",
        rule_evaluations=[
            dict(
                rule_source={"id": 42, "type": "ruleset"},
                rule_type="pull_request",
                details="At least 1 approving review is required by reviewers with write access.",
                enforcement="active",
                result="fail",
            )
        ],
    )
    responses = {
        "/rulesets/rule-suites/"
        + canary.github_evidence["retarget_denied_with_both_refs_unchanged"]: denial,
        "/rulesets/rule-suites/" + canary.github_evidence["required_check_denied"]: check_denial,
        "/rulesets/rule-suites/" + canary.github_evidence["required_review_denied"]: review_denial,
        "/git/commits/" + MERGED: {
            "sha": MERGED,
            "parents": [{"sha": BASE}, {"sha": HEAD}],
            "tree": {"sha": T1},
        },
        "/git/commits/" + TRIAL: {
            "sha": TRIAL,
            "parents": [{"sha": BASE}, {"sha": HEAD}],
            "tree": {"sha": T1},
        },
        "/branches/codex%2Ffuture": {"commit": {"sha": BASE}},
    }
    canary_reader = SimpleNamespace(
        target=SimpleNamespace(
            repository_id=2, base_branch="main", owner="operator", name="canary"
        ),
        ruleset=repo.ruleset,
        rules=repo.rules,
        base_details=repo.base_details,
        _get=responses.__getitem__,
        repository=lambda: {"id": 2, "owner": {"id": 201}, "fork": False},
        pull_request=lambda _: canary_pr,
        base_ref=lambda: MERGED,
    )
    canary = canary.model_copy(
        update={
            "destination_witness": _signed_exchange(repo, denial, name="canary", pr=2),
            "check_witness": _signed_exchange(repo, check_denial, name="canary", pr=2),
            "review_witness": _signed_exchange(repo, review_denial, name="canary", pr=2),
        }
    )
    pins = pins.model_copy(update={"canary_sha256": digest(canary.model_dump(mode="json"))})
    repo.scope = replace(repo.scope, automatic=pins)
    protected.host.scope = repo.scope
    certified = certify_github_canary(canary_reader, repo.target, pins, canary, key)
    subject = GovernanceSubject(
        repository_id=1,
        pr=12,
        destination="refs/heads/main",
        base=BASE,
        head=HEAD,
        merge_commit=TRIAL,
        tree=T1,
    )
    eligibility = dict(
        id=99,
        name=GOVERNANCE_CHECK,
        app={"id": 210},
        head_sha=TRIAL,
        status="completed",
        conclusion="success",
        check_suite={"id": 42},
        external_id=subject.external_id("routine-low"),
    )
    original = repo._request
    repo.mint_attempts = []

    @contextmanager
    def token(_target, _pins, _key, *, merge=False, guard, before_issue=None):
        if merge and hasattr(repo, "during_installation_lookup"):
            repo.during_installation_lookup()
        guard()
        if merge:
            before_issue()
        repo.mint_attempts.append(merge)
        yield None

    def request(method, path, **kwargs):
        if method != "PUT":
            return original(method, path, **kwargs)
        assert path == "/repos/operator/repository/pulls/12/merge"
        assert kwargs["body"] == {"sha": HEAD, "merge_method": "merge"}
        kwargs["before_send"]()
        repo.events.append(("PUT", path))
        repo.protected_merge()
        repo.pr["merged_by"].update(type="Bot", login="routine-integration[bot]")
        return {"merged": True, "sha": MERGED}

    repo.legacy_canary = certified
    repo.canary_reader = canary_reader
    repo.rules_key = key
    monkeypatch.setattr(protected.integration, "installation_credential", token)
    repo._request = request
    protected.host.merge_adapters = MergeAdapters(
        signing_key=lambda: None,
        ruleset_readback=lambda: seal_ruleset_readback(repo, pins, certified, key),
    )
    repo.pr.update(draft=True, mergeable_state="draft")
    assert protected.host.advance(protected.ref).state == "ready_for_review"
    repo.pr.update(mergeable_state="clean")
    repo.check_runs.append(eligibility)
    return protected


@pytest.mark.parametrize(
    "fault",
    [
        "thread",
        "missing",
        "ambiguous",
        "wrong_source",
        "mixed",
        "aggregate",
        "invented",
        "spurious",
    ],
)
def test_counted_canary_requires_an_isolated_provider_denial(unattended, repo, fault):
    from app.routine_merge_authority import certify_github_canary

    record = repo.legacy_canary.observed
    category = (
        "required_review_denied"
        if fault in {"thread", "missing", "ambiguous", "wrong_source"}
        else "required_check_denied"
    )
    suite = repo.canary_reader._get("/rulesets/rule-suites/" + record.github_evidence[category])
    row = suite["rule_evaluations"][0]
    if fault == "missing":
        row.pop("details", None)
    elif fault == "wrong_source":
        row["rule_source"] = {"id": 42, "type": "protected_branch"}
    else:
        row["details"] = {
            "thread": "All conversations must be resolved.",
            "ambiguous": "At least 1 approving review is required by reviewers with write access. Other failures.",
            "mixed": 'Required status check "frontend" is expected. Another check is expected.',
            "aggregate": "2 of 13 required status checks are expected.",
            "invented": json.dumps({"context": "frontend"}),
            "spurious": 'Required status check "extra-ci" is expected.',
        }[fault]
    with pytest.raises(DomainError) as refused:
        certify_github_canary(
            repo.canary_reader, repo.target, repo.scope.automatic, record, repo.rules_key
        )
    assert refused.value.code == "ROUTINE_DESTINATION_UNVERIFIED"


@pytest.mark.parametrize(
    "name,case",
    [
        ("destination_witness", "retarget_denied_with_both_refs_unchanged"),
        ("check_witness", "required_check_denied"),
        ("review_witness", "required_review_denied"),
    ],
)
@pytest.mark.parametrize(
    "fault", ["absent", "ref-update", "other-pr", "other-tree", "digest", "request-id"]
)
def test_canary_requires_distinct_authenticated_merge_exchanges(
    unattended, repo, name, case, fault
):
    from app.routine_merge_authority import certify_github_canary
    from app.self_build.policy import digest

    record = repo.legacy_canary.observed
    suite = repo.canary_reader._get("/rulesets/rule-suites/" + record.github_evidence[case])
    other = record.review_witness if name != "review_witness" else record.check_witness
    overrides = {
        "absent": {},
        "ref-update": {"path": "/repos/operator/canary/git/refs/heads/main"},
        "other-tree": {"tree": T0},
        "other-pr": {},
        "digest": {"suite_sha256": "9" * 64},
        "request-id": {"request_id": other.exchange.request_id.lower()},
    }[fault]
    changed = (
        None
        if fault == "absent"
        else _signed_exchange(
            repo, suite, name="canary", pr=3 if fault == "other-pr" else 2, **overrides
        )
    )
    record = record.model_copy(update={name: changed})
    pins = repo.scope.automatic.model_copy(
        update={"canary_sha256": digest(record.model_dump(mode="json"))}
    )
    with pytest.raises(DomainError) as refused:
        certify_github_canary(repo.canary_reader, repo.target, pins, record, repo.rules_key)
    assert refused.value.code == "ROUTINE_DESTINATION_UNVERIFIED"


def test_canary_cannot_certify_a_different_alternate_parent_with_the_same_tree(unattended, repo):
    from app.self_build.policy import digest

    other = "e" * 40
    observed = repo.legacy_canary.observed.model_copy(
        update={"alternate_before_denial": other, "alternate_after_denial": other}
    )
    pins = repo.scope.automatic.model_copy(
        update={"canary_sha256": digest(observed.model_dump(mode="json"))}
    )
    with pytest.raises(DomainError):
        observed.validate_for(repo.target, pins)


def test_counted_canary_and_readback_do_not_authorize_app_review(unattended, repo):
    from app.routine_merge_authority import seal_ruleset_readback, verify_rules

    pins = repo.scope.automatic
    legacy = repo.legacy_canary
    receipt = seal_ruleset_readback(repo, pins, legacy, repo.rules_key)
    assert "review_app_id" not in legacy.observed.model_dump(mode="json")
    assert "review_app_id" not in receipt.evidence.model_dump(mode="json")
    app_pins = pins.model_copy(update={"review_app_id": repo.target.reviewer_app.app_id})
    with pytest.raises(DomainError) as legacy_canary:
        seal_ruleset_readback(repo, app_pins, legacy, repo.rules_key)
    assert legacy_canary.value.code == "ROUTINE_DESTINATION_UNVERIFIED"
    with pytest.raises(DomainError) as legacy_readback:
        verify_rules(repo, app_pins, receipt, datetime.now(UTC))
    assert legacy_readback.value.code == "ROUTINE_DESTINATION_UNVERIFIED"


@pytest.mark.parametrize(
    ("layered", "fault"),
    [
        (False, None),
        (False, "wrong_base"),
        (False, "wrong_head"),
        (False, "wrong_tree"),
        (True, None),
        (True, "extra_actor"),
        (True, "wrong_mode"),
        (True, "extra_rule"),
        (True, "unbound"),
        (True, "other_rule"),
        (True, "methods"),
        (True, "late_actor"),
        (True, "shared_suite"),
        (True, "ci_is_review"),
        (True, "mixed_review"),
        (True, "actor_check"),
        (True, "wrong_pr"),
        (True, "wrong_pr_base"),
        (True, "late_ci"),
        (True, "late_review"),
        (True, "late_destination"),
        (True, "counted"),
        (True, "extra_failure"),
        (True, "actor_source"),
        (True, "actor_pass_source"),
        (True, "actor_status_policy"),
        (True, "actor_pr_policy"),
        (True, "actor_duplicate"),
        (True, "dismissed"),
        (True, "expired"),
        (True, "retarget"),
        (True, "actor_drift"),
        (True, "claim_expiry"),
        (True, "guard_expiry"),
        (True, "claim_dismissed"),
        (True, "claim_retarget"),
        (True, "claim_recheck"),
        (True, "claim_rerun"),
        (True, "claim_author"),
    ],
)
def test_app_canary_binds_the_failed_review_gate_to_the_exact_candidate(
    unattended, repo, layered, fault, monkeypatch
):
    from app.routine_merge_authority import (
        REVIEW_CHECK,
        certify_github_canary,
        seal_ruleset_readback,
    )
    from app.self_build.policy import digest

    reviewer_id = repo.target.reviewer_app.app_id
    canary = repo.legacy_canary.observed.model_copy(update={"review_app_id": reviewer_id})
    actor_denial = {
        "id": 101,
        "repository_id": 2,
        "actor_id": 201,
        "ref": "refs/heads/main",
        "before_sha": BASE,
        "after_sha": TRIAL,
        "pushed_at": "2026-12-27T23:00:00Z",
        "result": "fail",
        "rule_evaluations": [
            {
                "rule_source": {"id": 44, "type": "ruleset"},
                "rule_type": "update",
                "enforcement": "active",
                "result": "fail",
            },
            {
                "rule_source": {"id": 42, "type": "ruleset"},
                "rule_type": "required_status_checks",
                "enforcement": "active",
                "result": "fail" if fault == "extra_failure" else "pass",
            },
            {
                "rule_source": {"id": 42, "type": "ruleset"},
                "rule_type": "pull_request",
                "enforcement": "active",
                "result": "pass",
            },
        ],
    }
    update, status, pull = actor_denial["rule_evaluations"]
    if fault == "actor_source":
        update["rule_source"]["type"] = "protected_branch"
    if fault == "actor_pass_source":
        status["rule_source"].pop("type")
    if fault == "actor_status_policy":
        status["rule_source"]["id"] = 44
    if fault == "actor_pr_policy":
        pull["rule_source"]["id"] = 44
    if fault == "actor_duplicate":
        actor_denial["rule_evaluations"].append(dict(pull))
    if fault == "late_actor":
        actor_denial["pushed_at"] = "2026-12-28T00:00:00Z"
    if fault == "shared_suite":
        canary = canary.model_copy(
            update={
                "github_evidence": {
                    **canary.github_evidence,
                    "required_review_denied": canary.github_evidence["required_check_denied"],
                }
            }
        )
    if fault == "wrong_pr":
        repo.canary_reader.pull_request(2)["number"] = 55
    if fault == "wrong_pr_base":
        repo.canary_reader.pull_request(2)["base"]["sha"] = HEAD
    if layered:
        canary = canary.model_copy(
            update={
                "main_actor_ruleset_id": 44,
                "non_integrator_witness": None
                if fault == "unbound"
                else _signed_exchange(repo, actor_denial, name="canary", pr=2),
            }
        )
    pins = repo.scope.automatic.model_copy(
        update={
            "main_actor_ruleset_id": 44 if layered else None,
            "review_app_id": reviewer_id,
            "canary_sha256": digest(canary.model_dump(mode="json")),
        }
    )
    original_rules = repo.rules

    def app_rules():
        rules = original_rules()
        rules[1]["parameters"]["required_status_checks"].append(
            {"context": REVIEW_CHECK, "integration_id": reviewer_id}
        )
        if layered:
            rules[0]["parameters"].update(
                required_approving_review_count=1 if fault == "counted" else 0,
                allowed_merge_methods=["squash"] if fault == "methods" else ["merge"],
            )
            rules.append({"type": "update", "ruleset_id": 44})
            if fault == "other_rule":
                rules.append({"type": "update", "ruleset_id": 42})
        return rules

    original_ruleset = repo.ruleset

    def app_ruleset(identifier):
        ruleset = original_ruleset(identifier)
        if identifier == 42:
            ruleset["rules"] = [
                {key: value for key, value in row.items() if key != "ruleset_id"}
                for row in app_rules()
                if row["ruleset_id"] == 42
            ]
        if identifier == 44:
            ruleset["rules"] = [{"type": "update"}]
            ruleset["bypass_actors"] = [
                {
                    "actor_type": "Integration",
                    "actor_id": 203,
                    "bypass_mode": "always" if fault == "wrong_mode" else "pull_request",
                }
            ]
            if fault == "extra_actor":
                ruleset["bypass_actors"].append(
                    {"actor_type": "User", "actor_id": 201, "bypass_mode": "pull_request"}
                )
            if fault == "extra_rule":
                ruleset["rules"].append({"type": "deletion"})
        return ruleset

    repo.rules = app_rules
    repo.ruleset = repo.canary_reader.ruleset = app_ruleset
    repo.canary_reader.rules = app_rules
    denial_path = "/rulesets/rule-suites/" + canary.github_evidence["required_review_denied"]
    original_get = repo.canary_reader._get

    def get(path):
        if path == "/rulesets/rule-suites/101":
            return actor_denial
        if path == "/rulesets/rule-suites/" + canary.github_evidence["required_check_denied"]:
            if fault == "ci_is_review":
                original_get(path)["rule_evaluations"][0]["details"] = (
                    f'Required status check "{REVIEW_CHECK}" is expected.'
                )
            if fault == "late_ci":
                return {**original_get(path), "pushed_at": "2026-12-28T00:00:00Z"}
        if (
            fault == "late_destination"
            and path
            == "/rulesets/rule-suites/"
            + canary.github_evidence["retarget_denied_with_both_refs_unchanged"]
        ):
            return {**original_get(path), "pushed_at": "2026-12-28T00:00:00Z"}
        if path == denial_path:
            return {
                "id": int(canary.github_evidence["required_review_denied"]),
                "repository_id": canary.repository_id,
                "actor_id": pins.bot_id,
                "ref": "refs/heads/main",
                "before_sha": HEAD if fault == "wrong_base" else BASE,
                "after_sha": TRIAL,
                "pushed_at": "2026-12-28T00:00:00Z"
                if fault == "late_review"
                else "2026-12-27T23:00:00Z",
                "result": "fail",
                "rule_evaluations": [
                    {
                        "rule_source": {
                            "id": 44 if fault == "actor_check" else 42,
                            "type": "ruleset",
                        },
                        "rule_type": "required_status_checks",
                        "enforcement": "active",
                        "result": "fail",
                        "details": "2 of 13 required status checks are expected."
                        if fault == "mixed_review"
                        else f'Required status check "{REVIEW_CHECK}" is expected.',
                    }
                ],
            }
        if path == f"/git/commits/{TRIAL}":
            return {
                "sha": TRIAL,
                "parents": [{"sha": BASE}, {"sha": TRIAL if fault == "wrong_head" else HEAD}],
                "tree": {"sha": T0 if fault == "wrong_tree" else T1},
            }
        return original_get(path)

    repo.canary_reader._get = get
    canary = canary.model_copy(
        update={
            "review_witness": _signed_exchange(repo, get(denial_path), name="canary", pr=2),
            "check_witness": _signed_exchange(
                repo,
                get("/rulesets/rule-suites/" + canary.github_evidence["required_check_denied"]),
                name="canary",
                pr=2,
            ),
        }
    )
    pins = pins.model_copy(update={"canary_sha256": digest(canary.model_dump(mode="json"))})
    if fault and fault not in {
        "expired",
        "dismissed",
        "actor_drift",
        "retarget",
        "claim_expiry",
        "guard_expiry",
        "claim_dismissed",
        "claim_retarget",
        "claim_recheck",
        "claim_rerun",
        "claim_author",
    }:
        with pytest.raises(DomainError) as refused:
            certify_github_canary(repo.canary_reader, repo.target, pins, canary, repo.rules_key)
        assert refused.value.code == (
            "ROUTINE_STRICT_BASE_REQUIRED"
            if fault == "methods"
            else "ROUTINE_DESTINATION_UNVERIFIED"
        )
        return
    certified = certify_github_canary(repo.canary_reader, repo.target, pins, canary, repo.rules_key)
    readback = seal_ruleset_readback(repo, pins, certified, repo.rules_key)
    assert certified.observed.review_app_id == readback.evidence.review_app_id == reviewer_id
    if not layered:
        return
    scope = replace(repo.scope, automatic=pins)
    repo.check_runs.append(
        dict(
            prepare_independent_review_check(repo, scope, 12),
            id=630,
            app={"id": reviewer_id},
            check_suite={"id": 46},
        )
    )

    def merge(number, head, before_send):
        if fault == "dismissed":
            repo.bot_reviews[0]["state"] = "DISMISSED"
        if fault == "expired":
            later = time.time() + 65
            monkeypatch.setattr(time, "time", lambda: later)
        if fault == "actor_drift":
            repo.ruleset = lambda identifier: {**app_ruleset(identifier), "bypass_actors": []}
        if fault == "retarget":
            repo.pr["merge_commit_sha"] = MERGED
        return repo._request(
            "PUT",
            "/repos/operator/repository/pulls/12/merge",
            body={"sha": head, "merge_method": "merge"},
            before_send=before_send,
        )

    integrator = RoutineIntegrator(repo, scope, readback=lambda: readback, merge_transport=merge)

    repo.reviews = lambda number: copy.deepcopy(repo.bot_reviews)
    repo.pull_request = lambda number: copy.deepcopy(repo.pr)
    claimed = False
    if fault == "guard_expiry":
        strict = integrator.strict

        def delayed_guard():
            if claimed:
                later = time.time() + 65
                monkeypatch.setattr(time, "time", lambda: later)

        def with_delay(*, boundary_guards=None):
            result = strict(boundary_guards=boundary_guards)
            if boundary_guards is not None:
                boundary_guards.append(delayed_guard)
            return result

        integrator.strict = with_delay

    def claim(phase, evidence, **kwargs):
        nonlocal claimed
        claimed = kwargs.get("before_send")
        if claimed:
            if fault == "claim_dismissed":
                repo.bot_reviews[0] = dict(repo.bot_reviews[0], state="DISMISSED")
            if fault == "claim_retarget":
                repo.pr["base"]["ref"] = "other"
            if fault == "claim_author":
                repo.pr["user"]["id"] = repo.target.reviewer_app.bot_id
            if fault == "claim_recheck":
                repo.check_runs[-1]["conclusion"] = "failure"
            if fault == "claim_rerun":
                repo.run["run_attempt"] += 1
        if fault == "claim_expiry" and kwargs.get("before_send"):

            class Later(datetime):
                @classmethod
                def now(cls, tz=None):
                    return datetime.now(tz) + timedelta(seconds=65)

            monkeypatch.setattr("app.routine_merge_authority.datetime", Later)
        return None if claimed else readiness_identity(evidence)

    def advance():
        return integrator.advance(
            12,
            BRANCH,
            repo.code,
            revalidate=lambda: repo.code,
            claim=claim,
        )

    if fault:
        with pytest.raises(DomainError):
            advance()
        assert [event[0] for event in repo.events] == ["POST"]
    else:
        assert advance().state == "merged"
        assert [event[0] for event in repo.events] == ["POST", "PUT"]


def test_only_exact_pinned_actor_rule_is_understood_by_collector():
    from app.github_publication.collector import required_policy

    updates = [{"type": "update", "ruleset_id": 44}]
    assert required_policy({}, updates)[2] == ("additional_repository_rule_unconfirmed:update",)
    assert required_policy({}, updates, actor_ruleset_id=44)[2] == ()
    updates.append({"type": "update", "ruleset_id": 45})
    assert required_policy({}, updates, actor_ruleset_id=44)[2] == (
        "additional_repository_rule_unconfirmed:update",
    )


def _signed_exchange(repo, denial, *, name="repository", pr=99, **overrides):
    from app.routine_merge_authority import DeniedMerge, WitnessedDenial, signature_message
    from app.self_build.policy import digest

    exchange = DeniedMerge(
        path=f"/repos/operator/{name}/pulls/{pr}/merge",
        method="PUT",
        merge_method="merge",
        pr=pr,
        head=HEAD,
        tree=T1,
        response_status=405,
        request_id=f"AA:BB:CC:{denial['id']}",
        response_sha256="8" * 64,
        suite_id=denial["id"],
        suite_sha256=digest(denial),
    ).model_copy(update=overrides)
    return WitnessedDenial(
        exchange=exchange,
        signature=repo.witness_key.sign(
            signature_message(b"jarvis-denied-merge-v1", exchange)
        ).hex(),
    )


def _omit_destination_parameters(ruleset):
    if ruleset["id"] != 43:
        return ruleset
    return {**ruleset, "rules": [{"type": "update"}]}


@pytest.mark.parametrize(
    "fault",
    [
        None,
        "missing_denial",
        "direct_ref",
        "wrong_endpoint",
        "fork",
        "wrong_actor",
        "wrong_rule",
        "explicit_true",
        "empty_parameters",
        "missing_after_sha",
        "mismatched_after_sha",
        "wrong_parents",
        "wrong_tree",
        "unrelated_denial",
    ],
)
def test_canary_accepts_omitted_destination_flag_only_with_github_update_denial(
    unattended, repo, fault
):
    from app.routine_merge_authority import certify_github_canary, seal_ruleset_readback

    original_ruleset = repo.ruleset
    original_get = repo.canary_reader._get
    denial_path = (
        "/rulesets/rule-suites/"
        + repo.legacy_canary.observed.github_evidence["retarget_denied_with_both_refs_unchanged"]
    )

    def ruleset(identifier):
        current = original_ruleset(identifier)
        if identifier != 43:
            return current
        if fault == "explicit_true":
            return {
                **current,
                "rules": [
                    {"type": "update", "parameters": {"update_allows_fetch_and_merge": True}}
                ],
            }
        if fault == "empty_parameters":
            return {**current, "rules": [{"type": "update", "parameters": {}}]}
        return _omit_destination_parameters(current)

    def get(path):
        result = original_get(path)
        if path != denial_path:
            return result
        if fault == "missing_denial":
            raise KeyError(path)
        if fault == "wrong_actor":
            return {**result, "actor_id": 201}
        if fault == "wrong_rule":
            return {
                **result,
                "rule_evaluations": [
                    {
                        "rule_source": {"id": 43, "type": "ruleset"},
                        "rule_type": "deletion",
                        "enforcement": "active",
                        "result": "fail",
                    }
                ],
            }
        if fault == "missing_after_sha":
            omitted = dict(result)
            omitted.pop("after_sha", None)
            return omitted
        if fault == "mismatched_after_sha":
            return {**result, "after_sha": "e" * 40}
        if fault == "unrelated_denial":
            return {**result, "after_sha": "f" * 40}
        return result

    inspected = []

    def get_candidate(path):
        if path.startswith("/git/commits/"):
            inspected.append(path)
        if path == "/git/commits/" + "e" * 40:
            return {
                "sha": "e" * 40,
                "parents": [{"sha": BASE}, {"sha": MERGED}],
                "tree": {"sha": T1},
            }
        if path == "/git/commits/" + "f" * 40:
            return {
                "sha": "f" * 40,
                "parents": [{"sha": BASE}, {"sha": HEAD}],
                "tree": {"sha": T0},
            }
        result = get(path)
        if path == f"/git/commits/{TRIAL}" and fault == "wrong_parents":
            return {**result, "parents": [{"sha": HEAD}, {"sha": BASE}]}
        if path == f"/git/commits/{TRIAL}" and fault == "wrong_tree":
            return {**result, "tree": {"sha": T0}}
        return result

    repo.ruleset = repo.canary_reader.ruleset = ruleset
    repo.canary_reader._get = get_candidate
    pins = repo.scope.automatic
    from app.self_build.policy import digest

    witness = _signed_exchange(
        repo,
        get(denial_path)
        if fault in {"mismatched_after_sha", "unrelated_denial"}
        else original_get(denial_path),
        name="canary",
        pr=2,
        **(
            {"path": "/repos/operator/canary/git/refs/heads/alternate"}
            if fault == "wrong_endpoint"
            else {}
        ),
    )
    if fault == "fork":
        repo.canary_reader.repository = lambda: {"id": 2, "owner": {"id": 201}, "fork": True}
    canary = repo.legacy_canary.observed.model_copy(
        update={"destination_witness": None if fault == "direct_ref" else witness}
    )
    pins = pins.model_copy(update={"canary_sha256": digest(canary.model_dump(mode="json"))})
    if fault:
        with pytest.raises(DomainError) as refused:
            certify_github_canary(repo.canary_reader, repo.target, pins, canary, repo.rules_key)
        assert refused.value.code == "ROUTINE_DESTINATION_UNVERIFIED"
        if fault in {"mismatched_after_sha", "unrelated_denial"}:
            assert "/git/commits/" + get(denial_path)["after_sha"] in inspected
        return
    certified = certify_github_canary(repo.canary_reader, repo.target, pins, canary, repo.rules_key)
    assert certified.observed.destination_ruleset_id == 43
    with pytest.raises(DomainError) as production:
        seal_ruleset_readback(repo, pins, certified, repo.rules_key)
    assert production.value.code == "ROUTINE_DESTINATION_UNVERIFIED"


def test_canary_certificate_cannot_prove_production_destination(unattended, repo):
    from app.routine_merge_authority import (
        ProductionDestinationProof,
        certify_production_destination,
        seal_ruleset_readback,
        verify_rules,
    )

    pins = repo.scope.automatic
    original = repo.ruleset
    repo.ruleset = lambda identifier: _omit_destination_parameters(original(identifier))
    with pytest.raises(DomainError) as omitted:
        seal_ruleset_readback(repo, pins, repo.legacy_canary, repo.rules_key)
    assert omitted.value.code == "ROUTINE_DESTINATION_UNVERIFIED"
    proof = ProductionDestinationProof(
        repository_id=repo.target.repository_id,
        destination_ruleset_id=pins.destination_ruleset_id,
        denied_destination="refs/heads/codex/future",
        denial_suite_id=9,
        before_sha=BASE,
        after_sha=TRIAL,
        candidate_head=HEAD,
        candidate_tree=T1,
        canary_sha256=pins.canary_sha256,
        destination_updated_at=datetime(2026, 12, 27, tzinfo=UTC),
        destination_version_id=1,
        owner_acceptance={
            "repository_id": repo.target.repository_id,
            "destination_ruleset_id": pins.destination_ruleset_id,
            "denied_destination": "refs/heads/codex/future",
            "denial_suite_id": 9,
            "before_sha": BASE,
            "after_sha": TRIAL,
            "candidate_head": HEAD,
            "candidate_tree": T1,
            "canary_sha256": pins.canary_sha256,
            "destination_updated_at": datetime(2026, 12, 27, tzinfo=UTC),
            "destination_version_id": 1,
            "issued_at": datetime.now(UTC),
            "expires_at": datetime.now(UTC) + timedelta(minutes=5),
            "signature": "0" * 128,
        },
        observed_at=datetime.now(UTC),
    )
    original_get = repo._get

    def missing_suite(path):
        if path == "/rulesets/rule-suites/9":
            raise KeyError(path)
        return original_get(path)

    repo._get = missing_suite
    with pytest.raises(DomainError) as missing_live:
        certify_production_destination(
            repo,
            pins,
            proof,
            repo.rules_key,
            owner_key="b" * 64,
            revoked=lambda _: False,
        )
    assert missing_live.value.code == "ROUTINE_DESTINATION_UNVERIFIED"
    repo._get = original_get
    repo.ruleset = original
    receipt = seal_ruleset_readback(repo, pins, repo.legacy_canary, repo.rules_key)
    repo.ruleset = lambda identifier: _omit_destination_parameters(original(identifier))
    with pytest.raises(DomainError) as canary_reuse:
        verify_rules(
            repo,
            pins,
            receipt,
            datetime.now(UTC),
            production_destination_proof=repo.legacy_canary,
        )
    assert canary_reuse.value.code == "ROUTINE_DESTINATION_UNVERIFIED"


def _owner_acceptance(owner_key, pins, repo, **overrides):
    from app.routine_merge_authority import ProductionDestinationAcceptance
    from app.self_build.policy import digest

    now = datetime.now(UTC)
    fields = dict(
        repository_id=repo.target.repository_id,
        destination_ruleset_id=pins.destination_ruleset_id,
        denied_destination="refs/heads/codex/future",
        denial_suite_id=9,
        before_sha=BASE,
        after_sha=TRIAL,
        candidate_head=HEAD,
        candidate_tree=T1,
        canary_sha256=pins.canary_sha256,
        destination_updated_at=datetime(2026, 12, 27, tzinfo=UTC),
        destination_version_id=1,
        witness_sha256=digest(repo.witness.model_dump(mode="json")) if repo.witness else None,
        issued_at=now,
        expires_at=now + timedelta(minutes=5),
        signature="0" * 128,
    )
    fields.update(overrides)
    record = ProductionDestinationAcceptance(**fields)
    payload = record.model_dump(mode="json", exclude={"signature"})
    return record.model_copy(
        update={
            "signature": owner_key.sign(
                b"jarvis-owner-production-destination-v1\0" + digest(payload).encode()
            ).hex()
        }
    )


def _production_proof(owner_key, pins, repo, **overrides):
    from app.routine_merge_authority import ProductionDestinationProof

    fields = dict(
        repository_id=repo.target.repository_id,
        destination_ruleset_id=pins.destination_ruleset_id,
        denied_destination="refs/heads/codex/future",
        denial_suite_id=9,
        before_sha=BASE,
        after_sha=TRIAL,
        candidate_head=HEAD,
        candidate_tree=T1,
        canary_sha256=pins.canary_sha256,
        destination_updated_at=datetime(2026, 12, 27, tzinfo=UTC),
        destination_version_id=1,
        destination_witness=repo.witness,
        owner_acceptance=_owner_acceptance(owner_key, pins, repo),
        observed_at=datetime.now(UTC),
    )
    fields.update(overrides)
    return ProductionDestinationProof(**fields)


def _install_production_denial(repo, *, pushed_at=None, actor_id=11, ref="refs/heads/codex/future"):
    original = repo._get
    denial = dict(
        id=9,
        repository_id=repo.target.repository_id,
        actor_id=actor_id,
        ref=ref,
        before_sha=BASE,
        after_sha=TRIAL,
        pushed_at=(pushed_at or datetime.now(UTC)).isoformat().replace("+00:00", "Z"),
        result="fail",
        rule_evaluations=[
            dict(
                rule_source={"id": 43, "type": "ruleset"},
                rule_type="update",
                enforcement="active",
                result="fail",
            )
        ],
    )

    def get(path, **kwargs):
        if path == "/rulesets/rule-suites/9":
            return denial
        if path == "/branches/codex%2Ffuture":
            return {"commit": {"sha": BASE}}
        return original(path, **kwargs)

    repo._get = get
    repo.witness = _signed_exchange(repo, denial)
    pull_request = repo.pull_request
    repo.probe = dict(
        number=99,
        merged=False,
        head={"repo": {"id": 1}, "sha": HEAD},
        base={"repo": {"id": 1}, "ref": "codex/future", "sha": BASE},
    )
    repo.pull_request = lambda number: repo.probe if number == 99 else pull_request(number)
    return denial


@pytest.mark.parametrize(
    "fault",
    [
        None,
        "zero_digest",
        "no_witness",
        "forged_witness",
        "wrong_suite",
        "direct_ref",
        "moved_ref",
        "fork",
        "unknown_acceptance",
        "owner_is_verifier",
        "witness_alias",
        "mismatched_acceptance",
        "stale",
        "future",
        "old_denial",
        "wrong_update_source",
        "unknown_update_source",
        "non_integer_update_id",
        "extra_update_failure",
        "no_version",
        "ruleset_updated",
    ],
)
def test_production_proof_requires_owner_signature_and_github_time(unattended, repo, fault):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    from app.routine_merge_authority import certify_production_destination

    pins = repo.scope.automatic
    owner = Ed25519PrivateKey.generate()
    if fault == "owner_is_verifier":
        owner = repo.rules_key
    if fault == "witness_alias":
        owner = repo.witness_key
    original = repo.ruleset

    def ruleset(identifier):
        current = _omit_destination_parameters(original(identifier))
        if identifier == 43 and fault == "ruleset_updated":
            return {**current, "updated_at": datetime.now(UTC).isoformat().replace("+00:00", "Z")}
        if identifier == 43 and fault == "no_version":
            current.pop("version_id")
        return current

    repo.ruleset = ruleset
    pushed = datetime.now(UTC)
    if fault == "stale":
        pushed = pushed - timedelta(seconds=61)
    if fault == "future":
        pushed = pushed + timedelta(seconds=30)
    if fault == "old_denial":
        pushed = pushed - timedelta(days=365)
    denial = _install_production_denial(repo, pushed_at=pushed)
    update = denial["rule_evaluations"][0]
    if fault == "wrong_update_source":
        update["rule_source"]["type"] = "protected_branch"
    if fault == "unknown_update_source":
        update["rule_source"].pop("type")
    if fault == "non_integer_update_id":
        update["rule_source"]["id"] = 43.0
    if fault == "extra_update_failure":
        denial["rule_evaluations"].append(dict(update))
    repo.witness = _signed_exchange(repo, denial)
    if fault == "no_witness":
        repo.witness = None
    if fault == "forged_witness":
        repo.witness = repo.witness.model_copy(update={"signature": "0" * 128})
    if fault == "wrong_suite":
        repo.witness = _signed_exchange(repo, denial, suite_id=10)
    if fault == "direct_ref":
        repo.witness = _signed_exchange(
            repo, denial, path="/repos/operator/repository/git/refs/heads/codex/future"
        )
    if fault == "moved_ref":
        repo.probe["base"]["sha"] = TRIAL
    if fault == "fork":
        repo.repository = lambda: {"id": 1, "owner": {"id": 201}, "fork": True}
    proof = _production_proof(owner, pins, repo)
    if fault == "no_version":
        proof = proof.model_copy(
            update={
                "destination_version_id": None,
                "owner_acceptance": _owner_acceptance(
                    owner, pins, repo, destination_version_id=None
                ),
            }
        )
    if fault == "zero_digest":
        proof = proof.model_copy(update={"owner_acceptance": "0" * 64})
    if fault == "unknown_acceptance":
        proof = proof.model_copy(
            update={"owner_acceptance": _owner_acceptance(Ed25519PrivateKey.generate(), pins, repo)}
        )
    if fault == "mismatched_acceptance":
        proof = proof.model_copy(
            update={"owner_acceptance": _owner_acceptance(owner, pins, repo, candidate_head=MERGED)}
        )
    if fault == "old_denial":
        proof = proof.model_copy(update={"observed_at": datetime.now(UTC)})
    kwargs = dict(
        owner_key=owner.public_key().public_bytes_raw().hex(),
        revoked=lambda _: False,
    )
    if fault == "witness_alias":
        kwargs["owner_key"] = kwargs["owner_key"].upper()
    if fault:
        with pytest.raises(DomainError) as refused:
            certify_production_destination(repo, pins, proof, repo.rules_key, **kwargs)
        assert refused.value.code == "ROUTINE_DESTINATION_UNVERIFIED"
        return
    signed = certify_production_destination(repo, pins, proof, repo.rules_key, **kwargs)
    assert signed.evidence.denial_suite_id == 9
    assert signed.evidence.observed_at == pushed


@pytest.mark.parametrize(
    "fault",
    [
        None,
        "absent",
        "stale",
        "wrong_actor",
        "wrong_ref",
        "drifted",
        "hidden",
        "revoked_during_read",
        "expired_during_read",
        "revoked_after_read",
        "withdrawn_during_ready",
        "withdrawn_during_merge",
        "withdrawn_during_final_proof",
        "canary_only",
        "ruleset_updated",
    ],
)
def test_omitted_production_parameters_reach_strict_only_with_live_proof(
    unattended, repo, fault, monkeypatch
):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    from app.routine_integration import RoutineIntegrator
    from app.routine_merge_authority import (
        MergeAdapters,
        certify_production_destination,
        seal_ruleset_readback,
    )

    p = unattended
    pins = repo.scope.automatic
    owner = Ed25519PrivateKey.generate()
    original = repo.ruleset

    def ruleset(identifier):
        current = _omit_destination_parameters(original(identifier))
        if identifier == 43 and fault == "ruleset_updated":
            return {**current, "updated_at": datetime.now(UTC).isoformat().replace("+00:00", "Z")}
        return current

    repo.ruleset = ruleset
    pushed = datetime.now(UTC) - (timedelta(seconds=61) if fault == "stale" else timedelta(0))
    denial = _install_production_denial(
        repo,
        pushed_at=pushed,
        actor_id=201 if fault == "wrong_actor" else 11,
        ref="refs/heads/other" if fault == "wrong_ref" else "refs/heads/codex/future",
    )
    owner_hex = owner.public_key().public_bytes_raw().hex()

    def revoked(_):
        return False

    proof = None
    if fault != "absent":
        if fault == "canary_only":
            proof = repo.legacy_canary
        else:
            record = _production_proof(owner, pins, repo)
            if fault not in {"stale", "wrong_actor", "wrong_ref", "ruleset_updated"}:
                proof = certify_production_destination(
                    repo,
                    pins,
                    record,
                    repo.rules_key,
                    owner_key=owner_hex,
                    revoked=revoked,
                )
            else:
                proof = record
    if fault in {
        "hidden",
        "revoked_during_read",
        "expired_during_read",
        "revoked_after_read",
        "withdrawn_during_ready",
        "withdrawn_during_merge",
        "withdrawn_during_final_proof",
    }:
        from app import routine_merge_authority as authority

        receipt = seal_ruleset_readback(
            repo,
            pins,
            repo.legacy_canary,
            repo.rules_key,
            proof,
            owner_key=owner_hex,
            owner_acceptance_revoked=revoked,
        )
        withdrawn = False

        def limited(identifier):
            nonlocal withdrawn
            policy = ruleset(identifier)
            policy.pop("bypass_actors")
            withdrawn = withdrawn or fault == "revoked_during_read"
            if fault == "expired_during_read":

                class Later(datetime):
                    @classmethod
                    def now(cls, tz):
                        return datetime.now(tz) + timedelta(seconds=62)

                monkeypatch.setattr(authority, "datetime", Later)
            return policy

        repo.ruleset = limited
        engine = RoutineIntegrator(
            repo,
            repo.scope,
            readback=lambda: receipt,
            production_destination_proof=proof,
            owner_key=owner_hex,
            owner_acceptance_revoked=lambda _: withdrawn,
        )
        if fault in {
            "withdrawn_during_ready",
            "withdrawn_during_merge",
            "withdrawn_during_final_proof",
        }:
            from app.routine_integration import readiness_identity

            initial = list(repo.events)
            ready = fault == "withdrawn_during_ready"
            if ready:
                repo.pr.update(draft=True, mergeable_state="draft")

            armed = False

            def final_native_read():
                nonlocal withdrawn, armed
                if fault == "withdrawn_during_final_proof":
                    armed = True
                else:
                    withdrawn = True

            if fault == "withdrawn_during_final_proof":
                from app.github_publication.reviewer_app import VerifiedReviewProof

                current = VerifiedReviewProof.current

                def read(proof):
                    nonlocal withdrawn
                    valid = current(proof)
                    if armed:
                        assert valid
                        withdrawn = True
                    return valid

                monkeypatch.setattr(VerifiedReviewProof, "current", read)

            def claim(phase, evidence, *, before_send=False, **kwargs):
                if before_send:
                    return final_native_read
                return "ready-id" if ready else readiness_identity(evidence)

            engine.merge_transport = lambda number, head, before_send: repo._request(
                "PUT",
                "/repos/operator/repository/pulls/12/merge",
                body={"sha": head, "merge_method": "merge"},
                before_send=before_send,
            )
            with pytest.raises(DomainError) as refused:
                engine.advance(12, BRANCH, repo.code, revalidate=lambda: repo.code, claim=claim)
            assert withdrawn, refused.value.code
            assert refused.value.code == "ROUTINE_DESTINATION_UNVERIFIED"
            assert repo.events == initial
            return
        guards = []
        if fault in {"hidden", "revoked_after_read"}:
            assert engine.strict(boundary_guards=guards)
            if fault == "revoked_after_read":
                withdrawn = True
                with pytest.raises(DomainError):
                    guards[0]()
        else:
            with pytest.raises(DomainError):
                engine.strict()
        return
    if fault == "drifted":
        denial["after_sha"] = MERGED
    adapters = MergeAdapters(
        signing_key=lambda: None,
        ruleset_readback=lambda: (
            seal_ruleset_readback(
                repo,
                pins,
                repo.legacy_canary,
                repo.rules_key,
                production_destination_proof=proof,
                owner_key=owner_hex,
                owner_acceptance_revoked=revoked,
            )
            if fault is None
            else p.host.merge_adapters.ruleset_readback
        ),
        production_destination_proof=None if fault == "absent" else (lambda: proof),
        owner_key=owner_hex,
        owner_acceptance_revoked=revoked,
    )
    if fault is None:
        p.host.merge_adapters = adapters
        receipt = adapters.ruleset_readback()
        engine = RoutineIntegrator(
            repo,
            repo.scope,
            readback=adapters.ruleset_readback,
            production_destination_proof=adapters.production_destination_proof,
            owner_key=adapters.owner_key,
            owner_acceptance_revoked=adapters.owner_acceptance_revoked,
        )
        first = engine.strict()
        assert engine.strict() == first
        assert receipt.evidence.repository_id == repo.target.repository_id
        return
    if fault != "absent":
        with pytest.raises(DomainError):
            seal_ruleset_readback(
                repo,
                pins,
                repo.legacy_canary,
                repo.rules_key,
                production_destination_proof=proof,
                owner_key=owner_hex,
                owner_acceptance_revoked=revoked,
            )
    engine = RoutineIntegrator(
        repo,
        repo.scope,
        readback=lambda: seal_ruleset_readback(repo, pins, repo.legacy_canary, repo.rules_key),
        production_destination_proof=None if fault == "absent" else (lambda: proof),
        owner_key=owner_hex,
        owner_acceptance_revoked=revoked,
    )
    with pytest.raises(DomainError) as refused:
        engine.strict()
    assert refused.value.code in {
        "ROUTINE_DESTINATION_UNVERIFIED",
        "ROUTINE_PROTECTION_UNVERIFIED",
        "ROUTINE_INTEGRATION_UNAVAILABLE",
    }


def test_verify_rules_rejects_destination_ruleset_updated_after_denial(unattended, repo):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    from app.routine_integration import RoutineIntegrator
    from app.routine_merge_authority import (
        certify_production_destination,
        seal_ruleset_readback,
        verify_rules,
    )

    pins = repo.scope.automatic
    owner = Ed25519PrivateKey.generate()
    original = repo.ruleset
    repo.ruleset = lambda identifier: _omit_destination_parameters(original(identifier))
    denied_at = datetime.now(UTC) - timedelta(seconds=5)
    _install_production_denial(repo, pushed_at=denied_at)
    owner_hex = owner.public_key().public_bytes_raw().hex()

    def revoked(_):
        return False

    proof = certify_production_destination(
        repo,
        pins,
        _production_proof(owner, pins, repo),
        repo.rules_key,
        owner_key=owner_hex,
        revoked=revoked,
    )
    receipt = seal_ruleset_readback(
        repo,
        pins,
        repo.legacy_canary,
        repo.rules_key,
        production_destination_proof=proof,
        owner_key=owner_hex,
        owner_acceptance_revoked=revoked,
    )
    repo.ruleset = lambda identifier: {
        **_omit_destination_parameters(original(identifier)),
        "updated_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
    }
    with pytest.raises(DomainError) as refused:
        verify_rules(
            repo,
            pins,
            receipt,
            datetime.now(UTC),
            production_destination_proof=proof,
            owner_key=owner_hex,
            owner_acceptance_revoked=revoked,
        )
    assert refused.value.code == "ROUTINE_DESTINATION_UNVERIFIED"
    engine = RoutineIntegrator(
        repo,
        repo.scope,
        readback=lambda: receipt,
        production_destination_proof=lambda: proof,
        owner_key=owner_hex,
        owner_acceptance_revoked=revoked,
    )
    with pytest.raises(DomainError) as strict:
        engine.strict()
    assert strict.value.code == "ROUTINE_DESTINATION_UNVERIFIED"


def test_fresh_seal_cannot_reuse_proof_after_ruleset_version_change(unattended, repo):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    from app.routine_integration import RoutineIntegrator
    from app.routine_merge_authority import (
        certify_production_destination,
        seal_ruleset_readback,
        verify_rules,
    )

    pins = repo.scope.automatic
    owner = Ed25519PrivateKey.generate()
    original = repo.ruleset
    repo.ruleset = lambda identifier: _omit_destination_parameters(original(identifier))
    _install_production_denial(repo, pushed_at=datetime.now(UTC) - timedelta(seconds=5))
    owner_hex = owner.public_key().public_bytes_raw().hex()

    def revoked(_):
        return False

    proof = certify_production_destination(
        repo,
        pins,
        _production_proof(owner, pins, repo),
        repo.rules_key,
        owner_key=owner_hex,
        revoked=revoked,
    )
    assert proof.evidence.destination_version_id == 1
    repo.ruleset = lambda identifier: {
        **_omit_destination_parameters(original(identifier)),
        "version_id": 2,
    }
    with pytest.raises(DomainError) as reseal:
        seal_ruleset_readback(
            repo,
            pins,
            repo.legacy_canary,
            repo.rules_key,
            production_destination_proof=proof,
            owner_key=owner_hex,
            owner_acceptance_revoked=revoked,
        )
    assert reseal.value.code == "ROUTINE_DESTINATION_UNVERIFIED"
    repo.ruleset = lambda identifier: _omit_destination_parameters(original(identifier))
    receipt = seal_ruleset_readback(
        repo,
        pins,
        repo.legacy_canary,
        repo.rules_key,
        production_destination_proof=proof,
        owner_key=owner_hex,
        owner_acceptance_revoked=revoked,
    )
    repo.ruleset = lambda identifier: {
        **_omit_destination_parameters(original(identifier)),
        "version_id": 2,
    }
    with pytest.raises(DomainError) as refused:
        verify_rules(
            repo,
            pins,
            receipt,
            datetime.now(UTC),
            production_destination_proof=proof,
            owner_key=owner_hex,
            owner_acceptance_revoked=revoked,
        )
    assert refused.value.code == "ROUTINE_DESTINATION_UNVERIFIED"
    engine = RoutineIntegrator(
        repo,
        repo.scope,
        readback=lambda: receipt,
        production_destination_proof=lambda: proof,
        owner_key=owner_hex,
        owner_acceptance_revoked=revoked,
    )
    with pytest.raises(DomainError) as strict:
        engine.strict()
    assert strict.value.code == "ROUTINE_DESTINATION_UNVERIFIED"
    repo.ruleset = lambda identifier: {
        key: value
        for key, value in _omit_destination_parameters(original(identifier)).items()
        if key != "version_id"
    }
    with pytest.raises(DomainError) as missing:
        verify_rules(
            repo,
            pins,
            receipt,
            datetime.now(UTC),
            production_destination_proof=proof,
            owner_key=owner_hex,
            owner_acceptance_revoked=revoked,
        )
    assert missing.value.code == "ROUTINE_DESTINATION_UNVERIFIED"


def test_canary_rejects_destination_ruleset_updated_after_denial(unattended, repo):
    from app.routine_merge_authority import certify_github_canary

    original = repo.canary_reader.ruleset
    repo.canary_reader.ruleset = lambda identifier: (
        {**original(identifier), "updated_at": "2026-12-27T23:30:00Z"}
        if identifier == 43
        else original(identifier)
    )
    with pytest.raises(DomainError) as refused:
        certify_github_canary(
            repo.canary_reader,
            repo.target,
            repo.scope.automatic,
            repo.legacy_canary.observed,
            repo.rules_key,
        )
    assert refused.value.code == "ROUTINE_DESTINATION_UNVERIFIED"


def test_production_readback_refuses_omitted_destination_parameters(unattended, repo):
    from app.routine_merge_authority import seal_ruleset_readback, verify_rules

    original = repo.ruleset
    repo.ruleset = lambda identifier: _omit_destination_parameters(original(identifier))
    pins = repo.scope.automatic
    certified = repo.legacy_canary
    with pytest.raises(DomainError) as omitted:
        seal_ruleset_readback(repo, pins, certified, repo.rules_key)
    assert omitted.value.code == "ROUTINE_DESTINATION_UNVERIFIED"
    repo.ruleset = original
    receipt = seal_ruleset_readback(repo, pins, certified, repo.rules_key)
    repo.ruleset = lambda identifier: _omit_destination_parameters(original(identifier))
    with pytest.raises(DomainError) as live:
        verify_rules(repo, pins, receipt, datetime.now(UTC))
    assert live.value.code == "ROUTINE_DESTINATION_UNVERIFIED"


def test_automatic_request_requires_durable_rule_ci_review_and_app_evidence(unattended, repo):
    p = unattended
    assert p.host.advance(p.ref).commit == MERGED
    claim = p.host.evidence(p.event(p.integration.MERGE_CLAIM), p.ref)
    assert claim["automatic"]["governance_check_id"] == 99
    assert claim["automatic"]["installation_id"] == 204 and claim["review_ids"]
    assert p.event(p.integration.MERGED)
    assert [event[0] for event in repo.events] == ["POST", "PUT"]
    assert repo.mint_attempts == [False, False, True]


@pytest.mark.parametrize(
    "fault",
    ["unsigned", "no_update_fence", "unknown_update_policy", "exempt_app", "no_owner_gate", "high"],
)
def test_automatic_merge_refuses_missing_or_unsuitable_evidence(unattended, repo, fault):
    p = unattended
    original = repo.ruleset
    if fault == "unsigned":
        p.host.merge_adapters = replace(p.host.merge_adapters, ruleset_readback=lambda: None)
    if fault == "no_update_fence":
        repo.ruleset = lambda identifier: (
            {**original(identifier), "rules": []} if identifier == 43 else original(identifier)
        )
    if fault == "unknown_update_policy":
        repo.ruleset = lambda identifier: (
            {**original(identifier), "rules": [{"type": "update"}]}
            if identifier == 43
            else original(identifier)
        )
    if fault == "exempt_app":
        repo.ruleset = lambda identifier: (
            {
                **original(identifier),
                "bypass_actors": [
                    {"actor_type": "Integration", "actor_id": 203, "bypass_mode": "always"}
                ],
            }
            if identifier == 43
            else original(identifier)
        )
    if fault == "no_owner_gate":
        repo.check_runs.pop()
    if fault == "high":
        repo.files("apps/api/app/operational_authorization.py")
    with pytest.raises(DomainError):
        p.host.advance(p.ref)
    assert p.event(p.integration.MERGE_CLAIM) is None
    assert True not in repo.mint_attempts
    assert [event[0] for event in repo.events] == ["POST"]


@pytest.mark.parametrize("fault", ["rejection", "validation", "review", "stop"])
def test_credential_lookup_cannot_outlive_authority(unattended, repo, monkeypatch, fault):
    p = unattended

    def change():
        if fault == "rejection":
            p.cancel()
        elif fault == "validation":
            p.host.service.validation.boundary_guard = lambda: False
        elif fault == "review":
            repo.bot_reviews[0]["state"] = "DISMISSED"
        else:
            monkeypatch.setattr(p.integration, "admission_closed", lambda session: True)

    repo.during_installation_lookup = change
    with pytest.raises(DomainError):
        p.host.advance(p.ref)
    assert p.event(p.integration.MERGE_CLAIM)
    assert True not in repo.mint_attempts and [event[0] for event in repo.events] == ["POST"]


def test_automatic_claim_is_never_replayed_after_local_rejection(unattended, repo):
    p = unattended
    send = repo._request

    def reject(method, path, **kwargs):
        if method == "PUT":
            p.cancel()
        return send(method, path, **kwargs)

    repo._request = reject
    with pytest.raises(DomainError) as blocked:
        p.host.advance(p.ref)
    assert blocked.value.code == "ROUTINE_HANDOFF_REQUIRED"
    assert p.event(p.integration.MERGE_CLAIM)
    p.host._due = lambda *_: 1
    with pytest.raises(DomainError):
        p.host.advance(p.ref)
    assert repo.mint_attempts.count(True) == 1
    assert [event[0] for event in repo.events] == ["POST"]


@pytest.mark.parametrize("actor", [None, "RepositoryRole", "Team", "Integration", "DeployKey"])
def test_missing_or_exempt_ruleset_cannot_authorize_an_effect(repo, actor):
    ruleset = repo.ruleset(42)
    if actor is None:
        ruleset.pop("bypass_actors")
    else:
        ruleset["bypass_actors"] = [{"actor_id": 11, "actor_type": actor, "bypass_mode": "always"}]
    repo.ruleset = lambda _: ruleset
    with pytest.raises(DomainError, match="Routine integration evidence"):
        repo.advance()
    assert not repo.events and not repo.claims


@pytest.mark.parametrize("ruleset_only", [False, True])
def test_routine_draft_is_made_ready_separately_from_integration(repo, ruleset_only):
    repo.ruleset_only = ruleset_only
    repo.pr.update(draft=True, mergeable_state="draft")
    repo.bot_reviews.clear()
    result = repo.advance()
    assert result.state == "ready_for_review"
    assert [entry[0] for entry in repo.claims] == ["ready", "ready_confirmed"]
    assert [entry[0] for entry in repo.events] == ["POST"]


def test_draft_requires_strict_repository_protection_before_ready(repo):
    repo.pr.update(draft=True, mergeable_state="draft")
    repo.bot_reviews.clear()
    repo.strict = False
    with pytest.raises(DomainError):
        repo.advance()
    assert not repo.events and not repo.claims


@pytest.mark.parametrize("change", ["preview", "retarget", "head", "ci", "publisher", "ready"])
def test_ready_checks_current_draft_after_wait_before_graphql(repo, change):
    repo.pr.update(draft=True, mergeable_state="draft")
    repo.pull_request = lambda number: copy.deepcopy(repo.pr)

    def claim(phase, evidence, *, before_send=False):
        if before_send:
            if change == "preview":
                repo.pr["merge_commit_sha"] = MERGED
            elif change == "retarget":
                repo.pr["base"]["ref"] = "alternate"
            elif change == "head":
                repo.pr["head"]["sha"] = TRIAL
            elif change == "ci":
                repo.run["run_attempt"] += 1
            elif change == "publisher":
                repo.pr["user"]["id"] = repo.scope.integrator_id
            else:
                repo.pr.update(draft=False, mergeable_state="clean")
        return None if before_send else "ready-id"

    with pytest.raises(DomainError):
        RoutineIntegrator(repo, repo.scope).advance(
            12, BRANCH, repo.code, revalidate=lambda: repo.code, claim=claim
        )
    assert not repo.events


@pytest.mark.parametrize("phase", ["before_claim", "during_claim"])
def test_expired_rules_before_or_during_merge_claim_cannot_mint_write_token(
    unattended, repo, monkeypatch, phase
):
    host = unattended.host
    expired = False
    original = RoutineIntegrator.strict

    def guard():
        if expired:
            raise DomainError("EXPIRED", "Proof expired", 409)

    def strict(self, *, boundary_guards=None):
        proof = original(self, boundary_guards=boundary_guards)
        if boundary_guards is not None:
            boundary_guards.append(guard)
        return proof

    monkeypatch.setattr(RoutineIntegrator, "strict", strict)
    governance = RoutineIntegrator.governance

    def slow_check(*args):
        nonlocal expired
        result = governance(*args)
        expired = phase == "before_claim"
        return result

    monkeypatch.setattr(RoutineIntegrator, "governance", slow_check)
    event = host._event

    def slow_event(ref, kind, *args, **kwargs):
        nonlocal expired
        result = event(ref, kind, *args, **kwargs)
        if kind == unattended.integration.MERGE_CLAIM:
            expired = True
        return result

    host._event = slow_event
    with pytest.raises(DomainError) as denied:
        host.advance(unattended.ref)
    assert denied.value.code == "EXPIRED"
    assert True not in repo.mint_attempts
    assert bool(unattended.event(unattended.integration.MERGE_CLAIM)) == (phase == "during_claim")
    assert [event[0] for event in repo.events] == ["POST"]


@pytest.mark.parametrize("failure", ["local_stop", "prior_clock"])
def test_ready_final_revocation_lookup_cannot_outlive_prior_authority(repo, failure):
    repo.pr.update(draft=True, mergeable_state="draft")
    integrator = RoutineIntegrator(repo, repo.scope)
    strict = integrator.strict
    send = revoked = False

    def clock():
        if revoked and failure == "prior_clock":
            raise DomainError("EXPIRED", "Proof expired", 409)

    def local():
        if revoked and failure == "local_stop":
            raise DomainError("STOPPED", "Local stop", 409)

    def check(*, boundary_guards=None):
        nonlocal revoked
        result = strict(boundary_guards=boundary_guards)
        if boundary_guards is not None:
            if send:

                def last_lookup():
                    nonlocal revoked
                    revoked = True

                boundary_guards.append(last_lookup)
            else:
                boundary_guards.append(lambda: clock)
        return result

    def claim(phase, evidence, *, before_send=False):
        nonlocal send
        send = before_send
        return local if send else "ready-id"

    integrator.strict = check
    with pytest.raises(DomainError) as denied:
        integrator.advance(12, BRANCH, repo.code, revalidate=lambda: repo.code, claim=claim)
    assert denied.value.code == ("EXPIRED" if failure == "prior_clock" else "STOPPED")
    assert send and revoked and not repo.events


def test_ready_rechecks_boundary_after_lease_wait(repo):
    repo.pr.update(draft=True, mergeable_state="draft")
    integrator = RoutineIntegrator(repo, repo.scope)
    strict = integrator.strict
    expired = False

    def current():
        if expired:
            raise DomainError("EXPIRED", "Expired during claim", 409)

    def check(*, boundary_guards=None):
        if boundary_guards is not None:
            boundary_guards.append(current)
        return strict(boundary_guards=boundary_guards)

    def claim(phase, evidence, *, before_send=False):
        nonlocal expired
        expired = before_send
        return None if before_send else "ready-id"

    integrator.strict = check
    with pytest.raises(DomainError) as denied:
        integrator.advance(12, BRANCH, repo.code, revalidate=lambda: repo.code, claim=claim)
    assert denied.value.code == "EXPIRED" and not repo.events


@pytest.mark.parametrize("defect", ["parents", "tree", "changed_before_ready"])
def test_draft_requires_exact_prospective_merge_before_ready(repo, defect):
    repo.pr.update(draft=True, mergeable_state="draft")
    repo.bot_reviews.clear()
    original = repo._get
    seen = []

    def get(path, **kwargs):
        result = original(path, **kwargs)
        if path == "/git/commits/" + TRIAL:
            seen.append(path)
            if defect == "parents":
                result["parents"].reverse()
            if defect == "tree" or (defect == "changed_before_ready" and len(seen) > 1):
                result["tree"]["sha"] = T0
        return result

    repo._get = get
    with pytest.raises(DomainError):
        repo.advance()
    assert seen and not repo.events and not repo.claims


@pytest.mark.parametrize("draft", [True, False])
def test_moderate_needs_affected_domain_results_even_with_second_review(repo, draft):
    if draft:
        repo.pr.update(draft=True, mergeable_state="draft")
    repo.files(
        CODE, b"def distance(x):\n    return x + 1\n", b"def distance(x):\n    return x + 2\n"
    )
    second = repo.bot_reviews.pop()
    with pytest.raises(DomainError):
        repo.advance()
    assert not repo.events
    repo.bot_reviews.append(second)
    with pytest.raises(DomainError) as held:
        repo.advance()
    assert held.value.code == "ROUTINE_DOMAIN_VALIDATION_REQUIRED"
    assert not repo.events


@pytest.mark.parametrize(
    "defect",
    [
        "high",
        "wrong_preimage",
        "security",
        "unresolved",
        "draft_head_drift",
        "stale_base",
        "unknown_protection",
        "non_strict",
        "skip",
        "failed",
        "wrong_app",
        "missing_job",
        "wrong_suite",
        "stale_workflow",
        "wrong_repository",
        "untrusted_app",
        "review_dismissed",
        "wrong_author",
        "bad_signature",
        "symlink",
        "truncation",
        "foreign_branch",
        "syntax",
        "unexpected_call",
        "bypass",
        "manifest",
    ],
)
def test_integrator_refuses_untrusted_or_incomplete_evidence(repo, defect):
    if defect == "high":
        repo.files("apps/api/app/operational_authorization.py")
    elif defect == "wrong_preimage":
        repo.code = repo.code.model_copy(update={"changes": ()})
    elif defect == "security":
        repo.files(DOC, after=b"disable privileged approval")
    elif defect == "unresolved":
        repo.threads.append(
            dict(
                id="thread",
                isResolved=False,
                comments={"nodes": [dict(originalCommit={"oid": BASE}, pullRequestReview=None)]},
            )
        )
    elif defect == "draft_head_drift":
        repo.pr["draft"] = True
        repo.pr["head"]["sha"] = BASE
    elif defect == "stale_base":
        repo.live = HEAD
    elif defect == "unknown_protection":
        repo.protected = False
    elif defect == "non_strict":
        repo.strict = False
    elif defect == "skip":
        repo.check_runs[-1]["conclusion"] = "skipped"
    elif defect == "failed":
        repo.check_runs[0]["conclusion"] = "failure"
    elif defect == "wrong_app":
        repo.check_runs[-1]["app"]["id"] = 99
    elif defect == "missing_job":
        repo.check_runs.pop()
    elif defect == "wrong_suite":
        repo.check_runs[0]["check_suite"]["id"] = 90
    elif defect == "stale_workflow":
        repo.run["pull_requests"][0]["base"]["sha"] = MERGED
    elif defect == "wrong_repository":
        repo.run["repository"]["id"] = 2
    elif defect == "untrusted_app":
        repo.scope = replace(repo.scope, second_reviewer=repo.target.reviewer_app)
        repo.files(CODE, b"x = 1", b"x = 2")
    elif defect == "review_dismissed":
        repo.bot_reviews[0]["state"] = "DISMISSED"
    elif defect == "wrong_author":
        repo.pr["user"]["id"] = 99
    elif defect == "bad_signature":
        repo.target.reviewer_app.proof_path.write_bytes(b"bad")
    elif defect == "symlink":
        repo.trees[T1]["tree"][0]["mode"] = "120000"
    elif defect == "truncation":
        repo.trees[T1]["truncated"] = True
    elif defect == "foreign_branch":
        repo.pr["head"]["ref"] = "codex/other"
    elif defect == "syntax":
        repo.files(CODE, b"def f():\n    return 2", b"def f():\n    return (")
    elif defect == "unexpected_call":
        repo.files(CODE, b"def f():\n    return 2", b"def f():\n    return unknown(2)")
    elif defect == "bypass":
        repo.repository = lambda: {"permissions": {"admin": True}}
    elif defect == "manifest":
        repo.blobs[next(iter(repo.blobs))]["content"] = "AAAAAAAA"
    with pytest.raises(DomainError):
        repo.advance()
    assert not repo.events
    assert not repo.claims


@pytest.mark.parametrize("defect", ["stop", "replaced_validation", "claimed", "authority_changed"])
def test_fresh_validation_and_effect_claim_precede_the_only_write(repo, defect):
    calls = []

    def validate():
        calls.append("read")
        if len(calls) > 1:
            if defect == "stop":
                raise DomainError("EMERGENCY_STOP_ACTIVE", "stopped", 423)
            if defect == "replaced_validation":
                return repo.code.model_copy(update={"head_sha": MERGED})
        return repo.code

    def claim(phase, evidence, *, reviews=()):
        assert phase == "merge"
        if defect in {"claimed", "authority_changed"}:
            raise DomainError("ROUTINE_CLAIM_CONFLICT", "blocked", 409)

    with pytest.raises(DomainError):
        RoutineIntegrator(repo, repo.scope).advance(
            12,
            BRANCH,
            repo.code,
            revalidate=validate,
            claim=claim,
        )
    assert not repo.events


def test_release_profile_needs_separate_protected_opt_in_and_binds_reviewer(repo):
    from types import SimpleNamespace

    from app.operating_integration import integration_fingerprint, require_enrollment

    enabled = SimpleNamespace(
        integration_scope_sha256=integration_fingerprint(repo.scope, repo.target),
        source_validation=SimpleNamespace(allowed_paths=(DOC, CODE)),
        draft_publication=SimpleNamespace(repository_id=1),
    )
    require_enrollment(enabled, repo.scope, repo.target)
    with pytest.raises(DomainError):
        require_enrollment(
            enabled, repo.scope, replace(repo.target, reviewer_app=repo.scope.second_reviewer)
        )
    for change in (
        {"workflow_id": 301},
        {"integrator_id": 2},
        {"second_reviewer": None},
        {"allowed_paths": ("scripts/install.ps1",)},
        {"publisher_ids": (11,)},
    ):
        with pytest.raises(DomainError):
            require_enrollment(enabled, replace(repo.scope, **change), repo.target)
    enabled.integration_scope_sha256 = None
    with pytest.raises(DomainError):
        require_enrollment(enabled, repo.scope, repo.target)


def test_reconcile_lost_merge_response_demands_integrator_identity_parents_and_tree(repo):
    engine = RoutineIntegrator(repo, repo.scope)
    repo.advance()
    evidence = repo.claims[0][1]
    repo.protected_merge()
    repo.pr.pop("merged_by")
    with pytest.raises(DomainError):
        engine.reconcile(evidence, BRANCH)
    repo.pr["merged_by"] = {"id": 11}
    assert engine.reconcile(evidence, BRANCH).commit == MERGED
    assert not repo.events
    repo.pr["merged_by"] = {"id": 10}
    with pytest.raises(DomainError):
        engine.reconcile(evidence, BRANCH)
    repo.pr["merged_by"] = {"id": 11}
    with pytest.raises(DomainError):
        engine.reconcile(evidence | {"tree": T0}, BRANCH)


@pytest.mark.parametrize(
    "fault",
    [
        "",
        "ci",
        "sha",
        "attempt",
        "job",
        "main",
        "protection",
        "review",
        "late_review",
        "parent",
        "extra",
    ],
)
def test_deployment_checks_merged_tree_and_exact_main_ci_without_policy_approval(repo, fault):
    engine = RoutineIntegrator(repo, repo.scope)
    repo.advance()
    _, claim = repo.claims[0]
    repo.protected_merge()
    result = engine.reconcile(claim, BRANCH)
    repo.run.update(event="push", id=19, head_branch="main", head_sha=MERGED, pull_requests=[])
    for item in repo.check_runs:
        item["head_sha"] = MERGED
    if fault == "ci":
        repo.run["status"] = "queued"
    if fault == "sha":
        repo.run["head_sha"] = HEAD
    if fault == "attempt":
        repo.run["run_attempt"] = 0
    if fault == "job":
        repo.check_runs[0]["conclusion"] = "skipped"
    if fault == "extra":
        repo.check_runs.append(repo.check_runs[0])
    if fault == "main":
        repo.live = BASE
    if fault == "late_review":
        checks = repo.checks

        def withdraw(sha, **kwargs):
            repo.bot_reviews[0] = dict(repo.bot_reviews[0], state="DISMISSED")
            return checks(sha, **kwargs)

        repo.checks = withdraw
    if fault == "review":
        repo.bot_reviews[0]["state"] = "DISMISSED"
    if fault == "parent":
        claim["base"] = HEAD
    if fault == "protection":
        repo.protected = False
    if fault:
        with pytest.raises(DomainError):
            engine.validate_release(claim, BRANCH, repo.code, result)
    else:
        assert engine.validate_release(claim, BRANCH, repo.code, result) == (19, 1)
    assert not repo.events


@pytest.mark.parametrize("defect", ["approval", "rerun", "requirement", "thread", "stale"])
def test_current_check_and_review_evidence_is_required_just_before_claim(repo, defect):
    calls = []

    def revalidate():
        calls.append(1)
        if len(calls) == 2:
            if defect == "approval":
                repo.bot_reviews[0]["state"] = "DISMISSED"
            elif defect == "rerun":
                repo.run["run_attempt"] += 1
            else:
                rules = repo.rules()
                if defect == "requirement":
                    rules[1]["parameters"]["required_status_checks"].pop()
                else:
                    rules[0]["parameters"][
                        "required_review_thread_resolution"
                        if defect == "thread"
                        else "dismiss_stale_reviews_on_push"
                    ] = False
                repo.rules = lambda: rules
        return repo.code

    with pytest.raises(DomainError):
        RoutineIntegrator(repo, repo.scope).advance(
            12,
            BRANCH,
            repo.code,
            revalidate=revalidate,
            claim=lambda *args: repo.claims.append(args),
        )
    assert not repo.claims and not repo.events


@pytest.mark.parametrize("method", ["PUT", "POST"])
def test_rotated_integrator_credential_is_never_sent(repo, method):
    import httpx
    from pydantic import SecretStr

    from app.github_publication.transport import GitHubReader
    from app.operating_integration import StableCredential

    class Store:
        current = SecretStr("first")

        def resolve(self):
            return self.current

    requests = []

    def transport(request):
        requests.append(request.method)
        return httpx.Response(200, json={"id": 11})

    store = Store()
    reader = GitHubReader(
        repo.target, StableCredential(store), transport=httpx.MockTransport(transport)
    )
    try:
        assert reader._request("GET", "/user")["id"] == 11
        store.current = SecretStr("second")
        with pytest.raises(DomainError):
            reader._request(method, "/graphql")
        assert requests == ["GET"]
    finally:
        reader.close()


def test_review_expires_during_paginated_check_history(repo, monkeypatch):
    import time

    scope = replace(
        repo.scope,
        automatic=SimpleNamespace(
            review_app_id=repo.target.reviewer_app.app_id, governance_app_id=210, app_id=203
        ),
    )
    checks = repo.checks

    def delayed(sha, *, include_history=False):
        if include_history:
            later = time.time() + 65
            monkeypatch.setattr(time, "time", lambda: later)
        return checks(sha, include_history=include_history)

    repo.checks = delayed
    with pytest.raises(DomainError) as refused:
        prepare_independent_review_check(repo, scope, 12)
    assert refused.value.code == "ROUTINE_AUTOMATED_REVIEW_REQUIRED"


@pytest.mark.parametrize("history", [1, 2])
@pytest.mark.parametrize(
    "change",
    [
        "dismissed",
        "superseded",
        "preview",
        "retarget",
        "publisher",
        "branch",
        "reviewer",
        "issuer",
        "issuer_clock",
    ],
)
def test_review_history_cannot_publish_after_evidence_changes(repo, history, change, monkeypatch):
    app = repo.target.reviewer_app
    scope = replace(
        repo.scope,
        automatic=SimpleNamespace(review_app_id=app.app_id, governance_app_id=210, app_id=203),
    )
    pages = []
    sent = []

    def checks(sha, *, include_history=False):
        assert include_history and sha == TRIAL
        pages.append(sha)
        if len(pages) == history:
            if change == "dismissed":
                repo.bot_reviews[0]["state"] = "DISMISSED"
            elif change == "superseded":
                repo.bot_reviews.append(dict(repo.bot_reviews[0], id=3, state="CHANGES_REQUESTED"))
            elif change == "preview":
                repo.pr["merge_commit_sha"] = MERGED
            elif change == "retarget":
                repo.pr["base"]["ref"] = "elsewhere"
            elif change == "publisher":
                repo.pr["user"]["id"] = app.bot_id
            elif change == "branch":
                repo.pr["head"]["ref"] = "another-branch"
            elif change == "reviewer":
                repo.target = replace(repo.target, reviewer_app=scope.second_reviewer)
        return []

    def issuer():
        if len(pages) == history:
            if change == "issuer":
                raise DomainError("REVOKED", "Issuer revoked", 409)
            if change == "issuer_clock":
                issued = int(app.proof_path.read_text().split(":")[0])
                monkeypatch.setattr(time, "time", lambda: issued + 61)

    def unexpected(request):
        sent.append(request.method)
        pytest.fail("withdrawn review reached the GitHub write transport")

    repo.checks = checks
    broker = check_grant(repo, reviewer=True, guard=issuer)
    reader = GitHubReader(repo.target, broker, transport=httpx.MockTransport(unexpected))
    try:
        with pytest.raises(DomainError):
            reader.publish_independent_review_check(
                lambda: prepare_independent_review_check(repo, scope, 12), app.app_id
            )
        assert len(pages) == history and not sent
    finally:
        reader.close()


@pytest.mark.parametrize("phase", ["prepare", "send"])
def test_governance_rejects_review_expiring_during_check_pagination(repo, monkeypatch, phase):
    app = repo.target.reviewer_app
    scope = replace(
        repo.scope,
        automatic=SimpleNamespace(review_app_id=app.app_id, governance_app_id=210, app_id=203),
    )
    subject = governance_subject(repo, 12)
    payload = prepare_independent_review_check(repo, scope, 12)
    repo.check_runs.append(dict(payload, id=630, app={"id": app.app_id}, check_suite={"id": 9000}))
    original = repo.checks
    issued = int(app.proof_path.read_text().split(":")[0])
    monkeypatch.setattr(time, "time", lambda: issued + 59)
    preparations = []
    sent = []

    def delayed(sha, *, include_history=False):
        rows = original(sha, include_history=include_history)
        if sha == subject.merge_commit and (phase == "prepare" or len(preparations) == 2):
            monkeypatch.setattr(time, "time", lambda: issued + 61)
        return rows

    def prepare():
        preparations.append(True)
        return prepare_routine_check(repo, scope, subject, repo.code)

    repo.checks = delayed
    broker = check_grant(repo)

    def unexpected(request):
        sent.append(request.method)
        pytest.fail("an expired review reached the GitHub write transport")

    reader = GitHubReader(repo.target, broker, transport=httpx.MockTransport(unexpected))
    try:
        with pytest.raises(DomainError) as refused:
            if phase == "prepare":
                prepare()
            else:
                reader.publish_integration_check(prepare, scope.automatic.governance_app_id)
        assert refused.value.code == "ROUTINE_AUTOMATED_REVIEW_REQUIRED"
        assert len(preparations) == (1 if phase == "prepare" else 2)
        assert not sent
    finally:
        reader.close()


@pytest.mark.parametrize("canary", [False, True])
@pytest.mark.parametrize(
    "fault",
    [
        "cancel",
        "validation",
        "stop",
        "scope",
        "proof",
        "issuer",
        "none",
        "isolation",
        "grant_revoked",
        "grant_wait",
        "issuer_cancel",
        "issuer_validation",
        "issuer_isolation",
        "issuer_stop",
        "proof_isolation",
        "proof_stop",
        "proof_authority",
        "proof_issuer",
        "handoff_issuer",
        "handoff_proof",
        "handoff_replacement",
        "branch",
        "reviewer",
    ],
)
def test_governance_check_rechecks_native_authority_in_second_preparation(
    protected, repo, monkeypatch, canary, fault
):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    from app.routine_merge_authority import CanaryCheckAcceptance
    from app.self_build.policy import digest

    p = protected
    app = repo.target.reviewer_app
    pins = SimpleNamespace(
        review_app_id=app.app_id, governance_app_id=214 if fault == "issuer" else 210, app_id=203
    )
    scope = replace(repo.scope, automatic=pins)
    subject = governance_subject(repo, 12)
    check = prepare_independent_review_check(repo, scope, 12)
    repo.check_runs.append(dict(check, id=630, app={"id": app.app_id}, check_suite={"id": 90}))
    if canary:
        owner = Ed25519PrivateKey.generate()
        now = datetime.now(UTC)
        approval = CanaryCheckAcceptance(
            subject=subject,
            production_repository_id=2,
            app_id=203,
            integrator_bot_id=scope.integrator_id,
            governance_app_id=pins.governance_app_id,
            review_app_id=app.app_id,
            issued_at=now - timedelta(minutes=1),
            expires_at=now + timedelta(minutes=5),
            signature="0" * 128,
        )
        data = approval.model_dump(mode="json", exclude={"signature"})
        signed = owner.sign(b"jarvis-owner-canary-checks-v1\0" + digest(data).encode("ascii"))
        approval = approval.model_copy(update={"signature": signed.hex()})
        key = owner.public_key().public_bytes_raw().hex()
    else:
        p.host.scope = scope
    attempts, sent = [], []
    withdrawn = False

    def prepare():
        attempts.append(True)
        if len(attempts) == 2 and fault == "branch":
            p.host._publication(p.ref, repo)[0].plan.branch = "codex/jarvis-" + "f" * 32
        if len(attempts) == 2 and fault == "reviewer":
            p.host.service.target = replace(
                repo.target,
                reviewer_app=replace(app, proof_path=app.proof_path.with_name("foreign.proof")),
            )
        if canary:
            decision = p.host.canary_governance_check(
                p.ref, repo, approval, key, revoked=lambda _: withdrawn
            )
            if len(attempts) == 2 and fault == "withdrawal_at_handoff":
                original_handoff = p.host._handoff

                def change(*args):
                    nonlocal withdrawn
                    original_handoff(*args)
                    withdrawn = True

                p.host._handoff = change
            return decision
        return p.host.governance_check(p.ref, repo)

    original = repo.checks
    altered = False

    def check_runs(sha, **kwargs):
        nonlocal altered
        if len(attempts) == 2 and sha == TRIAL and not altered:
            altered = True
            if fault == "cancel":
                p.cancel()
            elif fault == "isolation":
                p.host.service.validation.boundary_guard = lambda: False
            elif fault == "validation":
                validation = p.host._publication(p.ref, repo)[1]
                validation.steps[0].receipt.measurement.finished_at -= timedelta(hours=2)
            elif fault == "stop":
                monkeypatch.setattr(p.integration, "admission_closed", lambda session: True)
            elif fault == "scope":

                def deny(*args):
                    raise DomainError("REVOKED", "Revoked", 409)

                p.host.authorized = deny
            elif fault == "proof":
                original_handoff = p.host._handoff

                def delayed(*args):
                    original_handoff(*args)
                    issued = int(app.proof_path.read_text().split(":")[0])
                    monkeypatch.setattr(time, "time", lambda: issued + 61)

                p.host._handoff = delayed
        return original(sha, **kwargs)

    repo.checks = check_runs

    def transport(request):
        sent.append(request.method)
        return httpx.Response(
            201, json={**json.loads(request.content), "id": 123, "app": {"id": 210}}
        )

    issuer_checks = 0
    crossed = False
    if fault.startswith("handoff_"):
        handoff = p.host._handoff

        def late_handoff(*args):
            nonlocal crossed
            handoff(*args)
            if not crossed and issuer_checks >= 3:
                crossed = True
                if fault == "handoff_proof":
                    app.proof_path.unlink()
                elif fault == "handoff_replacement":
                    replacement = app.proof_path.with_suffix(".replacement")
                    replacement.write_bytes(app.proof_path.read_bytes())
                    replacement.replace(app.proof_path)

        monkeypatch.setattr(p.host, "_handoff", late_handoff)
    if fault.startswith("proof_"):
        from app.github_publication.reviewer_app import VerifiedReviewProof

        current = VerifiedReviewProof.current

        def last_proof(proof):
            nonlocal crossed
            valid = current(proof)
            if issuer_checks >= 2 and not crossed:
                assert valid
                crossed = True
                if fault == "proof_isolation":
                    p.host.service.validation.boundary_guard = lambda: False
                if fault == "proof_stop":
                    monkeypatch.setattr(p.integration, "admission_closed", lambda session: True)
                if fault == "proof_authority":

                    def deny(*args):
                        raise DomainError("REVOKED", "Withdrawn.", 409)

                    p.host.authorized = deny
            return valid

        monkeypatch.setattr(VerifiedReviewProof, "current", last_proof)

    def delayed_guard():
        nonlocal issuer_checks
        if len(attempts) == 2:
            issuer_checks += 1
        if crossed and fault in {"proof_issuer", "handoff_issuer"}:
            raise DomainError("ISSUER_WITHDRAWN", "Withdrawn.", 403)
        if altered and fault == "issuer_cancel":
            p.cancel()
        if altered and fault == "issuer_validation":
            p.measurement.finished_at -= timedelta(hours=2)
        if altered and fault == "issuer_isolation":
            p.host.service.validation.boundary_guard = lambda: False
        if altered and fault == "issuer_stop":
            monkeypatch.setattr(p.integration, "admission_closed", lambda session: True)
        if altered and fault == "grant_revoked":
            raise DomainError("REVOKED", "Issuer revoked", 409)
        if altered and fault == "grant_wait":
            issued = int(app.proof_path.read_text().split(":")[0])
            monkeypatch.setattr(time, "time", lambda: issued + 61)

    client = GitHubReader(
        repo.target,
        check_grant(repo, guard=delayed_guard),
        transport=httpx.MockTransport(transport),
    )
    try:
        if fault == "none":
            assert client.publish_integration_check(prepare, 210) == 123 and sent == ["POST"]
        else:
            with pytest.raises(DomainError):
                client.publish_integration_check(prepare, 210)
            assert not sent
        if fault == "withdrawal_at_handoff":
            assert withdrawn
        if fault.startswith(("proof_", "handoff_")):
            assert crossed
        if fault == "issuer":
            assert len(attempts) == 1
        else:
            assert (altered or fault in {"branch", "reviewer"}) and len(attempts) == 2
    finally:
        client.close()


def test_canary_owner_withdrawal_at_handoff_cannot_publish(protected, repo, monkeypatch):
    test_governance_check_rechecks_native_authority_in_second_preparation(
        protected, repo, monkeypatch, True, "withdrawal_at_handoff"
    )


@pytest.mark.parametrize("fault", ["branch", "publisher", "preview", "rerun", "dismissed"])
def test_governance_refuses_changed_evidence_after_review_check(repo, fault):
    app = repo.target.reviewer_app
    scope = replace(
        repo.scope,
        automatic=SimpleNamespace(review_app_id=app.app_id, governance_app_id=210, app_id=203),
    )
    subject = governance_subject(repo, 12)
    payload = prepare_independent_review_check(repo, scope, 12)
    repo.check_runs.append(dict(payload, id=630, app={"id": app.app_id}, check_suite={"id": 9000}))
    original = repo.checks

    def changed(sha, *, include_history=False):
        if sha == subject.merge_commit:
            if fault == "branch":
                repo.pr["head"]["ref"] = "codex/jarvis-" + "1" * 32
            elif fault == "publisher":
                repo.pr["user"]["id"] = scope.integrator_id
            elif fault == "preview":
                repo.pr["merge_commit_sha"] = MERGED
            elif fault == "rerun":
                repo.run["run_attempt"] += 1
            else:
                repo.bot_reviews[0]["state"] = "DISMISSED"
        return original(sha, include_history=include_history)

    repo.checks = changed
    with pytest.raises(DomainError):
        prepare_routine_check(repo, scope, subject, repo.code)


@pytest.mark.parametrize("action", ["withdraw", "replace"])
def test_governance_holds_the_same_independent_check_across_final_ci(repo, action):
    app = repo.target.reviewer_app
    pins = SimpleNamespace(review_app_id=app.app_id, governance_app_id=210, app_id=203)
    scope = replace(repo.scope, automatic=pins)
    subject = governance_subject(repo, 12)
    payload = prepare_independent_review_check(repo, scope, 12)
    check = dict(payload, id=690, app={"id": app.app_id}, check_suite={"id": 9000})
    repo.check_runs.append(check)
    original = repo.checks
    ci = []

    def lookup(sha, *, include_history=False):
        if sha == HEAD:
            ci.append(sha)
            if len(ci) == 2:
                if action == "withdraw":
                    check["conclusion"] = "failure"
                else:
                    check["id"] = 691
        return original(sha, include_history=include_history)

    repo.checks = lookup
    with pytest.raises(DomainError) as refused:
        prepare_routine_check(repo, scope, subject, repo.code)
    assert len(ci) == 2
    assert refused.value.code == "ROUTINE_AUTOMATED_REVIEW_REQUIRED"


@pytest.mark.parametrize(
    "case",
    [
        "ok",
        "only_update",
        "only_pr",
        "wrong_source",
        "bypass",
        "rebase",
        "squash",
        "auto",
        "missing",
        "rules",
        "count",
        "reviewer",
        "method",
        "version",
        "unstated",
        "other_ref",
        "fork",
    ],
)
def test_supplemental_method_gate_needs_both_real_failures_and_cannot_replace_production_proof(
    unattended, repo, case
):
    from app.routine_merge_authority import certify_github_canary, seal_ruleset_readback
    from app.self_build.policy import digest

    reader = repo.canary_reader
    original = repo.legacy_canary.observed
    suite = reader._get(
        "/rulesets/rule-suites/"
        + original.github_evidence["retarget_denied_with_both_refs_unchanged"]
    )
    update = suite["rule_evaluations"][0]
    update["rule_source"]["type"] = "ruleset"
    pr = {**update, "rule_type": "pull_request"}
    if case == "wrong_source":
        pr["rule_source"] = {"id": 999, "type": "ruleset"}
    suite["rule_evaluations"] = (
        [update] if case == "only_update" else [pr] if case == "only_pr" else [pr, update]
    )
    candidate = original.model_copy(
        update={
            "destination_witness": _signed_exchange(repo, suite, name="canary", pr=2),
            "destination_method": None if case == "unstated" else "rebase",
        }
    )
    pins = repo.scope.automatic.model_copy(
        update={
            "destination_method": "rebase",
            "canary_sha256": digest(candidate.model_dump(mode="json")),
        }
    )
    state = {
        "default_branch": "main",
        "allow_auto_merge": case == "auto",
        "allow_merge_commit": True,
        "allow_squash_merge": case == "squash",
        "allow_rebase_merge": case == "rebase",
        "delete_branch_on_merge": False,
        "fork": case == "fork",
    }
    old = reader.repository()
    reader.repository = lambda: {**old, **state}
    if case == "missing":
        state.pop("allow_rebase_merge")
    prior = reader.ruleset

    def policy(identifier):
        rule = prior(identifier)
        if identifier != 43:
            return rule
        params = {
            "allowed_merge_methods": ["merge" if case == "method" else "rebase"],
            "required_approving_review_count": int(case == "count"),
            "require_code_owner_review": False,
            "require_last_push_approval": False,
            "required_review_thread_resolution": False,
            "dismiss_stale_reviews_on_push": False,
            "required_reviewers": [{}] if case == "reviewer" else [],
        }
        rule["rules"] = [{"type": "update"}, {"type": "pull_request", "parameters": params}]
        if case == "version":
            rule.pop("version_id")
        if case == "rules":
            rule["rules"].append({"type": "deletion"})
        if case == "other_ref":
            rule["conditions"]["ref_name"]["exclude"].append("refs/heads/release")
        if case == "bypass":
            rule["bypass_actors"].append(
                {"actor_id": pins.app_id, "actor_type": "Integration", "bypass_mode": "always"}
            )
        return rule

    reader.ruleset = repo.ruleset = policy
    if case != "ok":
        with pytest.raises(DomainError) as result:
            certify_github_canary(reader, repo.target, pins, candidate, repo.rules_key)
        assert result.value.code == "ROUTINE_DESTINATION_UNVERIFIED"
        return
    certified = certify_github_canary(reader, repo.target, pins, candidate, repo.rules_key)
    assert certified.observed.destination_method == "rebase"
    production = repo.repository()
    repo.repository = lambda: {**production, **state}
    with pytest.raises(DomainError) as blocked:
        seal_ruleset_readback(repo, pins, certified, repo.rules_key)
    assert blocked.value.code == "ROUTINE_DESTINATION_UNVERIFIED"


@pytest.mark.parametrize(
    "context,code",
    [
        ("jarvis/independent-review", "ROUTINE_AUTOMATED_REVIEW_REQUIRED"),
        ("jarvis/integration-authority", "ROUTINE_GOVERNANCE_CHECK_REQUIRED"),
        ("frontend", "ROUTINE_STRICT_BASE_REQUIRED"),
    ],
)
@pytest.mark.parametrize("source", [None, -1, 216, 210.0, 15368.0])
def test_conflicting_check_sources_across_effective_rules_are_refused(repo, context, code, source):
    from app.routine_merge_authority import GOVERNANCE_CHECK, REVIEW_CHECK

    rules = repo.rules()
    rules[1]["parameters"]["required_status_checks"].extend(
        [
            {"context": GOVERNANCE_CHECK, "integration_id": 210},
            {"context": REVIEW_CHECK, "integration_id": 211},
        ]
    )
    rules.extend({"type": name} for name in ("deletion", "non_fast_forward"))
    conflict = {"context": context}
    if source is not None:
        conflict["integration_id"] = source
    rules.append(
        {
            "type": "required_status_checks",
            "ruleset_id": 99,
            "parameters": {"required_status_checks": [conflict]},
        }
    )
    with pytest.raises(DomainError) as refused:
        verify_main_rules(rules, governance_app_id=210, review_app_id=211)
    assert refused.value.code == code


@pytest.mark.parametrize("kind", ["owner", "canary_governance", "canary_review"])
@pytest.mark.parametrize("withdrawn", [False, True, None])
def test_owner_authority_after_final_issuer_lookup(repo, kind, withdrawn):
    _check_owner_after_issuer(repo, kind, withdrawn)


@pytest.mark.parametrize("kind", ["canary_governance", "canary_review"])
@pytest.mark.parametrize("withdrawal", ["owner", "issuer"])
def test_final_canary_proof_read_cannot_miss_withdrawal(repo, kind, monkeypatch, withdrawal):
    _check_owner_after_issuer(repo, kind, True, late=monkeypatch, issuer=withdrawal == "issuer")


def _check_owner_after_issuer(repo, kind, withdrawn, *, late=None, issuer=False):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    from app.routine_integration import prepare_owner_check
    from app.routine_merge_authority import CanaryCheckAcceptance, OwnerAcceptance
    from app.self_build.policy import digest

    owner = Ed25519PrivateKey.generate()
    key = owner.public_key().public_bytes_raw().hex()
    scope = replace(repo.scope, automatic=None)
    subject = governance_subject(repo, 12)
    now = datetime.now(UTC)
    reviewer = repo.target.reviewer_app.app_id
    fields = dict(
        subject=subject,
        issued_at=now - timedelta(minutes=1),
        expires_at=now + timedelta(minutes=5),
        signature="0" * 128,
    )
    if kind == "owner":
        approval = OwnerAcceptance(**fields)
        domain = b"jarvis-owner-merge-acceptance-v1\0"
    else:
        approval = CanaryCheckAcceptance(
            **fields,
            production_repository_id=2,
            app_id=203,
            integrator_bot_id=scope.integrator_id,
            governance_app_id=210,
            review_app_id=reviewer,
        )
        domain = b"jarvis-owner-canary-checks-v1\0"
    binding = digest(approval.model_dump(mode="json", exclude={"signature"}))
    approval = approval.model_copy(
        update={"signature": owner.sign(domain + binding.encode("ascii")).hex()}
    )
    if kind == "canary_governance":
        payload = prepare_canary_independent_review_check(
            repo, scope, 12, approval, key, revoked=lambda _: False
        )
        repo.check_runs.append(
            dict(payload, id=630, app={"id": reviewer}, check_suite={"id": 9000})
        )

    decisions, sent, lookups = [], [], []
    after_wait = armed = crossed = False
    final_issuer_checks = 0
    if late is not None:
        from app.github_publication.reviewer_app import VerifiedReviewProof

        current = VerifiedReviewProof.current

        def delayed(proof):
            nonlocal crossed
            valid = current(proof)
            if armed:
                assert valid
                crossed = True
            return valid

        late.setattr(VerifiedReviewProof, "current", delayed)

    def revoked(identity):
        assert identity == binding
        lookups.append(after_wait)
        return withdrawn if not issuer and after_wait and (late is None or crossed) else False

    def prepare():
        if kind == "owner":
            result = prepare_owner_check(
                repo, 12, approval, key, revoked=revoked, governance_app_id=210
            )
        elif kind == "canary_governance":
            result = prepare_canary_routine_check(
                repo, scope, subject, repo.code, approval, key, revoked=revoked
            )
        else:
            result = prepare_canary_independent_review_check(
                repo, scope, 12, approval, key, revoked=revoked
            )
        if late is not None and not decisions:
            # Delay only the original receipt read after final preparation.
            recheck = result.recheck

            def final_read():
                nonlocal armed
                armed = final_issuer_checks >= 2
                recheck()

            result = replace(result, recheck=final_read)
        decisions.append(result)
        return result

    def guard():
        nonlocal after_wait, final_issuer_checks
        if issuer and crossed:
            raise DomainError("ISSUER_WITHDRAWN", "Withdrawn.", 403)
        if len(decisions) == 2:
            final_issuer_checks += 1
            after_wait = True

    is_review = kind == "canary_review"
    producer = reviewer if is_review else 210

    def transport(request):
        sent.append(request.method)
        return httpx.Response(
            201, json={**json.loads(request.content), "id": 123, "app": {"id": producer}}
        )

    client = GitHubReader(
        repo.target,
        check_grant(repo, reviewer=is_review, guard=guard),
        transport=httpx.MockTransport(transport),
    )
    try:
        publish = (
            client.publish_independent_review_check
            if is_review
            else client.publish_integration_check
        )
        if withdrawn is False:
            assert publish(prepare, producer) == 123 and sent == ["POST"]
        else:
            with pytest.raises(DomainError):
                publish(prepare, producer)
            assert not sent
        assert after_wait and lookups[-1] is True
        assert late is None or crossed
    finally:
        client.close()


@pytest.mark.parametrize("source", [None, 213])
def test_draft_cannot_discard_a_conflicting_collected_source(unattended, repo, monkeypatch, source):
    import app.routine_integration as integration
    from app.models.github_publication import RequiredCheck
    from app.routine_merge_authority import GOVERNANCE_CHECK

    original = integration.collect
    observed = []

    def collect(*args, **kwargs):
        value = original(*args, **kwargs)
        observed.append(value)
        return value.model_copy(
            update={
                "required_checks": (
                    *value.required_checks,
                    RequiredCheck(context=GOVERNANCE_CHECK, app_id=source),
                )
            }
        )

    monkeypatch.setattr(integration, "collect", collect)
    repo.events.clear()
    repo.pr.update(draft=True, mergeable_state="draft")
    calls = []

    def claim(phase, evidence, *, before_send=False):
        calls.append(phase)
        return None if before_send else "ready-id"

    host = RoutineIntegrator(
        repo, repo.scope, readback=unattended.host.merge_adapters.ruleset_readback
    )
    with pytest.raises(DomainError) as refused:
        host.advance(12, BRANCH, repo.code, revalidate=lambda: repo.code, claim=claim)
    assert refused.value.code == "ROUTINE_STRICT_BASE_REQUIRED"
    assert observed and not calls and not repo.events


@pytest.mark.parametrize("case", ["armed", "missing", "enabled", "unknown"])
def test_prearmed_automatic_merge_refused_by_producer_and_integrator(repo, case):
    if case == "armed":
        repo.pr["auto_merge"] = {"merge_method": "merge"}
    elif case == "missing":
        del repo.pr["auto_merge"]
    else:
        record = repo.repository()
        repo.repository = lambda: {
            **record,
            "allow_auto_merge": True if case == "enabled" else None,
        }
    with pytest.raises(DomainError):
        governance_subject(repo, 12)
    with pytest.raises(DomainError):
        RoutineIntegrator(repo, repo.scope)._current(12, BRANCH, repo.code)
    assert not repo.claims


@pytest.mark.parametrize(
    "change",
    [
        "rerun",
        "between_runs",
        "withdrawn",
        "dismissal",
        "preview",
        "different_check",
        "between_checks",
        "auto_merge",
        "other_branch",
    ],
)
def test_governance_retains_original_decision_through_last_issuer_read(repo, change):
    app = repo.target.reviewer_app
    scope = replace(
        repo.scope,
        automatic=SimpleNamespace(review_app_id=app.app_id, governance_app_id=210, app_id=203),
    )
    subject = governance_subject(repo, 12)
    payload = prepare_independent_review_check(repo, scope, 12)
    check = dict(payload, id=630, app={"id": app.app_id}, check_suite={"id": 9000})
    repo.check_runs.append(check)
    decisions, sent = [], []

    def decide():
        if decisions and change == "between_runs":
            repo.run["run_attempt"] += 1
        if decisions and change == "between_checks":
            check["id"] += 1
        result = prepare_routine_check(repo, scope, subject, repo.code)
        decisions.append(result)
        return result

    def issuer():
        if len(decisions) != 2:
            return
        if change == "rerun":
            repo.run["run_attempt"] += 1
        elif change == "withdrawn":
            check["conclusion"] = "failure"
        elif change == "different_check":
            check["id"] += 1
        elif change == "dismissal":
            repo.bot_reviews[0]["state"] = "DISMISSED"
        elif change == "preview":
            repo.pr["merge_commit_sha"] = MERGED
        elif change == "auto_merge":
            repo.pr["auto_merge"] = {"merge_method": "merge"}
        elif change == "other_branch":
            repo.pr["head"]["ref"] = "codex/jarvis-" + "2" * 32

    def transport(request):
        sent.append(request.method)
        return httpx.Response(
            201, json={**json.loads(request.content), "id": 123, "app": {"id": 210}}
        )

    client = GitHubReader(
        repo.target, check_grant(repo, guard=issuer), transport=httpx.MockTransport(transport)
    )
    try:
        with pytest.raises(DomainError):
            client.publish_integration_check(decide, 210)
        assert len(decisions) == 2 and not sent
    finally:
        client.close()


@pytest.mark.parametrize(
    "outcome",
    ["clear", "withdrawn", "expired", "review_restored", "last_expiry", "last_withdrawal"],
)
def test_canary_withdrawal_revalidates_after_final_issuer_wait(repo, monkeypatch, outcome):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    import app.routine_merge_authority as authority
    from app.routine_integration import reconcile_canary_independent_review_check
    from app.self_build.policy import digest

    owner = Ed25519PrivateKey.generate()
    scope = replace(repo.scope, automatic=None)
    subject = governance_subject(repo, 12)
    now = datetime.now(UTC)
    reviewer = repo.target.reviewer_app.app_id
    approval = authority.CanaryCheckAcceptance(
        subject=subject,
        production_repository_id=2,
        app_id=203,
        integrator_bot_id=scope.integrator_id,
        governance_app_id=210,
        review_app_id=reviewer,
        issued_at=now - timedelta(minutes=1),
        expires_at=now + timedelta(minutes=1),
        signature="0" * 128,
    )
    binding = digest(approval.model_dump(mode="json", exclude={"signature"}))
    approval = approval.model_copy(
        update={
            "signature": owner.sign(
                b"jarvis-owner-canary-checks-v1\0" + binding.encode("ascii")
            ).hex()
        }
    )
    key = owner.public_key().public_bytes_raw().hex()
    payload = prepare_canary_independent_review_check(
        repo, scope, 12, approval, key, revoked=lambda _: False
    )
    check = dict(payload, id=630, app={"id": reviewer})
    repo.check_runs = [check]
    repo.bot_reviews[0]["state"] = "DISMISSED"
    after_wait = False
    sent, auth = [], []

    def revoked(identity):
        assert identity == binding
        auth.append(after_wait)
        return outcome in {"withdrawn", "last_withdrawal"} and after_wait

    def issuer():
        nonlocal after_wait
        # The first caller authority check inside the PATCH has returned,
        # but the transport is still waiting on its installation guard.
        if len(auth) < (7 if outcome.startswith("last_") else 5):
            return
        after_wait = True
        if outcome in {"expired", "last_expiry"}:

            class Later(datetime):
                @classmethod
                def now(cls, tz=None):
                    return approval.expires_at

            monkeypatch.setattr(authority, "datetime", Later)
        if outcome == "review_restored":
            repo.bot_reviews[0]["state"] = "APPROVED"

    def transport(request):
        assert request.url.path.endswith("/check-runs/630")
        if request.method == "PATCH":
            sent.append(True)
            check.update(json.loads(request.content))
        return httpx.Response(200, json=check)

    client = GitHubReader(
        repo.target,
        check_grant(repo, reviewer=True, guard=issuer),
        transport=httpx.MockTransport(transport),
    )
    repo.invalidate_independent_review_check = client.invalidate_independent_review_check

    def reconcile():
        return reconcile_canary_independent_review_check(
            repo,
            scope,
            subject,
            1,
            630,
            approval,
            key,
            revoked=revoked,
            installation_guard=lambda: None,
        )

    try:
        if outcome == "clear":
            assert reconcile() and sent == [True]
        else:
            with pytest.raises(DomainError):
                reconcile()
            assert not sent
        assert after_wait
    finally:
        client.close()


@pytest.mark.parametrize("change", ["dismissed", "preview", "armed", "duplicate", "late_expiry"])
def test_review_decision_through_final_issuer_wait(repo, monkeypatch, change):
    app = repo.target.reviewer_app
    scope = replace(
        repo.scope,
        automatic=SimpleNamespace(review_app_id=app.app_id, governance_app_id=210, app_id=203),
    )
    decisions, sent = [], []

    def prepare():
        result = prepare_independent_review_check(repo, scope, 12)
        decisions.append(result)
        return result

    def issuer():
        if len(decisions) != 2:
            return
        if change == "dismissed":
            repo.bot_reviews[0]["state"] = "DISMISSED"
        if change == "preview":
            repo.pr["merge_commit_sha"] = MERGED
        if change == "armed":
            repo.pr["auto_merge"] = {"merge_method": "merge"}
        if change == "duplicate":
            repo.check_runs.append(dict(decisions[0], id=899, app={"id": app.app_id}))
        if change == "late_expiry":
            original = repo.base_ref
            issued = int(app.proof_path.read_text().split(":")[0])

            def delayed():
                monkeypatch.setattr(time, "time", lambda: issued + 61)
                return original()

            repo.base_ref = delayed

    def transport(request):
        sent.append(request.method)
        return httpx.Response(
            201, json={**json.loads(request.content), "id": 123, "app": {"id": app.app_id}}
        )

    reader = GitHubReader(
        repo.target,
        check_grant(repo, reviewer=True, guard=issuer),
        transport=httpx.MockTransport(transport),
    )
    try:
        with pytest.raises(DomainError):
            reader.publish_independent_review_check(prepare, app.app_id)
        assert len(decisions) == 2 and not sent
    finally:
        reader.close()


@pytest.mark.parametrize("reviewer", [False, True])
@pytest.mark.parametrize("loss", ["issuer", "proof", "replacement", "final_guard"])
def test_check_rejects_local_issuer_loss_during_final_remote_evidence(repo, reviewer, loss):
    app = repo.target.reviewer_app
    scope = replace(
        repo.scope,
        automatic=SimpleNamespace(review_app_id=app.app_id, governance_app_id=210, app_id=203),
    )
    subject = governance_subject(repo, 12)
    if not reviewer:
        payload = prepare_independent_review_check(repo, scope, 12)
        repo.check_runs.append(
            dict(payload, id=630, app={"id": app.app_id}, check_suite={"id": 9000})
        )
    producer = app.app_id if reviewer else 210
    decisions, sent = [], []
    active = True
    original = repo._get

    def delayed(suffix, **kw):
        nonlocal active
        result = original(suffix, **kw)
        if len(decisions) == 2 and suffix.startswith("/git/commits/"):
            active = False
            if loss == "proof":
                app.proof_path.unlink(missing_ok=True)
            if loss == "replacement":
                # Same timestamp prefix with different, unverified evidence.
                app.proof_path.write_text(str(int(time.time())) + ":1:invalid")
        return result

    repo._get = delayed
    repo.reviews = lambda _: copy.deepcopy(repo.bot_reviews)

    def issuer():
        if not active and loss == "final_guard":
            app.proof_path.unlink(missing_ok=True)
        if not active and loss == "issuer":
            raise DomainError("REVOKED", "Issuer revoked", 409)

    def decide():
        decision = (
            prepare_independent_review_check(repo, scope, 12)
            if reviewer
            else prepare_routine_check(repo, scope, subject, repo.code)
        )
        decisions.append(decision)
        return decision

    def transport(request):
        sent.append(request.method)
        return httpx.Response(
            201, json={**json.loads(request.content), "id": 123, "app": {"id": producer}}
        )

    client = GitHubReader(
        repo.target,
        check_grant(repo, reviewer=reviewer, guard=issuer),
        transport=httpx.MockTransport(transport),
    )
    try:
        publish = (
            client.publish_independent_review_check
            if reviewer
            else client.publish_integration_check
        )
        with pytest.raises(DomainError):
            publish(decide, producer)
        assert not active and not sent and len(decisions) == 2
    finally:
        client.close()


@pytest.mark.parametrize("reviewer", [False, True])
@pytest.mark.parametrize(
    "fault",
    [
        None,
        "removed",
        "before_id",
        "before_head",
        "unchanged",
        "after_id",
        "after_app",
        "after_name",
        "after_head",
        "after_external",
        "after_status",
    ],
)
def test_guarded_withdrawal_requires_local_issuer_and_exact_failure(repo, reviewer, fault):
    from app.routine_merge_authority import GOVERNANCE_CHECK, REVIEW_CHECK

    name = REVIEW_CHECK if reviewer else GOVERNANCE_CHECK
    producer = repo.target.reviewer_app.app_id if reviewer else 210
    expected = dict(head_sha=TRIAL, external_id="a" * 64)
    check = {
        **expected,
        "id": 630,
        "app": {"id": producer},
        "name": name,
        "status": "completed",
        "conclusion": "success",
    }
    sent, callbacks = [], []
    if fault == "before_id":
        check["id"] = 631
    if fault == "before_head":
        check["head_sha"] = BASE

    def transport(request):
        sent.append(request.method)
        assert request.url.path.endswith("/check-runs/630")
        if request.method == "PATCH":
            result = {**check, **json.loads(request.content)}
            if fault != "unchanged":
                check.update(result)
            return httpx.Response(200, json=result)
        if "PATCH" in sent:
            for key, value in [
                ("id", 631),
                ("app", {"id": producer + 1}),
                ("name", "other"),
                ("head_sha", BASE),
                ("external_id", "b" * 64),
                ("status", "in_progress"),
            ]:
                if fault == "after_" + key.split("_")[0]:
                    check[key] = value
        return httpx.Response(200, json=check)

    def issuer():
        if fault == "removed" and len(callbacks) >= 2:
            raise DomainError("REVOKED", "Issuer revoked", 409)

    def before_patch():
        callbacks.append(True)

    client = GitHubReader(
        repo.target,
        check_grant(repo, reviewer=reviewer, guard=issuer),
        transport=httpx.MockTransport(transport),
    )
    try:
        invalidate = (
            client.invalidate_independent_review_check
            if reviewer
            else client.invalidate_integration_check
        )
        if fault is None:
            invalidate(630, producer, before_patch, expected=expected)
        else:
            with pytest.raises(DomainError):
                invalidate(630, producer, before_patch, expected=expected)
        assert sent == (
            ["GET"] if fault in {"removed", "before_id", "before_head"} else ["GET", "PATCH", "GET"]
        )
    finally:
        client.close()


def test_withdrawn_local_proof_during_merge_claim_prevents_readiness_result(repo):
    def claim(phase, evidence, *, reviews=(), before_send=False):
        assert phase == "merge" and not before_send and reviews
        repo.target.reviewer_app.proof_path.unlink()
        return readiness_identity(evidence)

    with pytest.raises(DomainError) as stopped:
        RoutineIntegrator(repo, repo.scope).advance(
            12, BRANCH, repo.code, revalidate=lambda: repo.code, claim=claim
        )
    assert stopped.value.code == "ROUTINE_AUTOMATED_REVIEW_REQUIRED"
    assert not repo.events


def test_withdrawn_local_proof_after_final_writer_wait_prevents_put(unattended, repo):
    host = unattended.host
    original = host._after_reads
    changed = []

    def after(*args, **kwargs):
        original(*args, **kwargs)
        if True in repo.mint_attempts and kwargs.get("kind") == unattended.integration.MERGE_CLAIM:
            changed.append(True)
            repo.target.reviewer_app.proof_path.unlink(missing_ok=True)

    host._after_reads = after
    with pytest.raises(DomainError) as stopped:
        host.advance(unattended.ref)
    assert changed and stopped.value.code == "ROUTINE_AUTOMATED_REVIEW_REQUIRED"
    assert [event[0] for event in repo.events] == ["POST"]


@pytest.mark.parametrize("at_mint", [True, False])
@pytest.mark.parametrize(
    "expired, code",
    [
        ("rules", "ROUTINE_DESTINATION_UNVERIFIED"),
        ("validation", "ROUTINE_VALIDATION_EXPIRED"),
        ("isolation", "ROUTINE_VALIDATION_CHANGED"),
        ("closed", "ROUTINE_MAINTENANCE_ACTIVE"),
        ("hosted", "GITHUB_HOSTED_CI_COST_UNVERIFIED"),
        ("withdrawn", "REVOKED"),
    ],
)
def test_final_proof_read_cannot_outlive_pinned_deadlines(
    unattended, repo, monkeypatch, at_mint, expired, code
):
    from app import routine_integration, routine_merge_authority
    from app.github_publication.reviewer_app import VerifiedReviewProof

    host = unattended.host
    after_reads = host._after_reads
    current = VerifiedReviewProof.current
    armed = crossed = False

    def after(*args, **kwargs):
        nonlocal armed
        after_reads(*args, **kwargs)
        if kwargs.get("kind") == unattended.integration.MERGE_CLAIM:
            armed = at_mint == (True not in repo.mint_attempts)

    def delayed_read(proof):
        nonlocal crossed
        valid = current(proof)
        if armed and not crossed:
            assert valid
            crossed = True

            class Later(datetime):
                @classmethod
                def now(cls, tz=None):
                    return datetime.now(tz) + (
                        timedelta(seconds=62) if expired == "rules" else timedelta(hours=2)
                    )

            # Only a single live veto or deadline changes. The proof itself
            # remains byte-identical and the independent review clock fresh.
            if expired == "isolation":
                host.service.validation.boundary_guard = lambda: False
            elif expired == "closed":
                monkeypatch.setattr(
                    unattended.integration, "admission_closed", lambda session: True
                )
            elif expired == "hosted":
                host.service.hosted_ci_guard = lambda: False
            elif expired == "withdrawn":

                def deny(*args):
                    raise DomainError("REVOKED", "Withdrawn.", 409)

                host.authorized = deny
            elif expired == "rules":
                monkeypatch.setattr(routine_merge_authority, "datetime", Later)
            else:
                monkeypatch.setattr(routine_integration, "datetime", Later)
                monkeypatch.setattr(unattended.integration, "datetime", Later)
        return valid

    host._after_reads = after
    monkeypatch.setattr(VerifiedReviewProof, "current", delayed_read)
    with pytest.raises(DomainError) as stopped:
        host.advance(unattended.ref)
    assert crossed and stopped.value.code == code
    assert (True in repo.mint_attempts) is not at_mint
    assert [event[0] for event in repo.events] == ["POST"]
