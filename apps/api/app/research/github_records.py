"""Fixed official API paths and bounded public facts; repository text is data."""

import base64
import binascii
import re
from copy import deepcopy
from datetime import UTC, datetime
from hashlib import sha1, sha256
from urllib.parse import urlencode

from app.context.security import redact_sensitive_data
from app.core.errors import DomainError
from app.models.research_search import SearchCandidate, SearchQuery
from app.research_search import normalize_candidates


def fail(code="RESEARCH_RESPONSE_INVALID", status=409):
    raise DomainError(
        code, "Native repository research requires valid bounded evidence.", status
    ) from None


def hex40(value):
    if not isinstance(value, str) or re.fullmatch(r"[a-f0-9]{40}", value) is None:
        fail()
    return value


def text(value, maximum=500):
    if not isinstance(value, str) or len(value) > maximum or any(ord(c) < 32 for c in value):
        return None
    return None if redact_sensitive_data(value)[1] else value


def steps(plan):
    if plan.scope.operation == "source":
        return 3 + len(plan.scope.source_path.split("/"))
    return 3 + len(plan.scope.files) if plan.scope.operation == "evidence" else 1


def path(plan, step, facts):
    scope = plan.scope
    if type(step) is not int or not 0 <= step < steps(plan):
        fail("RESEARCH_STEP_INVALID")
    if scope.operation == "bootstrap":
        return "/rate_limit"
    if scope.operation == "search":
        return "/search/repositories?" + urlencode(
            {"q": scope.query + " is:public", "per_page": 3, "page": 1}
        )
    pin = scope.repository
    prefix = "/repos/" + pin.name
    if step == 0:
        return prefix
    if step == 1:
        return prefix + "/git/commits/" + pin.commit
    if step == 2:
        return prefix + "/git/trees/" + hex40(facts.get("tree"))
    if scope.operation == "source":
        if step < steps(plan) - 1:
            return prefix + "/git/trees/" + hex40(facts.get("tree"))
        return prefix + "/git/blobs/" + hex40(facts["files"][scope.source_path]["blob"])
    selected = facts["files"][scope.files[step - 3]]
    return prefix + "/git/blobs/" + hex40(selected["blob"]) if selected["present"] else None


def public_repository(payload, *, pin=None):
    if (
        not isinstance(payload, dict)
        or payload.get("private") is not False
        or payload.get("visibility") != "public"
    ):
        fail("RESEARCH_PUBLIC_REPOSITORY_REQUIRED", 403)
    identity, name = payload.get("id"), payload.get("full_name")
    if (
        type(identity) is not int
        or identity <= 0
        or not isinstance(name, str)
        or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9][A-Za-z0-9._-]{0,99}", name)
        is None
    ):
        fail()
    if pin is not None and (
        identity != pin.repository_id or name.casefold() != pin.name.casefold()
    ):
        fail("RESEARCH_REPOSITORY_IDENTITY_CHANGED")
    license_info = payload.get("license")
    return {
        "repository_id": identity,
        "name": name,
        "description": text(payload.get("description")),
        "default_branch": text(payload.get("default_branch"), 240),
        "license_identifier": text(license_info.get("spdx_id"), 100)
        if isinstance(license_info, dict)
        else None,
        "pushed_at": text(payload.get("pushed_at"), 40),
        "archived": payload.get("archived") if type(payload.get("archived")) is bool else None,
        "stars": payload.get("stargazers_count")
        if type(payload.get("stargazers_count")) is int
        and 0 <= payload["stargazers_count"] <= 1_000_000_000
        else None,
        "security_review": "unknown",
        "dependency_review": "unknown",
        "test_coverage": None,
    }


