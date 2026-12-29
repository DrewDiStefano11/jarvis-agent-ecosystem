"""Protected integrator. Never mount these effects on a runtime or publisher route."""

import base64
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha1, sha256

from app.core.errors import DomainError
from app.github_publication.collector import collect
from app.github_publication.readiness import assess
from app.github_publication.reviewer_app import ReviewerApp
from app.github_publication.validation_consumer import require_guard
from app.models.development_validation import FileChange
from app.routine_changes import Change, Risk, classify, routine_path
from app.routine_merge_authority import (
    GOVERNANCE_CHECK,
    REVIEW_CHECK,
    GovernanceSubject,
    MergeAppPins,
    OwnerAcceptance,
    PreparedCheck,
    RuleRecheck,
    check_payload,
    owner_acceptance_check,
    verify_canary_check_acceptance,
    verify_rules,
)
from app.self_build.policy import digest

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
    automatic: MergeAppPins | None = None


@dataclass(frozen=True)
class ClaimRecheck:
    """Check retained claim evidence, then use a separate local authority veto.

    The veto must not start another review-proof or GitHub read. It uses the
    native controller's current scope, stop and isolation checks.
    """

    evidence: Callable[[], None]
    veto: Callable[[], None]

    def __call__(self):
        return self.evidence()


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


def governance_subject(reader, number):
    """Read the exact prospective tree for the independently installed check producer."""
    return _governance_candidate(reader, number)[0]


def _no_auto_merge(repository, pull):
    # A successful check must not trigger an unrelated pending merge.
    # Read-only App responses can omit the administrative repository flag.
    # Require explicit absence of a pending merge on the actual pull.
    require(
        repository.get("allow_auto_merge", False) is False
        and "auto_merge" in pull
        and pull["auto_merge"] is None,
        "ROUTINE_REVISION_CHANGED",
    )


def _governance_candidate(reader, number):
    repository = reader.repository()
    pr = reader.pull_request(number)
    _no_auto_merge(repository, pr)
    require(
        reader.target.base_branch == "main"
        and pr["number"] == number
        and pr["state"] == "open"
        and pr["draft"] is False
        and pr["merged"] is False
        and pr["head"]["repo"]["id"] == pr["base"]["repo"]["id"] == reader.target.repository_id
        and pr["base"]["ref"] == "main"
        and pr["base"]["sha"] == reader.base_ref(),
        "ROUTINE_GOVERNANCE_CHECK_REQUIRED",
    )
    base, head = _sha(pr["base"]["sha"]), _sha(pr["head"]["sha"])
    preview = _sha(pr["merge_commit_sha"])
    subject = GovernanceSubject(
        repository_id=reader.target.repository_id,
        pr=number,
        destination="refs/heads/main",
        base=base,
        head=head,
        merge_commit=preview,
        tree=_tree(reader, preview, [base, head]),
    )
    return subject, pr


def _prepared(
    target,
    app_id,
    payload,
    review_proofs=(),
    *,
    evidence,
    identity,
    approval=None,
    revoked=None,
    final_guard=None,
    validation_times=(),
):
    # Freeze the reviewed decision's clocks and owner grant. A second
    # preparation cannot substitute a fresh grant for an expired one.
    original_proofs = tuple(review_proofs)
    final_proofs = []
    revisions = _proof_revisions(original_proofs)

    def refresh():
        # Keep original times immutable. A fresh proof cannot extend an
        # earlier decision, and the final proof must also survive local reads.
        evidence(final_proofs)

    validated = tuple(validation_times)
    window = None if approval is None else (approval.issued_at, approval.expires_at)
    binding = (
        None
        if approval is None
        else digest(approval.model_dump(mode="json", exclude={"signature"}))
    )

    def require_active():
        if binding is not None:
            require(
                callable(revoked) and revoked(binding) is False, "ROUTINE_OWNER_ACCEPTANCE_REQUIRED"
            )

    def check_authority():
        require_active()
        if final_guard is not None:
            require_guard(final_guard, "ROUTINE_AUTHORITY_CHANGED")
        require(_proof_revisions(original_proofs) == revisions, "ROUTINE_AUTOMATED_REVIEW_REQUIRED")

    def check_clocks():
        if original_proofs:
            _require_fresh_reviews(tuple(p.issued_at for p in (*original_proofs, *final_proofs)))
        now = datetime.now(UTC)
        if window is not None:
            require(window[0] <= now < window[1], "ROUTINE_OWNER_ACCEPTANCE_REQUIRED")
        if validated:
            require(
                all(timedelta(0) <= now - finished <= timedelta(hours=1) for finished in validated),
                "ROUTINE_VALIDATION_EXPIRED",
            )

    def recheck():
        # Read the pinned proof again after issuer, evidence and owner
        # lookups. Both preparations must pass a final clock-only check.
        if original_proofs:
            _require_current_reviews((*original_proofs, *final_proofs))
            # A canary disposition needs both the exact proof and the
            # original owner's live veto after that final file read.
            require_active()
        check_clocks()

    recheck()
    if original_proofs and final_guard is not None:
        # The initial preparation can itself outlive native authority.
        check_authority()
        require_active()
        check_clocks()
    return PreparedCheck(
        target,
        app_id,
        payload,
        (binding, validated, identity),
        refresh,
        check_authority,
        recheck,
        require_active,
        check_clocks,
    )


