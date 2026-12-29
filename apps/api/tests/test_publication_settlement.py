"""Real publication fold and intercepted PR transport. No installed App or live GitHub."""

from contextlib import contextmanager, nullcontext
from types import SimpleNamespace as NS

import httpx
import pytest

from app.core.errors import DomainError
from app.github_publication import orchestrator
from app.github_publication.current_observation import collect_guarded
from app.github_publication.deployment import observation_profile
from app.github_publication.lifecycle import fold
from app.github_publication.publisher_api import GitHubPublisherAPI
from app.github_publication.publisher_app import (
    PublisherApp,
    PublisherBroker,
    PublisherSession,
    publication_pass,
)
from app.self_build import commit_recovery_read
from tests import test_github_publisher_api as fixture
from tests.test_github_git_https import Broker
from tests.test_github_git_protocol import TARGET
from tests.test_publication_deployment import profile
from tests.test_publication_lifecycle import entry, history


class Interrupted(BaseException):
    pass


@pytest.fixture
def draft(monkeypatch):
    rows = history()[:3]
    plan = fold(rows).plan
    provider = fixture.Provider()
    monkeypatch.setattr(fixture, "HEAD", plan.commit_sha)
    monkeypatch.setattr(fixture, "BASE", plan.approved_base_sha)
    stage = NS(fault=None, effects=[], closed=False, rows=rows, provider=provider, listed=False)

    class Journal:
        def read(self, *args):
            return fold(rows)

        def append(self, actor, request, operation, actual, kind, guard, *, expected, **evidence):
            assert expected == fold(rows) and plan == actual
            stage.effects.append(kind)
            rows.append(entry(kind, rows[-1], **evidence))
            return fold(rows)

        def acknowledge(self, actor, request, snapshot, guard):
            return snapshot

        def checkpoint(self, *args):
            return ("checkpoint",)

    def inspect(*args, finalize, **kwargs):
        current = NS(
            state="checkpointed",
            plan=NS(plan_hash=plan.native_plan_hash, snapshot_digest=plan.source_snapshot_digest),
        )
        return finalize(
            None,
            NS(current=current, source_snapshot=NS(changes=[])),
            NS(commit_sha=plan.commit_sha, objects=()),
            lambda: None,
        )

    @contextmanager
    def session(broker, require):
        stage.closed = False
        stage.effects.append("open")
        try:
            yield broker
        finally:
            stage.effects.append("close")
            if stage.fault == "revoke":
                raise DomainError("ROUTINE_APP_REVOCATION_UNCONFIRMED", "Held.", 409)
            if stage.fault == "interrupt":
                raise Interrupted
            stage.closed = True

    def guard(*args):
        if stage.closed and stage.fault == "withdraw":
            raise DomainError("GITHUB_WITHDRAWN", "Withdrawn.", 403)

    def intercept(request):
        if request.url.path.endswith("/branches/main"):
            return httpx.Response(
                200,
                json={
                    "name": "main",
                    "commit": {
                        "sha": "e" * 40
                        if stage.listed and stage.fault == "base"
                        else plan.approved_base_sha
                    },
                },
            )
        if request.url.path.endswith("/git/ref/heads/codex/job"):
            if not fold(rows).branch_published or (stage.listed and stage.fault == "missing"):
                return httpx.Response(404, json={"message": "Not Found"})
            return httpx.Response(
                200,
                json={
                    "ref": "refs/heads/" + plan.branch,
                    "object": {
                        "type": "commit",
                        "sha": "f" * 40
                        if stage.listed and stage.fault == "head"
                        else plan.commit_sha,
                    },
                },
            )
        if (
            request.url.path.endswith("/pulls")
            and request.method == "GET"
            and stage.fault == "read"
        ):
            raise httpx.ReadError("no listing", request=request)
        if request.url.path.endswith("/pulls/7") and stage.fault == "post_read":
            raise httpx.ReadError("no confirmation", request=request)
        if request.url.path.endswith("/pulls/8") and request.method == "GET":
            return httpx.Response(200, json=provider.prs[0])
        if request.url.path.endswith("/pulls") and request.method == "GET":
            stage.listed = True
        response = provider(request)
        if request.method == "POST" and stage.fault == "reported_actor":
            return httpx.Response(201, json={**response.json(), "user": stage.reported_actor})
        if request.method == "POST" and stage.fault == "reported_base":
            reported = response.json()
            reported["base"]["sha"] = "d" * 40
            return httpx.Response(201, json=reported)
        if request.method == "PATCH" and stage.fault == "patch_ack":
            raise httpx.ReadError("missing update acknowledgement", request=request)
        return response

    def api(*args, **kwargs):
        return GitHubPublisherAPI(*args, transport=httpx.MockTransport(intercept), **kwargs)

    monkeypatch.setattr(commit_recovery_read, "inspect_recovery", inspect)
    monkeypatch.setattr(orchestrator, "PublicationJournal", lambda _: Journal())
    monkeypatch.setattr(orchestrator, "GitHubPublisherAPI", api)
    monkeypatch.setattr(orchestrator, "publication_pass", session)
    service = NS(
        native=NS(repository=NS(sessions=lambda: nullcontext(None))),
        slots=NS(hold=lambda _: nullcontext()),
        target=TARGET,
        broker=Broker(),
        publisher_ids=plan.publisher_ids,
        live=lambda *args: None,
        require_effect=guard,
        validation=NS(require=lambda *args: NS(steps=[])),
    )

    def advance():
        return orchestrator.advance_publication(service, object(), NS(command_id="test"), plan)

    stage.advance = advance
    return stage


