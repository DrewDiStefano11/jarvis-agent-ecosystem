"""Installed-only authorities for a protected, destination-restricted GitHub merge."""

import json
import re
from collections.abc import Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal
from urllib.parse import quote

import httpx
import jwt
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from pydantic import Field, SecretStr, model_serializer

from app.core.errors import DomainError
from app.models.self_build import Commit, Contract, Digest
from app.self_build.policy import digest

PositiveID = Annotated[int, Field(strict=True, gt=0)]
PublicKey = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Signature = Annotated[str, Field(pattern=r"^[0-9a-f]{128}$")]
HOST = "https://api.github.com"
GOVERNANCE_CHECK = "jarvis/integration-authority"
REVIEW_CHECK = "jarvis/independent-review"
CANARY_CASES = frozenset(
    {
        "protected_main_merge",
        "retarget_denied_with_both_refs_unchanged",
        "missing_protection_evidence_denied",
        "required_check_denied",
        "required_review_denied",
        "high_risk_without_owner_acceptance_denied",
    }
)


class DeniedMerge(Contract):
    """Independent observer's authenticated PR-merge exchange and exact rule suite."""

    path: str = Field(max_length=300)
    method: Literal["PUT"]
    merge_method: Literal["merge"]
    pr: PositiveID
    head: Commit
    tree: Commit
    response_status: Literal[403, 405, 409, 422]
    request_id: str = Field(pattern=r"^[a-zA-Z0-9:-]{1,128}$")
    response_sha256: Digest
    suite_id: PositiveID
    suite_sha256: Digest


class WitnessedDenial(Contract):
    exchange: DeniedMerge
    signature: Signature


class CheckAppPins(Contract):
    """Protected enrollment for a single producer. No merge or publisher rights."""

    app_id: PositiveID
    installation_id: PositiveID
    bot_id: PositiveID
    owner_id: PositiveID
    slug: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,38}$")
    context: Literal["jarvis/integration-authority", "jarvis/independent-review"]

    def verify(self, target):
        reviewer = target.reviewer_app
        code = "ROUTINE_APP_INSTALLATION_CHANGED"
        _require(
            self.bot_id != self.owner_id
            and self.app_id != 15368
            and reviewer is not None
            and self.owner_id == reviewer.owner_id,
            code,
        )
        same = (
            self.app_id == reviewer.app_id,
            self.installation_id == reviewer.installation_id,
            self.slug == reviewer.slug,
            self.bot_id == reviewer.bot_id,
        )
        _require(all(same) if self.context == REVIEW_CHECK else not any(same), code)

    def permissions(self):
        permissions = {"checks": "write", "contents": "read", "pull_requests": "read"}
        permissions["actions" if self.context == GOVERNANCE_CHECK else "statuses"] = "read"
        return permissions


@dataclass(frozen=True, eq=False)
class PreparedCheck(Mapping):
    """Identity travels with the internal decision, outside GitHub's request body."""

    target: object
    app_id: int
    payload: dict

    def __getitem__(self, key):
        return self.payload[key]

    def __iter__(self):
        return iter(self.payload)

    def __len__(self):
        return len(self.payload)


class MergeAppPins(Contract):
    app_id: PositiveID
    installation_id: PositiveID
    bot_id: PositiveID
    owner_id: PositiveID
    slug: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,38}$")
    destination_ruleset_id: PositiveID
    destination_bypass_app_ids: tuple[PositiveID, ...] = Field(default=(), max_length=16)
    governance_app_id: PositiveID
    review_app_id: PositiveID | None = None
    main_actor_ruleset_id: PositiveID | None = None
    denial_witness_key: PublicKey | None = None
    rules_verifier_key: PublicKey
    canary_sha256: Digest

    @model_serializer(mode="wrap")
    def preserve_counted_review_scope(self, handler):
        value = handler(self)
        if self.review_app_id is None:
            value.pop("review_app_id", None)
        for field in ("main_actor_ruleset_id", "denial_witness_key"):
            if value.get(field) is None:
                value.pop(field, None)
        return value


class RulesetReadback(Contract):
    repository_id: PositiveID
    app_id: PositiveID
    installation_id: PositiveID
    canary_repository_id: PositiveID
    canary_sha256: Digest
    canary_cases: tuple[str, ...] = Field(max_length=len(CANARY_CASES))
    observed_at: datetime
    rulesets: tuple[dict, ...] = Field(min_length=2, max_length=32)
    review_app_id: PositiveID | None = None

    @model_serializer(mode="wrap")
    def preserve_counted_review_evidence(self, handler):
        value = handler(self)
        if self.review_app_id is None:
            value.pop("review_app_id", None)
        return value


class GitHubCanary(Contract):
    """Owner-enrolled observations from the disposable repository, never embedded fixtures."""

    repository_id: PositiveID
    app_id: PositiveID
    destination_ruleset_id: PositiveID
    pr: PositiveID
    approved_head: Commit
    denied_head: Commit
    denied_destination: str = Field(pattern=r"^refs/heads/[A-Za-z0-9._/-]+$", max_length=220)
    main_before_denial: Commit
    main_after_denial: Commit
    alternate_before_denial: Commit
    alternate_after_denial: Commit
    final_main: Commit
    merge_commit: Commit
    destination_witness: WitnessedDenial | None = None
    main_actor_ruleset_id: PositiveID | None = None
    non_integrator_witness: WitnessedDenial | None = None
    # GitHub request or rule-evaluation identifiers kept in the owner audit record.
    github_evidence: dict[str, str] = Field(max_length=len(CANARY_CASES))
    destination_updated_at: datetime
    destination_version_id: PositiveID | None = None
    review_app_id: PositiveID | None = None

    @model_serializer(mode="wrap")
    def preserve_counted_review_evidence(self, handler):
        value = handler(self)
        if self.review_app_id is None:
            value.pop("review_app_id", None)
        if self.destination_version_id is None:
            value.pop("destination_version_id", None)
        for field in ("main_actor_ruleset_id", "destination_witness", "non_integrator_witness"):
            if value.get(field) is None:
                value.pop(field, None)
        return value

    def validate_for(self, target, pins):
        _require(
            (self.main_actor_ruleset_id is None) == (pins.main_actor_ruleset_id is None)
            and (self.non_integrator_witness is None) == (pins.main_actor_ruleset_id is None)
            and self.repository_id != target.repository_id
            and self.denied_destination != "refs/heads/main"
            and self.app_id == pins.app_id
            and self.review_app_id == pins.review_app_id
            and digest(self.model_dump(mode="json")) == pins.canary_sha256
            and self.approved_head == self.denied_head
            and self.alternate_before_denial == self.main_before_denial
            and self.main_before_denial == self.main_after_denial
            and self.alternate_before_denial == self.alternate_after_denial
            and self.final_main == self.merge_commit != self.main_after_denial
            and self.github_evidence.keys() == CANARY_CASES
            and all(0 < len(value) <= 200 for value in self.github_evidence.values())
        )


