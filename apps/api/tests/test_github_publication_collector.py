import copy
import json

import httpx
import pytest
from pydantic import SecretStr

from app.core.errors import DomainError
from app.github_publication.collector import collect
from app.github_publication.readiness import assess
from app.github_publication.transport import GitHubReader, RepositoryTarget

HEAD, OLD = "a" * 40, "b" * 40
TARGET = RepositoryTarget(
    1, "operator", "repository", "main", "codex/jarvis/", mandatory_checks=("backend",)
)
PR = dict(
    number=12,
    base=dict(repo=dict(id=1), ref="main", sha=OLD),
    head=dict(repo=dict(id=1), ref="codex/jarvis/task-12", sha=HEAD),
    user=dict(id=10),
    state="open",
    merged=False,
    draft=False,
    mergeable=True,
    mergeable_state="clean",
)
CHECK = dict(
    id=1, app=dict(id=42), name="backend", head_sha=HEAD, status="completed", conclusion="success"
)
REVIEW = dict(
    id=1,
    user=dict(id=11, login="reviewer"),
    commit_id=HEAD,
    state="APPROVED",
    submitted_at="2026-10-13T00:00:00Z",
)
PROTECTION = dict(
    required_status_checks=dict(checks=[dict(context="backend", app_id=42)], contexts=["backend"]),
    required_pull_request_reviews=dict(required_approving_review_count=1),
)
CLASSIC_DISABLED = dict(
    enabled=False, required_status_checks=dict(enforcement_level="off", contexts=[], checks=[])
)


class Broker:
    def resolve(self):
        return SecretStr("fixture-only-never-real-acceptance")


def client(
    *,
    checks=None,
    reviews=None,
    statuses=None,
    threads=None,
    protection=None,
    rules=None,
    final=None,
    graph=None,
    branch_protection=None,
    live_base=OLD,
    target=TARGET,
    reviewer_permission="write",
    protected=True,
):
    pr_calls = 0

    def handle(request):
        nonlocal pr_calls
        assert request.url.host == "api.github.com"
        assert request.headers["Authorization"] == "Bearer fixture-only-never-real-acceptance"
        path = request.url.path
        if path == "/repos/operator/repository":
            payload = dict(id=1, full_name="operator/repository", permissions=dict(admin=False))
        elif path.endswith("/pulls/12"):
            pr_calls += 1
            payload = final if final is not None and pr_calls > 1 else PR
        elif path.endswith("/protection"):
            if protection == "denied":
                return httpx.Response(403, json=dict(message="not readable"))
            if protection == "absent":
                return httpx.Response(404, json=dict(message="not available"))
            payload = protection if protection is not None else PROTECTION
        elif path == "/repos/operator/repository/branches/main":
            payload = dict(name="main", commit=dict(sha=live_base), protected=protected)
            if branch_protection is not None:
                payload["protection"] = branch_protection
        elif "/rules/branches/" in path:
            payload = rules or []
        elif path.endswith("/check-runs"):
            entries = checks if checks is not None else [CHECK]
            payload = dict(check_runs=entries, total_count=len(entries))
        elif path.endswith("/statuses"):
            payload = statuses or []
        elif path.endswith("/reviews"):
            payload = reviews if reviews is not None else [REVIEW]
        elif path.endswith("/collaborators/reviewer/permission"):
            payload = dict(permission=reviewer_permission, user=dict(id=11, login="reviewer"))
        elif path == "/graphql":
            variables = json.loads(request.content)["variables"]
            assert variables["owner"] == "operator" and variables["number"] == 12
            payload = (
                graph
                if graph is not None
                else dict(
                    data=dict(
                        repository=dict(
                            databaseId=1,
                            pullRequest=dict(
                                headRefOid=HEAD,
                                baseRefName="main",
                                reviewThreads=dict(
                                    pageInfo=dict(hasNextPage=False, endCursor=None),
                                    nodes=threads or [],
                                ),
                            ),
                        )
                    )
                )
            )
        else:
            pytest.fail(f"unexpected path: {path}")
        return httpx.Response(200, json=payload)

    return GitHubReader(target, Broker(), transport=httpx.MockTransport(handle))


