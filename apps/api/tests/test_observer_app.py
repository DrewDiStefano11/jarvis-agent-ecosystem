"""Separate read-only status actor. GitHub is intercepted at the HTTP boundary."""

import json
import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest

from app import routine_integration
from app.core.errors import DomainError
from app.github_publication import observer_app as module
from app.github_publication.observer_app import (
    DraftRead,
    MainRead,
    ObserverEnrollment,
    ReadbackPass,
    ReleaseRead,
    read_status,
)
from app.github_publication.review_delivery import ReviewEnrollment
from app.operating_integration import integration_fingerprint
from app.routine_merge_authority import AppRegistration, installation_credential
from tests.test_routine_deployment import _journal_host
from tests.test_routine_integration import BASE, BRANCH, HEAD, MERGED, T1, Provider, check_pins
from tests.test_routine_merge_authority import fixture_assertion
from tests.test_task_leases import database_url


@pytest.fixture
def observer(tmp_path, monkeypatch):
    repo = Provider(tmp_path)
    repo.scope = replace(repo.scope, publisher_ids=(71,))
    repo.pr["user"] = {"id": 71, "login": "publisher[bot]", "type": "Bot"}
    repo.advance()
    _, claim = repo.claims[0]
    repo.bot_reviews = repo.bot_reviews[:1]
    repo.pr["draft"] = True
    state = SimpleNamespace(
        repo=repo,
        calls=[],
        markers=[],
        fault=None,
        late=False,
        stopped=False,
        selected=None,
        owner=repo.target.reviewer_app.owner_id,
    )

    def actor(role, bot):
        return AppRegistration(
            role=role,
            slug=role,
            owner_id=state.owner,
            repository_id=1,
            app_id=100 + bot,
            installation_id=200 + bot,
            bot_id=bot,
        )

    state.enrollment = ObserverEnrollment(
        roles=ReviewEnrollment(
            reviewer=check_pins(repo, reviewer=True),
            publisher=actor("publisher", 71),
            governance=actor("governance", 72),
            integrator=actor("integrator", 11),
            decision_key="d" * 64,
            scope_sha256=integration_fingerprint(repo.scope, repo.target),
        ),
        observer=actor("observer", 73),
    )
    state.draft = DraftRead(
        repository_id=1,
        publisher_id=71,
        number=12,
        branch=BRANCH,
        base=BASE,
        head=HEAD,
    )
    state.release = ReleaseRead(
        **state.draft.model_dump(),
        revision=MERGED,
        tree=T1,
        node_id=claim["node_id"],
        integrator_id=11,
        review_id=claim["review_ids"][0],
        code=repo.code,
        automatic=None,
    )
    state.main = MainRead(repository_id=1, revision=MERGED)

    def merge():
        repo.protected_merge()
        repo.pr["draft"] = False
        repo.run.update(event="push", id=19, head_branch="main", head_sha=MERGED, pull_requests=[])
        for item in repo.check_runs:
            item["head_sha"] = MERGED

    state.merge = merge

    def begin(installation, repository, purpose):
        state.markers.append((installation, repository, purpose))
        return state.markers.append

    state.provider = fixture_assertion(173, begin_issue=begin)

    def guard():
        if state.stopped:
            raise DomainError("OBSERVER_WITHDRAWN", "Authorization withdrawn.", 403)

    def status(subject):
        return read_status(
            repo.target,
            repo.scope,
            state.enrollment,
            subject,
            provider=state.provider,
            guard=guard,
        )

    state.read = status
    original_client = httpx.Client

    def reply(request):
        assert request.url.host == "api.github.com"
        path, method = request.url.path, request.method
        state.calls.append((method, path))
        if path.endswith("/installation"):
            assert method == "GET"
            permissions = {
                "contents": "read",
                "pull_requests": "read",
                "checks": "read",
                "actions": "read",
                "statuses": "read",
                "metadata": "read",
            }
            if state.fault == "excess":
                permissions["administration"] = "read"
            return httpx.Response(
                200,
                json=dict(
                    id=273,
                    app_id=173,
                    target_id=state.owner,
                    app_slug="observer",
                    suspended_at=None,
                    repository_selection="selected",
                    permissions=permissions,
                ),
            )
        if path == "/app/installations/273/access_tokens":
            assert method == "POST"
            data = json.loads(request.content)
            assert data["repository_ids"] == [1]
            state.selected = data["permissions"]
            permissions = {**state.selected, "metadata": "read"}
            if state.fault == "wider_token":
                permissions["pull_requests"] = "write"
            return httpx.Response(
                201,
                json=dict(
                    permissions=permissions,
                    repositories=[{"id": 1}],
                    token="ghs_test_status_123",
                    expires_at=(datetime.now(UTC) + timedelta(minutes=40)).isoformat(),
                ),
            )
        assert request.headers["Authorization"] == "Bearer ghs_test_status_123"
        if path == "/installation/token":
            assert method == "DELETE"
            if state.fault == "withdraw_on_close":
                state.stopped = True
            if state.fault == "withdraw_proof_on_close":
                state.repo.target.reviewer_app.proof_path.unlink()
            if state.fault == "expire_on_close":
                state.late = True
            if state.fault == "timeout_on_close":
                monkeypatch.setattr(module, "monotonic", lambda: float("inf"))
            return httpx.Response(500 if state.fault == "unconfirmed" else 204)
        if path == "/users/observer[bot]":
            return httpx.Response(200, json=dict(type="Bot", login="observer[bot]", id=73))
        if path == "/graphql":
            data = json.loads(request.content)
            assert method == "POST" and "mutation" not in data["query"]
            assert data["variables"] == dict(
                owner="operator", name="repository", number=12, after=None
            )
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
                                    "nodes": [],
                                    "pageInfo": {"hasNextPage": False, "endCursor": None},
                                },
                            },
                        }
                    }
                },
            )
        assert method == "GET"
        prefix = "/repos/operator/repository"
        assert path.startswith(prefix)
        suffix = path[len(prefix) :]
        if suffix == "":
            if state.fault == "withdraw_on_read":
                state.stopped = True
            value = dict(
                id=1,
                owner={"id": 999 if state.fault == "owner" else state.owner},
                full_name="operator/repository",
                default_branch="main",
            )
            if state.fault == "writer":
                value["permissions"] = dict(
                    pull=True, push=True, admin=False, triage=False, maintain=False
                )
        elif suffix == "/branches/main":
            value = dict(
                name="main",
                protected=repo.protected,
                commit={"sha": repo.live},
                protection={
                    "enabled": False,
                    "required_status_checks": {
                        "enforcement_level": "off",
                        "checks": [],
                        "contexts": [],
                    },
                },
            )
        elif suffix == "/branches/main/protection":
            return httpx.Response(403, json={})
        elif suffix == "/pulls/12":
            value = repo.pr
        elif suffix == "/pulls/12/reviews":
            value = repo.bot_reviews
        elif suffix == "/rules/branches/main":
            value = repo.rules()
        elif suffix.endswith("/check-runs"):
            value = dict(check_runs=repo.check_runs, total_count=len(repo.check_runs))
        elif suffix.endswith("/statuses"):
            value = []
        else:
            value = repo._get(suffix, params=dict(request.url.params))
        return httpx.Response(200, json=value)

    def intercepted(**kwargs):
        assert kwargs["trust_env"] is False and kwargs["follow_redirects"] is False
        return original_client(**{**kwargs, "transport": httpx.MockTransport(reply)})

    monkeypatch.setattr(httpx, "Client", intercepted)
    return state