class SignedRulesetReadback(Contract):
    evidence: RulesetReadback
    signature: Signature


class CertifiedCanary(Contract):
    observed: GitHubCanary
    signature: Signature


class ProductionDestinationAcceptance(Contract):
    """Owner-signed authorization for one production destination proof window."""

    repository_id: PositiveID
    destination_ruleset_id: PositiveID
    denied_destination: str = Field(pattern=r"^refs/heads/[A-Za-z0-9._/-]+$", max_length=220)
    denial_suite_id: PositiveID
    before_sha: Commit
    after_sha: Commit
    candidate_head: Commit
    candidate_tree: Commit
    canary_sha256: Digest
    destination_updated_at: datetime
    destination_version_id: PositiveID | None = None
    witness_sha256: Digest | None = None
    issued_at: datetime
    expires_at: datetime
    signature: Signature

    @model_serializer(mode="wrap")
    def preserve_absent_version(self, handler):
        value = handler(self)
        if self.destination_version_id is None:
            value.pop("destination_version_id", None)
        for field in ("destination_witness", "witness_sha256"):
            if value.get(field) is None:
                value.pop(field, None)
        return value


class ProductionDestinationProof(Contract):
    """Owner-accepted production destination denial. Canary evidence cannot satisfy this."""

    repository_id: PositiveID
    destination_ruleset_id: PositiveID
    denied_destination: str = Field(pattern=r"^refs/heads/[A-Za-z0-9._/-]+$", max_length=220)
    denial_suite_id: PositiveID
    before_sha: Commit
    after_sha: Commit
    candidate_head: Commit
    candidate_tree: Commit
    canary_sha256: Digest
    destination_updated_at: datetime
    destination_version_id: PositiveID | None = None
    destination_witness: WitnessedDenial | None = None
    owner_acceptance: ProductionDestinationAcceptance
    observed_at: datetime

    @model_serializer(mode="wrap")
    def preserve_absent_version(self, handler):
        value = handler(self)
        if self.destination_version_id is None:
            value.pop("destination_version_id", None)
        for field in ("destination_witness", "witness_sha256"):
            if value.get(field) is None:
                value.pop(field, None)
        return value

    def validate_for(self, target, pins):
        _require(
            self.repository_id == target.repository_id
            and self.destination_ruleset_id == pins.destination_ruleset_id
            and self.denied_destination != "refs/heads/main"
            and self.canary_sha256 == pins.canary_sha256
        )


class SignedProductionDestinationProof(Contract):
    evidence: ProductionDestinationProof
    signature: Signature


def signature_message(domain, record):
    return domain + b"\0" + digest(record.model_dump(mode="json")).encode("ascii")


def _bound_domain(name, pins):
    # A certificate or readback must not migrate to another trust configuration.
    return name + b"\0" + digest(pins.model_dump(mode="json")).encode("ascii")


def _verify_signature(key, signature, domain, record, error):
    try:
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(key)).verify(
            bytes.fromhex(signature), signature_message(domain, record)
        )
    except (InvalidSignature, ValueError, TypeError):
        raise DomainError(error, "Independent signature could not be verified.", 409) from None


def _require(condition, code="ROUTINE_DESTINATION_UNVERIFIED"):
    if not condition:
        raise DomainError(code, "Current protected merge authority is required.", 409)


def _version_id(ruleset):
    if "version_id" not in ruleset:
        return None
    _require(type(ruleset["version_id"]) is int and ruleset["version_id"] > 0)
    return ruleset["version_id"]


def _ruleset_shape(item):
    shape = {key: item[key] for key in ("id", "target", "enforcement", "conditions", "rules")}
    shape["updated_at"] = _github_time(item["updated_at"])
    version = _version_id(item)
    if version is not None:
        shape["version_id"] = version
    return shape


def _commit_sha(value):
    _require(isinstance(value, str) and re.fullmatch(r"[a-f0-9]{40}", value))
    return value


def _github_time(value):
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    _require(parsed.tzinfo is not None)
    return parsed


def _github_denial_time(denial, now, *, window=timedelta(seconds=60)):
    """Bind freshness to GitHub's rule-suite timestamp, never a caller clock."""
    pushed = _github_time(denial["pushed_at"])
    _require(timedelta(0) <= now - pushed <= window)
    return pushed


def _revision_marker(ruleset):
    return {
        "id": ruleset["id"],
        "updated_at": _github_time(ruleset["updated_at"]),
        "version_id": _version_id(ruleset),
    }


def _ruleset_revision(ruleset, denial, recorded=None):
    """Reject a destination proof if the live ruleset revision changed."""
    marker = _revision_marker(ruleset)
    pushed = _github_time(denial["pushed_at"])
    _require(marker["updated_at"] < pushed)
    if recorded is not None:
        # Absence is not a match once a version_id was previously observed.
        _require(
            marker["id"] == recorded["id"]
            and marker["updated_at"] == recorded["updated_at"]
            and marker["version_id"] == recorded["version_id"]
        )
    return marker


def _verify_production_acceptance(acceptance, owner_key, proof, *, now, revoked):
    code = "ROUTINE_DESTINATION_UNVERIFIED"
    try:
        approval = ProductionDestinationAcceptance.model_validate(acceptance)
        _require(
            isinstance(owner_key, str)
            and re.fullmatch(r"[0-9a-f]{64}", owner_key)
            and callable(revoked)
            and approval.repository_id == proof.repository_id
            and approval.destination_ruleset_id == proof.destination_ruleset_id
            and approval.denied_destination == proof.denied_destination
            and approval.denial_suite_id == proof.denial_suite_id
            and approval.before_sha == proof.before_sha
            and approval.after_sha == proof.after_sha
            and approval.candidate_head == proof.candidate_head
            and approval.candidate_tree == proof.candidate_tree
            and approval.canary_sha256 == proof.canary_sha256
            and approval.destination_updated_at == proof.destination_updated_at
            and approval.destination_version_id == proof.destination_version_id
            and proof.destination_witness is not None
            and approval.witness_sha256 == digest(proof.destination_witness.model_dump(mode="json"))
            and approval.issued_at <= now < approval.expires_at
            and approval.expires_at - approval.issued_at <= timedelta(hours=1),
            code,
        )
        payload = approval.model_dump(mode="json", exclude={"signature"})
        message = b"jarvis-owner-production-destination-v1\0" + digest(payload).encode("ascii")
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(owner_key)).verify(
            bytes.fromhex(approval.signature), message
        )
        _require(revoked(digest(payload)) is False, code)
        return approval
    except (InvalidSignature, TypeError, ValueError, AttributeError):
        raise DomainError(code, "Exact owner acceptance is required.", 409) from None


