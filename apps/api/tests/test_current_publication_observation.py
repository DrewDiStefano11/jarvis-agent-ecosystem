"""Real bounded reader/collector with explicit provider fixtures, not live acceptance."""

from types import SimpleNamespace as NS

import pytest

from app.core.errors import DomainError
from app.github_publication import current_observation as current
from app.github_publication.readiness import assess
from app.github_publication.transport import GitHubReader
from tests.test_github_publication_collector import HEAD, OLD, PR, TARGET, Broker, client


@pytest.mark.parametrize("changed", [False, True])
def test_guarded_collection_rechecks_provider_head_and_closes_client(monkeypatch, changed):
    final = dict(PR, head=dict(PR["head"], sha="f" * 40)) if changed else None
    provider = client(final=final)
    clients = []

    class FixtureReader(GitHubReader):
        def __init__(self, target, broker):
            super().__init__(target, broker, transport=provider._client._transport)
            clients.append(self._client)

    monkeypatch.setattr(current, "GitHubReader", FixtureReader)
    calls = []
    service = NS(target=TARGET, broker=Broker(), publisher_ids=(10,))
    try:
        measured = current.collect_guarded(
            service, 12, OLD, lambda: calls.append(True), expected_branch=PR["head"]["ref"]
        )
        assert measured.head_sha == HEAD
        assert assess(measured).ready_for_manual_merge is (not changed)
        assert len(calls) > 2
        assert clients[0].is_closed
    finally:
        provider.close()


def test_guarded_collection_refuses_changed_branch_inside_allowed_namespace(monkeypatch):
    provider = client()

    class FixtureReader(GitHubReader):
        def __init__(self, target, broker):
            super().__init__(target, broker, transport=provider._client._transport)

    monkeypatch.setattr(current, "GitHubReader", FixtureReader)
    try:
        with pytest.raises(DomainError) as error:
            current.collect_guarded(
                NS(target=TARGET, broker=Broker(), publisher_ids=(10,)),
                12,
                OLD,
                lambda: None,
                expected_branch="codex/jarvis/different-task",
            )
        assert error.value.code == "GITHUB_PR_SCOPE_CHANGED"
    finally:
        provider.close()


def test_pinned_collection_stops_before_reading_checks_for_a_different_head(monkeypatch):
    provider = client()
    requests = []

    class FixtureReader(GitHubReader):
        def __init__(self, target, broker):
            super().__init__(target, broker, transport=provider._client._transport)

        def _request(self, method, path, **kwargs):
            requests.append(path)
            return super()._request(method, path, **kwargs)

    monkeypatch.setattr(current, "GitHubReader", FixtureReader)
    try:
        with pytest.raises(DomainError) as error:
            current.collect_guarded(
                NS(target=TARGET, broker=Broker(), publisher_ids=(10,)),
                12,
                OLD,
                lambda: None,
                expected_branch=PR["head"]["ref"],
                expected_head=OLD,
            )
        assert error.value.code == "GITHUB_PR_HEAD_CHANGED"
        assert len(requests) == 2 and requests[-1].endswith("/pulls/12")
    finally:
        provider.close()


def test_absent_credentials_refuse_before_reader_creation(monkeypatch):
    def forbidden(*args):
        pytest.fail("missing broker must never create network client")

    monkeypatch.setattr(current, "GitHubReader", type("Forbidden", (), {"__init__": forbidden}))
    with pytest.raises(DomainError) as error:
        current.collect_guarded(NS(broker=None), 12, OLD, lambda: None)
    assert error.value.code == "GITHUB_CREDENTIAL_UNAVAILABLE"


def test_completed_observation_retries_release_without_releasing_a_later_owner(
    tmp_path, monkeypatch
):
    from app.main import create_app
    from app.repositories.process_slots import CapacityUnavailable

    app = create_app(database_url=f"sqlite:///{(tmp_path / 'observation-slots.db').as_posix()}")
    slots = app.state.github_observation_slots
    claim = slots.try_acquire(30)
    slots.start(claim, 30)
    release = slots.release_settled

    def lost_ack(completed_claim):
        release(completed_claim)
        raise CapacityUnavailable

    monkeypatch.setattr(slots, "release_settled", lost_ack)
    with pytest.raises(CapacityUnavailable):
        slots.finish(claim)

    replacement = slots.try_acquire(30)
    assert replacement[0] == claim[0] and replacement[1] != claim[1]
    slots.start(replacement, 30)
    monkeypatch.setattr(slots, "release_settled", release)
    slots.reconcile()
    assert slots.occupied(slots.clock()) == 1
    slots.finish(replacement)
    assert slots.occupied(slots.clock()) == 0


@pytest.mark.parametrize("loss", ["permission", "deadline", "boolean"])
def test_collect_rechecks_after_credential_read_before_request(monkeypatch, loss):
    import httpx

    sent = []
    available = True

    class Withdrawal:
        def resolve(self):
            nonlocal available
            available = False
            return Broker().resolve()

    class FixtureReader(GitHubReader):
        def __init__(self, target, broker):
            super().__init__(
                target,
                broker,
                transport=httpx.MockTransport(
                    lambda request: sent.append(request.method) or httpx.Response(503)
                ),
            )

    def guard():
        if not available:
            if loss == "permission":
                raise DomainError("REVOKED", "Withdrawn.", 403)
            if loss == "boolean":
                return False

    monkeypatch.setattr(current, "GitHubReader", FixtureReader)
    monkeypatch.setattr(current, "monotonic", lambda: 0 if available or loss != "deadline" else 31)
    with pytest.raises(DomainError) as error:
        current.collect_guarded(
            NS(target=TARGET, broker=Withdrawal(), publisher_ids=(10,)), 12, OLD, guard
        )
    assert not sent
    assert (
        error.value.code
        == {
            "permission": "REVOKED",
            "deadline": "GITHUB_OBSERVATION_DEADLINE",
            "boolean": "GITHUB_REQUEST_AUTHORITY_CHANGED",
        }[loss]
    )
