from __future__ import annotations

import json
import time
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from app.runtime_supervisor.io import atomic_write_json, read_json, utc_now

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


def _valid_day(value: object) -> bool:
    if not isinstance(value, str):
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _sanitize_detail(detail: str | None) -> str | None:
    if detail is None:
        return None
    text = " ".join(str(detail).split())[:MAX_DETAIL_LENGTH]
    return text or None


def _counter_key(kind: str, component: str | None) -> str:
    return f"event.{kind}.{component}" if component else f"event.{kind}"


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
    day_key = timestamp.date().isoformat()
    path = reliability_path(runtime_home)
    # Never turn a read failure into an apparently fresh, empty history.
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        document = {}
    if not isinstance(document, dict):
        raise ValueError("Invalid supervisor reliability ledger")
    raw_days = document.get("days")
    days: dict[str, dict[str, int]] = {}
    if isinstance(raw_days, dict):
        for key, counters in raw_days.items():
            if not _valid_day(key) or not isinstance(counters, dict):
                continue
            cleaned = {
                name: value
                for name, value in counters.items()
                if isinstance(name, str)
                and isinstance(value, int)
                and not isinstance(value, bool)
                and value >= 0
            }
            if cleaned:
                days[key] = cleaned
    counters = days.setdefault(day_key, {})
    key = _counter_key(kind, component)
    counters[key] = counters.get(key, 0) + 1
    cutoff = timestamp.date() - timedelta(days=max(1, retention_days) - 1)
    days = {key: value for key, value in days.items() if date.fromisoformat(key) >= cutoff}
    raw_events = document.get("recentEvents")
    events = [
        event
        for event in (raw_events if isinstance(raw_events, list) else [])
        if isinstance(event, dict)
    ]
    retained_events = []
    for event in events:
        at_value = event.get("at")
        if isinstance(at_value, str) and len(at_value) >= 10:
            try:
                if date.fromisoformat(at_value[:10]) < cutoff:
                    continue
            except ValueError:
                pass
        retained_events.append(event)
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
        "updatedAt": utc_now(),
        "days": dict(sorted(days.items())),
        "recentEvents": events,
    }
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

    return summarize_ledger(
        read_json(reliability_path(runtime_home)) or {}, window_days=window_days, now=now
    )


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
                and value >= 0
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