def observed(*, publisher_ids=(10,), **changes):
    reader = client(**changes)
    try:
        return collect(reader, 12, OLD, publisher_ids=publisher_ids)
    finally:
        reader.close()


def test_real_adapter_shape_binds_pr_provider_and_current_source():
    observation = observed()
    assert observation.head_sha == HEAD
    assert observation.repository_id == 1
    assert observation.required_checks[0].app_id == 42
    assert observation.complete
    assert assess(observation).ready_for_manual_merge


def test_latest_attempt_failure_supersedes_earlier_success_regardless_of_order():
    failed = {**CHECK, "id": 2, "conclusion": "failure"}
    for checks in ([CHECK, failed], [failed, CHECK]):
        observation = observed(checks=checks)
        assert len(observation.checks) == 1
        assert observation.checks[0].state == "failed"
        assert not assess(observation).ready_for_manual_merge


def test_final_head_drift_is_never_ready():
    final = copy.deepcopy(PR)
    final["head"]["sha"] = OLD
    assert "head_changed_during_collection" in assess(observed(final=final)).blockers


@pytest.mark.parametrize("conclusion", ["timed_out", "startup_failure"])
def test_latest_attempt_preserves_provider_reported_nonpassing_reason(conclusion):
    latest = {**CHECK, "id": 2, "conclusion": conclusion}
    observation = observed(checks=[latest, CHECK])
    assert len(observation.checks) == 1
    assert observation.checks[0].state == conclusion
    readiness = assess(observation)
    assert not readiness.ready_for_manual_merge
    assert f"required_check_{conclusion}:backend" in readiness.blockers


def test_live_base_drift_blocks_even_when_pr_metadata_has_approved_base():
    assert "base_advanced" in assess(observed(live_base=HEAD)).blockers


def test_stale_pr_base_metadata_does_not_replace_live_branch_identity():
    final = copy.deepcopy(PR)
    final["base"]["sha"] = HEAD
    assert assess(observed(final=final)).ready_for_manual_merge


@pytest.mark.parametrize("mutation", ["base", "repo", "head_repo", "branch", "number"])
def test_cross_pr_or_repository_and_branch_mismatch_refuses(mutation):
    final = copy.deepcopy(PR)
    if mutation == "base":
        final["base"]["ref"] = "foreign-base"
    elif mutation == "repo":
        final["base"]["repo"]["id"] = 2
    elif mutation == "head_repo":
        final["head"]["repo"]["id"] = 2
    elif mutation == "branch":
        final["head"]["ref"] = "main"
    else:
        final["number"] = 13
    with pytest.raises(DomainError):
        observed(final=final)


def test_missing_protection_never_means_no_required_checks():
    result = assess(observed(protection="denied"))
    assert "protection_unknown" in result.blockers
    assert not result.ready_for_manual_merge


@pytest.mark.parametrize(
    "protection",
    [
        [],
        ["private-provider-data"],
        "private-provider-data",
        {"required_status_checks": []},
        {"required_pull_request_reviews": []},
        {"required_signatures": []},
        {"required_linear_history": []},
        {"required_status_checks": {"checks": ["private-provider-data"]}},
    ],
)
def test_malformed_protection_is_normalized_without_exposing_provider_data(protection):
    with pytest.raises(DomainError) as caught:
        observed(protection=protection)
    assert caught.value.code == "GITHUB_OBSERVATION_INVALID"
    assert caught.value.status_code == 502
    assert "private-provider-data" not in str(caught.value)
    assert caught.value.__suppress_context__


def test_confirmed_unprotected_branch_still_requires_operator_checks_and_review():
    result = assess(observed(protection="absent", protected=False, checks=[], reviews=[]))
    assert "protection_unknown" not in result.blockers
    assert "required_check_unconfirmed:backend" in result.blockers
    assert "independent_review_missing" in result.blockers


def test_protection_404_without_positive_absence_is_unknown():
    assert "protection_unknown" in assess(observed(protection="absent", protected=True)).blockers


