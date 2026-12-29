from __future__ import annotations

import json
import os
import re
import stat
import time
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, BinaryIO

from app.runtime_supervisor.io import atomic_write_json, utc_now

SCHEMA_VERSION = 1
RELIABILITY_FILENAME = "reliability.json"
DEFAULT_WINDOW_DAYS = 7
RETENTION_DAYS = 14
MAX_RECENT_EVENTS = 100
MAX_DETAIL_LENGTH = 240
COMPONENTS = ("api", "web", "autonomous_worker")


def reliability_path(runtime_home: Path) -> Path:
    return runtime_home / RELIABILITY_FILENAME


def _as_utc(value: datetime | None) -> datetime:
    current = datetime.now(UTC) if value is None else value
    if current.tzinfo is None:
        return current.replace(tzinfo=UTC)
    return current.astimezone(UTC)


def ledger_snapshot(path: Path) -> tuple[dict[str, Any], str | None]:
    """Read a single bounded file. Reject ambiguous JSON and duplicate keys."""

    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("duplicate ledger key")
        return result

    try:
        with path.open("rb") as stream:
            data = stream.read(1_048_577)
        if len(data) > 1_048_576:
            raise ValueError("oversized ledger")
        value = json.loads(data.decode("utf-8"), object_pairs_hook=unique)
        if not isinstance(value, dict):
            return {}, "invalid"
        json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
        return value, None
    except FileNotFoundError:
        return {}, "missing"
    except (OSError, ValueError, RecursionError, OverflowError):
        return {}, "invalid"


def ledger_timestamp(value: object) -> datetime:
    # fromisoformat normalizes offset minutes such as +00:99, changing
    # both UTC date coverage and elapsed time. Reject them before conversion.
    if not isinstance(value, str) or not re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}[T ][0-9]{2}:[0-9]{2}"
        r"(?::[0-9]{2}(?:\.[0-9]{1,6})?)?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])",
        value,
    ):
        raise ValueError("expected an ISO date and time with Z or a signed HH:MM offset")
    return datetime.fromisoformat(value)


def ledger_integrity(
    document: dict[str, Any], summary: dict[str, Any], now: datetime
) -> tuple[bool, bool]:
    """Check the supervisor counter vocabulary and reconcile the retained event tail."""
    names = {
        "supervisor.activeDay",
        "supervisor.started",
        "supervisor.cleanShutdown",
        "supervisor.uncleanShutdownDetected",
        "supervisor.failed",
        "ollama.unavailable",
        "ollama.recovered",
        "backup.success",
        "backup.failure",
    }
    pairs = {(name, None): "event." + name for name in names}
    pairs["worker.livenessRecovery", "autonomous_worker"] = (
        "event.worker.livenessRecovery.autonomous_worker"
    )
    pairs.update(
        {
            (kind, name): f"event.{kind}.{name}"
            for name in COMPONENTS
            for kind in (
                "process.started",
                "process.startupTimeout",
                "process.failure",
                "process.terminationFailure",
            )
        }
    )
    permitted = set(pairs.values())
    days = document.get("days")
    events = document.get("recentEvents")
    valid = (
        set(document) == {"schemaVersion", "updatedAt", "days", "recentEvents"}
        and type(document.get("schemaVersion")) is int
        and document["schemaVersion"] == SCHEMA_VERSION
        and isinstance(days, dict)
        and bool(days)
        and isinstance(events, list)
        and 0 < len(events) <= MAX_RECENT_EVENTS
    )
    failed = False
    total = 0
    updated = None
    try:
        stamp = ledger_timestamp(document["updatedAt"])
        if stamp.utcoffset() is None or stamp > now:
            valid = False
        else:
            updated = stamp.astimezone(UTC)
    except (TypeError, ValueError, KeyError, OverflowError):
        valid = False
    for day, counters in days.items() if isinstance(days, dict) else ():
        try:
            bucket = date.fromisoformat(day)
            if (
                bucket.isoformat() != day
                or updated is None
                or bucket > updated.date()
                or day > summary["windowEnd"]
            ):
                valid = False
        except ValueError:
            valid = False
        if (
            not isinstance(counters, dict)
            or not counters
            or any(
                key not in permitted or type(value) is not int or not 0 < value < 2**63
                for key, value in counters.items()
            )
        ):
            valid = False
        else:
            total += sum(counters.values())
    if not isinstance(events, list) or len(events) != min(MAX_RECENT_EVENTS, total):
        valid = False
    tail = {}
    first_day = previous_day = None
    for item in events if isinstance(events, list) else ():
        try:
            if not isinstance(item, dict) or set(item) != {"at", "kind", "component", "detail"}:
                valid = False
            at = ledger_timestamp(item["at"])
            if at.utcoffset() is None or at > now:
                valid = False
                continue
            if updated is None or at > updated:
                valid = False
            day = at.astimezone(UTC).date().isoformat()
            kind = item["kind"]
            if summary["windowStart"] <= day <= summary["windowEnd"] and kind in (
                "supervisor.failed",
                "process.terminationFailure",
            ):
                failed = True
            # Identify a definite failure even if other fields are malformed.
            # Retention can truncate the oldest UTC day, never a newer one.
            if previous_day and day < previous_day:
                valid = False
            previous_day = day
            first_day = first_day or day
            key = pairs[kind, item["component"]]
            detail = item["detail"]
            if detail is not None:
                if not isinstance(detail, str) or not 1 <= len(detail) <= MAX_DETAIL_LENGTH:
                    valid = False
                else:
                    # The writer collapses whitespace before truncating. An
                    # exact-limit prefix can therefore end at a single space.
                    normalized = " ".join(detail.split())
                    if detail != normalized and not (
                        len(detail) == MAX_DETAIL_LENGTH and detail == normalized + " "
                    ):
                        valid = False
            tail[day, key] = tail.get((day, key), 0) + 1
            count = days[day][key]
            if key not in permitted or type(count) is not int or count < tail[day, key]:
                valid = False
        except (KeyError, ValueError, TypeError, OverflowError):
            valid = False
    if valid and first_day is not None:
        for day, counters in days.items():
            if day > first_day and any(
                tail.get((day, key)) != count for key, count in counters.items()
            ):
                valid = False
    return valid, failed