@pytest.mark.parametrize("fault", ["revoke", "interrupt", "withdraw", None])
def test_draft_only_delivered_after_closed_issuer_and_fresh_check(draft, fault):
    draft.fault = fault
    if fault == "interrupt":
        with pytest.raises(Interrupted):
            draft.advance()
    else:
        draft.advance()
    if fault:
        snapshot = fold(draft.rows)
        assert snapshot.pr_request_digest is not None
        assert snapshot.pr_number is snapshot.pr_url is None
        assert "pr_created" not in draft.effects
        if fault != "interrupt":
            assert snapshot.state == "blocked"
        draft.fault = (
            None  # Simulate the custodian clearing a hold after independent reconciliation.
        )
        draft.advance()
    assert draft.effects[-2:] == ["close", "pr_created"]
    assert draft.advance().pr_number == 7
    assert draft.effects.count("pr_created") == 1
    assert (draft.provider.posts, draft.provider.patches) == (1, 0)


@pytest.mark.parametrize("visibility", ["absent", "stale", "exact"])
def test_uncertain_draft_write_cannot_post_or_patch_again(draft, visibility):
    draft.provider.lose_ack = True
    initial = draft.advance()
    assert initial.state == "blocked" and initial.pr_request_digest is not None
    if visibility == "absent":
        draft.provider.prs.clear()
    elif visibility == "stale":
        draft.provider.prs[0]["title"] = "not confirmed"
    recovered = draft.advance()
    assert (draft.provider.posts, draft.provider.patches) == (1, 0)
    if visibility == "exact":
        assert recovered.pr_number == 7
    else:
        assert recovered.pr_number is None and recovered.state == "blocked"