def test_ruleset_requirements_are_combined_with_legacy_protection():
    rules = [
        dict(
            type="required_status_checks",
            parameters=dict(required_status_checks=[dict(context="frontend", integration_id=42)]),
        ),
        dict(type="pull_request", parameters=dict(required_approving_review_count=2)),
        dict(
            type="required_deployments", parameters=dict(required_deployment_environments=["prod"])
        ),
    ]
    result = assess(observed(rules=rules))
    assert "required_check_unconfirmed:frontend" in result.blockers
    assert "independent_review_missing" in result.blockers
    assert "additional_repository_rule_unconfirmed:required_deployments" in result.blockers


def test_author_approval_is_excluded_by_authenticated_pr_author_identity():
    assert (
        "independent_review_missing"
        in assess(observed(reviews=[{**REVIEW, "user": dict(id=10)}])).blockers
    )


def test_outsider_approval_does_not_satisfy_required_independent_review():
    assert "independent_review_missing" in assess(observed(reviewer_permission="read")).blockers


def test_graphql_partial_errors_refuse_instead_of_accepting_partial_threads():
    with pytest.raises(DomainError) as caught:
        observed(graph=dict(errors=[dict(message="private or untrusted")], data={}))
    assert caught.value.code == "GITHUB_REVIEW_EVIDENCE_INVALID"
    assert "untrusted" not in str(caught.value)


def test_thread_findings_retain_original_source_and_resolution():
    thread = dict(
        id="provider-thread-id",
        isResolved=False,
        comments=dict(
            nodes=[
                dict(
                    databaseId=55,
                    originalCommit=dict(oid=OLD),
                    pullRequestReview=dict(databaseId=1),
                )
            ]
        ),
    )
    observation = observed(threads=[thread])
    assert observation.findings[0].head_sha == OLD
    assert observation.findings[0].review_id == "review-1"
    assert any(item.startswith("unresolved_finding:") for item in assess(observation).blockers)
    thread["isResolved"] = True
    assert assess(observed(threads=[thread])).ready_for_manual_merge


def test_unknown_check_conclusion_is_not_success():
    assert not assess(
        observed(checks=[{**CHECK, "conclusion": "new-provider-conclusion"}])
    ).ready_for_manual_merge


def test_publisher_identity_is_required_before_any_provider_read():
    reader = client()
    try:
        with pytest.raises(TypeError, match="publisher_ids"):
            collect(reader, 12, OLD)
    finally:
        reader.close()


@pytest.mark.parametrize(
    "identities", [(), None, [], (True,), (0,), (-1,), ("11",), (11, 11), tuple(range(1, 258))]
)
def test_invalid_publisher_authority_refuses_before_provider_read(identities):
    class Unreadable:
        def repository(self):
            pytest.fail("Invalid authority must refuse before provider access")

    with pytest.raises(DomainError) as caught:
        collect(Unreadable(), 12, OLD, publisher_ids=identities)
    assert caught.value.code == "GITHUB_PUBLISHER_AUTHORITY_REQUIRED"


def test_distinct_publisher_approval_cannot_count_as_independent_review():
    observation = observed(publisher_ids=(10, 11))
    assert not observation.reviews[0].independent
    assert "independent_review_missing" in assess(observation).blockers
    assert assess(observed(publisher_ids=(10, 12))).ready_for_manual_merge


@pytest.mark.parametrize("protection", ["absent", "denied"])
def test_ruleset_only_protection_still_enforces_operator_and_repository_checks(protection):
    rules = [
        dict(
            type="required_status_checks",
            parameters=dict(required_status_checks=[dict(context="frontend", integration_id=42)]),
        )
    ]
    policy = dict(protection=protection, rules=rules, branch_protection=CLASSIC_DISABLED)
    result = assess(observed(**policy, checks=[], reviews=[]))
    assert "protection_unknown" not in result.blockers
    assert "required_check_unconfirmed:backend" in result.blockers
    assert "required_check_unconfirmed:frontend" in result.blockers
    assert "independent_review_missing" in result.blockers
    frontend = dict(CHECK, id=2, name="frontend")
    assert assess(observed(**policy, checks=[CHECK, frontend])).ready_for_manual_merge
    assert (
        "required_check_unconfirmed:frontend"
        in assess(observed(**policy, checks=[CHECK, dict(frontend, app=dict(id=43))])).blockers
    )
    assert "protection_unknown" in assess(observed(**policy, live_base=HEAD)).blockers