def prepare_owner_check(reader, number, approval, owner_key, *, revoked, governance_app_id):
    """Protected check producer for changes outside automatic integration scope."""
    subject, pr = _governance_candidate(reader, number)
    branch, publisher = pr["head"]["ref"], pr["user"]["id"]

    def refresh(_):
        current, pull = _governance_candidate(reader, number)
        require(
            current == subject
            and pull["head"]["ref"] == branch
            and pull["user"]["id"] == publisher,
            "ROUTINE_REVISION_CHANGED",
        )

    payload = owner_acceptance_check(
        approval, owner_key, subject, now=datetime.now(UTC), revoked=revoked
    )
    return _prepared(
        reader.target,
        governance_app_id,
        payload,
        evidence=refresh,
        identity=(branch, publisher),
        approval=OwnerAcceptance.model_validate(approval),
        revoked=revoked,
    )


def _canary_check_pins(scope, subject, acceptance, owner_key, revoked):
    require(scope.automatic is None, "ROUTINE_OWNER_ACCEPTANCE_REQUIRED")
    pins = verify_canary_check_acceptance(
        acceptance, owner_key, subject, now=datetime.now(UTC), revoked=revoked
    )
    require(
        pins.integrator_bot_id == scope.integrator_id
        and len({ACTIONS, pins.app_id, pins.governance_app_id, pins.review_app_id}) == 4,
        "ROUTINE_OWNER_ACCEPTANCE_REQUIRED",
    )
    return pins


def prepare_canary_routine_check(
    reader,
    scope,
    subject,
    code,
    acceptance,
    owner_key,
    *,
    revoked,
    final_guard=None,
    validation_times=(),
    expected_branch=None,
):
    pins = _canary_check_pins(scope, subject, acceptance, owner_key, revoked)
    payload, review_proofs, refresh, identity = _prepare_routine_check(
        reader, scope, subject, code, pins, expected_branch
    )
    require(_canary_check_pins(scope, subject, acceptance, owner_key, revoked) == pins)
    if final_guard is not None:
        require_guard(final_guard, "ROUTINE_AUTHORITY_CHANGED")
    return _prepared(
        reader.target,
        pins.governance_app_id,
        payload,
        review_proofs,
        evidence=refresh,
        identity=identity,
        approval=pins,
        revoked=revoked,
        final_guard=final_guard,
        validation_times=validation_times,
    )


def prepare_routine_check(
    reader, scope, subject, code, *, final_guard=None, validation_times=(), expected_branch=None
):
    """Independently reconstruct the low-risk path, checks and review on the check host."""
    pins = scope.automatic
    require(pins is not None, "ROUTINE_GOVERNANCE_CHECK_REQUIRED")
    payload, review_proofs, refresh, identity = _prepare_routine_check(
        reader, scope, subject, code, pins, expected_branch
    )
    if final_guard is not None:
        require_guard(final_guard, "ROUTINE_AUTHORITY_CHANGED")
    return _prepared(
        reader.target,
        pins.governance_app_id,
        payload,
        review_proofs,
        evidence=refresh,
        identity=identity,
        final_guard=final_guard,
        validation_times=validation_times,
    )