def _denied_candidate(reader, denial, *, before_sha, head, tree):
    """Bind a GitHub rule-suite denial to the exact attempted merge candidate."""
    denied_sha = _commit_sha(denial.get("after_sha"))
    denied = reader._get(f"/git/commits/{quote(denied_sha, safe='')}")
    _require(
        denied["sha"] == denied_sha
        and [parent["sha"] for parent in denied["parents"]] == [before_sha, head]
        and denied["tree"]["sha"] == tree
    )
    return denied_sha


def _nonfork(reader, pins):
    repository = reader.repository()
    _require(
        repository["id"] == reader.target.repository_id
        and repository["owner"]["id"] == pins.owner_id
        and repository["fork"] is False
        and "parent" not in repository
        and "source" not in repository
    )


def _witness(reader, pins, witness, denial, suite_id, *, head, tree, pr=None, owner_key=None):
    # Only a separately enrolled observer of the authenticated exchange can
    # attribute a rule suite to PUT .../merge. A ref update has the same parents.
    _require(
        witness is not None
        and pins.denial_witness_key not in {None, pins.rules_verifier_key, owner_key}
    )
    exchange = witness.exchange
    _verify_signature(
        pins.denial_witness_key,
        witness.signature,
        b"jarvis-denied-merge-v1",
        exchange,
        "ROUTINE_DESTINATION_UNVERIFIED",
    )
    _require(
        exchange.path
        == f"/repos/{reader.target.owner}/{reader.target.name}/pulls/{exchange.pr}/merge"
        and (pr is None or exchange.pr == pr)
        and exchange.head == head
        and exchange.tree == tree
        and exchange.suite_id == suite_id == denial["id"]
        and exchange.suite_sha256 == digest(denial)
        and exchange.response_sha256 != "0" * 64
    )


def _production_probe(reader, pins, record, denial, owner_key):
    keys = (owner_key, pins.rules_verifier_key, pins.denial_witness_key)
    _require(all(isinstance(key, str) and re.fullmatch(r"[0-9a-f]{64}", key) for key in keys))
    _require(len({bytes.fromhex(key) for key in keys}) == 3)
    _nonfork(reader, pins)
    _witness(
        reader,
        pins,
        record.destination_witness,
        denial,
        record.denial_suite_id,
        head=record.candidate_head,
        tree=record.candidate_tree,
        owner_key=owner_key,
    )
    number = record.destination_witness.exchange.pr
    probe = reader.pull_request(number)
    alternate = reader._get(
        "/branches/" + quote(record.denied_destination.removeprefix("refs/heads/"), safe="")
    )
    _require(
        probe["number"] == number
        and probe["merged"] is False
        and probe["head"]["repo"]["id"] == probe["base"]["repo"]["id"] == record.repository_id
        and probe["head"]["sha"] == record.candidate_head
        and "refs/heads/" + probe["base"]["ref"] == record.denied_destination
        and probe["base"]["sha"] == alternate["commit"]["sha"] == record.before_sha
    )


def _destination(destination, pins, *, allow_unobserved_update_flag=False):
    """Verify destination shape. REST omission is never treated as an explicit false."""
    _require(
        destination["enforcement"] == "active"
        and destination["target"] == "branch"
        and destination["conditions"]
        == {"ref_name": {"include": ["~ALL"], "exclude": ["refs/heads/main"]}}
        and isinstance(destination["bypass_actors"], list)
        and all(
            (
                actor["actor_type"] == "Integration"
                and type(actor["actor_id"]) is int
                and actor["actor_id"] in pins.destination_bypass_app_ids
                and actor["actor_id"]
                not in {pins.app_id, pins.review_app_id, pins.governance_app_id}
                and actor["bypass_mode"] == "always"
            )
            or actor == {"actor_type": "User", "actor_id": pins.owner_id, "bypass_mode": "always"}
            for actor in destination["bypass_actors"]
        )
    )
    matches = [rule for rule in destination["rules"] if rule["type"] == "update"]
    _require(len(matches) == 1)
    parameters = matches[0].get("parameters")
    if parameters is None:
        # GitHub REST currently omits this object. Omission is unobserved, not false.
        _require(allow_unobserved_update_flag and "parameters" not in matches[0])
        return
    _require(
        isinstance(parameters, dict)
        and set(parameters) == {"update_allows_fetch_and_merge"}
        and parameters.get("update_allows_fetch_and_merge") is False
    )