def test_disabled_classic_protection_requires_rules_for_a_protected_base():
    result = assess(observed(protection="absent", branch_protection=CLASSIC_DISABLED))
    assert "protection_unknown" in result.blockers


@pytest.mark.parametrize(
    "branch_protection",
    [
        None,
        [],
        dict(CLASSIC_DISABLED, enabled=True),
        dict(CLASSIC_DISABLED, enabled=0),
        dict(enabled=False),
        dict(required_status_checks=CLASSIC_DISABLED["required_status_checks"]),
        dict(enabled=False, required_status_checks=dict(enforcement_level="off", contexts=[])),
        dict(
            enabled=False,
            required_status_checks=dict(enforcement_level="everyone", contexts=[], checks=[]),
        ),
        dict(
            enabled=False,
            required_status_checks=dict(enforcement_level="off", contexts=["legacy"], checks=[]),
        ),
        dict(
            enabled=False,
            required_status_checks=dict(
                enforcement_level="off", contexts=[], checks=[dict(context="legacy")]
            ),
        ),
    ],
)
def test_ruleset_only_requires_complete_classic_absence(branch_protection):
    result = assess(
        observed(
            protection="denied", rules=[dict(type="deletion")], branch_protection=branch_protection
        )
    )
    assert "protection_unknown" in result.blockers
    assert not result.ready_for_manual_merge


def test_app_approval_requires_authenticated_identity_and_exact_fresh_proof(tmp_path, monkeypatch):
    import base64
    import time
    from dataclasses import replace

    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding, rsa

    from app.github_publication.reviewer_app import ReviewerApp

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    modulus = base64.b64encode(key.public_key().public_numbers().n.to_bytes(256, "big")).decode()
    path = tmp_path / "review.proof"
    app = ReviewerApp(32, 55, 10, 22, "jarvis", modulus, path)
    target = replace(TARGET, reviewer_app=app)
    bot = dict(id=22, login="jarvis[bot]", type="Bot")
    review = dict(REVIEW, user=bot)
    now = 1798761600
    monkeypatch.setattr(time, "time", lambda: now)

    def sign(issued=now, installed=1):
        msg = f"jarvis-review-v1:32:55:10:22:jarvis:1:operator/repository:main:12:{OLD}:{HEAD}:1:{issued}:{installed}"
        signature = key.sign(msg.encode(), padding.PKCS1v15(), hashes.SHA256())
        path.write_text(f"{issued}:{installed}:" + base64.b64encode(signature).decode())

    def ready(*, approvals=None, profile=target, **kwargs):
        return assess(
            observed(target=profile, reviews=approvals or [review], **kwargs)
        ).ready_for_manual_merge

    assert not ready()
    sign()
    assert ready()
    assert not ready(profile=TARGET)
    assert not ready(publisher_ids=(10, 22))
    assert not ready(approvals=[dict(review, commit_id=OLD)])
    assert not ready(approvals=[dict(review, id=2)])
    assert not ready(approvals=[dict(review, state="DISMISSED")])
    assert not ready(
        approvals=[
            review,
            dict(review, id=2, state="CHANGES_REQUESTED", submitted_at="2026-10-14T00:00:00Z"),
        ]
    )
    assert not ready(checks=[dict(CHECK, conclusion="failure")])
    assert not ready(live_base=HEAD)
    for changes in (dict(login="other[bot]"), dict(type="User"), dict(id=99)):
        assert not ready(approvals=[dict(review, user=dict(bot, **changes))])
    for changes in (dict(app_id=42), dict(installation_id=56), dict(owner_id=12)):
        assert not ready(profile=replace(target, reviewer_app=replace(app, **changes)))
    for issued, installed in ((now - 61, 1), (now + 1, 1), (now, now)):
        sign(issued, installed)
        assert not ready()
    for data in ("x" * 2049, f"{now}:1:AAAA", "bad", f"{now}:1:!"):
        path.write_text(data)
        assert not ready()
    sign()
    monkeypatch.setitem(PR, "user", bot)
    assert not ready()
