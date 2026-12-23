"""Protected integrator. Never mount these effects on a runtime or publisher route."""

import base64
import re
from dataclasses import dataclass
from hashlib import sha1, sha256

from app.core.errors import DomainError
from app.github_publication.collector import collect
from app.github_publication.readiness import assess
from app.github_publication.reviewer_app import ReviewerApp
from app.models.development_validation import FileChange
from app.routine_changes import Change, Risk, classify, routine_path

ACTIONS = 15368
CI_JOBS = frozenset(
    {
        "backend-static",
        "backend-migrations",
        "backend-git-linux",
        "backend-tests-runtime",
        "backend-tests-autonomy",
        "backend-tests-models",
        "backend-tests-system",
        "backend",
        "frontend",
        "repository-integrity",
        "runtime-browser",
    }
)


@dataclass(frozen=True)
class IntegrationScope:
    allowed_paths: tuple[str, ...]
    publisher_ids: tuple[int, ...]
    workflow_id: int
    integrator_id: int
    second_reviewer: ReviewerApp | None = None


@dataclass(frozen=True)
class Result:
    state: str
    tree: str
    risk: Risk
    commit: str | None = None


def readiness_identity(evidence):
    # CI attempts and reviewer records can change between readiness and merge.
    return {
        k: evidence[k]
        for k in ("pr", "node_id", "repository_id", "integrator_id", "base", "head", "tree", "risk")
    }


def require(condition, code="ROUTINE_INTEGRATION_UNAVAILABLE"):
    if not condition:
        raise DomainError(code, "Routine integration evidence is missing or changed.", 409)


def _sha(value):
    require(isinstance(value, str) and re.fullmatch("[a-f0-9]{40}", value))
    return value


def _tree(reader, commit, parents=None):
    obj = reader._get("/git/commits/" + _sha(commit))
    require(obj["sha"] == commit)
    if parents is not None:
        require([entry["sha"] for entry in obj["parents"]] == parents)
    return _sha(obj["tree"]["sha"])


def _inventory(reader, tree):
    result = reader._get("/git/trees/" + tree, params={"recursive": "1"})
    require(result["sha"] == tree and result["truncated"] is False)
    entries = result["tree"]
    require(isinstance(entries, list) and 0 < len(entries) <= 20000)
    require(len({item["path"].casefold() for item in entries}) == len(entries))
    return {
        item["path"]: (item["mode"], item["type"], _sha(item["sha"]))
        for item in entries
        if item["type"] != "tree"
    }


def _blob(reader, entry):
    mode, kind, oid = entry
    require(mode == "100644" and kind == "blob")
    data = reader._get("/git/blobs/" + oid)
    require(data["sha"] == oid and data["encoding"] == "base64" and 0 < data["size"] <= 65536)
    raw = base64.b64decode(data["content"].replace("\n", ""), validate=True)
    require(
        len(raw) == data["size"] and sha1(f"blob {len(raw)}\0".encode() + raw).hexdigest() == oid
    )
    return raw


def _changes(reader, code, allowed):
    before = _inventory(reader, _tree(reader, code.base_sha))
    head_tree = _tree(reader, code.head_sha, [code.base_sha])
    after = _inventory(reader, head_tree)
    require(before.keys() == after.keys(), "ROUTINE_OPERATOR_REVIEW_REQUIRED")
    paths = sorted(path for path in before if before[path] != after[path])
    require(1 <= len(paths) <= 10 and paths == [item.path for item in code.changes])
    changes = []
    for path, expected in zip(paths, code.changes, strict=True):
        require(routine_path(path) and path in allowed, "ROUTINE_OPERATOR_REVIEW_REQUIRED")
        old = _blob(reader, before[path])
        new = _blob(reader, after[path])
        require(
            expected
            == FileChange(
                path=path,
                before_hash=sha256(old).hexdigest(),
                after_hash=sha256(new).hexdigest(),
                before_mode=before[path][0],
                after_mode=after[path][0],
            ),
            "ROUTINE_VALIDATED_BYTES_CHANGED",
        )
        changes.append(Change(path, old, new, before[path][0], after[path][0]))
    risk = classify(changes, allowed)
    require(risk != Risk.HIGH, "ROUTINE_OPERATOR_REVIEW_REQUIRED")
    # A second review and generic CI do not attest affected-domain checks.
    # Keep moderate changes held until a protected domain verifier is installed.
    require(risk == Risk.LOW, "ROUTINE_DOMAIN_VALIDATION_REQUIRED")
    return changes, head_tree, risk


