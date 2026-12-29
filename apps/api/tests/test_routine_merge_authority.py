from datetime import UTC, datetime, timedelta

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from pydantic import SecretStr

from app.core.errors import DomainError
from app.github_publication.transport import RepositoryTarget
from app.routine_merge_authority import (
    AppRegistration,
    GovernanceSubject,
    MergeAppPins,
    OwnerAcceptance,
    installation_credential,
    observe_app_installation,
    owner_acceptance_check,
)
from app.self_build.policy import digest


def fixture_assertion(app_id, *, begin_issue=None, mutate=None):
    import jwt
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    from app.routine_merge_authority import AppAssertionProvider

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    def issue():
        now = int(datetime.now(UTC).timestamp())
        payload = {"iss": str(app_id), "iat": now - 30, "exp": now + 180}
        if mutate is not None:
            mutate(payload)
        return SecretStr(jwt.encode(payload, key, algorithm="RS256"))

    public = key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    return AppAssertionProvider(
        app_id, public, issue, begin_issue or (lambda *_: lambda status: None)
    )


@pytest.mark.parametrize(
    "fault", ["wrong_app", "expired", "future", "too_long", "missing", "wrong_key", "extra"]
)
def test_issuer_rejects_invalid_signer_contract(fault):
    from dataclasses import replace

    def mutate(payload):
        if fault == "wrong_app":
            payload["iss"] = "2"
        elif fault == "expired":
            payload["exp"] -= 200
        elif fault == "future":
            payload["iat"] += 120
        elif fault == "too_long":
            payload["exp"] += 120
        elif fault == "missing":
            del payload["iat"]
        elif fault == "extra":
            payload["fixture"] = "hidden-diagnostic"

    issuer = fixture_assertion(1, mutate=mutate)
    if fault == "wrong_key":
        issuer = replace(issuer, public_key_pem=fixture_assertion(1).public_key_pem)
    with pytest.raises(DomainError) as refused:
        issuer()
    assert "hidden-diagnostic" not in str(refused.value)
    assert "PUBLIC KEY" not in repr(issuer)