def _prepare_routine_check(reader, scope, subject, code, pins, expected_branch):
    current, pr = _governance_candidate(reader, subject.pr)
    branch, publisher = pr["head"]["ref"], pr["user"]["id"]
    require(
        subject == current
        and (expected_branch is None or branch == expected_branch)
        and subject.base == code.base_sha
        and subject.head == code.head_sha
        and code.repository_identity
        == f"github.com/{reader.target.owner}/{reader.target.name}".lower()
        and publisher in scope.publisher_ids
        and publisher != scope.integrator_id
        and reader.target.branch(branch) == branch
        and re.fullmatch(r"codex/jarvis-[a-f0-9]{32}", branch),
        "ROUTINE_GOVERNANCE_CHECK_REQUIRED",
    )
    _, tree, risk = _changes(reader, code, scope.allowed_paths)
    require(risk == Risk.LOW and tree == subject.tree, "ROUTINE_GOVERNANCE_CHECK_REQUIRED")
    run = _ci(reader, scope, subject.pr, branch, code)
    review_proofs = []
    review_ids = _reviews(reader, scope, subject.pr, code, risk, review_proofs=review_proofs)
    review_check = None
    if pins.review_app_id is not None:
        review_check = _review_check(reader, pins, subject, review_ids[0])
    # Paginated check reads may span a rerun, a dismissal or a retarget.
    # Reuse these same checks after the final installation wait.
    target = reader.target

    def refresh(proofs):
        require(_ci(reader, scope, subject.pr, branch, code) == run, "ROUTINE_CHECKS_CHANGED")
        if review_check is not None:
            require(
                _review_check(reader, pins, subject, review_ids[0]) == review_check,
                "ROUTINE_AUTOMATED_REVIEW_REQUIRED",
            )
        require(
            _reviews(reader, scope, subject.pr, code, risk, review_proofs=proofs) == review_ids,
            "ROUTINE_REVIEWS_CHANGED",
        )
        final, pull = _governance_candidate(reader, subject.pr)
        require(
            reader.target == target
            and final == subject
            and pull["head"]["ref"] == branch
            and pull["user"]["id"] == publisher,
            "ROUTINE_REVISION_CHANGED",
        )

    refresh(review_proofs)
    identity = (branch, publisher, run, tuple(review_ids), review_check)
    return check_payload(subject, "routine-low"), review_proofs, refresh, identity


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


def _strict(
    reader,
    *,
    automatic=None,
    readback=None,
    production_destination_proof=None,
    owner_key=None,
    owner_acceptance_revoked=None,
    boundary_guards=None,
):
    # Effective rules describe what applies to the branch, but omit who may
    # bypass them. Accept only rulesets whose explicit exemption list is empty.
    base = reader.base_details()
    require(
        base["protected"] is True and base["classic_disabled"] is True,
        "ROUTINE_PROTECTION_UNVERIFIED",
    )
    if automatic is not None:
        proof = (
            production_destination_proof()
            if callable(production_destination_proof)
            else production_destination_proof
        )
        rules, protection_digest = verify_rules(
            reader,
            automatic,
            readback(),
            datetime.now(UTC),
            production_destination_proof=proof,
            owner_key=owner_key,
            owner_acceptance_revoked=owner_acceptance_revoked,
            boundary_guards=boundary_guards,
        )
    else:
        rules, protection_digest = reader.rules(), None
    sources = {rule["ruleset_id"] for rule in rules}
    require(sources and len(sources) <= 32, "ROUTINE_PROTECTION_UNVERIFIED")
    for source in [] if automatic is not None else sorted(sources):
        require(type(source) is int and source > 0, "ROUTINE_PROTECTION_UNVERIFIED")
        policy = reader.ruleset(source)
        require(
            policy["id"] == source
            and policy["target"] == "branch"
            and policy["enforcement"] == "active"
            and policy.get("bypass_actors") == [],
            "ROUTINE_PROTECTION_UNVERIFIED",
        )
    verify_main_rules(
        rules,
        governance_app_id=automatic.governance_app_id if automatic else None,
        review_app_id=automatic.review_app_id if automatic else None,
        actor_ruleset_id=automatic.main_actor_ruleset_id if automatic else None,
    )
    return protection_digest


def verify_main_rules(rules, *, governance_app_id, review_app_id=None, actor_ruleset_id=None):
    contexts = set()
    strict = False
    review = False
    governance = False
    app_review = False
    if review_app_id is not None:
        require(
            governance_app_id is not None and review_app_id not in {ACTIONS, governance_app_id},
            "ROUTINE_AUTOMATED_REVIEW_REQUIRED",
        )
    for rule in rules:
        params = rule.get("parameters") or {}
        if rule["type"] == "required_status_checks":
            strict |= params.get("strict_required_status_checks_policy") is True
            for item in params["required_status_checks"]:
                source = item.get("integration_id")
                if item["context"] in CI_JOBS:
                    require(
                        type(source) is int and source == ACTIONS, "ROUTINE_STRICT_BASE_REQUIRED"
                    )
                    contexts.add(item["context"])
                if governance_app_id is not None and item["context"] == GOVERNANCE_CHECK:
                    require(
                        type(source) is int and source == governance_app_id,
                        "ROUTINE_GOVERNANCE_CHECK_REQUIRED",
                    )
                    governance = True
                if review_app_id is not None and item["context"] == REVIEW_CHECK:
                    require(
                        type(source) is int and source == review_app_id,
                        "ROUTINE_AUTOMATED_REVIEW_REQUIRED",
                    )
                    app_review = True
        if rule["type"] == "pull_request":
            count = params.get("required_approving_review_count")
            review |= (
                type(count) is int
                and (
                    count >= 1
                    or (
                        count == 0
                        and review_app_id is not None
                        and actor_ruleset_id is not None
                        and params.get("allowed_merge_methods") == ["merge"]
                        and [r["ruleset_id"] for r in rules if r["type"] == "update"]
                        == [actor_ruleset_id]
                    )
                )
                and params.get("dismiss_stale_reviews_on_push") is True
                and params.get("required_review_thread_resolution") is True
            )
    require(strict and review and CI_JOBS <= contexts, "ROUTINE_STRICT_BASE_REQUIRED")
    if review_app_id is not None:
        require(app_review, "ROUTINE_AUTOMATED_REVIEW_REQUIRED")
    if governance_app_id is not None:
        require(governance, "ROUTINE_GOVERNANCE_CHECK_REQUIRED")
        require(
            {"deletion", "non_fast_forward"} <= {rule["type"] for rule in rules},
            "ROUTINE_STRICT_BASE_REQUIRED",
        )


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