def _strict(reader):
    # The ordinary merge API pins only the head. Require GitHub to enforce
    # the current base, unskippable check identities and review discipline.
    contexts = set()
    strict = False
    review = False
    for rule in reader.rules():
        params = rule.get("parameters") or {}
        if rule["type"] == "required_status_checks":
            strict |= params.get("strict_required_status_checks_policy") is True
            contexts.update(
                item["context"]
                for item in params["required_status_checks"]
                if item.get("integration_id") == ACTIONS
            )
        if rule["type"] == "pull_request":
            review |= (
                params.get("required_approving_review_count", 0) >= 1
                and params.get("dismiss_stale_reviews_on_push") is True
                and params.get("required_review_thread_resolution") is True
            )
    if not (strict and review and CI_JOBS <= contexts):
        classic = reader.protection()
        current = classic.get("required_status_checks") or {}
        strict |= current.get("strict") is True
        contexts.update(
            item["context"] for item in current.get("checks", []) if item.get("app_id") == ACTIONS
        )
        approvals = classic.get("required_pull_request_reviews") or {}
        review |= (
            approvals.get("required_approving_review_count", 0) >= 1
            and approvals.get("dismiss_stale_reviews") is True
            and (classic.get("required_conversation_resolution") or {}).get("enabled") is True
        )
    require(strict and review and CI_JOBS <= contexts, "ROUTINE_STRICT_BASE_REQUIRED")


def _ci(reader, scope, number, branch, code, *, merged=None):
    sha = merged or code.head_sha
    trigger = "push" if merged else "pull_request"
    runs = reader._get(
        f"/actions/workflows/{scope.workflow_id}/runs",
        params={"head_sha": sha, "event": trigger, "per_page": 100},
    )
    require(0 < runs["total_count"] == len(runs["workflow_runs"]) <= 100)
    run = max(runs["workflow_runs"], key=lambda r: r["id"])
    require(
        run["path"] == ".github/workflows/ci.yml"
        and run["workflow_id"] == scope.workflow_id
        and run["event"] == trigger
        and run["head_branch"] == branch
        and type(run["run_attempt"]) is int
        and run["run_attempt"] > 0
        and run["repository"]["id"] == run["head_repository"]["id"] == reader.target.repository_id
        and run["head_sha"] == sha
        and (
            merged is not None
            or (
                len(run["pull_requests"]) == 1
                and run["pull_requests"][0]["number"] == number
                and run["pull_requests"][0]["base"]["sha"] == code.base_sha
                and run["pull_requests"][0]["head"]["sha"] == code.head_sha
            )
        )
        and run["status"] == "completed"
        and run["conclusion"] == "success",
        "ROUTINE_EXACT_CI_REQUIRED",
    )
    checks = [
        item for item in reader.checks(sha) if item["check_suite"]["id"] == run["check_suite_id"]
    ]
    require(
        len(checks) == len(CI_JOBS)
        and {item["name"] for item in checks} == CI_JOBS
        and all(
            item["app"]["id"] == ACTIONS
            and item["status"] == "completed"
            and item["head_sha"] == sha
            and item["conclusion"] == "success"
            for item in checks
        ),
        "ROUTINE_EXACT_CI_REQUIRED",
    )
    return run["id"], run["run_attempt"]


def _reviews(reader, scope, number, code, risk):
    return confirmed_reviews(reader.target, scope, number, code, risk, reader.reviews(number))


def confirmed_reviews(target, scope, number, code, risk, reviews):
    """Offline check of the exact approvals selected from one remote response."""
    first = target.reviewer_app
    require(first is not None, "ROUTINE_AUTOMATED_REVIEW_REQUIRED")
    apps = [first]
    if risk == Risk.MODERATE:
        second = scope.second_reviewer
        require(
            second is not None
            and second.app_id != first.app_id
            and second.installation_id != first.installation_id
            and second.bot_id != first.bot_id
            and second.slug != first.slug
            and second.public_key().public_numbers() != first.public_key().public_numbers(),
            "ROUTINE_SECOND_REVIEW_REQUIRED",
        )
        apps.append(second)
    confirmed = []
    for app in apps:
        require(app.bot_id not in (*scope.publisher_ids, scope.integrator_id))
        matches = [
            item
            for item in reviews
            if item["user"]["id"] == app.bot_id and item["state"] not in {"PENDING", "COMMENTED"}
        ]
        require(matches, "ROUTINE_AUTOMATED_REVIEW_REQUIRED")
        latest = max(matches, key=lambda item: item["id"])
        require(
            app.confirms(target, number, code.base_sha, code.head_sha, latest),
            "ROUTINE_AUTOMATED_REVIEW_REQUIRED",
        )
        confirmed.append(latest["id"])
    return confirmed


