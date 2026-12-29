"""Fixed-host, bounded authenticated reads. No caller-supplied URLs or Git commands."""

import json
import re
import time
from dataclasses import dataclass
from urllib.parse import quote

import httpx

from app.core.errors import DomainError
from app.github_publication.reviewer_app import ReviewerApp
from app.github_publication.validation_consumer import require_guard
from app.github_publication.windows_credential_reader import CredentialBroker

REVIEW_THREADS_QUERY = """query($owner:String!,$name:String!,$number:Int!,$after:String){
          repository(owner:$owner,name:$name){databaseId
            pullRequest(number:$number){headRefOid baseRefName
              reviewThreads(first:100,after:$after){
                pageInfo{hasNextPage endCursor}
                nodes{id isResolved comments(first:1){nodes{
                  databaseId originalCommit{oid} pullRequestReview{databaseId}
                }}}
              }
            }
          }
        }"""


@dataclass(frozen=True)
class RepositoryTarget:
    repository_id: int
    owner: str
    name: str
    base_branch: str
    branch_prefix: str
    minimum_approvals: int = 1
    mandatory_checks: tuple[str, ...] = (
        "backend",
        "frontend",
        "repository-integrity",
        "runtime-browser",
    )

    reviewer_app: ReviewerApp | None = None

    def __post_init__(self):
        if (
            type(self.repository_id) is not int
            or self.repository_id <= 0
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}", self.owner)
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}", self.name)
            or not safe_branch(self.base_branch)
            or not self.branch_prefix.endswith("/")
            or not safe_branch(self.branch_prefix + "candidate")
            or self.base_branch.startswith(self.branch_prefix)
            or not self.branch_prefix.startswith("codex/")
            or type(self.minimum_approvals) is not int
            or not 1 <= self.minimum_approvals <= 100
            or not isinstance(self.mandatory_checks, tuple)
            or len(self.mandatory_checks) > 256
            or len(set(self.mandatory_checks)) != len(self.mandatory_checks)
            or any(
                not isinstance(context, str) or not 1 <= len(context) <= 200
                for context in self.mandatory_checks
            )
        ):
            raise DomainError("GITHUB_REPOSITORY_POLICY_INVALID", "Invalid repository policy.")

    def branch(self, value):
        if (
            not safe_branch(value)
            or not value.startswith(self.branch_prefix)
            or value == self.base_branch
        ):
            raise DomainError(
                "GITHUB_BRANCH_SCOPE_DENIED", "Branch is outside publication scope.", 403
            )
        return value


def safe_branch(value):
    return (
        isinstance(value, str)
        and 0 < len(value) <= 200
        and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]*", value) is not None
        and all(
            part and not part.startswith(".") and not part.endswith((".", ".lock"))
            for part in value.split("/")
        )
        and ".." not in value
        and "//" not in value
    )


class GitHubRetry(DomainError):
    def __init__(self, retry_after_seconds=60):
        super().__init__("GITHUB_RETRY_REQUIRED", "GitHub request must be retried later.", 503)
        self.retry_after_seconds = retry_after_seconds