@pytest.mark.parametrize("role", ["draft", "release", "main"])
def test_only_requested_read_permissions_and_no_return_before_close(observer, role):
    if role != "draft":
        observer.merge()
    result = observer.read(getattr(observer, role))
    assert observer.markers == [
        (273, 1, "publication-readback" if role == "draft" else "release-readback"),
        "revoked",
    ]
    assert observer.calls[-1] == ("DELETE", "/installation/token")
    assert observer.selected == {
        "contents": "read",
        "pull_requests": "read",
        "checks": "read",
        ("statuses" if role == "draft" else "actions"): "read",
    }
    assert "ghs_" not in repr(result)
    if role == "draft":
        assert result.pr_number == 12 and result.head_sha == HEAD and result.protection_known
        assert result.draft and result.complete and result.reviews[0].independent
        assert ("POST", "/graphql") in observer.calls
        assert any(path.endswith("/statuses") for _, path in observer.calls)
        assert not any("/actions/" in path for _, path in observer.calls)
    elif role == "release":
        assert result.current_ci() == (19, 1)
        assert not any(
            path.endswith("/statuses") or path == "/graphql" for _, path in observer.calls
        )
    else:
        assert result == observer.main
        assert not any(path.endswith("/check-runs") for _, path in observer.calls)


@pytest.mark.parametrize("role", ["draft", "release"])
@pytest.mark.parametrize(
    "fault",
    [
        "owner",
        "excess",
        "writer",
        "wider_token",
        "withdraw_on_read",
        "withdraw_on_close",
        "unconfirmed",
        "timeout_on_close",
        "head",
        "actor",
        "branch",
        "publisher_login",
    ],
)
def test_conflicting_or_withdrawn_readback_cannot_escape(observer, role, fault):
    if role == "release":
        observer.merge()
    observer.fault = fault
    if fault == "head":
        observer.repo.pr["head"]["sha"] = "e" * 40
    if fault == "actor":
        observer.repo.pr["user"]["id"] = 72
    if fault == "branch":
        observer.repo.pr["head"]["ref"] = BRANCH + "-new"
    if fault == "publisher_login":
        observer.repo.pr["user"]["login"] = "unexpected[bot]"
    with pytest.raises(DomainError) as error:
        observer.read(getattr(observer, role))
    assert "ghs_" not in str(error.value)
    if fault == "excess":
        assert observer.markers == []
    else:
        assert observer.calls[-1] == ("DELETE", "/installation/token")
        assert observer.markers[1:] == ([] if fault == "unconfirmed" else ["revoked"])
    if fault == "withdraw_on_read":
        assert observer.calls[-2] == ("GET", "/repos/operator/repository")