@pytest.mark.parametrize(
    "purpose",
    [
        "readiness",
        "merge",
        "overbroad",
        "revoked",
        "denied_revoke",
        "lost_revoke",
        "held",
        "lost_mint",
        "lost_marker",
        "observation",
        "wrong_bot",
        "late_assertion",
        "late_identity",
        "late_yield",
    ],
)
def test_selected_repository_short_lived_app_tokens_are_revoked(purpose, monkeypatch):
    import json

    from app import routine_merge_authority as authority

    merge = purpose in {"merge", "revoked", "denied_revoke", "lost_revoke"}
    target = RepositoryTarget(12, "operator", "repo", "main", "codex/")
    pins = MergeAppPins(
        app_id=3,
        installation_id=4,
        bot_id=5,
        owner_id=8,
        slug="integrator",
        destination_ruleset_id=6,
        governance_app_id=7,
        rules_verifier_key="8" * 64,
        canary_sha256="9" * 64,
    )
    permissions = (
        {"contents": "write"}
        if merge
        else {
            "contents": "read",
            "actions": "read",
            "checks": "read",
            "pull_requests": "write",
            "statuses": "read",
        }
    )
    requests, markers = [], []

    class Clock(datetime):
        offset = 0

        @classmethod
        def now(cls, tz=None):
            return datetime.now(tz) + timedelta(seconds=cls.offset)

    monkeypatch.setattr(authority, "datetime", Clock)

    withdrawn = False

    def live_guard():
        if withdrawn:
            raise DomainError("WITHDRAWN", "Installation suspended.", 409)
        if purpose == "late_assertion" and markers:
            Clock.offset = 170
        if purpose == "late_identity" and len(requests) == 2:
            Clock.offset = 3585
        if purpose == "late_yield" and len(requests) == 3:
            Clock.offset = 3585

    def begin(installation_id, repository_id, operation):
        assert (installation_id, repository_id) == (4, 12)
        assert operation == (
            "merge" if merge else "observation" if purpose == "observation" else "readiness"
        )
        if purpose == "held":
            raise RuntimeError("private-marker-detail")
        markers.append("held")

        def finish(status):
            if purpose == "lost_marker":
                raise RuntimeError("private-marker-detail")
            markers.append(status)

        return finish

    if purpose == "observation":
        permissions = {"contents": "read"}

    def guard():
        if purpose == "revoked" and requests:
            raise DomainError("REVOKED", "Grant revoked during lookup", 409)

    def handler(request):
        requests.append(request)
        if request.url.path == "/users/integrator[bot]":
            return httpx.Response(
                200,
                json={
                    "id": 6 if purpose == "wrong_bot" else 5,
                    "login": "integrator[bot]",
                    "type": "Bot",
                },
            )
        if request.method == "GET":
            return httpx.Response(
                200,
                json={
                    "id": 4,
                    "app_id": 3,
                    "app_slug": "integrator",
                    "repository_selection": "selected",
                    "permissions": {
                        "contents": "write",
                        "actions": "read",
                        "checks": "read",
                        "metadata": "read",
                        "statuses": "read",
                        "pull_requests": "write",
                    },
                    "target_id": 8,
                    "suspended_at": None,
                },
            )
        if request.method == "POST":
            assert markers == ["held"]
            if purpose == "lost_mint":
                raise httpx.ReadError("ambiguous")
            assert json.loads(request.content) == {
                "repository_ids": [12],
                "permissions": permissions,
            }
            result = {**permissions, "metadata": "read"}
            if purpose == "overbroad":
                result["administration"] = "write"
            return httpx.Response(
                201,
                json={
                    "token": "ghs_fixture",
                    "expires_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
                    "permissions": result,
                    "repositories": [{"id": 12}],
                },
            )
        if purpose == "lost_revoke":
            raise httpx.ReadError("fixture read error")
        return httpx.Response(401 if purpose == "denied_revoke" else 204)

    client = httpx.Client
    monkeypatch.setattr(
        authority.httpx,
        "Client",
        lambda **kwargs: client(**{**kwargs, "transport": httpx.MockTransport(handler)}),
    )
    if purpose == "observation":
        pins = AppRegistration(
            role="integrator",
            app_id=3,
            installation_id=4,
            bot_id=5,
            owner_id=8,
            repository_id=12,
            slug="integrator",
        )
    mint = installation_credential(
        target,
        pins,
        fixture_assertion(3, begin_issue=begin),
        merge=merge,
        guard=live_guard,
        before_issue=guard if merge else None,
        observation=purpose == "observation",
    )

    def exercise():
        nonlocal withdrawn
        with mint as grant:
            assert not purpose.startswith("late_")
            assert grant.resolve().get_secret_value() == "ghs_fixture"
            assert markers == ["held"]
            if purpose in {"readiness", "merge", "observation"}:
                from app.github_publication.transport import GitHubReader

                # Revocation after mint must veto even a subsequent read, while
                # the context must still close the issued token exactly once.
                withdrawn = True
                sent = len(requests)
                reader = GitHubReader(target, grant, transport=httpx.MockTransport(handler))
                try:
                    with pytest.raises(DomainError) as blocked:
                        reader._get("/pulls/7")
                    assert blocked.value.code == "GITHUB_CREDENTIAL_UNAVAILABLE"
                    assert len(requests) == sent
                finally:
                    reader.close()
            assert purpose in {
                "merge",
                "readiness",
                "observation",
                "lost_marker",
                "denied_revoke",
                "lost_revoke",
            }
        with pytest.raises(DomainError):
            grant.resolve()

    if purpose in {"readiness", "merge", "observation"}:
        exercise()
    else:
        with pytest.raises(DomainError) as error:
            exercise()
        assert "private-marker-detail" not in str(error.value)
        if purpose in {"lost_mint", "denied_revoke", "lost_revoke", "lost_marker"}:
            assert error.value.code == "ROUTINE_APP_REVOCATION_UNCONFIRMED"
    methods = [request.method for request in requests]
    if purpose == "held":
        assert not markers and methods == ["GET"]
    elif purpose in {"revoked", "late_assertion"}:
        assert markers == ["held", "unsent"] and methods == ["GET"]
    elif purpose == "lost_mint":
        assert markers == ["held"] and methods == ["GET", "POST"]
    else:
        assert markers == (
            ["held"]
            if purpose in {"denied_revoke", "lost_revoke", "lost_marker"}
            else ["held", "revoked"]
        )
        assert methods == (
            ["GET", "POST", "DELETE"]
            if purpose in {"overbroad", "late_identity"}
            else ["GET", "POST", "GET", "DELETE"]
        )
        assert requests[-1].url.path == "/installation/token"
        assert requests[-1].headers["Authorization"] == "Bearer ghs_fixture"