def _reviews(reader, scope, number, code, risk, *, review_proofs=None):
    return confirmed_reviews(
        reader.target,
        scope,
        number,
        code,
        risk,
        reader.reviews(number),
        review_proofs=review_proofs,
    )


def _latest_decisive_review(app, reviews):
    # IDs are allocated before a pending review is submitted. Only an
    # unambiguous, timezone-aware submission order can supersede a decision.
    decisions = {}
    for item in reviews:
        if item["user"]["id"] != app.bot_id or item["state"] in {"PENDING", "COMMENTED"}:
            continue
        try:
            submitted = datetime.fromisoformat(item["submitted_at"])
        except (TypeError, ValueError, KeyError):
            raise DomainError(
                "ROUTINE_REVIEWS_CHANGED", "Invalid review submission time.", 409
            ) from None
        require(
            submitted.tzinfo is not None and submitted not in decisions, "ROUTINE_REVIEWS_CHANGED"
        )
        decisions[submitted] = item
    return decisions[max(decisions)] if decisions else None


def _require_fresh_reviews(issued_times):
    now = time.time()
    require(
        issued_times and all(0 <= now - stamp <= 60 for stamp in issued_times),
        "ROUTINE_AUTOMATED_REVIEW_REQUIRED",
    )


def _proof_revisions(proofs):
    # An additional local withdrawal signal across a database wait. Never
    # accept on stat alone. The caller must also reopen and verify the full
    # signed bytes, and the protected writer must replace proofs atomically.
    try:
        revisions = {}
        for proof in set(proofs):
            stat = proof.path.stat()
            revisions[proof] = (
                stat.st_dev,
                stat.st_ino,
                stat.st_size,
                stat.st_mtime_ns,
                stat.st_ctime_ns,
                stat.st_nlink,
            )
        return revisions
    except OSError:
        raise DomainError(
            "ROUTINE_AUTOMATED_REVIEW_REQUIRED", "Review proof unavailable.", 409
        ) from None


def _require_current_reviews(review_proofs):
    # One bounded local read per distinct verified proof. Never substitute
    # a new file or use its later timestamp to extend an earlier decision.
    proofs = set(review_proofs)
    require(proofs and all(item.current() for item in proofs), "ROUTINE_AUTOMATED_REVIEW_REQUIRED")
    _require_fresh_reviews(tuple(item.issued_at for item in proofs))


def _confirmed_review(app, target, number, base, head, reviews, review_proofs):
    latest = _latest_decisive_review(app, reviews)
    require(
        latest is not None
        and app.confirms(target, number, base, head, latest, review_proofs=review_proofs),
        "ROUTINE_AUTOMATED_REVIEW_REQUIRED",
    )
    return latest["id"]


def prepare_independent_review_check(reader, scope, number):
    """Produce the independent App check only from an exact, signed review."""
    return _prepare_review_check(reader, scope, number, scope.automatic)


def prepare_canary_independent_review_check(
    reader, scope, number, acceptance, owner_key, *, revoked
):
    subject = governance_subject(reader, number)
    pins = _canary_check_pins(scope, subject, acceptance, owner_key, revoked)
    payload = _prepare_review_check(reader, scope, number, pins, approval=pins, revoked=revoked)
    require(_canary_check_pins(scope, subject, acceptance, owner_key, revoked) == pins)
    payload.recheck()
    return payload