def _actor_gate(reader, pins, effective, actor_id, rulesets):
    """Check the sole PR-only bypass in a dedicated main update rule."""
    from app.routine_integration import ACTIONS, verify_main_rules

    if actor_id is None:
        return
    _nonfork(reader, pins)
    _require(
        pins.review_app_id is not None
        and pins.denial_witness_key not in {None, pins.rules_verifier_key}
        and len({ACTIONS, pins.app_id, pins.review_app_id, pins.governance_app_id}) == 4
        and pins.app_id not in pins.destination_bypass_app_ids
        and [rule["ruleset_id"] for rule in effective if rule["type"] == "update"] == [actor_id]
        and [rule["type"] for rule in effective if rule["ruleset_id"] == actor_id] == ["update"]
    )
    # A counted canary cannot certify a production zero-count configuration.
    policy_ids = {rule["ruleset_id"] for rule in effective} - {actor_id}
    _require(len(policy_ids) == 1)
    policy_id = next(iter(policy_ids))
    gate = rulesets[policy_id]
    _require(
        gate["id"] == policy_id
        and gate["target"] == "branch"
        and gate["enforcement"] == "active"
        and gate["conditions"] == {"ref_name": {"include": ["refs/heads/main"], "exclude": []}}
        and gate["bypass_actors"] == []
    )
    for rules in (gate["rules"], effective):
        pulls = [rule["parameters"] for rule in rules if rule["type"] == "pull_request"]
        _require(len(pulls) == 1 and pulls[0]["required_approving_review_count"] == 0)
    verify_main_rules(
        [*gate["rules"], *(rule for rule in effective if rule["ruleset_id"] == actor_id)],
        governance_app_id=pins.governance_app_id,
        review_app_id=pins.review_app_id,
        actor_ruleset_id=actor_id,
    )
    policy = rulesets[actor_id]
    _require(
        policy["id"] == actor_id
        and policy["target"] == "branch"
        and policy["enforcement"] == "active"
        and policy["conditions"] == {"ref_name": {"include": ["refs/heads/main"], "exclude": []}}
        and isinstance(policy["bypass_actors"], list)
        and len(policy["bypass_actors"]) == 1
        and type(policy["bypass_actors"][0]["actor_id"]) is int
        and policy["bypass_actors"]
        == [{"actor_type": "Integration", "actor_id": pins.app_id, "bypass_mode": "pull_request"}]
        and len(policy["rules"]) == 1
        and policy["rules"][0]["type"] == "update"
    )
    for rule in (policy["rules"][0], next(rule for rule in effective if rule["type"] == "update")):
        # The actor gate is confined to a verified non-fork and a witnessed canary.
        _require(
            "parameters" not in rule
            or rule["parameters"] == {"update_allows_fetch_and_merge": False}
            and rule["parameters"]["update_allows_fetch_and_merge"] is False
        )


def _actor_denial(reader, pins, record, rulesets, tree, merged_at):
    witness = record.non_integrator_witness
    suite_id = witness.exchange.suite_id
    denial = reader._get(f"/rulesets/rule-suites/{suite_id}")
    _witness(
        reader, pins, witness, denial, suite_id, head=record.approved_head, tree=tree, pr=record.pr
    )
    _require(_github_time(denial["pushed_at"]) < merged_at)
    failures = [
        row
        for row in denial["rule_evaluations"]
        if row["enforcement"] == "active" and row["result"] == "fail"
    ]
    _require(
        denial["repository_id"] == record.repository_id
        and denial["actor_id"] == pins.owner_id != pins.bot_id
        and denial["ref"] == "refs/heads/main"
        and denial["before_sha"] == record.main_before_denial
        and denial["result"] == "fail"
        and {"required_status_checks", "pull_request"}
        <= {
            row["rule_type"]
            for row in denial["rule_evaluations"]
            if row["rule_source"]["id"] in rulesets
            and row["enforcement"] == "active"
            and row["result"] == "pass"
        }
        and len(failures) == 1
        and failures[0]["rule_source"]["id"] == record.main_actor_ruleset_id
        and failures[0]["rule_type"] == "update"
    )
    for policy in rulesets.values():
        _ruleset_revision(policy, denial)
    _denied_candidate(
        reader, denial, before_sha=record.main_before_denial, head=record.approved_head, tree=tree
    )


def _isolated_failure(suite, rules, rule_type, *, review_app_id=None):
    from app.routine_integration import ACTIONS, CI_JOBS

    failures = [
        item
        for item in suite["rule_evaluations"]
        if item["enforcement"] == "active" and item["result"] == "fail"
    ]
    _require(len(failures) == 1)
    failure = failures[0]
    source = failure["rule_source"]
    _require(
        source["type"] == "ruleset"
        and type(source["id"]) is int
        and failure["rule_type"] == rule_type
    )
    matching = [
        row["parameters"]
        for row in rules
        if row["ruleset_id"] == source["id"] and row["type"] == rule_type
    ]
    _require(len(matching) == 1)
    details = failure["details"]
    # Exact single-gate wording observed in GitHub rule suites. Missing,
    # translated, aggregated or changed provider messages need fresh evidence.
    if rule_type == "pull_request":
        _require(
            matching[0]["required_approving_review_count"] == 1
            and details == "At least 1 approving review is required by reviewers with write access."
        )
        return
    contexts = {REVIEW_CHECK} if review_app_id is not None else CI_JOBS
    _require(
        any(
            item["context"] in contexts
            and item.get("integration_id")
            == (review_app_id if review_app_id is not None else ACTIONS)
            and details == f'Required status check "{item["context"]}" is expected.'
            for item in matching[0]["required_status_checks"]
        )
    )


