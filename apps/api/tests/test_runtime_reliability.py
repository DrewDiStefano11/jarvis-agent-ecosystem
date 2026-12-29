from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.runtime_supervisor.reliability import (
    MAX_DETAIL_LENGTH,
    MAX_RECENT_EVENTS,
    RETENTION_DAYS,
    record_event,
    summarize,
)


def test_rolling_window_records_active_days_and_passes_complete_week(tmp_path: Path) -> None:
    now = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
    start = now - timedelta(days=6)
    record_event(tmp_path, "supervisor.started", at=start, detail="instance=test")
    for offset in range(7):
        record_event(
            tmp_path,
            "supervisor.activeDay",
            at=start + timedelta(days=offset, hours=1),
            detail=f"day={offset}",
        )
    summary = summarize(tmp_path, window_days=7, now=now)
    assert summary["windowDays"] == 7
    assert summary["observedDays"] == 7
    assert summary["windowComplete"] is True
    assert summary["activeDays"] == 7
    assert summary["supervisorStarts"] == 1
    assert summary["status"] == "pass"


def test_incomplete_window_blocks_reliability_assessment(tmp_path: Path) -> None:
    now = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
    record_event(tmp_path, "supervisor.started", at=now - timedelta(days=5))
    for offset in range(6):
        record_event(
            tmp_path,
            "supervisor.activeDay",
            at=now - timedelta(days=5) + timedelta(days=offset),
        )
    summary = summarize(tmp_path, window_days=7, now=now)
    assert summary["observedDays"] == 6
    assert summary["windowComplete"] is False
    assert summary["status"] == "blocked"
    empty = summarize(tmp_path / "missing", window_days=7, now=now)
    assert empty["observedDays"] == 0
    assert empty["status"] == "blocked"


def test_events_and_restarts_cannot_make_up_for_missing_heartbeat_days(tmp_path: Path) -> None:
    now = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
    start = now - timedelta(days=6)
    record_event(tmp_path, "supervisor.started", at=start)
    record_event(tmp_path, "backup.success", at=start)
    for offset in range(1, 7):
        record_event(tmp_path, "supervisor.activeDay", at=start + timedelta(days=offset))
    record_event(tmp_path, "supervisor.activeDay", at=now)

    summary = summarize(tmp_path, window_days=7, now=now)
    assert summary["windowComplete"] is True
    assert summary["activeDays"] == 6
    assert summary["status"] == "blocked"


def test_supervisor_and_termination_failures_fail_reliability(tmp_path: Path) -> None:
    now = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
    for offset in range(7):
        record_event(tmp_path, "supervisor.activeDay", at=now - timedelta(days=6 - offset))
    record_event(tmp_path, "supervisor.failed", at=now, detail="boom")
    summary = summarize(tmp_path, window_days=7, now=now)
    assert summary["supervisorFailures"] == 1
    assert summary["status"] == "fail"

    failing = tmp_path / "termination"
    for offset in range(7):
        record_event(failing, "supervisor.activeDay", at=now - timedelta(days=6 - offset))
    record_event(
        failing,
        "process.terminationFailure",
        component="api",
        at=now,
        detail="forced kill failed",
    )
    summary = summarize(failing, window_days=7, now=now)
    assert summary["terminationFailures"] == 1
    assert summary["status"] == "fail"


def test_reliability_aggregates_components_and_events(tmp_path: Path) -> None:
    now = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
    record_event(tmp_path, "supervisor.started", at=now)
    record_event(tmp_path, "supervisor.cleanShutdown", at=now)
    record_event(tmp_path, "supervisor.uncleanShutdownDetected", at=now)
    record_event(tmp_path, "process.started", component="api", at=now)
    record_event(tmp_path, "process.failure", component="api", at=now, detail="exit 1")
    record_event(tmp_path, "process.failure", component="autonomous_worker", at=now)
    record_event(tmp_path, "process.startupTimeout", component="web", at=now)
    record_event(tmp_path, "worker.livenessRecovery", component="autonomous_worker", at=now)
    record_event(tmp_path, "backup.success", at=now)
    record_event(tmp_path, "backup.failure", at=now, detail="disk full")
    record_event(tmp_path, "ollama.unavailable", at=now)
    record_event(tmp_path, "ollama.recovered", at=now)

    summary = summarize(tmp_path, window_days=7, now=now)
    assert summary["supervisorStarts"] == 1
    assert summary["cleanShutdowns"] == 1
    assert summary["uncleanShutdownsDetected"] == 1
    assert summary["processStarts"] == {"api": 1, "web": 0, "autonomous_worker": 0}
    assert summary["processFailures"] == {"api": 1, "web": 0, "autonomous_worker": 1}
    assert summary["startupTimeouts"] == {"api": 0, "web": 1, "autonomous_worker": 0}
    assert summary["workerLivenessRecoveries"] == 1
    assert summary["backupSuccesses"] == 1
    assert summary["backupFailures"] == 1
    assert summary["ollamaUnavailableObservations"] == 1
    assert summary["ollamaRecoveries"] == 1
    assert summary["lastEventAt"] == now.isoformat().replace("+00:00", "Z")
    assert summary["status"] == "blocked"