@pytest.mark.parametrize("failure", ["patch_ack", "interrupt", "revoke"])
@pytest.mark.parametrize("visibility", ["other_number", "absent", "stale", "exact"])
def test_interrupted_draft_update_retains_the_exact_number(draft, failure, visibility):
    # Get a provider-shaped, exact-marker fixture of an older revision, then
    # start a fresh operation at the durable branch-published checkpoint.
    assert draft.advance().pr_number == 7
    draft.rows[:] = draft.rows[:3]
    draft.effects.clear()
    draft.provider.prs[0]["title"] = "Prior revision"
    draft.fault = failure
    if failure == "interrupt":
        with pytest.raises(Interrupted):
            draft.advance()
    else:
        assert draft.advance().state == "blocked"
    pending = fold(draft.rows)
    assert pending.pr_number is None and pending.pr_request_digest is not None
    assert draft.provider.patches == 1
    draft.fault = None
    if visibility == "other_number":
        draft.provider.prs[0].update(
            number=8, html_url="https://github.com/example/repository/pull/8"
        )
    elif visibility == "absent":
        draft.provider.prs.clear()
    elif visibility == "stale":
        draft.provider.prs[0]["title"] = "Prior revision"
    recovered = draft.advance()
    assert (draft.provider.posts, draft.provider.patches) == (1, 1)
    assert recovered.pr_request_digest == pending.pr_request_digest
    assert draft.effects.count("pr_intent") == 1
    if visibility == "exact":
        assert recovered.pr_number == 7
        assert draft.effects[-2:] == ["close", "pr_created"]
    else:
        assert recovered.pr_number is None and recovered.state == "blocked"
        assert "pr_created" not in draft.effects


