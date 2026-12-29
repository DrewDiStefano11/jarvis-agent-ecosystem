"""Sanitized GitHub REST response shapes. These fixtures do not certify a repository."""

from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace

import httpx
import pytest
from pydantic import SecretStr

from app.core.errors import DomainError
from app.github_publication.rule_observation import ProtectedRuleObserver
from app.github_publication.transport import GitHubReader, RepositoryTarget
from app.routine_merge_authority import _ruleset_revision, _ruleset_shape


def fixture():
    target = RepositoryTarget(77, "owner", "sample", "main", "codex/")
    public = {
        "id": 8,
        "name": "Fence",
        "target": "branch",
        "source_type": "Repository",
        "source": "owner/sample",
        "enforcement": "active",
        "conditions": {"ref_name": {"include": ["~ALL"], "exclude": ["refs/heads/main"]}},
        "rules": [{"type": "update"}],
        "updated_at": "2026-12-23T18:03:08.229Z",
    }
    full = {
        **deepcopy(public),
        "updated_at": "2026-12-23T13:03:08.229-05:00",
        "bypass_actors": [{"actor_type": "User", "actor_id": 9, "bypass_mode": "always"}],
    }
    history = [
        {
            "version_id": 34,
            "updated_at": "2026-12-23T13:03:08.322-05:00",
            "actor": {"id": 9, "type": "User"},
        }
    ]
    version = {**deepcopy(history[0]), "state": {**deepcopy(full), "updated_at": None}}
    calls = []
    reads = {
        "detail": [full, deepcopy(full)],
        "history": [history, deepcopy(history)],
        "version": [version],
        "suite": [{"id": 56, "repository_id": 77}],
    }

    def read(repo, operation, identifier, revision):
        calls.append((repo, operation, identifier, revision))
        return reads[operation].pop(0)

    observer = ProtectedRuleObserver(77, "owner/sample", frozenset({8}), frozenset({56}), read)
    return target, public, observer, reads, calls


def test_installation_and_separately_authorized_rule_history_have_distinct_channels():
    target, public, observer, _, calls = fixture()
    requests = []

    def github(request):
        requests.append((request.method, request.url.path))
        return httpx.Response(200, json=public)

    reader = GitHubReader(
        target,
        SimpleNamespace(resolve=lambda: SecretStr("fake")),
        rule_observer=observer,
        transport=httpx.MockTransport(github),
    )
    try:
        result = reader.ruleset(8)
        assert result["version_id"] == 34
        assert result["rules"] == [{"type": "update"}]
        assert result["bypass_actors"][0]["actor_id"] == 9
        shape = _ruleset_shape(result)
        assert shape["history_updated_at"] > shape["updated_at"]
        with pytest.raises(DomainError):
            _ruleset_revision(result, {"pushed_at": "2026-12-23T18:03:08.300Z"})
        assert _ruleset_revision(result, {"pushed_at": "2026-12-23T18:03:09Z"})["version_id"] == 34
        assert reader._get("/rulesets/rule-suites/56") == {"id": 56, "repository_id": 77}
        with pytest.raises(DomainError):
            reader._get("/rulesets/rule-suites/56", params={"extra": "query"})
        assert requests == [("GET", "/repos/owner/sample/rulesets/8")]
        assert calls == [
            (77, "detail", 8, None),
            (77, "history", 8, None),
            (77, "version", 8, 34),
            (77, "detail", 8, None),
            (77, "history", 8, None),
            (77, "suite", 56, None),
        ]
    finally:
        reader.close()


@pytest.mark.parametrize(
    "fault",
    [
        "public",
        "source",
        "public-bypass",
        "redacted",
        "renamed",
        "state-time",
        "changed",
        "id",
        "version",
        "state",
        "history",
        "late-history",
        "missing-actor",
        "actor",
        "types",
        "null",
        "privilege",
        "extra",
        "mismatch",
        "foreign",
        "absent",
    ],
)
def test_ambiguous_or_changed_rule_evidence_is_unusable(fault):
    target, public, observer, reads, calls = fixture()
    first, last = reads["detail"]
    row = reads["version"][0]
    state = row["state"]
    if fault == "public":
        public["rules"] = []
    if fault == "source":
        public["source_type"] = "Organization"
    if fault == "public-bypass":
        public["bypass_actors"] = []
    if fault == "redacted":
        del first["bypass_actors"]
    if fault == "renamed":
        state["name"] = "different"
    if fault == "state-time":
        state["updated_at"] = "2026-12-22T00:00:00Z"
    if fault == "changed":
        last["bypass_actors"] = []
    if fault == "id":
        last["id"] = 99
    if fault == "version":
        row["version_id"] = 35
    if fault == "state":
        state["rules"][0]["parameters"] = {"update_allows_fetch_and_merge": False}
    if fault == "history":
        reads["history"][0] = []
    if fault == "late-history":
        reads["history"][1][0]["version_id"] = 35
    if fault == "missing-actor":
        del state["bypass_actors"]
    if fault == "actor":
        row["actor"]["id"] = 10
    if fault == "types":
        first["bypass_actors"][0]["actor_id"] = True
    if fault == "null":
        row["updated_at"] = None
    if fault == "privilege":

        def fail(*args):
            raise RuntimeError("sensitive diagnostics")

        observer = replace(observer, read=fail)
    if fault == "extra":
        reads["history"][0].append(row)
    if fault == "mismatch":
        public["version_id"] = 35
    if fault == "foreign":
        target = replace(target, repository_id=88)
    if fault == "absent":
        observer = replace(observer, rule_ids=frozenset({1}))
    with pytest.raises(DomainError) as caught:
        observer.ruleset(target, 8, public)
    assert caught.value.code == "ROUTINE_DESTINATION_UNVERIFIED"
    assert "sensitive" not in str(caught.value)
    if fault in {"foreign", "absent"}:
        assert not calls


@pytest.mark.parametrize(
    "value", ["../56", "056", "57", "56?param=1", "-56", "56/other", "other-repo", "wrong-id"]
)
def test_rule_suite_lookup_is_bound_and_has_no_unprivileged_fallback(value):
    target, _, observer, reads, calls = fixture()
    if value == "other-repo":
        reads["suite"][0]["repository_id"] = 88
        value = "56"
    if value == "wrong-id":
        reads["suite"][0]["id"] = 57
        value = "56"
    with pytest.raises(DomainError):
        observer.suite(target, "/rulesets/rule-suites/" + value)
    assert len(calls) == int(value == "56")