def _prepare_review_check(reader, scope, number, pins, *, approval=None, revoked=None):
    review_proofs = []
    subject, pr = _governance_candidate(reader, number)
    require(
        approval is None or approval.subject == subject,
        "ROUTINE_OWNER_ACCEPTANCE_REQUIRED",
    )
    reviewer = reader.target.reviewer_app
    publisher, branch = pr["user"]["id"], pr["head"]["ref"]
    require(
        pins is not None
        and reviewer is not None
        and reviewer.app_id == pins.review_app_id
        and reviewer.app_id not in {ACTIONS, pins.governance_app_id, pins.app_id}
        and reviewer.bot_id not in (*scope.publisher_ids, scope.integrator_id, publisher),
        "ROUTINE_AUTOMATED_REVIEW_REQUIRED",
    )

    def selected_review(proofs):
        return _confirmed_review(
            reviewer,
            reader.target,
            number,
            subject.base,
            subject.head,
            reader.reviews(number),
            proofs,
        )

    review_id = selected_review(review_proofs)
    payload = check_payload(subject, f"independent-review-{review_id}", name=REVIEW_CHECK)

    def refresh(proofs):
        require(
            not _bound_review_checks(reader, pins.review_app_id, payload),
            "ROUTINE_AUTOMATED_REVIEW_CHECK_ALREADY_RECORDED",
        )
        # The check history can span multiple pages. Verify the decisive
        # review and prospective merge after those reads, including at send.
        require(selected_review(proofs) == review_id, "ROUTINE_REVIEWS_CHANGED")
        current, pull = _governance_candidate(reader, number)
        require(
            current == subject
            and reader.target.reviewer_app == reviewer
            and pull["user"]["id"] == publisher
            and pull["head"]["ref"] == branch,
            "ROUTINE_AUTOMATED_REVIEW_REQUIRED",
        )

    refresh(review_proofs)
    return _prepared(
        reader.target,
        pins.review_app_id,
        payload,
        review_proofs,
        identity=(branch, publisher, review_id),
        evidence=refresh,
        approval=approval,
        revoked=revoked,
    )


def _bound_review_checks(reader, app_id, payload):
    return [
        check
        for check in reader.checks(payload["head_sha"], include_history=True)
        if check["name"] == REVIEW_CHECK
        and check["app"]["id"] == app_id
        and check.get("external_id") == payload["external_id"]
        and check.get("head_sha") == payload["head_sha"]
    ]


def reconcile_independent_review_check(
    reader, scope, subject, review_id, check_id, *, installation_guard
):
    """Withdraw a recorded exact check from the protected reviewer host."""
    return _reconcile_review_check(
        reader, scope.automatic, subject, review_id, check_id, installation_guard
    )


def reconcile_canary_independent_review_check(
    reader,
    scope,
    subject,
    review_id,
    check_id,
    acceptance,
    owner_key,
    *,
    revoked,
    installation_guard,
):
    pins = _canary_check_pins(scope, subject, acceptance, owner_key, revoked)

    def veto():
        require(_canary_check_pins(scope, subject, acceptance, owner_key, revoked) == pins)

    def current():
        require(callable(installation_guard) and installation_guard() is None)
        veto()

    return _reconcile_review_check(
        reader, pins, subject, review_id, check_id, current, final_veto=veto
    )


def _reconcile_review_check(
    reader, pins, subject, review_id, check_id, installation_guard, *, final_veto=None
):
    require(callable(installation_guard) and installation_guard() is None)
    app = reader.target.reviewer_app
    require(
        pins is not None
        and app is not None
        and app.app_id == pins.review_app_id
        and subject.repository_id == reader.target.repository_id
        and type(review_id) is int
        and review_id > 0
        and type(check_id) is int
        and check_id > 0,
        "ROUTINE_AUTOMATED_REVIEW_REQUIRED",
    )
    expected = check_payload(subject, f"independent-review-{review_id}", name=REVIEW_CHECK)
    checks = _bound_review_checks(reader, app.app_id, expected)
    require(
        any(check.get("id") == check_id for check in checks), "ROUTINE_AUTOMATED_REVIEW_REQUIRED"
    )

    def withdrawn():
        require(installation_guard() is None)
        pull = reader.pull_request(subject.pr)
        base, head = pull["base"], pull["head"]
        require(pull["number"] == subject.pr and base["repo"]["id"] == subject.repository_id)
        if (
            pull["state"] == "closed"
            or pull["draft"] is True
            or base["ref"] != "main"
            or base["sha"] != subject.base
            or pull["merge_commit_sha"] != subject.merge_commit
            or head["sha"] != subject.head
            or (head.get("repo") or {}).get("id") != subject.repository_id
        ):
            return True
        reviews = reader.reviews(subject.pr)
        original = [
            row for row in reviews if row["id"] == review_id and row["user"]["id"] == app.bot_id
        ]
        require(len(original) == 1 and original[0]["commit_id"] == subject.head)
        if original[0]["state"] == "DISMISSED":
            return True
        require(original[0]["state"] == "APPROVED", "ROUTINE_REVIEWS_CHANGED")
        latest = _latest_decisive_review(app, reviews)
        return latest is not None and latest["id"] != review_id

    eligible = [check for check in checks if check.get("conclusion") != "failure"]
    if not eligible or not withdrawn():
        return False

    def assert_withdrawn():
        require(withdrawn(), "ROUTINE_AUTOMATED_REVIEW_STILL_CURRENT")
        require(installation_guard() is None)

    for check in eligible:
        reader.invalidate_independent_review_check(
            check["id"], app.app_id, assert_withdrawn, expected=expected, final_veto=final_veto
        )
    return True