@pytest.mark.parametrize(
    "role, permissions",
    [
        (
            "publisher",
            {"contents": "write", "pull_requests": "write"},
        ),
        (
            "observer",
            {
                "contents": "read",
                "pull_requests": "read",
                "checks": "read",
                "statuses": "read",
                "actions": "read",
            },
        ),
        (
            "reviewer",
            {"contents": "read", "pull_requests": "write", "checks": "write", "statuses": "read"},
        ),
        (
            "governance",
            {"contents": "read", "pull_requests": "read", "checks": "write", "actions": "read"},
        ),
        (
            "integrator",
            {
                "contents": "write",
                "pull_requests": "write",
                "checks": "read",
                "actions": "read",
                "statuses": "read",
            },
        ),
    ],
)
@pytest.mark.parametrize(
    "case", ["ok", "wrong_owner", "wrong_app", "excess", "wrong_repo", "bad_revoke"]
)
def test_one_shot_observation_never_requests_a_write(monkeypatch, role, permissions, case):
    import json

    from app import routine_merge_authority as authority

    target = RepositoryTarget(12, "operator", "repo", "main", "codex/")
    registration = AppRegistration(
        role=role,
        app_id=3,
        installation_id=4,
        owner_id=8,
        bot_id=5,
        slug="fixture",
        repository_id=13 if case == "wrong_repo" else 12,
    )
    calls, markers = [], []

    def begin(installation, repository, purpose):
        markers.append((installation, repository, purpose))
        return markers.append

    def handler(request):
        assert request.url.host == "api.github.com"
        path = request.url.path
        calls.append((request.method, path))
        if path.endswith("/installation"):
            installed = {**permissions, "metadata": "read"}
            if case == "excess":
                installed["administration"] = "write"
            return httpx.Response(
                200,
                json={
                    "id": 4,
                    "app_id": 3,
                    "app_slug": "fixture",
                    "target_id": 8,
                    "suspended_at": None,
                    "repository_selection": "selected",
                    "permissions": installed,
                },
            )
        if request.method == "POST":
            assert path == "/app/installations/4/access_tokens"
            assert json.loads(request.content) == {
                "repository_ids": [12],
                "permissions": {"contents": "read"},
            }
            return httpx.Response(
                201,
                json={
                    "token": "ghs_ephemeral",
                    "permissions": {"contents": "read", "metadata": "read"},
                    "repositories": [{"id": 12}],
                    "expires_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
                },
            )
        assert request.headers["Authorization"] == "Bearer ghs_ephemeral"
        if path == "/users/fixture[bot]":
            return httpx.Response(200, json={"type": "Bot", "login": "fixture[bot]", "id": 5})
        if path == "/repos/operator/repo":
            return httpx.Response(
                200,
                json={
                    "id": 12,
                    "owner": {"id": 9 if case == "wrong_owner" else 8},
                    "full_name": "operator/repo",
                    "default_branch": "main",
                },
            )
        if path == "/repos/operator/repo/branches/main":
            return httpx.Response(
                200, json={"name": "main", "commit": {"sha": "c" * 40}, "protected": True}
            )
        assert request.method == "DELETE" and path == "/installation/token"
        return httpx.Response(500 if case == "bad_revoke" else 204)

    client = httpx.Client

    def intercepted(**kwargs):
        assert kwargs["trust_env"] is False and kwargs["follow_redirects"] is False
        return client(**{**kwargs, "transport": httpx.MockTransport(handler)})

    monkeypatch.setattr(authority.httpx, "Client", intercepted)
    issuer = fixture_assertion(7 if case == "wrong_app" else 3, begin_issue=begin)
    if case == "ok":
        result = observe_app_installation(target, registration, issuer, guard=lambda: None)
        assert result == {
            **registration.model_dump(mode="json"),
            "head_sha": "c" * 40,
            "revoked": True,
        }
        assert "ghs_" not in repr(result)
    else:
        with pytest.raises(DomainError):
            observe_app_installation(target, registration, issuer, guard=lambda: None)
    if case in {"wrong_repo", "wrong_app", "excess"}:
        assert not markers and all(method == "GET" for method, _ in calls)
    else:
        assert markers[0] == (4, 12, "observation")
        assert markers[1:] == ([] if case == "bad_revoke" else ["revoked"])
        assert [method for method, _ in calls].count("POST") == 1
        assert calls[-1] == ("DELETE", "/installation/token")


@pytest.mark.parametrize("fault", [None, "missing", "changed", "revoked", "expired"])
def test_exact_owner_acceptance_needed_for_owner_governance_check(fault):
    source = GovernanceSubject(
        repository_id=1,
        pr=2,
        destination="refs/heads/main",
        base="1" * 40,
        head="2" * 40,
        merge_commit="5" * 40,
        tree="3" * 40,
    )
    key = Ed25519PrivateKey.generate()
    now = datetime.now(UTC)
    record = OwnerAcceptance(
        subject=source,
        issued_at=now - timedelta(minutes=5),
        expires_at=now + timedelta(minutes=5),
        signature="0" * 128,
    )
    payload = record.model_dump(mode="json", exclude={"signature"})
    record = record.model_copy(
        update={
            "signature": key.sign(
                b"jarvis-owner-merge-acceptance-v1\0" + digest(payload).encode()
            ).hex()
        }
    )
    args = (
        None if fault == "missing" else record,
        key.public_key().public_bytes_raw().hex(),
        source.model_copy(update={"tree": "4" * 40}) if fault == "changed" else source,
    )
    kwargs = dict(
        now=now + timedelta(minutes=8) if fault == "expired" else now,
        revoked=lambda _: fault == "revoked",
    )
    if fault is not None:
        with pytest.raises(DomainError):
            owner_acceptance_check(*args, **kwargs)
    else:
        assert owner_acceptance_check(*args, **kwargs)["external_id"] == source.external_id(
            "owner-accepted"
        )