def test_unversioned_draft_intent_is_not_adopted_as_creation(draft):
    import json
    from hashlib import sha256

    assert draft.advance().pr_number == 7
    draft.rows[:] = draft.rows[:3]
    draft.effects.clear()
    pr = draft.provider.prs[0]
    metadata = dict(
        title=pr["title"], body=pr["body"], head=pr["head"]["ref"], base="main", draft=True
    )
    # The legacy digest cannot tell a create from an update to a different PR.
    legacy = sha256(
        json.dumps(
            dict(metadata=metadata, head_sha=pr["head"]["sha"]),
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    draft.rows.append(entry("pr_intent", draft.rows[-1], request_digest=legacy))
    snapshot = draft.advance()
    assert snapshot.pr_number is None and snapshot.state == "blocked"
    assert "pr_created" not in draft.effects
    assert (draft.provider.posts, draft.provider.patches) == (1, 0)


def test_transient_preflight_read_does_not_consume_the_only_draft_write(draft):
    draft.fault = "read"
    initial = draft.advance()
    assert initial.state == "blocked" and initial.pr_request_digest is None
    draft.fault = None
    assert draft.advance().pr_number == 7 and draft.provider.posts == 1


def pins_and_app():
    return PublisherApp(7, 8, 9, 42, "draft-bot", 123), NS(
        state=NS(self_build_native_commit_service=object())
    )


def test_preopened_publisher_session_is_never_a_service_or_pass_factory():
    pins, app = pins_and_app()
    session = PublisherSession(TARGET, pins, lambda: None)
    with pytest.raises(DomainError):
        profile(app, publisher_app=pins, publisher_session=session)
    assert not hasattr(app.state, "github_publication_service")
    with pytest.raises(DomainError), publication_pass(session, lambda: None):
        pytest.fail("nested session")


@pytest.mark.parametrize("access", ["fallback", "direct", "preopened"])
def test_observation_never_opens_a_publication_credential(access):
    pins, app = pins_and_app()
    broker = PublisherBroker(TARGET, pins, lambda _: pytest.fail("publication mint"))
    service = profile(app, publisher_app=pins, publisher_session=broker)
    if access == "fallback":
        assert observation_profile(app) is None
        explicit = app.state.github_observation_profile = object()
        assert observation_profile(app) is explicit
    else:
        if access == "preopened":
            service = NS(
                broker=PublisherSession(TARGET, pins, lambda: None),
                target=TARGET,
                publisher_ids=(42,),
            )
        with pytest.raises(DomainError) as denied:
            collect_guarded(service, 12, "c" * 40, lambda: None)
        assert denied.value.code == "GITHUB_OBSERVATION_CREDENTIAL_REQUIRED"


def test_uncertain_push_is_read_back_only_even_if_remote_missing(draft, monkeypatch):
    draft.rows.pop()
    assert fold(draft.rows).state == "pushing"

    class NoRepeat:
        def __init__(self, *args, **kwargs):
            pass

        async def advertise(self):
            pytest.fail("push intent is no longer eligible for dispatch")

    monkeypatch.setattr(orchestrator, "GitHubPushHTTPS", NoRepeat)
    snapshot = draft.advance()
    assert snapshot.state == "blocked" and not snapshot.branch_published
    assert snapshot.error_code == "GITHUB_PUSH_UNCONFIRMED"
    assert not draft.provider.posts


@pytest.mark.parametrize("method", ["POST", "PATCH"])
@pytest.mark.parametrize("fault", ["missing", "head", "base"])
def test_pr_write_rechecks_live_refs_after_listing_and_retry(draft, method, fault):
    if method == "PATCH":
        assert draft.advance().pr_number == 7
        draft.rows[:] = draft.rows[:3]
        draft.effects.clear()
        draft.provider.prs[0]["title"] = "Older revision"
    draft.fault = "read"
    assert draft.advance().state == "blocked"
    draft.listed = False
    draft.fault = fault
    recovered = draft.advance()
    assert recovered.state == "blocked" and recovered.pr_request_digest is None
    assert draft.listed and "pr_intent" not in draft.effects
    assert (draft.provider.posts, draft.provider.patches) == (int(method == "PATCH"), 0)


@pytest.mark.parametrize("failure", ["revoke", "interrupt", "post_read", "reported_base"])
def test_exact_observed_creation_survives_interrupted_close(draft, failure):
    draft.fault = failure
    if failure == "interrupt":
        with pytest.raises(Interrupted):
            draft.advance()
    else:
        assert draft.advance().state == "blocked"
    first = fold(draft.rows)
    assert first.pr_number is None and first.pr_request_digest is not None
    assert "pr_created" not in draft.effects
    draft.fault = None
    pr = draft.provider.prs[0]
    pr.update(number=8, html_url="https://github.com/example/repository/pull/8")
    recovered = draft.advance()
    assert recovered.pr_number is None and recovered.state == "blocked"
    assert "pr_created" not in draft.effects
    pr.update(number=7, html_url="https://github.com/example/repository/pull/7")
    assert draft.advance().pr_number == 7
    assert draft.effects.count("pr_identified") == 1
    assert draft.effects.count("pr_created") == 1
    assert (draft.provider.posts, draft.provider.patches) == (1, 0)


@pytest.mark.parametrize("user", [None, {}, {"id": True}, {"id": 0}, {"id": 99999}])
def test_creation_with_known_number_and_unverified_author_stays_held(draft, user):
    draft.fault = "reported_actor"
    draft.reported_actor = user
    assert draft.advance().state == "blocked"
    assert fold(draft.rows).pr_identity_digest is not None
    draft.fault = None
    assert draft.advance().state == "blocked"
    assert "pr_created" not in draft.effects
    assert (draft.provider.posts, draft.provider.patches) == (1, 0)


@pytest.mark.parametrize("method", ["POST", "PATCH"])
@pytest.mark.parametrize("fault", ["missing", "head", "base"])
def test_confirmed_pr_also_requires_current_refs_after_lost_reply(draft, method, fault):
    if method == "PATCH":
        assert draft.advance().pr_number == 7
        draft.rows[:] = draft.rows[:3]
        draft.effects.clear()
        draft.provider.prs[0]["title"] = "Prior revision"
        draft.fault = "patch_ack"
    else:
        draft.provider.lose_ack = True
    assert draft.advance().state == "blocked"
    draft.listed = False
    draft.fault = fault
    observed = draft.advance()
    assert observed.state == "blocked" and observed.pr_number is None
    assert "pr_created" not in draft.effects
    draft.fault = None
    assert draft.advance().pr_number == 7
    assert (draft.provider.posts, draft.provider.patches) == (1, int(method == "PATCH"))
