"""Exercise ordinary PR integration with independent signed reviews and Git object evidence."""

import base64
import time
from dataclasses import replace
from datetime import UTC, datetime
from hashlib import sha1, sha256

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from app.core.errors import DomainError
from app.github_publication.reviewer_app import ReviewerApp
from app.github_publication.transport import RepositoryTarget
from app.models.development_validation import CodeState, FileChange
from app.routine_integration import (
    CI_JOBS,
    IntegrationScope,
    RoutineIntegrator,
)
from tests.test_routine_changes import CODE, DOC

BASE, HEAD, TRIAL, MERGED = (token * 40 for token in "abcd")
T0, T1 = "1" * 40, "2" * 40
BRANCH = "codex/jarvis-" + "0" * 32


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
            allow_merge_commit=True,
            delete_branch_on_merge=False,
            permissions={"admin": False, "push": True},
        )

    def base_details(self):
        return dict(protected=self.protected, sha=self.live)

    def base_ref(self):
        return self.live

    def pull_request(self, number):
        assert number == 12
        return self.pr

    def rules(self):
        return [
            {
                "type": "pull_request",
                "parameters": {
                    "required_approving_review_count": 1,
                    "dismiss_stale_reviews_on_push": True,
                    "required_review_thread_resolution": True,
                },
            },
            {
                "type": "required_status_checks",
                "parameters": {
                    "strict_required_status_checks_policy": self.strict,
                    "required_status_checks": [
                        {"context": name, "integration_id": 15368} for name in sorted(CI_JOBS)
                    ],
                },
            },
        ]

    def protection(self):
        return {}

    def checks(self, sha):
        return self.check_runs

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
        self.events.append((method, path, kwargs))
        if method == "POST":
            assert path == "/graphql"
            self.pr["draft"] = False
            return {
                "data": {
                    "markPullRequestReadyForReview": {
                        "pullRequest": {
                            "id": "PR_12",
                            "isDraft": False,
                            "headRefOid": HEAD,
                            "baseRefOid": BASE,
                        }
                    }
                }
            }
        assert method == "PUT" and path == "/repos/operator/repository/pulls/12/merge"
        assert kwargs["body"] == {"sha": HEAD, "merge_method": "merge"}
        self.pr.update(merged=True, state="closed", merge_commit_sha=MERGED, merged_by={"id": 11})
        self.live = MERGED
        return {"merged": True, "sha": MERGED}

    def advance(self):
        return RoutineIntegrator(self, self.scope).advance(
            12,
            BRANCH,
            self.code,
            revalidate=lambda: self.code,
            claim=lambda phase, evidence: self.claims.append((phase, evidence)),
        )


@pytest.fixture
def repo(tmp_path):
    return Provider(tmp_path)


def test_exact_low_risk_pr_uses_one_review_normal_merge_and_postmerge_tree(repo):
    repo.bot_reviews.pop()
    result = repo.advance()
    assert result.state == "merged" and result.commit == MERGED and result.tree == T1
    assert [entry[0] for entry in repo.claims] == ["merge"]
    assert len(repo.events) == 1


def test_routine_draft_is_made_ready_separately_from_integration(repo):
    repo.pr.update(draft=True, mergeable_state="draft")
    repo.bot_reviews.clear()
    result = repo.advance()
    assert result.state == "ready_for_review"
    assert [entry[0] for entry in repo.claims] == ["ready"]
    assert [entry[0] for entry in repo.events] == ["POST"]


def test_draft_requires_strict_repository_protection_before_ready(repo):
    repo.pr.update(draft=True, mergeable_state="draft")
    repo.bot_reviews.clear()
    repo.strict = False
    with pytest.raises(DomainError):
        repo.advance()
    assert not repo.events and not repo.claims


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

    def claim(phase, evidence):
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
    result = repo.advance()
    evidence = repo.claims[0][1]
    repo.pr.pop("merged_by")
    with pytest.raises(DomainError):
        engine.reconcile(evidence, BRANCH)
    repo.pr["merged_by"] = {"id": 11}
    assert engine.reconcile(evidence, BRANCH) == result
    assert len(repo.events) == 1
    repo.pr["merged_by"] = {"id": 10}
    with pytest.raises(DomainError):
        engine.reconcile(evidence, BRANCH)
    repo.pr["merged_by"] = {"id": 11}
    with pytest.raises(DomainError):
        engine.reconcile(evidence | {"tree": T0}, BRANCH)


@pytest.mark.parametrize(
    "fault", ["", "ci", "sha", "attempt", "job", "main", "protection", "review", "parent", "extra"]
)
def test_deployment_checks_merged_tree_and_exact_main_ci_without_policy_approval(repo, fault):
    engine = RoutineIntegrator(repo, repo.scope)
    result = repo.advance()
    _, claim = repo.claims[0]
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
    assert len(repo.events) == 1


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
