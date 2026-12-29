"""Join public rules with a separate, constrained observer's authenticated reads.

The callback is installed outside the repository. It accepts only a pinned repository
ID, operation, numeric ID and optional numeric version. The integrator never receives
a credential capable of reading privileged history or changing settings.
"""

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime

from app.core.errors import DomainError


def _positive(value):
    return type(value) is int and value > 0


def _require(value):
    if not value:
        raise ValueError


def _time(value):
    _require(type(value) is str)
    parsed = datetime.fromisoformat(value)
    _require(parsed.tzinfo is not None)
    return parsed.astimezone(UTC)


def _canonical(value):
    # JSON equality distinguishes booleans from numbers and freezes each read.
    payload = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    _require(len(payload) <= 1024 * 1024)
    return payload


def _unavailable():
    return DomainError("ROUTINE_DESTINATION_UNVERIFIED", "Rule observation unavailable.", 409)


@dataclass(frozen=True)
class ProtectedRuleObserver:
    """Separate host channel. No arbitrary URL, method, ref, credential or request body."""

    repository_id: int
    repository: str
    rule_ids: frozenset[int]
    suite_ids: frozenset[int]
    read: Callable = field(repr=False)

    def _bind(self, target):
        _require(
            _positive(self.repository_id)
            and self.repository_id == target.repository_id
            and self.repository == f"{target.owner}/{target.name}"
            and target.base_branch == "main"
            and type(self.rule_ids) is frozenset
            and 0 < len(self.rule_ids) <= 32
            and type(self.suite_ids) is frozenset
            and len(self.suite_ids) <= 32
            and all(map(_positive, self.rule_ids | self.suite_ids))
            and callable(self.read)
        )

    def _read(self, operation, identifier, version=None):
        return json.loads(_canonical(self.read(self.repository_id, operation, identifier, version)))

    def suite(self, target, suffix):
        try:
            self._bind(target)
            match = re.fullmatch(r"/rulesets/rule-suites/([1-9][0-9]{0,19})", suffix)
            _require(match is not None)
            identifier = int(match[1])
            _require(identifier in self.suite_ids)
            value = self._read("suite", identifier)
            _require(
                _positive(value["id"])
                and value["id"] == identifier
                and _positive(value["repository_id"])
                and value["repository_id"] == self.repository_id
            )
            return value
        except Exception:
            raise _unavailable() from None

    def _shape(self, value, identifier):
        _require(
            _positive(value["id"])
            and value["id"] == identifier
            and value["source_type"] == "Repository"
            and value["source"] == self.repository
            and value["target"] == "branch"
            and value["enforcement"] == "active"
            and type(value["rules"]) is list
            and type(value["conditions"]) is dict
        )
        return _canonical(
            {
                key: value[key]
                for key in (
                    "id",
                    "name",
                    "target",
                    "source_type",
                    "source",
                    "enforcement",
                    "conditions",
                    "rules",
                )
            }
        )

    def ruleset(self, target, identifier, public):
        """Confirm the latest version without treating an absent update flag as false."""
        try:
            self._bind(target)
            _require(_positive(identifier) and identifier in self.rule_ids)
            expected = self._shape(public, identifier)
            stamp = _time(public["updated_at"])
            current = self._read("detail", identifier)
            history = self._read("history", identifier)
            _require(type(history) is list and len(history) == 1)
            version = history[0]["version_id"]
            _require(_positive(version))
            latest = self._read("version", identifier, version)
            version_stamp = _time(latest["updated_at"])
            _require(
                _positive(latest["version_id"])
                and latest["version_id"] == version
                and version_stamp == _time(history[0]["updated_at"])
                and _canonical(latest["actor"]) == _canonical(history[0]["actor"])
            )
            # GitHub's version time can differ from the rule's own updated_at.
            # Historical state.updated_at is null on observed GitHub responses.
            state = latest["state"]
            _require(state["updated_at"] is None or _time(state["updated_at"]) == stamp)
            actors = current["bypass_actors"]
            _require(
                type(actors) is list and _canonical(state["bypass_actors"]) == _canonical(actors)
            )
            _require(self._shape(state, identifier) == expected)
            again = self._read("detail", identifier)
            _require(_canonical(self._read("history", identifier)) == _canonical(history))
            for row in (public, current, again):
                _require(
                    self._shape(row, identifier) == expected
                    and _time(row["updated_at"]) == stamp
                    and (
                        "version_id" not in row
                        or (_positive(row["version_id"]) and row["version_id"] == version)
                    )
                    and (
                        row is public
                        and "bypass_actors" not in row
                        or _canonical(row["bypass_actors"]) == _canonical(actors)
                    )
                )
            return {**current, "version_id": version, "history_updated_at": latest["updated_at"]}
        except Exception:
            raise _unavailable() from None