@pytest.mark.parametrize("field", ["app_id", "installation_id", "bot_id", "slug"])
@pytest.mark.parametrize("role", ["publisher", "integrator", "governance", "reviewer", "second"])
def test_read_role_never_shares_a_mutating_actor(observer, role, field):
    actor = (
        observer.repo.scope.second_reviewer
        if role == "second"
        else getattr(observer.enrollment.roles, role)
    )
    observer.enrollment = observer.enrollment.model_copy(
        update=dict(
            observer=observer.enrollment.observer.model_copy(update={field: getattr(actor, field)}),
        )
    )
    with pytest.raises(DomainError):
        observer.read(observer.draft)
    assert not observer.calls and not observer.markers


@pytest.mark.parametrize(
    "fault",
    [
        "scope",
        "role",
        "repo",
        "publisher",
        "caller",
        "purpose",
        "issuer",
        "suspended",
        "automatic",
    ],
)
def test_cross_role_or_unenrolled_read_never_issues(observer, fault):
    req = observer.draft
    repo = observer.repo
    if fault == "scope":
        repo.scope = replace(repo.scope, workflow_id=99)
    if fault == "role":
        observer.enrollment = observer.enrollment.model_copy(
            update=dict(observer=observer.enrollment.roles.governance)
        )
    if fault == "repo":
        req = req.model_copy(update=dict(repository_id=8))
    if fault == "publisher":
        req = req.model_copy(update=dict(publisher_id=8))
    if fault == "issuer":
        observer.provider = fixture_assertion(174)
    if fault == "suspended":
        observer.stopped = True
    if fault == "automatic":
        req = observer.release.model_copy(update=dict(integrator_id=74))
    with pytest.raises(DomainError):
        if fault in {"purpose", "caller"}:
            with installation_credential(
                repo.target,
                observer.enrollment.roles.publisher
                if fault == "caller"
                else observer.enrollment.observer,
                observer.provider,
                guard=lambda: None,
                observation=True,
                readback=ReadbackPass(
                    observer.enrollment,
                    repo.scope,
                    "publication" if fault == "purpose" else "release-readback",
                ),
            ):
                pytest.fail("read grant escaped")
        else:
            observer.read(req)
    assert not observer.calls and not observer.markers