def _check_history(document: dict[str, Any], now: datetime) -> None:
    window = {"windowStart": date.min.isoformat(), "windowEnd": now.date().isoformat()}
    if not ledger_integrity(document, window, now)[0]:
        raise ValueError("Invalid supervisor reliability ledger")


def _sanitize_detail(detail: str | None) -> str | None:
    if detail is None:
        return None
    text = " ".join(str(detail).split())[:MAX_DETAIL_LENGTH]
    return text or None


def _counter_key(kind: str, component: str | None) -> str:
    return f"event.{kind}.{component}" if component else f"event.{kind}"


def _gap_path(runtime_home: Path, day: date) -> Path:
    return runtime_home / f"reliability-gap-{day.isoformat()}.flag"


def mark_write_gap(runtime_home: Path, day: date) -> None:
    try:
        with _gap_path(runtime_home, day).open("xb") as stream:
            os.fsync(stream.fileno())
    except FileExistsError:
        pass


# A data-free fallback for transient marker reads and a full/unwritable
# directory. Hold a verified file handle for the lifetime of the owner.
# Never resolve a fresh writable path while root ownership is uncertain.
_GAP_DATES = "reliability-write-gaps.log"
_MAX_GAP_BYTES = 65536


def _gap_dates(stream: BinaryIO) -> set[date]:
    data = stream.read(_MAX_GAP_BYTES + 1)
    if len(data) > _MAX_GAP_BYTES or len(data) % 11:
        raise ValueError("Malformed reliability write history")
    days = set()
    for offset in range(0, len(data), 11):
        entry = data[offset : offset + 11]
        day = date.fromisoformat(entry[:10].decode("ascii"))
        if (day.isoformat() + "\n").encode("ascii") != entry:
            raise ValueError("Invalid reliability write date")
        days.add(day)
    return days


def _ordinary_history(path: Path):
    info = path.lstat()
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_nlink != 1
        or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise ValueError("Invalid reliability write history file")
    return info


def _existing_history(path: Path, *, writable=False):
    info = _ordinary_history(path)
    stream = path.open("r+b" if writable else "rb", buffering=0)
    try:
        if not os.path.samestat(info, os.fstat(stream.fileno())):
            raise ValueError("Reliability write history changed")
        return stream, _gap_dates(stream)
    except BaseException:
        stream.close()
        raise