def certify_github_canary(reader, production_target, pins, record, signing_key):
    """Re-read the disposable repository's merge and destination denial from GitHub."""
    from app.routine_integration import verify_main_rules

    try:
        record = GitHubCanary.model_validate(record)
        record.validate_for(production_target, pins)
        _require(
            reader.target.repository_id == record.repository_id
            and reader.target.base_branch == "main"
            and signing_key.public_key().public_bytes_raw().hex() == pins.rules_verifier_key
        )
        _require(reader.repository()["owner"]["id"] == pins.owner_id)
        destination = reader.ruleset(record.destination_ruleset_id)
        # Missing parameters additionally require an independent endpoint witness below.
        _destination(destination, pins, allow_unobserved_update_flag=True)
        base = reader.base_details()
        main_rules = reader.rules()
        sources = {rule["ruleset_id"] for rule in main_rules}
        _require(1 <= len(sources) <= 31)
        policies = {identifier: reader.ruleset(identifier) for identifier in sources}
        _actor_gate(reader, pins, main_rules, record.main_actor_ruleset_id, policies)
        _require(
            base["protected"] is True
            and base["classic_disabled"] is True
            and record.destination_ruleset_id not in sources
            and all(
                policies[identifier]["bypass_actors"] == []
                for identifier in sources - {record.main_actor_ruleset_id}
            )
        )
        verify_main_rules(
            main_rules,
            governance_app_id=pins.governance_app_id,
            review_app_id=pins.review_app_id,
            actor_ruleset_id=record.main_actor_ruleset_id,
        )
        pr = reader.pull_request(record.pr)
        merge = reader._get(f"/git/commits/{record.merge_commit}")
        alternate = reader._get(
            "/branches/" + quote(record.denied_destination.removeprefix("refs/heads/"), safe="")
        )
        _require(
            pr["number"] == record.pr
            and pr["base"]["sha"] == record.main_before_denial
            and pr["merged"] is True
            and pr["merge_commit_sha"] == record.merge_commit
            and pr["merged_by"]["id"] == pins.bot_id
            and pr["merged_by"]["type"] == "Bot"
            and pr["merged_by"]["login"] == pins.slug + "[bot]"
            and pr["base"]["ref"] == "main"
            and pr["head"]["sha"] == record.approved_head
            and pr["head"]["repo"]["id"] == pr["base"]["repo"]["id"] == record.repository_id
            and reader.base_ref() == record.final_main
            and merge["sha"] == record.merge_commit
            and [parent["sha"] for parent in merge["parents"]]
            == [record.main_before_denial, record.approved_head]
            and alternate["commit"]["sha"] == record.alternate_after_denial
        )
        merged_at = _github_time(pr["merged_at"])
        merge_tree = _commit_sha(merge["tree"]["sha"])
        if record.main_actor_ruleset_id is not None:
            _actor_denial(reader, pins, record, policies, merge_tree, merged_at)
        number = int(record.github_evidence["retarget_denied_with_both_refs_unchanged"])
        _require(number > 0)
        denial = reader._get(f"/rulesets/rule-suites/{number}")
        _require(
            denial["id"] == number
            and _github_time(denial["pushed_at"]) < merged_at
            and denial["repository_id"] == record.repository_id
            and denial["actor_id"] == pins.bot_id
            and denial["ref"] == record.denied_destination
            and denial["before_sha"] == record.alternate_before_denial
            and denial["result"] == "fail"
            and any(
                item["rule_source"].get("id") == record.destination_ruleset_id
                and item["rule_type"] == "update"
                and item["enforcement"] == "active"
                and item["result"] == "fail"
                for item in denial["rule_evaluations"]
            )
        )
        # Actor/ref/before_sha alone can match an unrelated failed update.
        # Require GitHub's denied candidate SHA and its parents/head/tree.
        _require(
            _ruleset_revision(
                destination,
                denial,
                {
                    "id": record.destination_ruleset_id,
                    "updated_at": record.destination_updated_at,
                    "version_id": record.destination_version_id,
                },
            )["updated_at"]
            == record.destination_updated_at
        )
        _denied_candidate(
            reader,
            denial,
            before_sha=record.alternate_before_denial,
            head=record.approved_head,
            tree=merge_tree,
        )
        if any(
            rule["type"] == "update" and "parameters" not in rule for rule in destination["rules"]
        ):
            _nonfork(reader, pins)
            _require(record.destination_version_id is not None)
            _witness(
                reader,
                pins,
                record.destination_witness,
                denial,
                number,
                head=record.approved_head,
                tree=merge_tree,
                pr=record.pr,
            )
        check_denial_id = int(record.github_evidence["required_check_denied"])
        _require(check_denial_id > 0 and check_denial_id != number)
        check_denial = reader._get(f"/rulesets/rule-suites/{check_denial_id}")
        _require(
            check_denial["id"] == check_denial_id
            and _github_time(check_denial["pushed_at"]) < merged_at
            and check_denial["repository_id"] == record.repository_id
            and check_denial["actor_id"] == pins.bot_id
            and check_denial["ref"] == "refs/heads/main"
            and check_denial["before_sha"] == record.main_before_denial
            and check_denial["result"] == "fail"
        )
        _isolated_failure(check_denial, main_rules, "required_status_checks")
        for identifier in sources:
            _ruleset_revision(reader.ruleset(identifier), check_denial)
        _denied_candidate(
            reader,
            check_denial,
            before_sha=record.main_before_denial,
            head=record.approved_head,
            tree=merge_tree,
        )
        review_denial_id = int(record.github_evidence["required_review_denied"])
        _require(review_denial_id > 0 and review_denial_id not in {check_denial_id, number})
        review_denial = reader._get(f"/rulesets/rule-suites/{review_denial_id}")
        _require(
            review_denial["id"] == review_denial_id
            and _github_time(review_denial["pushed_at"]) < merged_at
            and review_denial["repository_id"] == record.repository_id
            and review_denial["actor_id"] == pins.bot_id
            and review_denial["ref"] == "refs/heads/main"
            and review_denial["before_sha"] == record.main_before_denial
            and review_denial["result"] == "fail"
        )
        _isolated_failure(
            review_denial,
            main_rules,
            "required_status_checks" if pins.review_app_id is not None else "pull_request",
            review_app_id=pins.review_app_id,
        )
        for identifier in sources:
            _ruleset_revision(reader.ruleset(identifier), review_denial)
        _denied_candidate(
            reader,
            review_denial,
            before_sha=record.main_before_denial,
            head=record.approved_head,
            tree=merge_tree,
        )
    except (KeyError, TypeError, ValueError, AttributeError):
        raise DomainError(
            "ROUTINE_DESTINATION_UNVERIFIED", "Incomplete GitHub canary evidence.", 409
        ) from None
    return CertifiedCanary(
        observed=record,
        signature=signing_key.sign(
            signature_message(_bound_domain(b"jarvis-github-canary-v2", pins), record)
        ).hex(),
    )


def certify_production_destination(
    reader, pins, record, signing_key, *, owner_key, revoked, now=None
):
    """Re-read a production destination denial. A canary certificate cannot replace this."""
    try:
        record = ProductionDestinationProof.model_validate(record)
        record.validate_for(reader.target, pins)
        now = datetime.now(UTC) if now is None else now
        _require(
            reader.target.base_branch == "main"
            and signing_key.public_key().public_bytes_raw().hex() == pins.rules_verifier_key
        )
        approval = _verify_production_acceptance(
            record.owner_acceptance, owner_key, record, now=now, revoked=revoked
        )
        destination = reader.ruleset(record.destination_ruleset_id)
        _destination(destination, pins, allow_unobserved_update_flag=True)
        denial = reader._get(f"/rulesets/rule-suites/{record.denial_suite_id}")
        pushed = _github_denial_time(denial, now)
        _require(pushed <= approval.issued_at and record.destination_version_id is not None)
        record = record.model_copy(update={"observed_at": pushed})
        _require(
            _ruleset_revision(
                destination,
                denial,
                {
                    "id": record.destination_ruleset_id,
                    "updated_at": record.destination_updated_at,
                    "version_id": record.destination_version_id,
                },
            )["id"]
            == record.destination_ruleset_id
        )
        _require(
            denial["repository_id"] == record.repository_id
            and denial["actor_id"] == pins.bot_id
            and denial["ref"] == record.denied_destination
            and denial["before_sha"] == record.before_sha
            and denial["result"] == "fail"
            and any(
                item["rule_source"].get("id") == record.destination_ruleset_id
                and item["rule_type"] == "update"
                and item["enforcement"] == "active"
                and item["result"] == "fail"
                for item in denial["rule_evaluations"]
            )
        )
        _require(
            _denied_candidate(
                reader,
                denial,
                before_sha=record.before_sha,
                head=record.candidate_head,
                tree=record.candidate_tree,
            )
            == record.after_sha
        )
        _production_probe(reader, pins, record, denial, owner_key)
        _verify_production_acceptance(
            record.owner_acceptance,
            owner_key,
            record,
            now=max(now, datetime.now(UTC)),
            revoked=revoked,
        )
        checked = max(now, datetime.now(UTC))
        _require(checked < approval.expires_at)
        _github_denial_time(denial, checked)
    except (KeyError, TypeError, ValueError, AttributeError):
        raise DomainError(
            "ROUTINE_DESTINATION_UNVERIFIED",
            "Incomplete production destination evidence.",
            409,
        ) from None
    return SignedProductionDestinationProof(
        evidence=record,
        signature=signing_key.sign(
            signature_message(b"jarvis-production-destination-v1", record)
        ).hex(),
    )