@pytest.mark.parametrize(
    "fault",
    ["blocked", "moved", "unprotected", "withdrawn", "expire_on_close", "withdraw_proof_on_close"],
)
def test_release_requires_fresh_review_and_passing_finish(observer, fault, monkeypatch):
    observer.merge()
    observer.fault = fault
    if fault == "blocked":
        observer.repo.check_runs[0]["status"] = "queued"
    elif fault == "moved":
        observer.repo.live = "e" * 40
    elif fault == "unprotected":
        observer.repo.protected = False
    elif fault == "withdrawn":
        observer.repo.bot_reviews[0]["state"] = "DISMISSED"
    elif fault == "expire_on_close":
        monkeypatch.setattr(
            routine_integration,
            "time",
            SimpleNamespace(time=lambda: time.time() + (61 if observer.late else 0)),
        )
    with pytest.raises(DomainError) as error:
        observer.read(observer.release)
    assert observer.markers[-1] == "revoked"
    if fault == "expire_on_close":
        assert observer.late and error.value.code == "ROUTINE_AUTOMATED_REVIEW_REQUIRED"
    if fault == "withdraw_proof_on_close":
        assert not observer.repo.target.reviewer_app.proof_path.exists()
        assert error.value.code == "ROUTINE_AUTOMATED_REVIEW_REQUIRED"


def client_for(state, exchange=None, *, caller="publication-monitor"):
    from app.github_publication.status_channel import StatusClient, answer_status

    def answer(request):
        return answer_status(
            request,
            state.repo.target,
            state.repo.scope,
            state.enrollment,
            caller=caller,
            provider=state.provider,
            guard=lambda: None,
        )

    return StatusClient(
        state.repo.target,
        state.repo.scope,
        state.enrollment,
        exchange or answer,
        lambda: None,
        caller,
    )


def test_local_collector_uses_only_enrolled_channel_and_cannot_resolve_a_token(observer):
    from app.github_publication.current_observation import collect_guarded
    from app.github_publication.deployment import configure_status_observation

    app = SimpleNamespace(state=SimpleNamespace(remote_control_service=object()))
    profile = configure_status_observation(app, client_for(observer))
    assert not hasattr(profile.broker, "resolve")
    result = collect_guarded(
        profile,
        12,
        BASE,
        profile.configuration_guard,
        expected_branch=BRANCH,
        expected_head=HEAD,
    )
    assert result.pr_number == 12 and result.head_sha == HEAD
    app.state.remote_control_service = object()
    with pytest.raises(DomainError):
        collect_guarded(
            profile,
            12,
            BASE,
            profile.configuration_guard,
            expected_branch=BRANCH,
            expected_head=HEAD,
        )
    assert len(observer.markers) == 2


@pytest.mark.parametrize(
    "fault", ["replay", "enrollment", "nonce", "wrong_pr", "wrong_mode", "lost", "guard"]
)
def test_request_and_response_bound_to_one_operation(observer, fault):
    from app.github_publication.status_channel import answer_status

    replies = []
    stopped = False

    def guard():
        if stopped:
            raise DomainError("WITHDRAWN", "Denied.", 403)

    def exchange(request):
        nonlocal stopped
        if replies:
            return replies[0]
        if fault == "enrollment":
            request = request.model_copy(update=dict(enrollment_sha256="a" * 64))
        if fault == "nonce":
            request = request.model_copy(update=dict(nonce="b" * 64))
        reply = answer_status(
            request,
            observer.repo.target,
            observer.repo.scope,
            observer.enrollment,
            caller="publication-monitor",
            provider=observer.provider,
            guard=guard,
        )
        if fault == "lost":
            raise OSError("private channel diagnostic")
        if fault == "guard":
            stopped = True
        if fault == "wrong_mode":
            return reply.model_copy(update=dict(evidence=observer.main))
        if fault == "wrong_pr":
            return reply.model_copy(
                update=dict(evidence=reply.evidence.model_copy(update=dict(pr_number=23)))
            )
        replies.append(reply)
        return reply

    client = client_for(observer, exchange)

    def observe():
        return client.publication(
            observer.repo.target,
            (71,),
            12,
            BASE,
            BRANCH,
            HEAD,
            guard,
        )

    if fault == "replay":
        assert observe().pr_number == 12
    with pytest.raises(DomainError) as error:
        observe()
    assert "private channel diagnostic" not in str(error.value)
    assert len(observer.markers) == (0 if fault == "enrollment" else 2)