def parse(plan, step, payload, previous, now=None):
    scope, facts = plan.scope, deepcopy(previous)
    if not isinstance(payload, dict):
        fail()
    if scope.operation == "bootstrap":
        # Quota interpretation is separately resource-specific in the native ledger.
        return {"resources_observed": ["core", "search"]}
    if scope.operation == "search":
        items = payload.get("items")
        if (
            not isinstance(items, list)
            or len(items) > 3
            or payload.get("incomplete_results") is not False
        ):
            fail()
        repositories = [public_repository(item) for item in items]
        if len({item["repository_id"] for item in repositories}) != len(repositories):
            fail()
        query = SearchQuery(query=scope.query)
        batch = normalize_candidates(
            query,
            "github-public",
            [
                SearchCandidate(
                    title=item["name"],
                    url="https://github.com/" + item["name"],
                    snippet=item["description"],
                )
                for item in repositories
            ],
            retrieved_at=now or datetime.now(UTC),
            maximum_results=3,
        )
        return {
            "query": scope.query,
            "repositories": repositories,
            "search": batch.model_dump(mode="json"),
        }
    if step == 0:
        facts = {"repository": public_repository(payload, pin=scope.repository), "files": {}}
        if scope.operation == "source":
            facts["source_reference"] = {
                "path": scope.source_path,
                "license_evaluation_id": scope.evaluation_record_id,
            }
        return facts
    if step == 1:
        if payload.get("sha") != scope.repository.commit or not isinstance(
            payload.get("tree"), dict
        ):
            fail("RESEARCH_PIN_CHANGED")
        facts["commit"] = hex40(payload["sha"])
        facts["tree"] = hex40(payload["tree"].get("sha"))
        return facts
    if step == 2 or (scope.operation == "source" and step < steps(plan) - 1):
        entries = payload.get("tree")
        if (
            payload.get("sha") != facts["tree"]
            or payload.get("truncated") is not False
            or not isinstance(entries, list)
            or len(entries) > 1024
        ):
            fail("RESEARCH_TREE_UNAVAILABLE")
        if scope.operation == "source":
            parts = scope.source_path.split("/")
            found = [
                item
                for item in entries
                if isinstance(item, dict) and item.get("path") == parts[step - 2]
            ]
            if len(found) != 1:
                fail("RESEARCH_SOURCE_PATH_UNAVAILABLE")
            item = found[0]
            if step < steps(plan) - 2:
                if item.get("type") != "tree" or item.get("mode") != "040000":
                    fail("RESEARCH_FILE_TYPE_DENIED", 403)
                facts["tree"] = hex40(item.get("sha"))
            else:
                if item.get("type") != "blob" or item.get("mode") not in {"100644", "100755"}:
                    fail("RESEARCH_FILE_TYPE_DENIED", 403)
                if type(item.get("size")) is not int or not 0 <= item["size"] <= 65536:
                    fail("RESEARCH_BLOB_LIMIT")
                facts["files"][scope.source_path] = {
                    "present": True,
                    "blob": hex40(item.get("sha")),
                }
            return facts
        for selected in scope.files:
            found = [
                item for item in entries if isinstance(item, dict) and item.get("path") == selected
            ]
            if len(found) > 1:
                fail()
            if not found:
                facts["files"][selected] = {"present": False}
                continue
            item = found[0]
            if item.get("type") != "blob" or item.get("mode") not in {"100644", "100755"}:
                fail("RESEARCH_FILE_TYPE_DENIED", 403)
            facts["files"][selected] = {"present": True, "blob": hex40(item.get("sha"))}
        return facts
    selected = facts["files"][
        scope.source_path if scope.operation == "source" else scope.files[step - 3]
    ]
    if not selected["present"]:
        return facts
    encoded = payload.get("content")
    if (
        payload.get("sha") != selected["blob"]
        or payload.get("encoding") != "base64"
        or not isinstance(encoded, str)
        or len(encoded) > 90000
    ):
        fail("RESEARCH_BLOB_INVALID")
    try:
        raw = base64.b64decode(encoded.replace("\n", ""), validate=True)
        if len(raw) > 65536 or payload.get("size") != len(raw):
            fail("RESEARCH_BLOB_LIMIT")
        if sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest() != selected["blob"]:
            fail("RESEARCH_BLOB_INVALID")
        decoded = raw.decode("utf-8")
    except (ValueError, UnicodeError, binascii.Error):
        fail("RESEARCH_BLOB_INVALID")
    sensitive = bool(redact_sensitive_data(decoded)[1])
    selected.update(
        {"sha256": sha256(raw).hexdigest(), "bytes": len(raw), "content_available": not sensitive}
    )
    if not sensitive:
        selected["text"] = decoded
    else:
        selected["withheld"] = "sensitive_content"
    return facts