class RoutineIntegrator:
    """One externally triggered step with protected validation and durable effect claims."""

    def __init__(self, reader, scope):
        self.reader = reader
        self.scope = scope

    def _current(self, number, branch, code):
        reader = self.reader
        target = reader.target
        require(
            target.base_branch == "main"
            and re.fullmatch(r"codex/jarvis-[a-f0-9]{32}", branch)
            and target.branch(branch) == branch
            and code.repository_identity == f"github.com/{target.owner}/{target.name}".lower()
            and self.scope.integrator_id not in self.scope.publisher_ids
            and reader._request("GET", "/user")["id"] == self.scope.integrator_id
        )
        repo = reader.repository()
        require(
            repo["permissions"]["admin"] is False
            and repo["permissions"]["push"] is True
            and repo["delete_branch_on_merge"] is False
            and repo["allow_merge_commit"] is True
        )
        current = reader.base_details()
        pr = reader.pull_request(number)
        require(
            current["protected"] is True
            and current["sha"] == code.base_sha
            and pr["number"] == number
            and isinstance(pr["node_id"], str)
            and bool(pr["node_id"])
            and pr["user"]["id"] in self.scope.publisher_ids
            and pr["head"]["repo"]["id"] == pr["base"]["repo"]["id"] == target.repository_id
            and pr["head"]["ref"] == branch
            and pr["head"]["sha"] == code.head_sha
            and pr["base"]["ref"] == target.base_branch
            and pr["base"]["sha"] == code.base_sha
            and pr["state"] == "open"
            and pr["merged"] is False,
            "ROUTINE_REVISION_CHANGED",
        )
        return pr

    def advance(self, number, branch, code, *, revalidate, claim):
        try:
            return self._advance(number, branch, code, revalidate, claim)
        except (
            AttributeError,
            TypeError,
            KeyError,
            ValueError,
            SyntaxError,
            RecursionError,
            IndexError,
        ):
            raise DomainError(
                "ROUTINE_EVIDENCE_INVALID", "Incomplete release evidence.", 409
            ) from None

    def _advance(self, number, branch, code, revalidate, claim):
        reader, scope = self.reader, self.scope
        require(revalidate() == code)
        pr = self._current(number, branch, code)
        _, tree, risk = _changes(reader, code, scope.allowed_paths)
        parents = [code.base_sha, code.head_sha]
        require(_tree(reader, pr["merge_commit_sha"], parents) == tree)

        def gates():
            observed = collect(
                reader,
                number,
                code.base_sha,
                publisher_ids=(*scope.publisher_ids, scope.integrator_id),
            )
            require(observed.head_sha == code.head_sha and observed.draft == pr["draft"])
            blockers = set(assess(observed).blockers)
            if pr["draft"]:
                blockers -= {
                    "pr_is_draft",
                    "independent_review_missing",
                    "merge_policy_unconfirmed",
                }
            require(not blockers, "ROUTINE_PR_NOT_READY")
            return _ci(reader, scope, number, branch, code)

        run, attempt = gates()
        evidence = dict(
            pr=number,
            node_id=pr["node_id"],
            repository_id=reader.target.repository_id,
            integrator_id=scope.integrator_id,
            base=code.base_sha,
            head=code.head_sha,
            tree=tree,
            workflow_run=run,
            attempt=attempt,
            risk=risk.value,
        )
        if pr["draft"]:
            require(pr["mergeable_state"] == "draft" and revalidate() == code)
            _strict(reader)
            require(gates() == (run, attempt), "ROUTINE_CHECKS_CHANGED")
            final = self._current(number, branch, code)
            require(final == pr and _tree(reader, final["merge_commit_sha"], parents) == tree)
            request_id = claim("ready", evidence)
            require(isinstance(request_id, str) and request_id, "ROUTINE_READINESS_REQUIRED")
            response = reader._request(
                "POST",
                "/graphql",
                before_send=lambda: claim("ready", evidence, before_send=True),
                body={
                    "query": "mutation($id: ID!, $request: String!) { markPullRequestReadyForReview(input:{pullRequestId:$id, clientMutationId:$request}) { clientMutationId pullRequest { id number isDraft headRefOid baseRefOid } } }",
                    "variables": {"id": pr["node_id"], "request": request_id},
                },
            )
            require(
                not response.get("errors")
                and response["data"]["markPullRequestReadyForReview"]["clientMutationId"]
                == request_id
                and response["data"]["markPullRequestReadyForReview"]["pullRequest"]["isDraft"]
                is False
                and response["data"]["markPullRequestReadyForReview"]["pullRequest"]
                == {
                    "id": pr["node_id"],
                    "number": number,
                    "isDraft": False,
                    "headRefOid": code.head_sha,
                    "baseRefOid": code.base_sha,
                }
            )
            claim("ready_confirmed", {**evidence, "ready_claim_id": request_id})
            return Result("ready_for_review", tree, risk)
        _strict(reader)
        evidence["review_ids"] = _reviews(reader, scope, number, code, risk)
        require(revalidate() == code)
        _strict(reader)
        require(gates() == (run, attempt), "ROUTINE_CHECKS_CHANGED")
        reviews = reader.reviews(number)
        require(
            confirmed_reviews(reader.target, scope, number, code, risk, reviews)
            == evidence["review_ids"],
            "ROUTINE_REVIEWS_CHANGED",
        )
        final = self._current(number, branch, code)
        require(
            final["mergeable_state"] == "clean"
            and final["mergeable"] is True
            and final["draft"] is False
            and final["node_id"] == evidence["node_id"]
            and final["merge_commit_sha"] == pr["merge_commit_sha"]
        )
        require(
            claim("merge", evidence, reviews=reviews) == readiness_identity(evidence),
            "ROUTINE_READINESS_REQUIRED",
        )
        target = reader.target
        result = reader._request(
            "PUT",
            f"/repos/{target.owner}/{target.name}/pulls/{number}/merge",
            before_send=lambda: claim("merge", evidence, reviews=reviews, before_send=True),
            body={"sha": code.head_sha, "merge_method": "merge"},
        )
        require(result["merged"] is True)
        commit = _sha(result["sha"])
        merged = reader.pull_request(number)
        require(
            merged["merged"] is True
            and merged["merged_by"]["id"] == scope.integrator_id
            and merged["merge_commit_sha"] == commit
            and merged["head"]["sha"] == code.head_sha
            and reader.base_ref() == commit
            and _tree(reader, commit, parents) == tree,
            "ROUTINE_POST_MERGE_MISMATCH",
        )
        return Result("merged", tree, risk, commit)

    def validate_release(self, evidence, branch, code, result):
        """Read-only, after the ordinary merge. Require the exact push suite on main."""
        try:
            current = self.reader.base_details()
            require(
                result.state == "merged"
                and result.commit
                and current["protected"] is True
                and current["sha"] == result.commit
                and self.reader.target.base_branch == "main"
                and evidence["base"] == code.base_sha
                and evidence["head"] == code.head_sha
                and self.reconcile(evidence, branch) == result,
                "ROUTINE_POST_MERGE_MISMATCH",
            )
            _, tree, risk = _changes(self.reader, code, self.scope.allowed_paths)
            require(tree == result.tree and risk == result.risk)
            require(
                _reviews(self.reader, self.scope, evidence["pr"], code, risk)
                == evidence["review_ids"]
            )
            return _ci(self.reader, self.scope, None, "main", code, merged=result.commit)
        except (
            AttributeError,
            IndexError,
            ValueError,
            KeyError,
            TypeError,
            RecursionError,
            SyntaxError,
        ):
            raise DomainError(
                "ROUTINE_RELEASE_INVALID", "Incomplete merged release.", 409
            ) from None

    def reconcile(self, evidence, branch):
        """Resolve an ambiguous write by reading. Never retry the merge here."""
        try:
            reader = self.reader
            reader.repository()
            current = reader.pull_request(evidence["pr"])
            commit = _sha(current["merge_commit_sha"])
            risk = Risk(evidence["risk"])
            require(
                risk == Risk.LOW
                and current["merged"] is True
                and current["merged_by"]["id"] == self.scope.integrator_id
                and current["number"] == evidence["pr"]
                and current["node_id"] == evidence["node_id"]
                and evidence["integrator_id"] == self.scope.integrator_id
                and evidence["repository_id"] == reader.target.repository_id
                and current["head"]["ref"] == branch
                and current["head"]["sha"] == evidence["head"]
                and current["base"]["ref"] == reader.target.base_branch
                and current["base"]["repo"]["id"] == reader.target.repository_id
                and current["head"]["repo"]["id"] == reader.target.repository_id
                and reader.base_ref() == commit
                and _tree(reader, commit, [evidence["base"], evidence["head"]]) == evidence["tree"],
                "ROUTINE_POST_MERGE_MISMATCH",
            )
            return Result("merged", evidence["tree"], risk, commit)
        except (TypeError, ValueError, KeyError, AttributeError):
            raise DomainError(
                "ROUTINE_RECONCILIATION_REQUIRED", "Unsettled merge claim.", 409
            ) from None