@pytest.mark.parametrize(
    "mode", ["initial", "verify", "in_window", "withdrawn", "changed", "drift"]
)
def test_rollout_status_channel_closes_before_local_release_use(observer, mode, monkeypatch):
    from contextlib import nullcontext

    from app import operating_rollout
    from app.operating_rollout import WindowsRollout
    from app.routine_changes import Risk
    from app.routine_integration import Result

    observer.merge()
    candidate = SimpleNamespace(revision=MERGED, code=observer.repo.code)
    evidence = observer.repo.claims[0][1]
    result = Result("merged", T1, Risk.LOW, MERGED)
    rollout = object.__new__(WindowsRollout)
    rollout.ref = SimpleNamespace(workspace_id=BRANCH.removeprefix("codex/"))
    rollout.status_client = client_for(observer, caller="release-controller")
    rollout.integration = SimpleNamespace(
        service=SimpleNamespace(target=observer.repo.target),
        scope=observer.repo.scope,
    )
    rollout.window_initialized = mode == "in_window"
    rollout.window = SimpleNamespace(
        active=lambda _: candidate if rollout.window_initialized else None
    )
    rollout.leases = SimpleNamespace(session_factory=lambda: nullcontext(None))

    def settled():
        if mode == "withdrawn" and observer.markers:
            raise DomainError("WITHDRAWN", "Denied.", 403)

    def bound(session, actual, *, fresh):
        assert fresh == (mode != "initial")
        assert candidate == actual
        if mode == "changed" and observer.markers:
            return None, {}, result
        return None, evidence, result

    rollout.settlement_guard = settled
    rollout._bound = bound
    monkeypatch.setattr(operating_rollout, "require_idle", lambda _: None)
    if mode == "drift":
        observer.repo.live = BASE
    if mode in ("withdrawn", "changed", "drift"):
        with pytest.raises(DomainError):
            rollout._remote(candidate, evidence, result)
    else:
        actual = rollout._remote(candidate, evidence, result, measuring=mode == "initial")
        assert actual == (None if mode == "in_window" else (19, 1))
    assert observer.markers == [(273, 1, "release-readback"), "revoked"]


@pytest.mark.parametrize("role", ["draft", "release", "main"])
def test_status_wire_is_bounded_typed_and_canonical(observer, role):
    from app.github_publication import status_channel as channel
    from app.self_build.policy import digest

    subject = getattr(observer, role)
    request = channel.StatusRequest(
        nonce="a" * 64,
        enrollment_sha256=digest(observer.enrollment.model_dump(mode="json")),
        subject=subject,
    )
    if role != "draft":
        observer.merge()
    frozen = channel.request_wire(request)
    checked = channel.parse_request(frozen)
    assert type(checked.subject) is type(subject) and checked == request
    result = channel.answer_status(
        checked,
        observer.repo.target,
        observer.repo.scope,
        observer.enrollment,
        caller="publication-monitor" if role == "draft" else "release-controller",
        provider=observer.provider,
        guard=lambda: None,
    )
    receipt = channel.reply_wire(result)
    received = channel.parse_reply(receipt)
    assert received == result and received.binding == checked.binding()
    assert type(received.evidence) is type(result.evidence)
    assert len(observer.markers) == 2 and observer.markers[-1] == "revoked"
    for encode, parse, item, raw, field, limit in (
        (channel.request_wire, channel.parse_request, request, frozen, "nonce", 1 << 20),
        (channel.reply_wire, channel.parse_reply, result, receipt, "binding", 8 << 20),
    ):
        assert raw == item.model_dump_json().encode("utf-8")
        duplicate = json.dumps({field: getattr(item, field)}).encode()[:-1] + b"," + raw[1:]
        for bad in (
            None,
            bytearray(raw),
            "",
            b"",
            b"\xff",
            raw[:-1],
            b"\xef\xbb\xbf" + raw,
            raw + b"\n",
            raw + raw,
            raw + b" " * (limit + 1 - len(raw)),
            duplicate,
            json.dumps(json.loads(raw), sort_keys=True).encode(),
            raw[:-1] + b',"extra":"private-diagnostic"}',
        ):
            with pytest.raises(DomainError) as err:
                parse(bad)
            assert "private-diagnostic" not in str(err.value)
        with pytest.raises(DomainError):
            encode(item.model_copy(update={field: "z" * 64}))
        with pytest.raises(DomainError):
            encode(raw)
    with pytest.raises(DomainError):
        channel.parse_reply(frozen)
    with pytest.raises(DomainError):
        channel.parse_request(receipt)
    with pytest.raises(DomainError):
        channel.parse_request(frozen.replace(b'"repository_id":1', b'"repository_id":true'))
    assert len(observer.markers) == 2


def test_draft_disallows_independent_verdict_withdrawn_during_revocation(observer):
    observer.fault = "withdraw_proof_on_close"
    with pytest.raises(DomainError):
        observer.read(observer.draft)
    assert observer.markers == [(273, 1, "publication-readback"), "revoked"]