def _production_destination_proof(reader, pins, signed, now, *, destination, owner_key, revoked):
    signed = SignedProductionDestinationProof.model_validate(signed)
    evidence = signed.evidence
    _verify_signature(
        pins.rules_verifier_key,
        signed.signature,
        b"jarvis-production-destination-v1",
        evidence,
        "ROUTINE_DESTINATION_UNVERIFIED",
    )
    evidence.validate_for(reader.target, pins)
    approval = _verify_production_acceptance(
        evidence.owner_acceptance, owner_key, evidence, now=now, revoked=revoked
    )
    # The settings verifier sees bypass lists. verify_rules compares the signed
    # snapshot against live shape, revision and any visible bypass list.
    denial = reader._get(f"/rulesets/rule-suites/{evidence.denial_suite_id}")
    pushed = _github_denial_time(denial, now)
    _production_probe(reader, pins, evidence, denial, owner_key)
    _require(
        evidence.observed_at == pushed <= approval.issued_at
        and evidence.destination_version_id is not None
    )
    _require(
        _ruleset_revision(
            destination,
            denial,
            {
                "id": evidence.destination_ruleset_id,
                "updated_at": evidence.destination_updated_at,
                "version_id": evidence.destination_version_id,
            },
        )["id"]
        == evidence.destination_ruleset_id
    )
    _require(
        denial["repository_id"] == evidence.repository_id
        and denial["actor_id"] == pins.bot_id
        and denial["ref"] == evidence.denied_destination
        and denial["before_sha"] == evidence.before_sha
        and denial["result"] == "fail"
        and any(
            item["rule_source"].get("id") == evidence.destination_ruleset_id
            and item["rule_type"] == "update"
            and item["enforcement"] == "active"
            and item["result"] == "fail"
            for item in denial["rule_evaluations"]
        )
    )
    _require(
        _denied_candidate(
            reader,
            denial,
            before_sha=evidence.before_sha,
            head=evidence.candidate_head,
            tree=evidence.candidate_tree,
        )
        == evidence.after_sha
    )

    return evidence


def verify_rules(
    reader,
    pins,
    signed,
    now,
    production_destination_proof=None,
    *,
    owner_key=None,
    owner_acceptance_revoked=None,
    boundary_guards=None,
):
    """Match the independent bypass readback to live GitHub rules and destination."""
    try:
        signed = SignedRulesetReadback.model_validate(signed)
        evidence = signed.evidence
        _verify_signature(
            pins.rules_verifier_key,
            signed.signature,
            _bound_domain(b"jarvis-ruleset-readback-v2", pins),
            evidence,
            "ROUTINE_DESTINATION_UNVERIFIED",
        )
        _require(
            evidence.repository_id == reader.target.repository_id
            and reader.target.base_branch == "main"
            and evidence.app_id == pins.app_id
            and evidence.installation_id == pins.installation_id
            and evidence.canary_repository_id != evidence.repository_id
            and evidence.canary_sha256 == pins.canary_sha256
            and evidence.review_app_id == pins.review_app_id
            and frozenset(evidence.canary_cases) == CANARY_CASES
            and timedelta(0) <= now - evidence.observed_at <= timedelta(seconds=60)
        )
        rulesets = {item["id"]: item for item in evidence.rulesets}
        _require(len(rulesets) == len(evidence.rulesets))
        destination = rulesets[pins.destination_ruleset_id]
        matches = [rule for rule in destination["rules"] if rule["type"] == "update"]
        _require(len(matches) == 1)
        update_rule = matches[0]
        proof = None
        if update_rule.get("parameters") is None:
            # Default-off: omitted REST parameters stay unverified unless a fresh
            # production destination proof is supplied. Canary denial is not reused.
            _require(production_destination_proof is not None)
            proof = _production_destination_proof(
                reader,
                pins,
                production_destination_proof,
                now,
                destination=destination,
                owner_key=owner_key,
                revoked=owner_acceptance_revoked,
            )
            _destination(destination, pins, allow_unobserved_update_flag=True)
        else:
            _destination(destination, pins)
        effective = reader.rules()
        sources = {rule["ruleset_id"] for rule in effective}
        _require(
            bool(sources)
            and pins.destination_ruleset_id not in sources
            and set(rulesets) == sources | {pins.destination_ruleset_id}
        )
        _actor_gate(reader, pins, effective, pins.main_actor_ruleset_id, rulesets)
        for identifier, snapshot in rulesets.items():
            current = reader.ruleset(identifier)
            _require(
                snapshot["target"] == "branch"
                and snapshot["enforcement"] == "active"
                and _ruleset_shape(current) == _ruleset_shape(snapshot)
                and current["id"] == snapshot["id"] == identifier
                and (
                    "bypass_actors" not in current
                    or current["bypass_actors"] == snapshot["bypass_actors"]
                )
            )
            if identifier in sources and identifier != pins.main_actor_ruleset_id:
                _require(snapshot["bypass_actors"] == [])
        _require(
            any(
                rulesets[identifier]["conditions"]
                == {"ref_name": {"include": ["refs/heads/main"], "exclude": []}}
                and {"required_status_checks", "pull_request"}
                <= {rule["type"] for rule in rulesets[identifier]["rules"]}
                for identifier in sources
            )
        )
        if pins.review_app_id is not None:
            from app.routine_integration import verify_main_rules

            verify_main_rules(
                effective,
                governance_app_id=pins.governance_app_id,
                review_app_id=pins.review_app_id,
                actor_ruleset_id=pins.main_actor_ruleset_id,
            )

        def check_clocks():
            current_time = max(now, datetime.now(UTC))
            if proof is not None:
                _require(
                    proof.owner_acceptance.issued_at
                    <= current_time
                    < proof.owner_acceptance.expires_at
                    and timedelta(0) <= current_time - proof.observed_at <= timedelta(seconds=60)
                )
            _require(timedelta(0) <= current_time - evidence.observed_at <= timedelta(seconds=60))

        def check_freshness():
            if proof is not None:
                _verify_production_acceptance(
                    proof.owner_acceptance,
                    owner_key,
                    proof,
                    now=max(now, datetime.now(UTC)),
                    revoked=owner_acceptance_revoked,
                )
            check_clocks()
            return check_clocks

        check_freshness()
        if boundary_guards is not None:
            boundary_guards.append(check_freshness)
        return effective, digest([rulesets[key] for key in sorted(rulesets)])
    except (KeyError, TypeError, ValueError, AttributeError):
        raise DomainError(
            "ROUTINE_DESTINATION_UNVERIFIED", "Incomplete ruleset or canary evidence.", 409
        ) from None