class WriteGapHistory:
    """Opened under both lifetime locks. Store at most one UTC date per affected day."""

    def __init__(self, home: Path):
        path = home / _GAP_DATES
        try:
            self.stream = path.open("xb", buffering=0)
            self.days: set[date] = set()
        except FileExistsError:
            self.stream, self.days = _existing_history(path, writable=True)

    def close(self) -> None:
        self.stream.close()

    def miss(self, day: date) -> None:
        if day in self.days:
            return
        payload = (day.isoformat() + "\n").encode("ascii")
        end = self.stream.seek(0, os.SEEK_END)
        if end + len(payload) > _MAX_GAP_BYTES or self.stream.write(payload) != len(payload):
            raise OSError("Cannot retain the missed reliability date")
        os.fsync(self.stream.fileno())
        self.days.add(day)


def has_write_gap(runtime_home: Path, summary: dict[str, Any]) -> bool:
    """Check only covered dates. A marker needs no contents or read access."""
    start = date.fromisoformat(summary["windowStart"])
    end = date.fromisoformat(summary["windowEnd"])
    try:
        stream, days = _existing_history(runtime_home / _GAP_DATES)
    except FileNotFoundError:
        pass  # A legacy installation may have only the ledger.
    except (OSError, ValueError):
        return True
    else:
        stream.close()
        if any(start <= day <= end for day in days):
            return True
    for offset in range(summary["windowDays"]):
        try:
            _gap_path(runtime_home, start + timedelta(days=offset)).lstat()
        except FileNotFoundError:
            continue
        except OSError:
            return True
        return True
    return False


def record_event(
    runtime_home: Path,
    kind: str,
    *,
    component: str | None = None,
    detail: str | None = None,
    at: datetime | None = None,
    retention_days: int = RETENTION_DAYS,
) -> dict[str, Any]:
    """Append one bounded counter/event to the durable reliability ledger.

    The ledger is intentionally separate from the application SQLite database:
    it must remain writable while the API is down, migrating, or failing.  The
    runtime-home ownership marker is the supervisor's responsibility; callers
    only pass verified homes.
    """

    timestamp = _as_utc(at)
    try:
        return _append_event(runtime_home, kind, component, detail, timestamp, retention_days)
    except (OSError, ValueError, TypeError, RecursionError, OverflowError):
        # An older complete ledger can survive even a lost fatal event.
        # Create a separate presence-only marker without touching previous
        # evidence. Later successful appends must never clear it.
        try:
            mark_write_gap(runtime_home, timestamp.date())
        except OSError as error:
            raise OSError("Reliability event and write-gap marker both failed") from error
        raise


def _append_event(runtime_home, kind, component, detail, timestamp, retention_days):
    day_key = timestamp.date().isoformat()
    path = reliability_path(runtime_home)
    # Never repair or truncate evidence as a side effect of appending.
    # The same rules apply to the writer and to the acceptance reader.
    document, problem = ledger_snapshot(path)
    updated_at = utc_now()
    current = ledger_timestamp(updated_at).astimezone(UTC)
    if problem == "invalid":
        raise ValueError("Invalid supervisor reliability ledger")
    if problem is None:
        _check_history(document, current)
    days = document.get("days", {})
    counters = days.setdefault(day_key, {})
    key = _counter_key(kind, component)
    counters[key] = counters.get(key, 0) + 1
    cutoff = timestamp.date() - timedelta(days=max(1, retention_days) - 1)
    days = {key: value for key, value in days.items() if date.fromisoformat(key) >= cutoff}
    retained_events = [
        event
        for event in document.get("recentEvents", [])
        if ledger_timestamp(event["at"]).astimezone(UTC).date() >= cutoff
    ]
    events = retained_events[-(MAX_RECENT_EVENTS - 1) :] if MAX_RECENT_EVENTS > 1 else []
    events.append(
        {
            "at": timestamp.isoformat().replace("+00:00", "Z"),
            "kind": kind,
            "component": component,
            "detail": _sanitize_detail(detail),
        }
    )
    updated = {
        "schemaVersion": SCHEMA_VERSION,
        "updatedAt": updated_at,
        "days": dict(sorted(days.items())),
        "recentEvents": events,
    }
    _check_history(updated, current)
    # A short concurrent read of the destination can block Windows
    # os.replace. Retry only this single-writer ledger, keeping the event
    # and counters fixed. Other supervisor writes keep their own fences.
    for delay in (0.01, 0.02, 0.04, 0.08):
        try:
            atomic_write_json(path, updated)
            return updated
        except PermissionError as error:
            if getattr(error, "winerror", None) not in {5, 32, 33} or error.filename2 != str(path):
                raise
            time.sleep(delay)
    atomic_write_json(path, updated)
    return updated