@pytest.mark.parametrize("role", ["release", "draft"])
@pytest.mark.parametrize(
    "fault", ["after_reply", "replaced", "caller_guard", "missing", "stamp", "digest"]
)
def test_caller_checks_exact_proof_after_transit_and_guard(observer, role, fault):
    from app.github_publication.status_channel import answer_status
    from app.routine_changes import Risk
    from app.routine_integration import Result

    if role == "release":
        observer.merge()
    repo = observer.repo
    path = repo.target.reviewer_app.proof_path
    caller = "publication-monitor" if role == "draft" else "release-controller"
    replies = []

    def exchange(request):
        result = answer_status(
            request,
            repo.target,
            repo.scope,
            observer.enrollment,
            provider=observer.provider,
            guard=lambda: None,
            caller=caller,
        )
        replies.append(result)
        assert observer.markers[-1] == "revoked"
        if fault == "after_reply":
            path.unlink()
        if fault == "replaced":
            path.write_bytes(path.read_bytes() + b" ")
        if fault == "missing":
            return result.model_copy(update={"proof": None})
        if fault in ("stamp", "digest"):
            # A different stamp must not be substituted, even if still fresh.
            fields = (
                {"issued_at": result.proof.issued_at - 1}
                if fault == "stamp"
                else {"sha256": "f" * 64}
            )
            return result.model_copy(update={"proof": result.proof.model_copy(update=fields)})
        return result

    def guard():
        if replies and fault == "caller_guard":
            path.unlink(missing_ok=True)

    client = client_for(observer, exchange, caller=caller)
    with pytest.raises(DomainError):
        if role == "release":
            client.release(
                BRANCH,
                SimpleNamespace(revision=MERGED, code=repo.code),
                repo.claims[0][1],
                Result("merged", T1, Risk.LOW, MERGED),
                guard,
            )
        else:
            client.publication(repo.target, (71,), 12, BASE, BRANCH, HEAD, guard)
    assert len(replies) == 1 and len(observer.markers) == 2
    assert replies[0].proof is not None
    assert "ghs_" not in repr(replies)


def _review_request(observer, *, merged):
    from cryptography.hazmat.primitives.asymmetric import ed25519

    from app.github_publication.review_delivery import DOMAIN, IndependentReview, SignedReview
    from app.routine_merge_authority import signature_message
    from app.self_build.policy import digest

    key = ed25519.Ed25519PrivateKey.generate()
    repo = observer.repo
    repo.pr["draft"] = False
    roles = observer.enrollment.roles.model_copy(
        update={"decision_key": key.public_key().public_bytes_raw().hex()}
    )
    observer.enrollment = observer.enrollment.model_copy(update={"roles": roles})
    now = int(time.time())
    report = IndependentReview(
        subject=routine_integration.governance_subject(repo, 12),
        code=repo.code,
        branch=BRANCH,
        enrollment_sha256=digest(roles.model_dump(mode="json")),
        native_validation_sha256="c" * 64,
        review_record_sha256="b" * 64,
        ci_run=18,
        ci_attempt=1,
        review="fresh-independent-read-only-complete-diff",
        coverage="functional-and-security-low-risk-data-only",
        gaps="no-live-rollout-no-unrelated-behavior",
        disposition="approve-no-findings",
        issued_at=now - 10,
        expires_at=now + 300,
    )
    repo.bot_reviews[0]["body"] = report.report(roles)
    if merged:
        observer.merge()
        repo.pr.update(
            merged_at=datetime.fromtimestamp(now, UTC).isoformat(),
            merged_by={"id": 11, "type": "Bot", "login": "integrator[bot]"},
        )
    return SignedReview(review=report, signature=key.sign(signature_message(DOMAIN, report)).hex())