def _review_check(reader, pins, subject, review_id):
    app = reader.target.reviewer_app
    require(
        app is not None and app.app_id == pins.review_app_id,
        "ROUTINE_AUTOMATED_REVIEW_REQUIRED",
    )
    expected = check_payload(subject, f"independent-review-{review_id}", name=REVIEW_CHECK)
    checks = [
        item
        for item in reader.checks(subject.merge_commit)
        if item["name"] == REVIEW_CHECK and item["app"]["id"] == app.app_id
    ]
    require(
        len(checks) == 1
        and type(checks[0]["id"]) is int
        and checks[0]["id"] > 0
        and all(checks[0].get(key) == value for key, value in expected.items())
        and _bound_review_checks(reader, app.app_id, expected) == checks,
        "ROUTINE_AUTOMATED_REVIEW_REQUIRED",
    )
    return checks[0]["id"]


def confirmed_reviews(
    target, scope, number, code, risk, reviews, *, review_proofs=None, issued_times=None
):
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
    review_proofs = [] if review_proofs is None else review_proofs
    start = len(review_proofs)
    confirmed = []
    for app in apps:
        require(app.bot_id not in (*scope.publisher_ids, scope.integrator_id))
        confirmed.append(
            _confirmed_review(
                app, target, number, code.base_sha, code.head_sha, reviews, review_proofs
            )
        )
    _require_current_reviews(review_proofs)
    if issued_times is not None:
        issued_times.extend(p.issued_at for p in review_proofs[start:])
        _require_fresh_reviews(issued_times)
    return confirmed


