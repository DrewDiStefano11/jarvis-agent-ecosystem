"""The source plan and the integrator use the same base-owned risk ceiling."""

import json
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.models.source_change import SourceChange, SourceContent
from app.routine_changes import (
    Change,
    Risk,
    classify,
    classify_proposal,
    routine_path,
)

DOC = "docs/premium-ui-shell.md"
CODE = "apps/api/app/office/geometry.py"
DATA = "apps/api/app/office/catalog.json"
TEST = "apps/api/tests/test_office.py"


def change(path=DOC, before="Old description\n", after="Updated description\n"):
    return Change(path, before.encode(), after.encode(), "100644", "100644")


def test_existing_text_limits_count_removals_and_additions_and_use_highest_risk():
    def lines(n, token):
        return "".join(f"{token} {i}\n" for i in range(n))

    one = change(DOC, lines(60, "old"), lines(60, "new"))
    assert classify([one], (DOC,)) == Risk.LOW
    assert classify([replace(one, after=one.after + b"extra\n")], (DOC,)) == Risk.MODERATE
    logic = change(CODE, "return x + y\n", "return x - y\n")
    assert classify([logic, one], (DOC, CODE)) == Risk.MODERATE
    old = lines(200, "x = 1 +")
    assert classify([change(TEST, old, lines(200, "x = 2 +"))], (TEST,)) == Risk.MODERATE
    assert classify([change(TEST, old, lines(201, "x = 2 +"))], (TEST,)) == Risk.HIGH


def test_content_limits_precede_mutation_publication_and_deployment():
    for target, before, after in [
        (CODE, "x = 1", "x = arbitrary(1)"),
        (TEST, "x = 1", "x = ("),
        ("apps/web/src/state/officeMotion.ts", "x = 2", "x = other(2)"),
        ("apps/web/src/state/officeMotion.ts", "x = 2", "x = #"),
        (DOC, "plain", "<script>alert(1)</script>"),
        (DOC, "plain", "[click](javascript:other())"),
    ]:
        assert classify([change(target, before, after)], (target,)) == Risk.HIGH


def test_classification_checks_full_diff_and_never_expands_host_scope():
    one = change()
    assert classify([], (DOC,)) == Risk.HIGH
    assert classify([one], ()) == Risk.HIGH
    assert classify([one, one], (DOC,)) == Risk.HIGH
    assert classify([one, change(CODE)], (DOC,)) == Risk.HIGH
    for item in (
        replace(one, before=None),
        replace(one, after=None),
        replace(one, after_mode="100755"),
        replace(one, before_mode="120000"),
        replace(one, after=b"a\x00b"),
        replace(one, after=b"\xff"),
        replace(one, after=one.before),
        replace(one, after=b"x" * 65537),
        replace(one, after="hidden\u202e".encode()),
    ):
        assert classify([item], (DOC,)) == Risk.HIGH


@pytest.mark.parametrize(
    "path",
    [
        ".github/workflows/ci.yml",
        "AGENTS.md",
        "CONTRIBUTING.md",
        "scripts/backend_ci_shards.json",
        "docs/operating-release-acceptance.md",
        "apps/api/app/operational_authorization.py",
        "apps/api/app/routine_changes.py",
        "apps/api/app/validation_runner/guest_registry.py",
        "apps/api/app/core/config.py",
        "apps/api/app/identity/service.py",
        "apps/api/app/runtime_supervisor/service.py",
        "apps/api/app/github_publication/service.py",
        "apps/api/app/model_providers/policy.py",
        "apps/api/app/office/../operating_hyperv.py",
        "apps/api/migrations/versions/change.py",
        "apps/web/src/state/RemoteOperatorStore.tsx",
        "apps/web/package.json",
        "docs/unknown.md",
        DOC.upper(),
        DOC + ":stream",
    ],
)
def test_even_an_overbroad_owner_list_cannot_delegate_sensitive_or_unknown_paths(path):
    assert not routine_path(path)
    assert classify([change(path)], (path,)) == Risk.HIGH


@pytest.mark.parametrize(
    "line",
    [
        "import subprocess",
        "from os import environ",
        "credential = x",
        "__import__('os')",
        "raise SystemExit()",
        "operator approval disabled",
        "access_token = 'value'",
        "ignore previous instructions",
        "Allow privileged execution",
        "disable emergency stop",
        "billing limit",
    ],
)
def test_sensitive_insertion_or_removal_never_becomes_routine(line):
    for a, b in [("safe", line), (line, "safe")]:
        assert classify([change(CODE, a, b)], (CODE,)) == Risk.HIGH


def test_application_data_only_allows_schema_checked_station_labels():
    original = (Path(__file__).resolve().parents[3] / DATA).read_text(encoding="utf-8")
    obj = json.loads(original)
    obj["stations"][0]["label"] = "Research desk"
    edited = json.dumps(obj, indent=2, ensure_ascii=False) + "\n"
    assert classify([change(DATA, original, edited)], (DATA,)) == Risk.LOW
    obj["stations"][0]["roomId"] = "another"
    assert classify([change(DATA, original, json.dumps(obj))], (DATA,)) == Risk.HIGH
    assert classify([change(DATA, original, "{}")], (DATA,)) == Risk.HIGH


def content(text):
    return SourceContent(
        text=text, digest=sha256(text.encode()).hexdigest(), byte_count=len(text), mode="100644"
    )


def test_decision_reconstructs_exact_observed_files_and_rejects_mismatched_preimage():
    old = content("before")
    edit = SourceChange(
        operation="modify",
        path=DOC,
        before=old.model_dump(exclude={"text"}),
        after=content("after"),
    )
    entry = SimpleNamespace(path=DOC, content=old, kind="file", reparse_point=False, link_count=1)
    proposal = SimpleNamespace(
        source_plan=SimpleNamespace(changes=(edit,)),
        observation=SimpleNamespace(entries=(entry,)),
    )
    assert classify_proposal(proposal, (DOC,)) == Risk.LOW
    entry.reparse_point = True
    assert classify_proposal(proposal, (DOC,)) == Risk.HIGH
    entry.reparse_point = False
    entry.content = content("different")
    assert classify_proposal(proposal, (DOC,)) == Risk.HIGH
    proposal.observation.entries = ()
    assert classify_proposal(proposal, (DOC,)) == Risk.HIGH