@pytest.mark.parametrize("merged", [False, True])
@pytest.mark.parametrize(
    "case",
    [
        "ok",
        "no_proof",
        "other_caller",
        "peer",
        "bad_signature",
        "other_source",
        "bad_actor",
        "held",
        "withdrawn",
        "dismissed",
        "wrong_read",
        "wrong_approval",
        "absent",
    ],
)
def test_review_reader_has_one_typed_credential_free_purpose(observer, merged, case):
    from app.github_publication import status_channel as channel

    signed = _review_request(observer, merged=merged)
    repo = observer.repo
    release = observer.release if merged else None
    caller = "publication-monitor" if case == "other_caller" else "review-delivery"
    if case == "no_proof":
        repo.target.reviewer_app.proof_path.unlink()
    if case == "bad_signature":
        signed = signed.model_copy(update={"signature": "a" * 128})
    if case == "other_source":
        repo.files(repo.code.changes[0].path, after=b"Other content")
    if case == "held":
        observer.fault = "unconfirmed"
    if case == "withdrawn":
        observer.fault = "withdraw_on_close"
    if case == "bad_actor":
        repo.pr["user"]["login"] = "someone-else[bot]"
    if case == "dismissed":
        repo.bot_reviews[0]["state"] = "DISMISSED"
    if case == "wrong_approval":
        repo.bot_reviews[0]["body"] += " edited"
    if case == "absent":
        repo.bot_reviews.clear()

    def guard():
        if observer.stopped:
            raise DomainError("STOPPED", "Withdrawn.", 409)

    def exchange(request):
        wire = channel.request_wire(request)
        assert type(request.subject) is module.ReviewRead
        assert b"ghs_" not in wire and b"proof_path" not in wire
        response = channel.answer_status(
            channel.parse_request(wire),
            repo.target,
            repo.scope,
            observer.enrollment,
            provider=observer.provider,
            guard=guard,
            caller="release-controller" if case == "peer" else caller,
        )
        assert response.proof is None
        if case == "wrong_read":
            response = response.model_copy(update={"evidence": observer.main})
        return channel.parse_reply(channel.reply_wire(response))

    client = client_for(observer, exchange, caller=caller)
    if case in {"ok", "no_proof"} or (case == "absent" and not merged):
        value = client.review(signed, guard, release=release)
        if case == "absent":
            assert value is None
        else:
            assert value == (
                observer.release.review_id,
                datetime.fromisoformat(repo.bot_reviews[0]["submitted_at"]).timestamp(),
            )
        assert observer.selected == {
            "contents": "read",
            "pull_requests": "read",
            "checks": "read",
            "actions": "read",
        }
        assert any(path.endswith("/actions/workflows/300/runs") for _, path in observer.calls)
        assert ("POST", "/graphql") in observer.calls
    else:
        with pytest.raises(DomainError):
            client.review(signed, guard, release=release)
    if case in {"other_caller", "peer", "bad_signature"}:
        assert not observer.calls
    else:
        assert observer.markers[0] == (273, 1, "review-readback")
        assert observer.calls[-1] == ("DELETE", "/installation/token")
        if case == "held":
            assert len(observer.markers) == 1
        else:
            assert observer.markers[-1] == "revoked"
    assert all(
        m == "GET"
        or p in {"/graphql", "/app/installations/273/access_tokens", "/installation/token"}
        for m, p in observer.calls
    )


@pytest.mark.parametrize("purpose", ["review-delivery", "release-controller"])
def test_publication_does_not_share_caller_role(observer, purpose):
    client = client_for(observer, caller=purpose)
    with pytest.raises(DomainError):
        client.publication(observer.repo.target, (71,), 12, BASE, BRANCH, HEAD, lambda: None)
    assert not observer.calls