class RoutineIntegrator:
    """One externally triggered step with protected validation and durable effect claims."""

    def __init__(
        self,
        reader,
        scope,
        *,
        readback=None,
        merge_transport=None,
        production_destination_proof=None,
        owner_key=None,
        owner_acceptance_revoked=None,
    ):
        self.reader = reader
        self.scope = scope
        self.readback = readback
        self.merge_transport = merge_transport
        self.production_destination_proof = production_destination_proof
        self.owner_key = owner_key
        self.owner_acceptance_revoked = owner_acceptance_revoked

    def strict(self, *, boundary_guards=None):
        return _strict(
            self.reader,
            automatic=self.scope.automatic,
            readback=self.readback,
            production_destination_proof=self.production_destination_proof,
            owner_key=self.owner_key,
            owner_acceptance_revoked=self.owner_acceptance_revoked,
            boundary_guards=boundary_guards,
        )

    def governance(self, number, code, tree, preview, review_id):
        subject = GovernanceSubject(
            repository_id=self.reader.target.repository_id,
            pr=number,
            destination="refs/heads/main",
            base=code.base_sha,
            head=code.head_sha,
            merge_commit=preview,
            tree=tree,
        )
        if self.scope.automatic.review_app_id is not None:
            _review_check(self.reader, self.scope.automatic, subject, review_id)
        checks = [
            item
            for item in self.reader.checks(preview)
            if item["name"] == GOVERNANCE_CHECK
            and item["app"]["id"] == self.scope.automatic.governance_app_id
        ]
        require(len(checks) == 1, "ROUTINE_GOVERNANCE_CHECK_REQUIRED")
        check = checks[0]
        require(
            type(check["id"]) is int
            and check["id"] > 0
            and check["head_sha"] == preview
            and check["external_id"] == subject.external_id("routine-low")
            and check["status"] == "completed"
            and check["conclusion"] == "success",
            "ROUTINE_GOVERNANCE_CHECK_REQUIRED",
        )
        return check["id"]

    def _current(self, number, branch, code):
        reader = self.reader
        target = reader.target
        require(
            target.base_branch == "main"
            and re.fullmatch(r"codex/jarvis-[a-f0-9]{32}", branch)
            and target.branch(branch) == branch
            and code.repository_identity == f"github.com/{target.owner}/{target.name}".lower()
            and self.scope.integrator_id not in self.scope.publisher_ids
            and (
                self.scope.automatic is not None
                or reader._request("GET", "/user")["id"] == self.scope.integrator_id
            )
        )
        repo = reader.repository()
        require(
            (
                self.scope.automatic is not None
                or (repo["permissions"]["admin"] is False and repo["permissions"]["push"] is True)
            )
            and repo["delete_branch_on_merge"] is False
            and repo["allow_merge_commit"] is True
        )
        current = reader.base_details()
        pr = reader.pull_request(number)
        _no_auto_merge(repo, pr)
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

    def advance(self, number, branch, code, *, revalidate, claim, validation_times=()):
        try:
            return self._advance(number, branch, code, revalidate, claim, tuple(validation_times))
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

    def _advance(self, number, branch, code, revalidate, claim, validation_times):
        reader, scope = self.reader, self.scope
        require(revalidate() == code)
        pr = self._current(number, branch, code)
        target, publisher = reader.target, pr["user"]["id"]
        preview, draft = pr["merge_commit_sha"], pr["draft"]
        _, tree, risk = _changes(reader, code, scope.allowed_paths)
        parents = [code.base_sha, code.head_sha]
        require(_tree(reader, pr["merge_commit_sha"], parents) == tree)

        def gates():
            observed = collect(
                reader,
                number,
                code.base_sha,
                publisher_ids=(*scope.publisher_ids, scope.integrator_id),
                actor_ruleset_id=scope.automatic.main_actor_ruleset_id if scope.automatic else None,
            )
            require(observed.head_sha == code.head_sha and observed.draft == draft)
            require(
                all(
                    item.context not in CI_JOBS or item.app_id == ACTIONS
                    for item in observed.required_checks
                ),
                "ROUTINE_STRICT_BASE_REQUIRED",
            )
            if scope.automatic is not None:
                # Only the enrolled pairs are evaluated on the prospective
                # merge commit. Refuse ambiguous sources on this read too.
                preview_apps = {GOVERNANCE_CHECK: scope.automatic.governance_app_id}
                if scope.automatic.review_app_id is not None:
                    preview_apps[REVIEW_CHECK] = scope.automatic.review_app_id
                require(
                    all(
                        check.context not in preview_apps
                        or preview_apps[check.context] == check.app_id
                        for check in observed.required_checks
                    ),
                    "ROUTINE_STRICT_BASE_REQUIRED",
                )
                observed = observed.model_copy(
                    update={
                        "required_checks": tuple(
                            check
                            for check in observed.required_checks
                            if (check.context, check.app_id) not in preview_apps.items()
                        )
                    }
                )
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
        guards = []
        claim_proofs = None

        def check_guards(local=None):
            # A protected claim may wait after policy readback. Recheck
            # all pinned withdrawals after that wait, then only clocks.
            checks = [guard() for guard in guards]
            if local is not None:
                require_guard(local, "ROUTINE_AUTHORITY_CHANGED")
            for check in checks:
                if type(check) is RuleRecheck:
                    require_guard(check.require_active, "ROUTINE_DESTINATION_UNVERIFIED")
            # The proof file can block after the initial owner veto. Check
            # the same pinned destination authority again at the effect
            # boundary. Only the final clock samples may follow this veto.
            if claim_proofs is not None:
                revisions = _proof_revisions(claim_proofs)
                _require_current_reviews(claim_proofs)
                if local is not None:
                    veto = local.veto if type(local) is ClaimRecheck else local
                    require_guard(veto, "ROUTINE_AUTHORITY_CHANGED")
                    require(
                        _proof_revisions(claim_proofs) == revisions,
                        "ROUTINE_AUTOMATED_REVIEW_REQUIRED",
                    )
                for check in checks:
                    if type(check) is RuleRecheck:
                        require_guard(check.require_active, "ROUTINE_DESTINATION_UNVERIFIED")
            for check in checks:
                clock = check.clocks if type(check) is RuleRecheck else check
                if clock is not None:
                    require(callable(clock) and clock() is None, "ROUTINE_AUTHORITY_CHANGED")

            if validation_times:
                now = datetime.now(UTC)
                require(
                    all(
                        timedelta(0) <= now - finished <= timedelta(hours=1)
                        for finished in validation_times
                    ),
                    "ROUTINE_VALIDATION_EXPIRED",
                )
            if claim_proofs is not None:
                _require_fresh_reviews(tuple(p.issued_at for p in claim_proofs))

        def current_candidate():
            current = self._current(number, branch, code)
            require(
                reader.target == target
                and current["user"]["id"] == publisher
                and current["node_id"] == evidence["node_id"]
                and current["merge_commit_sha"] == preview
                and current["draft"] is draft
                and current["mergeable_state"] == ("draft" if draft else "clean")
                and current["mergeable"] is True,
                "ROUTINE_REVISION_CHANGED",
            )
            return current

        if draft:
            require(pr["mergeable_state"] == "draft" and revalidate() == code)
            protection = self.strict(boundary_guards=guards)
            require(gates() == (run, attempt), "ROUTINE_CHECKS_CHANGED")
            final = current_candidate()
            require(final == pr and _tree(reader, final["merge_commit_sha"], parents) == tree)
            check_guards()
            request_id = claim("ready", evidence)
            check_guards()
            require(isinstance(request_id, str) and request_id, "ROUTINE_READINESS_REQUIRED")

            def before_ready():
                check_guards()
                local = claim("ready", evidence, before_send=True)
                check_guards()
                # GraphQL identifies a PR by node, not by head or destination.
                # Re-read both after any wait for the protected writer.
                require(
                    self.strict(boundary_guards=guards) == protection, "ROUTINE_PROTECTION_CHANGED"
                )
                require(gates() == (run, attempt), "ROUTINE_CHECKS_CHANGED")
                require(_tree(reader, preview, parents) == tree)
                current_candidate()
                check_guards(local)

            response = reader._request(
                "POST",
                "/graphql",
                before_send=before_ready,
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
        protection = self.strict(boundary_guards=guards)
        claim_proofs = []
        evidence["review_ids"] = _reviews(
            reader, scope, number, code, risk, review_proofs=claim_proofs
        )
        require(revalidate() == code)
        require(self.strict(boundary_guards=guards) == protection, "ROUTINE_PROTECTION_CHANGED")
        require(gates() == (run, attempt), "ROUTINE_CHECKS_CHANGED")
        reviews = reader.reviews(number)
        require(
            confirmed_reviews(
                reader.target, scope, number, code, risk, reviews, review_proofs=claim_proofs
            )
            == evidence["review_ids"],
            "ROUTINE_REVIEWS_CHANGED",
        )
        current_candidate()
        if scope.automatic is not None:
            require(callable(self.merge_transport), "ROUTINE_APP_TOKEN_REQUIRED")
            evidence["automatic"] = {
                "rules_sha256": protection,
                "governance_check_id": self.governance(
                    number, code, tree, preview, evidence["review_ids"][0]
                ),
                "app_id": scope.automatic.app_id,
                "installation_id": scope.automatic.installation_id,
                "canary_sha256": scope.automatic.canary_sha256,
            }
        check_guards()
        require(
            claim("merge", evidence, reviews=reviews) == readiness_identity(evidence),
            "ROUTINE_READINESS_REQUIRED",
        )
        check_guards()
        if scope.automatic is None:
            return Result("awaiting_protected_merge", tree, risk)

        def merge_evidence():
            require(gates() == (run, attempt), "ROUTINE_CHECKS_CHANGED")
            require(
                self.governance(number, code, tree, preview, evidence["review_ids"][0])
                == evidence["automatic"]["governance_check_id"],
                "ROUTINE_GOVERNANCE_CHECK_CHANGED",
            )
            require(self.strict(boundary_guards=guards) == protection, "ROUTINE_PROTECTION_CHANGED")
            current_candidate()
            current_reviews = reader.reviews(number)
            require(
                confirmed_reviews(
                    target, scope, number, code, risk, current_reviews, review_proofs=claim_proofs
                )
                == evidence["review_ids"],
                "ROUTINE_REVIEWS_CHANGED",
            )
            check_guards()
            return current_reviews

        def before_send():
            current_reviews = merge_evidence()
            local = claim("merge", evidence, reviews=current_reviews, before_send=True)
            check_guards()
            # Review responses are detached snapshots. A claim can wait behind
            # another writer. Never re-verify only the old response after it.
            merge_evidence()
            check_guards(local)

        response = self.merge_transport(number, code.head_sha, before_send)
        require(response["merged"] is True, "ROUTINE_MERGE_UNCONFIRMED")
        merged = self.reconcile(evidence, branch)
        require(merged.commit == response["sha"], "ROUTINE_POST_MERGE_MISMATCH")
        return merged

    def validate_release(self, evidence, branch, code, result, *, review_proofs=None):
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
            # The isolated status reader also verifies these exact proofs
            # after confirming revocation of its installation grant.
            require(review_proofs is None or (type(review_proofs) is list and not review_proofs))
            review_proofs = [] if review_proofs is None else review_proofs
            require(
                _reviews(
                    self.reader, self.scope, evidence["pr"], code, risk, review_proofs=review_proofs
                )
                == evidence["review_ids"]
            )
            run = _ci(self.reader, self.scope, None, "main", code, merged=result.commit)
            require(
                _reviews(
                    self.reader, self.scope, evidence["pr"], code, risk, review_proofs=review_proofs
                )
                == evidence["review_ids"],
                "ROUTINE_REVIEWS_CHANGED",
            )
            _require_current_reviews(review_proofs)
            return run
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
                and (
                    "automatic" not in evidence
                    or (
                        self.scope.automatic is not None
                        and current["merged_by"]["type"] == "Bot"
                        and current["merged_by"]["login"] == self.scope.automatic.slug + "[bot]"
                        and evidence["automatic"]["app_id"] == self.scope.automatic.app_id
                        and evidence["automatic"]["installation_id"]
                        == self.scope.automatic.installation_id
                        and evidence["automatic"]["canary_sha256"]
                        == self.scope.automatic.canary_sha256
                    )
                )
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