def _assess(summary: dict[str, Any]) -> str:
    if summary["supervisorFailures"] > 0 or summary["terminationFailures"] > 0:
        return "fail"
    if summary["activeDays"] != summary["windowDays"] or summary["supervisorStarts"] < 1:
        return "blocked"
    return "pass"


def summarize(
    runtime_home: Path,
    *,
    window_days: int = DEFAULT_WINDOW_DAYS,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Aggregate bounded reliability counters over a rolling UTC-day window."""

    document, problem = ledger_snapshot(reliability_path(runtime_home))
    summary = summarize_ledger(document, window_days=window_days, now=now)
    # Partial counters can help diagnosis, but cannot prove success.
    if summary["status"] == "pass" and (
        problem
        or not ledger_integrity(document, summary, datetime.now(UTC))[0]
        or has_write_gap(runtime_home, summary)
    ):
        summary["status"] = "blocked"
    return summary


def summarize_ledger(
    document: dict[str, Any], *, window_days: int, now: datetime | None = None
) -> dict[str, Any]:
    """Aggregate one snapshot. Diagnostic readers tolerate incomplete counters."""
    window_days = max(1, min(int(window_days), 60))
    current = _as_utc(now)
    today = current.date()
    start_day = today - timedelta(days=window_days - 1)
    raw_days = document.get("days")
    days = raw_days if isinstance(raw_days, dict) else {}
    totals: dict[str, int] = {}
    observed_days: list[str] = []
    active_days = 0
    heartbeat = _counter_key("supervisor.activeDay", None)
    last_event_at: str | None = None
    for offset in range(window_days):
        day_key = (start_day + timedelta(days=offset)).isoformat()
        counters = days.get(day_key)
        if not isinstance(counters, dict) or not counters:
            continue
        observed_days.append(day_key)
        for key, value in counters.items():
            if (
                isinstance(key, str)
                and isinstance(value, int)
                and not isinstance(value, bool)
                and 0 <= value < 2**63
            ):
                totals[key] = totals.get(key, 0) + value
                if key == heartbeat and value > 0:
                    active_days += 1

    def total(kind: str, component: str | None = None) -> int:
        return totals.get(_counter_key(kind, component), 0)

    def component_total(kind: str) -> int:
        return sum(total(kind, name) for name in COMPONENTS) + total(kind)

    raw_events = document.get("recentEvents")
    recent_events = [
        {
            "at": str(event.get("at"))[:64],
            "kind": str(event.get("kind"))[:80],
            "component": str(event["component"])[:80]
            if event.get("component") is not None
            else None,
            "detail": _sanitize_detail(
                event.get("detail") if isinstance(event.get("detail"), str) else None
            ),
        }
        for event in (raw_events if isinstance(raw_events, list) else [])
        if isinstance(event, dict) and isinstance(event.get("kind"), str)
    ][-20:]
    if recent_events:
        last_event_at = recent_events[-1]["at"]
    summary: dict[str, Any] = {
        "schemaVersion": SCHEMA_VERSION,
        "generatedAt": utc_now(),
        "windowDays": window_days,
        "windowStart": start_day.isoformat(),
        "windowEnd": today.isoformat(),
        "observedDays": len(observed_days),
        "observedDayList": observed_days,
        "windowComplete": len(observed_days) >= window_days,
        "activeDays": active_days,
        "supervisorStarts": total("supervisor.started"),
        "cleanShutdowns": total("supervisor.cleanShutdown"),
        "supervisorFailures": total("supervisor.failed"),
        "uncleanShutdownsDetected": total("supervisor.uncleanShutdownDetected"),
        "terminationFailures": component_total("process.terminationFailure"),
        "processFailures": {name: total("process.failure", name) for name in COMPONENTS},
        "processStarts": {name: total("process.started", name) for name in COMPONENTS},
        "startupTimeouts": {name: total("process.startupTimeout", name) for name in COMPONENTS},
        "workerLivenessRecoveries": component_total("worker.livenessRecovery"),
        "backupSuccesses": total("backup.success"),
        "backupFailures": total("backup.failure"),
        "ollamaUnavailableObservations": total("ollama.unavailable"),
        "ollamaRecoveries": total("ollama.recovered"),
        "lastEventAt": last_event_at,
        "recentEvents": recent_events,
    }
    summary["status"] = _assess(summary)
    return summary