class GitHubReader:
    def __init__(
        self,
        target: RepositoryTarget,
        broker: CredentialBroker,
        *,
        transport=None,
        rule_observer=None,
    ):
        from app.github_publication.rule_observation import ProtectedRuleObserver

        if rule_observer is not None and type(rule_observer) is not ProtectedRuleObserver:
            raise DomainError("ROUTINE_DESTINATION_UNVERIFIED", "Invalid rule observer.", 409)
        self._rule_observer = rule_observer
        self.target = target
        self._broker = broker
        # No inherited proxy, netrc, environment credentials, cookies or redirects.
        self._client = httpx.Client(
            base_url="https://api.github.com",
            timeout=20,
            follow_redirects=False,
            trust_env=False,
            transport=transport,
        )
        self._prefix = f"/repos/{target.owner}/{target.name}"

    def close(self):
        self._client.close()

    def _get(self, suffix, *, params=None):
        if self._rule_observer is not None and suffix.startswith("/rulesets/rule-suites/"):
            if params is not None:
                raise DomainError("GITHUB_RULESET_INVALID", "Invalid rule suite request.")
            return self._rule_observer.suite(self.target, suffix)
        return self._request("GET", self._prefix + suffix, params=params)

    def _request(
        self, method, path, *, params=None, body=None, before_send=None, expected_status=200
    ):
        try:
            token = self._broker.resolve()
            raw_token = token.get_secret_value()
            if (
                not raw_token
                or not raw_token.isascii()
                or any(character.isspace() for character in raw_token)
            ):
                raise ValueError
        except Exception:
            raise DomainError(
                "GITHUB_CREDENTIAL_UNAVAILABLE", "Operator credential unavailable.", 503
            ) from None
        if before_send is not None:
            from app.routine_merge_authority import InstallationCredential

            require_guard(before_send, "GITHUB_REQUEST_AUTHORITY_CHANGED")
            if type(self._broker) is InstallationCredential:
                self._broker.require_open(token)
        try:
            with self._client.stream(
                method,
                path,
                params=params,
                json=body,
                headers={
                    "Authorization": "Bearer " + token.get_secret_value(),
                    "Accept": "application/vnd.github+json",
                    "X-GitHub-Api-Version": "2022-11-28",
                    "Cookie": "",
                },
            ) as response:
                if response.status_code in {429, 502, 503, 504} or (
                    response.status_code == 403
                    and (
                        "retry-after" in response.headers
                        or response.headers.get("x-ratelimit-remaining") == "0"
                    )
                ):
                    retry = response.headers.get("retry-after", "60")
                    seconds = (
                        min(max(int(retry), 1), 86400)
                        if retry.isdigit() and len(retry) <= 6
                        else 60
                    )
                    reset = response.headers.get("x-ratelimit-reset", "")
                    if (
                        response.headers.get("x-ratelimit-remaining") == "0"
                        and reset.isdigit()
                        and len(reset) <= 12
                    ):
                        seconds = min(86400, max(seconds, max(1, int(reset) - int(time.time()))))
                    raise GitHubRetry(seconds)
                if response.status_code == 401:
                    raise DomainError(
                        "GITHUB_AUTHENTICATION_REQUIRED",
                        "GitHub credential expired or was revoked.",
                        503,
                    )
                if response.status_code == 403:
                    # GitHub can omit rate headers for a secondary limit. Read
                    # only bounded provider data and retain no diagnostic prose.
                    payload = bytearray()
                    for chunk in response.iter_bytes():
                        if len(payload) + len(chunk) > 1048576:
                            raise DomainError(
                                "GITHUB_RESPONSE_LIMIT", "GitHub response exceeded its bound.", 502
                            )
                        payload.extend(chunk)
                    try:
                        error = json.loads(payload)
                    except (ValueError, UnicodeError):
                        error = None
                    message = error.get("message") if isinstance(error, dict) else None
                    if isinstance(message, str) and "secondary rate limit" in message.casefold():
                        raise GitHubRetry(60)
                    raise DomainError(
                        "GITHUB_ACCESS_DENIED", "GitHub repository access denied.", 403
                    )
                if response.status_code == 404:
                    raise DomainError(
                        "GITHUB_RESOURCE_UNAVAILABLE", "GitHub resource unavailable.", 404
                    )
                if response.status_code != expected_status:
                    raise DomainError(
                        "GITHUB_RESPONSE_REJECTED", "Unexpected GitHub response.", 502
                    )
                payload = bytearray()
                for chunk in response.iter_bytes():
                    payload.extend(chunk)
                    if len(payload) > 1048576:
                        raise DomainError(
                            "GITHUB_RESPONSE_LIMIT", "GitHub response exceeded its bound.", 502
                        )
                try:
                    return json.loads(payload)
                except (ValueError, UnicodeError):
                    raise DomainError(
                        "GITHUB_RESPONSE_INVALID", "Invalid GitHub response.", 502
                    ) from None
        except httpx.HTTPError:
            # HTTP exceptions retain credential-bearing requests. Never propagate.
            raise DomainError(
                "GITHUB_TRANSPORT_UNAVAILABLE", "GitHub connection unavailable.", 503
            ) from None

    def repository(self):
        payload = self._get("")
        if (
            not isinstance(payload, dict)
            or type(payload.get("id")) is not int
            or payload.get("id") != self.target.repository_id
            or not isinstance(payload.get("full_name"), str)
            or payload.get("full_name", "").casefold()
            != f"{self.target.owner}/{self.target.name}".casefold()
        ):
            raise DomainError(
                "GITHUB_REPOSITORY_IDENTITY_CHANGED", "GitHub repository identity changed.", 409
            )
        return payload

    def pull_request(self, number):
        if type(number) is not int or number <= 0:
            raise DomainError("GITHUB_PR_INVALID", "Invalid PR number.")
        return self._get(f"/pulls/{number}")

    def protection(self):
        return self._get("/branches/" + quote(self.target.base_branch, safe="") + "/protection")

    def base_ref(self):
        return self.base_details()["sha"]

    def base_details(self):
        payload = self._get("/branches/" + quote(self.target.base_branch, safe=""))
        try:
            sha = payload["commit"]["sha"]
            if payload["name"] != self.target.base_branch or not re.fullmatch(r"[a-f0-9]{40}", sha):
                raise ValueError
            protected = payload["protected"]
            if type(protected) is not bool:
                raise ValueError
            # The contents-readable branch endpoint distinguishes classic protection
            # from the overall protected flag, which also includes active rulesets.
            protection = payload.get("protection")
            statuses = (
                protection.get("required_status_checks") if isinstance(protection, dict) else None
            )
            classic_disabled = (
                isinstance(statuses, dict)
                and protection.get("enabled") is False
                and statuses.get("enforcement_level") == "off"
                and statuses.get("checks") == []
                and statuses.get("contexts") == []
            )
            return dict(sha=sha, protected=protected, classic_disabled=classic_disabled)
        except (KeyError, TypeError, ValueError):
            raise DomainError(
                "GITHUB_BASE_IDENTITY_INVALID", "GitHub base branch identity unavailable.", 502
            ) from None

    def _pages(self, suffix, key=None, params=None):
        entries = []
        total = None
        seen = set()
        for page in range(1, 22):
            payload = self._get(suffix, params={**(params or {}), "per_page": 100, "page": page})
            values = (
                payload.get(key)
                if key and isinstance(payload, dict)
                else payload
                if key is None
                else None
            )
            if not isinstance(values, list) or len(values) > 100:
                raise DomainError("GITHUB_RESPONSE_INVALID", "Invalid GitHub collection.", 502)
            if key == "check_runs":
                count = payload.get("total_count")
                if (
                    type(count) is not int
                    or not 0 <= count <= 2048
                    or (total is not None and total != count)
                    or len(values) != min(100, count - len(entries))
                ):
                    raise DomainError(
                        "GITHUB_RESPONSE_INVALID", "Incomplete GitHub check history.", 502
                    )
                total = count
            if key == "check_runs" or suffix.endswith("/reviews"):
                for row in values:
                    identifier = row.get("id") if isinstance(row, dict) else None
                    if type(identifier) is not int or identifier <= 0 or identifier in seen:
                        raise DomainError(
                            "GITHUB_RESPONSE_INVALID", "Ambiguous GitHub evidence.", 502
                        )
                    seen.add(identifier)
            entries.extend(values)
            if len(entries) > 2048:
                raise DomainError(
                    "GITHUB_EVIDENCE_LIMIT", "GitHub evidence exceeded its bound.", 502
                )
            if len(values) < 100 or len(entries) == total:
                return entries
        raise DomainError("GITHUB_EVIDENCE_LIMIT", "GitHub pagination exceeded its bound.", 502)

    def rules(self):
        return self._pages("/rules/branches/" + quote(self.target.base_branch, safe=""))

    def ruleset(self, identifier):
        if type(identifier) is not int or identifier <= 0:
            raise DomainError("GITHUB_RULESET_INVALID", "Invalid repository ruleset.")
        raw = self._get(f"/rulesets/{identifier}", params={"includes_parents": "true"})
        if self._rule_observer is None:
            return raw
        return self._rule_observer.ruleset(self.target, identifier, raw)

    def publish_integration_check(self, prepare, expected_app_id):
        from app.routine_merge_authority import GOVERNANCE_CHECK

        return self._publish_protected_check(prepare, expected_app_id, GOVERNANCE_CHECK)

    def publish_independent_review_check(self, prepare, expected_app_id):
        from app.routine_merge_authority import REVIEW_CHECK

        return self._publish_protected_check(prepare, expected_app_id, REVIEW_CHECK)

    def _check_issuer(self, app_id, name):
        from app.routine_merge_authority import InstallationCredential

        if type(self._broker) is not InstallationCredential:
            raise DomainError(
                "ROUTINE_APP_INSTALLATION_CHANGED",
                "A protected check installation is required.",
                409,
            )
        self._broker.require_check(self.target, app_id, name)

    def _publish_protected_check(self, prepare, expected_app_id, check_name):
        """Bind the producer to the decision before either write preparation."""
        from app.routine_merge_authority import PreparedCheck

        def decision(*, original=None):
            self._check_issuer(expected_app_id, check_name)
            value = prepare()
            if (
                type(value) is not PreparedCheck
                or value.target != self.target
                or type(value.app_id) is not int
                or value.app_id != expected_app_id
                or value["name"] != check_name
                or value["status"] != "completed"
                or value["conclusion"] != "success"
            ):
                raise DomainError(
                    "ROUTINE_GOVERNANCE_CHECK_REQUIRED", "Invalid check binding.", 409
                )
            self._check_issuer(expected_app_id, check_name)
            # Refresh the exact remote decision after the last issuer
            # lookup. Finish local revocation reads before checking clocks.
            if original is not None:
                # Do not start new evidence reads on a lapsed decision.
                require_guard(original.recheck, "ROUTINE_GOVERNANCE_CHECK_CHANGED")
                require_guard(value.recheck, "ROUTINE_GOVERNANCE_CHECK_CHANGED")
                require_guard(value.evidence, "ROUTINE_GOVERNANCE_CHECK_CHANGED")
            require_guard(value.authority, "ROUTINE_GOVERNANCE_CHECK_CHANGED")
            if original is not None:
                # The last remote evidence and local authority reads may
                # outlive the App enrollment. This synchronous issuer veto
                # and the pinned withdrawal vetoes must be local and bounded.
                self._check_issuer(expected_app_id, check_name)
                require_guard(original.require_active, "ROUTINE_GOVERNANCE_CHECK_CHANGED")
                require_guard(value.require_active, "ROUTINE_GOVERNANCE_CHECK_CHANGED")
            require_guard(value.recheck, "ROUTINE_GOVERNANCE_CHECK_CHANGED")
            return value

        payload = decision()

        def before_send():
            require_guard(payload.recheck, "ROUTINE_GOVERNANCE_CHECK_CHANGED")
            final = decision(original=payload)
            require_guard(payload.recheck, "ROUTINE_GOVERNANCE_CHECK_CHANGED")
            # The proof reads can wait after the last issuer or control
            # lookup. Recheck the exact grant and native stop/isolation
            # boundaries before the final owner vetoes and clock samples.
            self._check_issuer(expected_app_id, check_name)
            require_guard(final.authority, "ROUTINE_GOVERNANCE_CHECK_CHANGED")
            require_guard(payload.authority, "ROUTINE_GOVERNANCE_CHECK_CHANGED")
            # Native authority can include a database handoff. The final
            # local enrollment veto must follow both of those waits.
            self._check_issuer(expected_app_id, check_name)
            require_guard(final.require_active, "ROUTINE_GOVERNANCE_CHECK_CHANGED")
            require_guard(payload.require_active, "ROUTINE_GOVERNANCE_CHECK_CHANGED")
            # No further file or network I/O before the final clocks.
            require_guard(final.clocks, "ROUTINE_GOVERNANCE_CHECK_CHANGED")
            require_guard(payload.clocks, "ROUTINE_GOVERNANCE_CHECK_CHANGED")
            if final.binding != payload.binding or dict(final) != dict(payload):
                raise DomainError(
                    "ROUTINE_GOVERNANCE_CHECK_CHANGED", "Integration check changed.", 409
                )

        result = self._request(
            "POST",
            self._prefix + "/check-runs",
            body=dict(payload),
            before_send=before_send,
            expected_status=201,
        )
        if (
            result.get("app", {}).get("id") != expected_app_id
            or not all(result.get(key) == payload[key] for key in payload)
            or type(result.get("id")) is not int
            or result["id"] <= 0
        ):
            raise DomainError("ROUTINE_GOVERNANCE_CHECK_CHANGED", "Integration check changed.", 409)
        return result["id"]

    def invalidate_integration_check(self, identifier, expected_app_id, before_send, *, expected):
        from app.routine_merge_authority import GOVERNANCE_CHECK

        self._invalidate_protected_check(
            identifier, expected_app_id, before_send, GOVERNANCE_CHECK, expected
        )

    def invalidate_independent_review_check(
        self, identifier, expected_app_id, before_send, *, expected, final_veto=None
    ):
        from app.routine_merge_authority import REVIEW_CHECK

        self._invalidate_protected_check(
            identifier, expected_app_id, before_send, REVIEW_CHECK, expected, final_veto=final_veto
        )

    def _invalidate_protected_check(
        self, identifier, expected_app_id, before_send, check_name, expected, *, final_veto=None
    ):
        from app.routine_merge_authority import REVIEW_CHECK

        try:
            binding = {key: expected[key] for key in ("head_sha", "external_id")}
            if (
                type(identifier) is not int
                or identifier <= 0
                or not re.fullmatch(r"[0-9a-f]{40}", binding["head_sha"])
                or not re.fullmatch(r"[0-9a-f]{64}", binding["external_id"])
            ):
                raise ValueError
        except (TypeError, KeyError, ValueError):
            raise DomainError(
                "ROUTINE_GOVERNANCE_CHECK_REQUIRED", "Invalid check binding.", 409
            ) from None
        path = f"/check-runs/{identifier}"

        def confirm(*, withdrawn=False):
            check = self._get(path)
            if (
                type(check.get("id")) is not int
                or check["id"] != identifier
                or check.get("name") != check_name
                or not isinstance(check.get("app"), dict)
                or type(check["app"].get("id")) is not int
                or check["app"]["id"] != expected_app_id
                or any(check.get(key) != value for key, value in binding.items())
                or (
                    withdrawn
                    and (check.get("status") != "completed" or check.get("conclusion") != "failure")
                )
            ):
                code = (
                    "ROUTINE_AUTOMATED_REVIEW_REQUIRED"
                    if withdrawn and check_name == REVIEW_CHECK
                    else "ROUTINE_GOVERNANCE_CHECK_CHANGED"
                )
                raise DomainError(code, "Protected check readback changed.", 409)

        self._check_issuer(expected_app_id, check_name)
        confirm()

        def authorized():
            self._check_issuer(expected_app_id, check_name)
            require_guard(before_send, "ROUTINE_GOVERNANCE_CHECK_CHANGED")
            self._check_issuer(expected_app_id, check_name)
            # Re-read the reason for withdrawal after the issuer lookup.
            # Recheck local enrollment after any resulting remote waits.
            require_guard(before_send, "ROUTINE_GOVERNANCE_CHECK_CHANGED")
            self._check_issuer(expected_app_id, check_name)
            if final_veto is not None:
                require_guard(final_veto, "ROUTINE_GOVERNANCE_CHECK_CHANGED")

        self._request(
            "PATCH",
            self._prefix + path,
            body={"status": "completed", "conclusion": "failure"},
            before_send=authorized,
        )
        confirm(withdrawn=True)

    def review_threads(self, number):
        if type(number) is not int or number <= 0:
            raise DomainError("GITHUB_PR_INVALID", "Invalid PR number.")
        query = REVIEW_THREADS_QUERY
        entries, after, cursors = [], None, set()
        head = None
        for _ in range(21):
            payload = self._request(
                "POST",
                "/graphql",
                body={
                    "query": query,
                    "variables": {
                        "owner": self.target.owner,
                        "name": self.target.name,
                        "number": number,
                        "after": after,
                    },
                },
            )
            try:
                if not isinstance(payload, dict) or payload.get("errors"):
                    raise ValueError
                repository = payload["data"]["repository"]
                pr = repository["pullRequest"]
                if (
                    repository["databaseId"] != self.target.repository_id
                    or pr["baseRefName"] != self.target.base_branch
                ):
                    raise ValueError
                if head is not None and pr["headRefOid"] != head:
                    raise ValueError
                head = pr["headRefOid"]
                connection = pr["reviewThreads"]
                nodes, info = connection["nodes"], connection["pageInfo"]
                if (
                    not isinstance(nodes, list)
                    or len(nodes) > 100
                    or type(info["hasNextPage"]) is not bool
                ):
                    raise ValueError
                entries.extend(nodes)
                if len(entries) > 2048:
                    raise ValueError
                if not info["hasNextPage"]:
                    return head, entries
                after = info["endCursor"]
                if not isinstance(after, str) or not after or len(after) > 500 or after in cursors:
                    raise ValueError
                cursors.add(after)
            except (KeyError, TypeError, ValueError):
                raise DomainError(
                    "GITHUB_REVIEW_EVIDENCE_INVALID", "Incomplete GitHub review evidence.", 502
                ) from None
        raise DomainError("GITHUB_EVIDENCE_LIMIT", "GitHub pagination exceeded its bound.", 502)

    def checks(self, sha, *, include_history=False):
        if not isinstance(sha, str) or not re.fullmatch(r"[a-f0-9]{40}", sha):
            raise DomainError("GITHUB_HEAD_INVALID", "Invalid commit SHA.")
        check_filter = "all" if include_history else "latest"
        return self._pages(f"/commits/{sha}/check-runs", "check_runs", {"filter": check_filter})

    def statuses(self, sha):
        if not isinstance(sha, str) or not re.fullmatch(r"[a-f0-9]{40}", sha):
            raise DomainError("GITHUB_HEAD_INVALID", "Invalid commit SHA.")
        return self._pages(f"/commits/{sha}/statuses")

    def reviews(self, number):
        if type(number) is not int or number <= 0:
            raise DomainError("GITHUB_PR_INVALID", "Invalid PR number.")
        return self._pages(f"/pulls/{number}/reviews")

    def comments(self, number):
        if type(number) is not int or number <= 0:
            raise DomainError("GITHUB_PR_INVALID", "Invalid PR number.")
        return self._pages(f"/pulls/{number}/comments")

    def eligible_reviewer(self, login, user_id):
        if (
            not isinstance(login, str)
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}(?:\[bot\])?", login)
            or type(user_id) is not int
            or user_id <= 0
        ):
            raise DomainError("GITHUB_REVIEWER_INVALID", "Invalid reviewer identity.", 502)
        try:
            payload = self._get("/collaborators/" + quote(login, safe="") + "/permission")
        except DomainError as error:
            if error.code in {"GITHUB_ACCESS_DENIED", "GITHUB_RESOURCE_UNAVAILABLE"}:
                return False
            raise
        try:
            if (
                payload["user"]["id"] != user_id
                or payload["user"]["login"].casefold() != login.casefold()
            ):
                raise ValueError
            return payload["permission"] in {"write", "admin", "maintain"}
        except (KeyError, TypeError, ValueError, AttributeError):
            raise DomainError(
                "GITHUB_REVIEWER_INVALID", "Reviewer permission identity unavailable.", 502
            ) from None
