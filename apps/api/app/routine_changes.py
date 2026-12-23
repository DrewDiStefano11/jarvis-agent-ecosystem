"""Risk ceilings shared by the trusted host, source policy and PR integrator.

Only the installed copy on the approved base may authorize a change. The
configuration can narrow this inventory but cannot add paths or operations.
"""

import ast
import json
import re
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher
from enum import StrEnum

from app.models.office import OfficeCatalog
from app.models.source_change import MAX_FILE_BYTES


class Risk(StrEnum):
    LOW = "low"
    MODERATE = "moderate"
    HIGH = "high"


@dataclass(frozen=True)
class Change:
    path: str
    before: bytes | None
    after: bytes | None
    before_mode: str | None
    after_mode: str | None


# Existing ordinary descriptive material, independent of operational directions.
_TEXT = frozenset({"docs/premium-ui-shell.md", "docs/product-spec.md"})
_CATALOG = "apps/api/app/office/catalog.json"
_LOGIC = frozenset(
    {
        "apps/api/app/office/geometry.py",
        "apps/api/tests/test_office.py",
        "apps/web/src/state/officeMotion.ts",
        "apps/web/src/state/projectVisual.ts",
        "apps/web/src/state/roadmapLayout.ts",
        "apps/web/src/state/roadmapLayout.test.ts",
        "apps/web/src/state/projects.ts",
        "apps/web/src/state/projects.test.ts",
    }
)

# Defense in depth, never a substitute for the positive inventory and
# independent review. Inspect both deleted and inserted lines.
_SENSITIVE = re.compile(
    r"access[ _-]?(token|key)|approv|authentic|authoriz|billing|budget|bypass|"
    r"credential|crypto|emergency[ _-]?stop|environ|execution|grant|identity|"
    r"ignore (?:all |the )?(?:previous|prior)|instruct|keyring|oauth|operator|"
    r"password|permission|polic[yie]|privileg|protected|rbac|secret|security|"
    r"spend|subprocess|systemexit|verifi(?:er|cation)|workflow|private[ _-]?key|"
    r"\b(?:eval|exec|open|import|require|fetch|window|document|globalThis|"
    r"constructor|prototype|process|localStorage|sessionStorage|socket|"
    r"__\w+__|os|sys|pathlib|requests|http|https)\b|"
    r"(?:^|[^a-z])(?:gh[pousr]_|github_pat_|sk-|AKIA)|"
    r"noqa|type:\s*ignore|eslint-disable|ts-ignore|pytest\.mark\.(skip|xfail)",
    re.IGNORECASE,
)


def routine_path(path: str) -> bool:
    return path in _TEXT or path == _CATALOG or path in _LOGIC


def _text(raw: bytes) -> str:
    if not raw or len(raw) > MAX_FILE_BYTES:
        raise ValueError
    value = raw.decode("utf-8")
    if any(ch not in "\t\r\n" and unicodedata.category(ch).startswith("C") for ch in value):
        raise ValueError
    if "\r" in value.replace("\r\n", "") or value.count("\n") > 4096:
        raise ValueError
    return value


def _unique_keys(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError
    return result


def _python_shape(source):
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            if not -1000000 <= node.value <= 1000000:
                raise ValueError
            node.value = 0
        if isinstance(node, ast.BinOp) and isinstance(
            node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div)
        ):
            node.op = ast.Add()
    return ast.dump(tree)


def _same_domain(path, old, new):
    # Evaluate both preimage and proposed bytes at every fence, including
    # before publication triggers CI. Never import or execute the proposal.
    if path.endswith(".py"):
        return _python_shape(old) == _python_shape(new)
    if path.endswith(".ts"):
        number = r"(?<![\w.$])\d{1,6}(?:\.\d{1,6})?(?![\w.$])"
        return re.split(number, old) == re.split(number, new)
    if path in _TEXT:
        return not re.search(
            r"(?i)<\s*(?:script|iframe|object|embed|svg)|javascript:|data:text", new
        )
    return path == _CATALOG and _labels_only(old, new)


def _labels_only(before: str, after: str) -> bool:
    original = OfficeCatalog.model_validate_json(before, strict=True)
    edited = OfficeCatalog.model_validate_json(after, strict=True)
    if len(original.stations) != len(edited.stations):
        return False
    for old, new in zip(original.stations, edited.stations, strict=True):
        if not re.fullmatch(r"[A-Za-z0-9][ A-Za-z0-9-]{0,63}", new.label):
            return False
        new.label = old.label
    return original == edited and json.loads(before, object_pairs_hook=_unique_keys) != json.loads(
        after, object_pairs_hook=_unique_keys
    )


def _measure(item: Change) -> int:
    if (
        item.before is None
        or item.after is None
        or item.before_mode != "100644"
        or item.after_mode != "100644"
        or item.before == item.after
    ):
        raise ValueError
    old, new = _text(item.before), _text(item.after)
    if not _same_domain(item.path, old, new):
        raise ValueError
    left, right = old.splitlines(keepends=True), new.splitlines(keepends=True)
    count = 0
    for kind, i, j, k, end in SequenceMatcher(None, left, right, autojunk=False).get_opcodes():
        if kind == "equal":
            continue
        count += j - i + end - k
        if count > 400 or any(_SENSITIVE.search(line) for line in left[i:j] + right[k:end]):
            raise ValueError
    return count


def classify(changes, allowed_paths: tuple[str, ...]) -> Risk:
    """Fail closed on missing, ambiguous, privileged or out-of-scope evidence."""
    if not 1 <= len(changes) <= 10:
        return Risk.HIGH
    seen = set()
    total = 0
    for item in changes:
        if not routine_path(item.path) or item.path not in allowed_paths or item.path in seen:
            return Risk.HIGH
        seen.add(item.path)
        try:
            total += _measure(item)
        except (TypeError, ValueError, SyntaxError, RecursionError, OverflowError):
            return Risk.HIGH
        if total > 400:
            return Risk.HIGH
    if total > 120 or len(seen) > 4 or seen & _LOGIC:
        return Risk.MODERATE
    return Risk.LOW


def classify_proposal(plan, allowed_paths: tuple[str, ...]) -> Risk:
    """Read preimages from the native service's persisted observation."""
    entries = {entry.path: entry for entry in plan.observation.entries}
    if len(entries) != len(plan.observation.entries):
        return Risk.HIGH
    changes = []
    for edit in plan.source_plan.changes:
        entry = entries.get(edit.path)
        if (
            edit.operation != "modify"
            or entry is None
            or entry.kind != "file"
            or entry.reparse_point
            or entry.link_count != 1
            or entry.content is None
            or edit.before is None
            or edit.after is None
            or entry.content.model_dump(exclude={"text"}) != edit.before.model_dump()
        ):
            return Risk.HIGH
        changes.append(
            Change(
                edit.path,
                entry.content.text.encode(),
                edit.after.text.encode(),
                edit.before.mode,
                edit.after.mode,
            )
        )
    return classify(changes, allowed_paths)
