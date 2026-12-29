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
    stage = NS(fault=None, effects=[], closed=False, rows=rows, provider=provider)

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
                200, json={"name": "main", "commit": {"sha": plan.approved_base_sha}}
            )
        if request.url.path.endswith("/git/ref/heads/codex/job"):
            return httpx.Response(404, json={"message": "Not Found"})
        if (
            request.url.path.endswith("/pulls")
            and request.method == "GET"
            and stage.fault == "read"
        ):
            raise httpx.ReadError("no listing", request=request)
        return provider(request)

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
