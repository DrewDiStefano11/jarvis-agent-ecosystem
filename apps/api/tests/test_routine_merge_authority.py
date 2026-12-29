from datetime import UTC, datetime, timedelta

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from pydantic import SecretStr

from app.core.errors import DomainError
from app.github_publication.transport import RepositoryTarget
from app.routine_merge_authority import (
    GovernanceSubject,
    MergeAppPins,
    OwnerAcceptance,
    installation_credential,
    owner_acceptance_check,
)
from app.self_build.policy import digest


@pytest.mark.parametrize("purpose", ["readiness", "merge", "overbroad"])
def test_selected_repository_short_lived_app_tokens_are_revoked(purpose, monkeypatch):
    import json

    from app import routine_merge_authority as authority

    merge = purpose == "merge"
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
    requests = []

    def handler(request):
        requests.append(request)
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
        return httpx.Response(204)

    client = httpx.Client
    monkeypatch.setattr(
        authority.httpx,
        "Client",
        lambda **kwargs: client(**kwargs, transport=httpx.MockTransport(handler)),
    )
    monkeypatch.setattr(authority.jwt, "encode", lambda *a, **kw: "fixture_assertion")
    if purpose == "overbroad":
        with pytest.raises(DomainError):
            with installation_credential(target, pins, lambda: SecretStr("fixture"), merge=merge):
                pytest.fail("overbroad credentials cannot authorize any effect")
    else:
        with installation_credential(
            target, pins, lambda: SecretStr("fixture"), merge=merge
        ) as grant:
            assert grant.resolve().get_secret_value() == "ghs_fixture"
        with pytest.raises(DomainError):
            grant.resolve()
    assert [(request.method, request.url.path) for request in requests] == [
        ("GET", "/repos/operator/repo/installation"),
        ("POST", "/app/installations/4/access_tokens"),
        ("DELETE", "/installation/token"),
    ]
    assert requests[-1].headers["Authorization"] == "Bearer ghs_fixture"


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