def test_events_outside_window_are_ignored_and_retention_prunes_old_days(tmp_path: Path) -> None:
    now = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
    old = now - timedelta(days=RETENTION_DAYS + 5)
    record_event(tmp_path, "supervisor.failed", at=old, detail="old failure")
    record_event(tmp_path, "supervisor.started", at=now)
    summary = summarize(tmp_path, window_days=7, now=now)
    assert summary["supervisorFailures"] == 0
    stored = (tmp_path / "reliability.json").read_text(encoding="utf-8")
    assert old.date().isoformat() not in stored
    assert summary["observedDays"] == 1


def test_reliability_bounds_recent_events_and_sanitizes_details(tmp_path: Path) -> None:
    now = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
    record_event(
        tmp_path, "process.failure", component="api", at=now, detail="line1\nline2\t" + "x" * 600
    )
    for index in range(MAX_RECENT_EVENTS + 10):
        record_event(tmp_path, "supervisor.activeDay", at=now, detail=f"event {index}")
    summary = summarize(tmp_path, window_days=7, now=now)
    assert len(summary["recentEvents"]) == 20
    assert summary["recentEvents"][-1]["detail"] == f"event {MAX_RECENT_EVENTS + 9}"
    first = summary["recentEvents"][0]
    assert "\n" not in (first["detail"] or "")
    assert len(first["detail"] or "") <= 20

    separate = tmp_path / "details"
    record_event(
        separate, "process.failure", component="api", at=now, detail="line1\nline2\t" + "x" * 600
    )
    event = summarize(separate, window_days=7, now=now)["recentEvents"][0]
    assert "\n" not in event["detail"]
    assert "\t" not in event["detail"]
    assert len(event["detail"]) == MAX_DETAIL_LENGTH


def test_corrupt_or_invalid_ledger_entries_are_ignored(tmp_path: Path) -> None:
    path = tmp_path / "reliability.json"
    path.write_text("{not json", encoding="utf-8")
    summary = summarize(tmp_path, window_days=7, now=datetime(2026, 12, 21, tzinfo=UTC))
    assert summary["observedDays"] == 0
    assert summary["status"] == "blocked"

    path.write_text(
        '{"days":{"not-a-day":{"event.supervisor.started":5},'
        '"2026-12-21":{"event.supervisor.started":-1,"event.backup.success":true,'
        '"event.backup.failure":2,"bad key":3}},'
        '"recentEvents":[{"at":5,"kind":null}, {"kind":"backup.success","detail":7}]}',
        encoding="utf-8",
    )
    summary = summarize(tmp_path, window_days=7, now=datetime(2026, 12, 21, tzinfo=UTC))
    assert summary["supervisorStarts"] == 0
    assert summary["backupSuccesses"] == 0
    assert summary["backupFailures"] == 2
    assert summary["observedDays"] == 1
    assert [event["kind"] for event in summary["recentEvents"]] == ["backup.success"]


def test_record_event_clamps_requested_window_and_survives_repeated_writes(tmp_path: Path) -> None:
    now = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
    for _ in range(5):
        for _ in range(3):
            record_event(tmp_path, "backup.success", at=now, retention_days=1)
    assert summarize(tmp_path, window_days=0, now=now)["windowDays"] == 1
    assert summarize(tmp_path, window_days=999, now=now)["windowDays"] == 60
    summary = summarize(tmp_path, window_days=1, now=now)
    assert summary["backupSuccesses"] == 15
    assert summary["status"] == "blocked"


def test_heartbeat_only_advances_after_durable_record(monkeypatch):
    from types import SimpleNamespace

    from app.runtime_supervisor.supervisor import RuntimeSupervisor

    days = []

    def persist(kind, *, detail):
        days.append((kind, detail))
        return len(days) > 1

    host = SimpleNamespace(_reliability_day=None, _record_reliability=persist)
    RuntimeSupervisor._record_daily_heartbeat(host)
    assert host._reliability_day is None
    RuntimeSupervisor._record_daily_heartbeat(host)
    RuntimeSupervisor._record_daily_heartbeat(host)
    assert host._reliability_day and len(days) == 2 and days[0] == days[1]


def test_unreadable_ledger_is_not_replaced_by_a_new_history(tmp_path):

    from app.runtime_supervisor.reliability import reliability_path

    path = reliability_path(tmp_path)
    path.write_bytes(b"{invalid")
    with pytest.raises(ValueError):
        record_event(tmp_path, "supervisor.activeDay")
    assert path.read_bytes() == b"{invalid"


@pytest.mark.parametrize(
    ("code", "match", "count"),
    [
        (5, True, 5),
        (32, True, 5),
        (33, True, 5),
        (5, False, 1),
        (87, True, 1),
    ],
)
def test_atomic_ledger_retry_is_bounded_and_only_for_windows_destination(
    tmp_path, monkeypatch, code, match, count
):
    import os

    from app.runtime_supervisor.reliability import reliability_path

    path = reliability_path(tmp_path)
    record_event(tmp_path, "supervisor.started")
    prior = path.read_bytes()
    attempts = []

    def refuse(source, destination):
        attempts.append(source)
        error = PermissionError("replace")
        error.winerror = code
        error.filename2 = os.fspath(destination) if match else "other"
        raise error

    monkeypatch.setattr(os, "replace", refuse)
    with pytest.raises(PermissionError):
        record_event(tmp_path, "supervisor.failed")
    assert len(attempts) == count and path.read_bytes() == prior
    assert not list(tmp_path.glob("*.tmp"))