@pytest.mark.parametrize(
    "fault",
    [
        "fresh",
        "fetch",
        "health",
        "changed",
        "clock",
        "binding",
        "ci",
        "closing",
        "settlement",
        "no_guard",
        "retry",
    ],
)
def test_review_reaches_actual_window_transaction(observer, tmp_path, monkeypatch, fault):
    from app import routine_integration
    from app.main import create_app
    from app.operating_rollout import WindowsRollout
    from app.routine_changes import Risk
    from app.routine_deployment import ApplicationRelease
    from app.routine_integration import Result

    observer.merge()
    repo = observer.repo
    candidate = ApplicationRelease(
        policy_id="p-1", repository_id=1, revision=MERGED, tree=T1, risk=Risk.LOW, code=repo.code
    )
    path = repo.target.reviewer_app.proof_path
    evidence = dict(repo.claims[0][1])
    result = Result("merged", T1, Risk.LOW, MERGED)
    app = create_app(database_url=database_url(tmp_path / "review-window.db"))
    try:
        host = _journal_host(app, candidate)
        host.ref = SimpleNamespace(workspace_id=BRANCH.removeprefix("codex/"))
        host.status_client = client_for(observer, caller="release-controller")
        host.integration = SimpleNamespace(
            service=SimpleNamespace(target=repo.target), scope=repo.scope
        )
        host.window_initialized = False
        host.ci = (19, 1)
        host._remote = lambda *a, **kw: WindowsRollout._remote(host, *a, **kw)
        bound = host._bound
        host._bound = lambda *a, **kw: (bound(*a, **kw)[0], evidence, result)
        issued = []

        def fetch(actual):
            assert actual == candidate and observer.markers[-1] == "revoked"
            issued.append(int(path.read_bytes().split(b":")[0]))
            if fault == "fetch":
                path.unlink()

        host.checkout = SimpleNamespace(fetch=fetch)
        start = host.window.enter
        touched = []

        def closing(*args, **kwargs):
            start(*args, **kwargs)
            touched.append(True)
            if fault == "closing":
                path.unlink()
            if fault == "settlement":
                host.settlement_guard = lambda: False

        monkeypatch.setattr(host.window, "enter", closing)

        def attempt():
            if fault != "no_guard":
                WindowsRollout.guard(host, candidate)
            if fault == "health":
                path.unlink()
            if fault == "changed":
                path.write_bytes(path.read_bytes() + b" ")
            if fault == "clock":
                monkeypatch.setattr(
                    routine_integration, "time", SimpleNamespace(time=lambda: issued[0] + 61)
                )
            if fault == "binding":
                evidence["review_ids"] = [779]
            if fault == "ci":
                host.ci = (19, 2)
            if fault == "retry":
                host.settlement_guard = lambda: False
                with pytest.raises(DomainError):
                    WindowsRollout.enter(host, candidate)
                host.settlement_guard = lambda: None
            WindowsRollout.enter(host, candidate)

        if fault == "fresh":
            attempt()
        else:
            with pytest.raises(DomainError):
                attempt()
        assert bool(touched) == (fault in {"fresh", "closing", "settlement"})
        assert len(issued) == int(fault != "no_guard")
        with host.leases.session_factory() as session:
            assert host.window.active(session) == (candidate if fault == "fresh" else None)
    finally:
        app.state.engine.dispose()


@pytest.mark.parametrize("side", ["observer", "caller"])
@pytest.mark.parametrize("role", ["draft", "release"])
@pytest.mark.parametrize("fault", ["withdrawn", "aged"])
def test_final_status_proof_cannot_hide_withdrawal(observer, monkeypatch, side, role, fault):
    from app import routine_integration
    from app.github_publication.reviewer_app import VerifiedReviewProof
    from app.github_publication.status_channel import answer_status
    from app.routine_changes import Risk
    from app.routine_integration import Result

    repo = observer.repo
    caller = "publication-monitor" if role == "draft" else "release-controller"
    if role == "release":
        observer.merge()
    after_reply = False
    current = VerifiedReviewProof.current
    crossed = []

    def proof_read(proof):
        valid = current(proof)
        if (
            observer.markers[-1:] == ["revoked"]
            and (side == "caller") == after_reply
            and not crossed
        ):
            assert valid
            crossed.append(proof.issued_at)
        return valid

    def guard():
        if crossed and (side == "caller") == after_reply:
            if fault == "withdrawn":
                raise DomainError("WITHDRAWN", "Stopped.", 403)
            monkeypatch.setattr(
                routine_integration, "time", SimpleNamespace(time=lambda: crossed[0] + 61)
            )

    def exchange(request):
        nonlocal after_reply
        reply = answer_status(
            request,
            repo.target,
            repo.scope,
            observer.enrollment,
            caller=caller,
            provider=observer.provider,
            guard=guard,
        )
        after_reply = True
        return reply

    monkeypatch.setattr(VerifiedReviewProof, "current", proof_read)
    client = client_for(observer, exchange, caller=caller)
    with pytest.raises(DomainError) as caught:
        if role == "release":
            client.release(
                BRANCH,
                SimpleNamespace(revision=MERGED, code=repo.code),
                repo.claims[0][1],
                Result("merged", T1, Risk.LOW, MERGED),
                guard,
            )
        else:
            client.publication(repo.target, (71,), 12, BASE, BRANCH, HEAD, guard)
    assert crossed and after_reply == (side == "caller")
    assert caught.value.code == (
        "WITHDRAWN" if fault == "withdrawn" else "ROUTINE_AUTOMATED_REVIEW_REQUIRED"
    )
    assert len(observer.markers) == 2 and observer.markers[-1] == "revoked"