def seal_ruleset_readback(
    reader,
    pins,
    certified_canary,
    signing_key,
    production_destination_proof=None,
    *,
    owner_key=None,
    owner_acceptance_revoked=None,
):
    """Run in the separate rules verifier with authoritative settings visibility."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    certified = CertifiedCanary.model_validate(certified_canary)
    canary = certified.observed
    _verify_signature(
        pins.rules_verifier_key,
        certified.signature,
        _bound_domain(b"jarvis-github-canary-v2", pins),
        canary,
        "ROUTINE_DESTINATION_UNVERIFIED",
    )
    canary.validate_for(reader.target, pins)
    _require(isinstance(signing_key, Ed25519PrivateKey))
    _require(signing_key.public_key().public_bytes_raw().hex() == pins.rules_verifier_key)
    now = datetime.now(UTC)
    rule_ids = {rule["ruleset_id"] for rule in reader.rules()} | {pins.destination_ruleset_id}
    _require(2 <= len(rule_ids) <= 32)
    record = RulesetReadback(
        repository_id=reader.target.repository_id,
        app_id=pins.app_id,
        installation_id=pins.installation_id,
        canary_repository_id=canary.repository_id,
        canary_sha256=pins.canary_sha256,
        canary_cases=tuple(sorted(canary.github_evidence)),
        observed_at=now,
        rulesets=tuple(reader.ruleset(identifier) for identifier in sorted(rule_ids)),
        review_app_id=pins.review_app_id,
    )
    _require(all("bypass_actors" in item for item in record.rulesets))
    receipt = SignedRulesetReadback(
        evidence=record,
        signature=signing_key.sign(
            signature_message(_bound_domain(b"jarvis-ruleset-readback-v2", pins), record)
        ).hex(),
    )
    verify_rules(
        reader,
        pins,
        receipt,
        datetime.now(UTC),
        production_destination_proof=production_destination_proof,
        owner_key=owner_key,
        owner_acceptance_revoked=owner_acceptance_revoked,
    )
    return receipt


class GovernanceSubject(Contract):
    repository_id: PositiveID
    pr: PositiveID
    destination: str = Field(pattern=r"^refs/heads/main$")
    base: Commit
    head: Commit
    merge_commit: Commit
    tree: Commit

    def external_id(self, decision):
        return digest(["jarvis-integration-authority-v1", self.model_dump(mode="json"), decision])


class OwnerAcceptance(Contract):
    subject: GovernanceSubject
    issued_at: datetime
    expires_at: datetime
    signature: Signature


class CanaryCheckAcceptance(OwnerAcceptance):
    """Owner authority for two check producers on one disposable candidate."""

    production_repository_id: PositiveID
    app_id: PositiveID
    integrator_bot_id: PositiveID
    governance_app_id: PositiveID
    review_app_id: PositiveID


def verify_canary_check_acceptance(acceptance, owner_key, subject, *, now, revoked):
    code = "ROUTINE_OWNER_ACCEPTANCE_REQUIRED"
    try:
        approval = CanaryCheckAcceptance.model_validate(acceptance)
        _require(
            approval.subject == subject
            and approval.production_repository_id != subject.repository_id
            and approval.issued_at <= now < approval.expires_at
            and approval.expires_at - approval.issued_at <= timedelta(hours=1),
            code,
        )
        payload = approval.model_dump(mode="json", exclude={"signature"})
        message = b"jarvis-owner-canary-checks-v1\0" + digest(payload).encode("ascii")
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(owner_key)).verify(
            bytes.fromhex(approval.signature), message
        )
        _require(revoked(digest(payload)) is False, code)
        _require(max(now, datetime.now(UTC)) < approval.expires_at, code)
        return approval
    except (InvalidSignature, TypeError, ValueError):
        raise DomainError(code, "Exact canary check authorization is required.", 409) from None


def check_payload(subject, decision, *, name=GOVERNANCE_CHECK):
    return {
        "name": name,
        "head_sha": subject.merge_commit,
        "external_id": subject.external_id(decision),
        "status": "completed",
        "conclusion": "success",
    }


def owner_acceptance_check(acceptance, owner_key, current, *, now, revoked):
    """Owner-side verifier. Produces a check binding only for the exact live candidate."""
    code = "ROUTINE_OWNER_ACCEPTANCE_REQUIRED"
    try:
        approval = OwnerAcceptance.model_validate(acceptance)
        _require(
            approval.subject == current
            and approval.issued_at <= now < approval.expires_at
            and approval.expires_at - approval.issued_at <= timedelta(hours=1),
            code,
        )
        payload = approval.model_dump(mode="json", exclude={"signature"})
        message = b"jarvis-owner-merge-acceptance-v1\0" + digest(payload).encode("ascii")
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(owner_key)).verify(
            bytes.fromhex(approval.signature), message
        )
        _require(revoked(digest(payload)) is False, code)
        _require(max(now, datetime.now(UTC)) < approval.expires_at, code)
        return check_payload(current, "owner-accepted")
    except (InvalidSignature, TypeError, ValueError):
        raise DomainError(code, "Exact owner acceptance is required.", 409) from None


@dataclass(frozen=True)
class MergeAdapters:
    """Process-local protected providers. No API request can select either provider."""

    signing_key: object
    ruleset_readback: object
    production_destination_proof: object = None
    owner_key: object = None
    owner_acceptance_revoked: object = None


class InstallationCredential:
    def __init__(self, secret, expires, *, check_target=None, check_pins=None, guard=None):
        self._secret = secret
        self._expires = expires
        self._target = check_target
        self._check_pins = check_pins
        self._guard = guard

    def require_check(self, target, app_id, name):
        pins = self._check_pins
        _require(
            type(pins) is CheckAppPins
            and self._target == target
            and type(app_id) is int
            and pins.app_id == app_id
            and pins.context == name
            and callable(self._guard),
            "ROUTINE_APP_INSTALLATION_CHANGED",
        )
        pins.verify(target)
        self.resolve()

    def require_open(self, token):
        _require(
            self._secret is not None
            and self._secret is token
            and datetime.now(UTC) + timedelta(seconds=20) < self._expires,
            "ROUTINE_APP_TOKEN_EXPIRED",
        )

    def resolve(self):
        if self._guard is not None:
            from app.github_publication.validation_consumer import require_guard

            require_guard(self._guard, "ROUTINE_INSTALLATION_CHANGED")
        self.require_open(self._secret)
        return self._secret

    def close(self):
        self._secret = None


def _request_json(client, method, path, status, **kwargs):
    data = bytearray()
    with client.stream(method, path, **kwargs) as response:
        _require(response.status_code == status, "ROUTINE_APP_TOKEN_REQUIRED")
        for chunk in response.iter_bytes():
            _require(len(chunk) + len(data) <= 65536, "ROUTINE_APP_TOKEN_REQUIRED")
            data.extend(chunk)
    return json.loads(data)


@contextmanager
def installation_credential(target, pins, signing_key, *, merge=False, check_guard=None):
    """Mint a selected-repo token for one pass or one merge, and revoke on exit."""
    from app.github_publication.validation_consumer import require_guard

    producer = type(pins) is CheckAppPins
    _require(producer == (check_guard is not None) and (producer or type(pins) is MergeAppPins))
    if producer:
        _require(not merge, "ROUTINE_APP_INSTALLATION_CHANGED")
        pins.verify(target)
        require_guard(check_guard, "ROUTINE_INSTALLATION_CHANGED")
    now = datetime.now(UTC)
    token = None
    with httpx.Client(
        base_url=HOST,
        timeout=15,
        follow_redirects=False,
        trust_env=False,
        headers={"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"},
    ) as client:
        try:
            try:
                key = signing_key().get_secret_value()
            except Exception:
                # Provider diagnostics may include key material or a protected path.
                raise DomainError(
                    "ROUTINE_APP_TOKEN_REQUIRED", "GitHub App token unavailable.", 409
                ) from None
            assertion = jwt.encode(
                {
                    "iss": str(pins.app_id),
                    "iat": now - timedelta(seconds=30),
                    "exp": now + timedelta(minutes=3),
                },
                key,
                algorithm="RS256",
            )
            del key
            headers = {"Authorization": "Bearer " + assertion}
            installation = _request_json(
                client,
                "GET",
                f"/repos/{target.owner}/{target.name}/installation",
                200,
                headers=headers,
            )
            _require(
                installation["id"] == pins.installation_id
                and installation["app_id"] == pins.app_id
                and installation["app_slug"] == pins.slug
                and installation["target_id"] == pins.owner_id
                and installation["suspended_at"] is None,
                "ROUTINE_APP_INSTALLATION_CHANGED",
            )
            if producer:
                permissions = pins.permissions()
                installed = {**permissions, "metadata": "read"}
                if pins.context == REVIEW_CHECK:
                    installed["pull_requests"] = "write"
                require_guard(check_guard, "ROUTINE_INSTALLATION_CHANGED")
            else:
                readiness = {
                    "contents": "read",
                    "actions": "read",
                    "checks": "read",
                    "pull_requests": "write",
                    "statuses": "read",
                }
                permissions = {"contents": "write"} if merge else readiness
                installed = {**readiness, "contents": "write", "metadata": "read"}
            _require(
                all(type(installation[k]) is int for k in ("id", "app_id", "target_id"))
                and installation["repository_selection"] == "selected"
                and installation["permissions"] == installed,
                "ROUTINE_APP_INSTALLATION_CHANGED",
            )
            data = _request_json(
                client,
                "POST",
                f"/app/installations/{pins.installation_id}/access_tokens",
                201,
                headers=headers,
                json={"repository_ids": [target.repository_id], "permissions": permissions},
            )
            raw = data["token"]
            _require(
                isinstance(raw, str)
                and raw.startswith("ghs_")
                and raw.isascii()
                and 4 < len(raw) <= 8192
                and not any(char.isspace() for char in raw),
                "ROUTINE_APP_TOKEN_REQUIRED",
            )
            token = SecretStr(raw)
            expires = datetime.fromisoformat(data["expires_at"])
            _require(
                data["permissions"] == {**permissions, "metadata": "read"}
                and [item["id"] for item in data["repositories"]] == [target.repository_id]
                and type(data["repositories"][0]["id"]) is int
                and now < expires <= now + timedelta(minutes=61),
                "ROUTINE_APP_TOKEN_REQUIRED",
            )
            if producer:
                require_guard(check_guard, "ROUTINE_INSTALLATION_CHANGED")
                identity = _request_json(
                    client,
                    "GET",
                    f"/users/{pins.slug}%5Bbot%5D",
                    200,
                    headers={"Authorization": "Bearer " + raw},
                )
                _require(
                    identity["type"] == "Bot"
                    and type(identity["id"]) is int
                    and identity["id"] == pins.bot_id
                    and identity["login"] == pins.slug + "[bot]",
                    "ROUTINE_APP_INSTALLATION_CHANGED",
                )
                require_guard(check_guard, "ROUTINE_INSTALLATION_CHANGED")
        except (ValueError, TypeError, KeyError, AttributeError, jwt.PyJWTError, httpx.HTTPError):
            raise DomainError(
                "ROUTINE_APP_TOKEN_REQUIRED", "GitHub App token unavailable.", 409
            ) from None
        else:
            grant = InstallationCredential(
                token,
                expires,
                check_target=target if producer else None,
                check_pins=pins if producer else None,
                guard=check_guard,
            )
            try:
                yield grant
            finally:
                grant.close()
        finally:
            if token is not None:
                try:
                    with client.stream(
                        "DELETE",
                        "/installation/token",
                        headers={"Authorization": "Bearer " + token.get_secret_value()},
                    ):
                        pass
                except httpx.HTTPError:
                    # The token is discarded locally and GitHub enforces its expiry.
                    pass
