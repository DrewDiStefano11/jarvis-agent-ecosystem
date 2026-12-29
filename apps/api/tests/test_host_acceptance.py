"""Acceptance runner controls; fixtures never establish production readiness."""

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location(
    "host_acceptance", ROOT / "scripts/permanent-host-acceptance.py"
)
host = importlib.util.module_from_spec(spec)
spec.loader.exec_module(host)


def test_offline_default_never_executes_a_model_or_process(tmp_path, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("offline preparation must not execute a command")

    monkeypatch.setattr(host.subprocess, "run", forbidden)
    assert host.main(["--out", str(tmp_path)]) == 2
    report = json.loads(next(tmp_path.glob("*/acceptance.json")).read_text())
    assert report["production_ready"] is False
    assert report["overall"] == "NOT TESTED"
    assert {row["id"] for row in report["criteria"]} == set("ABCDEF")
    assert all(row["status"] == "NOT TESTED" for row in report["criteria"])
    assert report["checks"] == []


@pytest.mark.parametrize(
    "arguments",
    [
        ["--local-model"],
        ["--task-id", "task"],
        ["--worker-id", "worker"],
        ["--timeout-seconds", "0"],
        ["--timeout-seconds", "nan"],
        ["--timeout-seconds", "inf"],
        ["--timeout-seconds", "601"],
    ],
)
def test_invalid_host_options_do_not_run_any_checks(tmp_path, monkeypatch, arguments):
    monkeypatch.setattr(host, "run_check", lambda *a, **kw: pytest.fail("invalid options executed"))
    with pytest.raises(SystemExit) as exc:
        host.main(["--out", str(tmp_path), *arguments])
    assert exc.value.code == 2
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "exit_code,status", [(0, "PASS"), (1, "FAIL"), (2, "BLOCKED"), (17, "FAIL")]
)
def test_process_status_mapping(tmp_path, exit_code, status):
    # Real bounded process verifies exit propagation and log handling.
    check = host.run_check("exit", ["-c", f"raise SystemExit({exit_code})"], tmp_path, 10)
    assert check["status"] == status
    assert check["exit_code"] == exit_code
    assert (tmp_path / check["log"]).is_file()


def test_process_deadline_is_a_failure(tmp_path):
    check = host.run_check("timeout", ["-c", "import time; time.sleep(10)"], tmp_path, 0.05)
    assert check["status"] == "FAIL"
    assert check["reason"] == "deadline_exceeded"


@pytest.mark.parametrize(
    "invalid", ["fixture", "empty", "failed", "omitted", "duplicate", "wrong_model", "missing"]
)
def test_invalid_live_evidence_cannot_pass(tmp_path, invalid):
    from app.model_evaluation.cases import all_cases

    evidence = {
        "inference": {"mode": "installed_local", "provider": "ollama", "model": "installed"},
        "cases": [{"case_id": case.case_id, "passed": True} for case in all_cases()],
    }
    if invalid == "fixture":
        evidence["inference"]["mode"] = "fixture"
    elif invalid == "empty":
        evidence["cases"] = []
    elif invalid == "failed":
        evidence["cases"][0]["passed"] = False
    elif invalid == "omitted":
        evidence["cases"].pop()
    elif invalid == "duplicate":
        evidence["cases"][-1] = evidence["cases"][0]
    elif invalid == "wrong_model":
        evidence["inference"]["model"] = "other"
    path = tmp_path / "model/model-evaluation-local.json"
    path.parent.mkdir()
    if invalid != "missing":
        path.write_text(json.dumps(evidence), encoding="utf-8")
    check = host.validate_model_evidence(
        {"name": "live", "status": "PASS"}, path, provider="ollama", model="installed"
    )
    assert check["status"] == "FAIL"


def test_nonpassing_preflight_does_not_start_authorized_task(tmp_path, monkeypatch):
    calls = []

    def blocked(name, *args):
        calls.append(name)
        return {"name": name, "status": "BLOCKED"}

    monkeypatch.setattr(host, "run_check", blocked)
    assert (
        host.main(
            [
                "--out",
                str(tmp_path),
                "--local-model",
                "--model",
                "installed",
                "--task-id",
                "task",
                "--worker-id",
                "worker",
            ]
        )
        == 2
    )
    assert calls == ["installed-local-evaluation"]
    report = json.loads(next(tmp_path.glob("*/acceptance.json")).read_text())
    assert report["checks"][-1]["status"] == "BLOCKED"


def test_previous_evidence_cannot_satisfy_new_run(tmp_path):
    assert host.main(["--out", str(tmp_path)]) == 2
    first = next(tmp_path.glob("*/acceptance.json"))
    first.write_text('{"production_ready":true}')
    assert host.main(["--out", str(tmp_path)]) == 2
    reports = list(tmp_path.glob("*/acceptance.json"))
    assert len(reports) == 2
    fresh = next(path for path in reports if path != first)
    assert json.loads(fresh.read_text())["production_ready"] is False


@pytest.mark.parametrize(
    "option,name",
    [("--discover", "installed-model-discovery"), ("--runtime-diagnostics", "runtime-doctor")],
)
def test_explicit_read_only_host_checks_are_dispatched(tmp_path, monkeypatch, option, name):
    calls = []

    def record(check_name, arguments, out, timeout):
        calls.append((check_name, arguments, timeout))
        return {"name": check_name, "status": "PASS"}

    monkeypatch.setattr(host, "run_check", record)
    assert host.main(["--out", str(tmp_path), option]) == 2
    assert calls[0][0] == name
    assert calls[0][1][0].startswith(str(ROOT / "scripts"))
    assert calls[0][2] <= 120


@pytest.mark.parametrize("status,expected_exit", [("FAIL", 1), ("BLOCKED", 2)])
def test_report_surfaces_failed_or_blocked_checks(tmp_path, monkeypatch, status, expected_exit):
    monkeypatch.setattr(host, "run_check", lambda name, *args: {"name": name, "status": status})
    assert host.main(["--out", str(tmp_path), "--fixture-controls"]) == expected_exit
    report = json.loads(next(tmp_path.glob("*/acceptance.json")).read_text())
    assert report["overall"] == status
    assert report["production_ready"] is False


@pytest.mark.parametrize(
    "state,reason,exit_code,status",
    [
        ("in_progress", "active", 1, "BLOCKED"),
        ("queued", "planning_pending", 1, "BLOCKED"),
        ("blocked", "COORDINATION_AUTHORIZATION_REVOKED", 1, "BLOCKED"),
        ("in_progress", "failed", 1, "FAIL"),
        ("completed", "inference_identity_mismatch", 1, "FAIL"),
        ("failed", "failed", 1, "FAIL"),
    ],
)
def test_production_evidence_preserves_pending_and_real_failure(
    tmp_path, state, reason, exit_code, status
):
    from datetime import UTC, datetime

    from app.autonomy.evidence import AcceptanceEvidence, EvidenceIds, InferenceIdentity

    evidence = AcceptanceEvidence(
        repo_sha="a" * 40,
        scenario="production_golden_path",
        inference=InferenceIdentity(mode="installed_local", provider="ollama", model="installed"),
        started_at=datetime.now(UTC),
        ended_at=datetime.now(UTC),
        verdict="fail",
        terminal_state=state,
        failure_reason=reason,
        ids=EvidenceIds(task_ids=("task",)),
    )
    path = tmp_path / "production-autonomy.json"
    path.write_text(evidence.model_dump_json(), encoding="utf-8")
    result = host.validate_production_evidence(
        {"name": "production", "status": "FAIL", "exit_code": exit_code},
        path,
        provider="ollama",
        model="installed",
        task_id="task",
    )
    assert result["status"] == status


def test_production_malformed_evidence_cannot_turn_failure_into_blocked(tmp_path):
    path = tmp_path / "production-autonomy.json"
    path.write_text('{"terminal_state":"blocked"}', encoding="utf-8")
    result = host.validate_production_evidence(
        {"name": "production", "status": "FAIL", "exit_code": 1},
        path,
        provider="ollama",
        model="installed",
        task_id="task",
    )
    assert result["status"] == "FAIL"


@pytest.mark.parametrize(
    "change,expected",
    [
        (None, "PASS"),
        ("fixture", "FAIL"),
        ("wrong_task", "FAIL"),
        ("no_checks", "FAIL"),
        ("no_result", "FAIL"),
    ],
)
def test_completed_production_requires_matching_live_evidence(tmp_path, change, expected):
    from datetime import UTC, datetime

    from app.autonomy.evidence import (
        AcceptanceCheck,
        AcceptanceEvidence,
        EvidenceIds,
        InferenceIdentity,
    )

    evidence = AcceptanceEvidence(
        repo_sha="a" * 40,
        scenario="production_golden_path",
        inference=InferenceIdentity(
            mode="fixture" if change == "fixture" else "installed_local",
            provider="ollama",
            model="installed",
        ),
        started_at=datetime.now(UTC),
        ended_at=datetime.now(UTC),
        verdict="pass",
        terminal_state="completed",
        ids=EvidenceIds(task_ids=("other" if change == "wrong_task" else "task",)),
        checks=()
        if change == "no_checks"
        else (
            AcceptanceCheck(
                name="completion", expected="completed", actual="completed", passed=True
            ),
        ),
        final_result="" if change == "no_result" else "Validated result",
    )
    path = tmp_path / "production-autonomy.json"
    path.write_text(evidence.model_dump_json(), encoding="utf-8")
    result = host.validate_production_evidence(
        {"name": "production", "status": "PASS", "exit_code": 0},
        path,
        provider="ollama",
        model="installed",
        task_id="task",
    )
    assert result["status"] == expected


@pytest.mark.parametrize("option", ["--runtime-diagnostics", "--discover", "--fixture-controls"])
@pytest.mark.parametrize("status,code", [("FAIL", 1), ("BLOCKED", 2)])
def test_requested_preflight_failure_blocks_live_work(tmp_path, monkeypatch, option, status, code):
    calls = []

    def diagnostic(name, *args):
        calls.append(name)
        return {"name": name, "status": status}

    monkeypatch.setattr(host, "run_check", diagnostic)
    result = host.main(
        [
            "--out",
            str(tmp_path),
            option,
            "--local-model",
            "--model",
            "installed",
            "--task-id",
            "task",
            "--worker-id",
            "worker",
        ]
    )
    assert result == code
    assert len(calls) == 1
    report = json.loads(next(tmp_path.glob("*/acceptance.json")).read_text())
    assert report["overall"] == status
    assert [(item["name"], item["status"]) for item in report["checks"][1:]] == [
        ("installed-local-evaluation", "BLOCKED"),
        ("authorized-production-task", "BLOCKED"),
    ]


def _write_reliability_window(home: Path, *, days: int, failure: bool = False) -> None:
    from datetime import UTC, datetime, timedelta

    from app.runtime_supervisor.reliability import record_event

    now = datetime.now(UTC)
    start = now - timedelta(days=days - 1)
    record_event(home, "supervisor.started", at=start)
    for offset in range(days):
        record_event(home, "supervisor.activeDay", at=start + timedelta(days=offset))
    if failure:
        record_event(home, "supervisor.failed", at=now, detail="simulated failure")


def test_reliability_window_check_passes_only_with_complete_ledger(tmp_path):
    home = tmp_path / "runtime"
    _write_reliability_window(home, days=7)
    assert (
        host.main(
            [
                "--out",
                str(tmp_path / "out"),
                "--reliability-runtime-home",
                str(home),
            ]
        )
        == 2
    )
    report = json.loads(next((tmp_path / "out").glob("*/acceptance.json")).read_text())
    check = report["checks"][0]
    assert check["name"] == "reliability-window"
    assert check["status"] == "PASS"
    assert check["observedDays"] == 7
    assert check["windowComplete"] is True
    assert check["summary"]["status"] == "pass"
    criteria = {row["id"]: row["status"] for row in report["criteria"]}
    assert criteria == {
        "A": "BLOCKED",
        "B": "NOT TESTED",
        "C": "NOT TESTED",
        "D": "NOT TESTED",
        "E": "NOT TESTED",
        "F": "NOT TESTED",
    }
    assert report["production_ready"] is False
    markdown = next((tmp_path / "out").glob("*/acceptance.md")).read_text(encoding="utf-8")
    assert "reliability window observed: 7/7 UTC days" in markdown
    assert "A: Recoverable 24/7 runtime — BLOCKED" in markdown
    assert "Rolling UTC dates" in markdown
    assert check["windowMode"] == "rolling_dates"
    assert check["continuousUptimeEstablished"] is False
    assert "--campaign-start" in markdown


def test_incomplete_or_failed_reliability_ledger_blocks_criterion_a(tmp_path, monkeypatch):
    incomplete = tmp_path / "incomplete"
    _write_reliability_window(incomplete, days=4)
    assert (
        host.main(["--out", str(tmp_path / "out-a"), "--reliability-runtime-home", str(incomplete)])
        == 2
    )
    report = json.loads(next((tmp_path / "out-a").glob("*/acceptance.json")).read_text())
    assert report["checks"][0]["status"] == "BLOCKED"
    assert report["checks"][0]["observedDays"] == 4
    assert report["checks"][0]["ledgerEvidence"] == "partial"
    assert "Partial UTC coverage" in next((tmp_path / "out-a").glob("*/acceptance.md")).read_text(
        encoding="utf-8"
    )
    assert {row["id"]: row["status"] for row in report["criteria"]}["A"] == "BLOCKED"

    failed = tmp_path / "failed"
    _write_reliability_window(failed, days=7, failure=True)
    assert (
        host.main(["--out", str(tmp_path / "out-b"), "--reliability-runtime-home", str(failed)])
        == 1
    )
    report = json.loads(next((tmp_path / "out-b").glob("*/acceptance.json")).read_text())
    assert report["checks"][0]["status"] == "FAIL"
    assert report["overall"] == "FAIL"
    assert {row["id"]: row["status"] for row in report["criteria"]}["A"] == "FAIL"


def test_reliability_window_option_validation(tmp_path):
    with pytest.raises(SystemExit) as exc:
        host.main(["--out", str(tmp_path), "--reliability-window-days", "0"])
    assert exc.value.code == 2
    with pytest.raises(SystemExit) as exc:
        host.main(["--out", str(tmp_path), "--reliability-window-days", "61"])
    assert exc.value.code == 2
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    ("seconds", "failure", "expected"),
    [(604799, False, "BLOCKED"), (604800, False, "PASS"), (604800, True, "FAIL")],
)
def test_campaign_covers_first_day_and_requires_elapsed_time(
    tmp_path, monkeypatch, seconds, failure, expected
):
    from datetime import UTC, datetime, timedelta

    from app.runtime_supervisor.reliability import record_event

    start = datetime(2026, 12, 1, 16, tzinfo=UTC)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return start + timedelta(seconds=seconds)

    monkeypatch.setattr(host, "datetime", Clock)
    monkeypatch.setattr(
        "app.runtime_supervisor.reliability.utc_now", lambda: Clock.now(UTC).isoformat()
    )
    home = tmp_path / "runtime"
    record_event(home, "supervisor.started", at=start)
    record_event(home, "supervisor.started", at=start + timedelta(minutes=10))
    record_event(home, "process.startupTimeout", component="web", at=start + timedelta(minutes=10))
    record_event(home, "process.failure", component="api", at=start + timedelta(minutes=11))
    record_event(
        home,
        "worker.livenessRecovery",
        component="autonomous_worker",
        at=start + timedelta(minutes=12),
    )
    record_event(home, "supervisor.uncleanShutdownDetected", at=start + timedelta(minutes=13))
    if failure:
        record_event(home, "supervisor.failed", at=start)
    for day in range(8):
        record_event(home, "supervisor.activeDay", at=start + timedelta(days=day, minutes=-1))
    result = host.main(
        [
            "--out",
            str(tmp_path / "out"),
            "--reliability-runtime-home",
            str(home),
            "--campaign-start",
            "2026-12-02T01:00:00+09:00",
        ]
    )
    assert result == (1 if failure else 2)
    report = json.loads(next((tmp_path / "out").glob("*/acceptance.json")).read_text())
    check = report["checks"][0]
    assert check["windowDays"] == 8
    assert check["elapsedSeconds"] == seconds
    assert check["windowMode"] == "elapsed_campaign"
    assert check["continuousUptimeEstablished"] is False
    assert check["recoverySignals"] == {
        "supervisorStarts": 2,
        "uncleanShutdownsDetected": 1,
        "processFailures": 1,
        "startupTimeouts": 1,
        "workerLivenessRecoveries": 1,
    }
    markdown = next((tmp_path / "out").glob("*/acceptance.md")).read_text(encoding="utf-8")
    assert "2 supervisor starts" in markdown
    assert "1 process failure" in markdown
    assert "1 startup timeout" in markdown
    assert "1 worker recovery" in markdown
    assert check["status"] == expected
    assert report["criteria"][0]["status"] == expected
    assert report["production_ready"] is False


@pytest.mark.parametrize(
    "value", ["invalid", "2026-01-01", "2099-01-01T00:00:00Z", "2000-01-01T00:00:00Z"]
)
def test_reject_invalid_campaign_start(tmp_path, value):
    with pytest.raises(SystemExit):
        host.main(
            [
                "--out",
                str(tmp_path),
                "--reliability-runtime-home",
                str(tmp_path),
                "--campaign-start",
                value,
            ]
        )
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(
    "bad",
    [
        "missing",
        "directory",
        "utf8",
        "json",
        "unicode",
        "array",
        "overflow",
        "duplicate",
        "version",
        "days",
        "counter",
        "boolean",
        "recovery",
        "negative",
        "unknown",
        "deleted",
        "tail_failure",
        "missing_component",
        "event_alias",
        "bad_detail",
        "long_detail",
        "multiline",
        "malformed_event_offset",
        "malformed_update_offset",
        "aliased_start",
        "lost_tail",
        "inflated",
        "future",
        "old",
        "both",
        "excess",
        "offset",
    ],
)
def test_campaign_cannot_consume_ambiguous_ledger_or_launch_live_work(tmp_path, monkeypatch, bad):
    from datetime import UTC, datetime, timedelta

    home = tmp_path / "runtime"
    _write_reliability_window(home, days=8)
    path = home / "reliability.json"
    document = json.loads(path.read_bytes())
    last = sorted(document["days"])[-1]
    row = document["days"][last]
    if bad == "version":
        document["schemaVersion"] = True
    if bad == "array":
        document = []
    if bad == "overflow":
        row["event.worker.livenessRecovery.autonomous_worker"] = 2**63
    if bad == "days":
        document["days"] = None
    if bad == "counter":
        row["event.supervisor.failed"] = "1"
    if bad == "boolean":
        row["event.process.terminationFailure.api"] = True
    if bad == "recovery":
        row["event.worker.livenessRecovery.autonomous_worker"] = 0.5
    if bad == "negative":
        row["event.supervisor.uncleanShutdownDetected"] = -1
    if bad == "unknown":
        row["event.process.terminationFailure.unknown"] = 1
    if bad == "deleted":
        row["event.supervisor.activeDay"] = 0
    if bad == "offset":
        document["recentEvents"][-1]["at"] = last
    if bad == "lost_tail":
        document["recentEvents"].pop()
    if bad == "inflated":
        row["event.supervisor.activeDay"] += 1
    if bad == "future":
        document["updatedAt"] = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    if bad == "old":
        document["updatedAt"] = (datetime.now(UTC) - timedelta(days=2)).isoformat()
    if bad == "event_alias":
        document["recentEvents"][-1].update(kind="supervisor", component="activeDay")
    if bad == "aliased_start":
        document["recentEvents"][0].update(kind="supervisor", component="started")
    if bad == "missing_component":
        document["recentEvents"][-1]["kind"] = "supervisor.failed"
        del document["recentEvents"][-1]["component"]
    if bad == "long_detail":
        document["recentEvents"][-1]["detail"] = "x" * 241
    if bad == "multiline":
        document["recentEvents"][-1]["detail"] = "first\nsecond"
    if bad == "malformed_event_offset":
        document["recentEvents"][-1]["at"] = last + "T12:00:00+11:60"
    if bad == "malformed_update_offset":
        stamp = datetime.fromisoformat(document["updatedAt"]).astimezone(UTC).replace(tzinfo=None)
        document["updatedAt"] = (stamp + timedelta(minutes=99)).isoformat() + "+00:99"
    if bad == "bad_detail":
        document["recentEvents"][-1]["detail"] = {}
    if bad == "tail_failure":
        document["recentEvents"].append(
            {
                "at": last + "T00:00:00Z",
                "kind": "supervisor.failed",
                "component": None,
                "detail": None,
            }
        )
    if bad == "both":
        row["event.process.terminationFailure.api"] = 1
        row["event.supervisor.started"] = False
    path.write_text(json.dumps(document), encoding="utf-8")
    if bad in {"missing", "directory"}:
        path.unlink()
        if bad == "directory":
            path.mkdir()
    if bad == "utf8":
        path.write_bytes(b"\xff")
    if bad == "json":
        path.write_text("{")
    if bad == "unicode":
        document["recentEvents"][-1]["detail"] = chr(0xD800)
        path.write_text(json.dumps(document))
    if bad == "duplicate":
        path.write_text('{"schemaVersion":1,' + json.dumps(document)[1:])
    if bad == "excess":
        path.write_bytes(path.read_bytes() + b" " * 1_048_576)
    monkeypatch.setattr(host, "run_check", lambda *_args, **_kwargs: pytest.fail("live dispatch"))
    started = datetime.now(UTC) - timedelta(days=7)
    outcome = host.main(
        [
            "--out",
            str(tmp_path / "out"),
            "--reliability-runtime-home",
            str(home),
            "--campaign-start",
            started.isoformat(),
            "--local-model",
            "--model",
            "fixture",
        ]
    )
    report = json.loads(next((tmp_path / "out").glob("*/acceptance.json")).read_bytes())
    check, live = report["checks"]
    expected = "FAIL" if bad in {"both", "tail_failure", "missing_component"} else "BLOCKED"
    assert outcome == (1 if expected == "FAIL" else 2)
    assert check["status"] == report["criteria"][0]["status"] == expected
    assert check["ledgerEvidence"] in {"missing", "invalid"}
    assert check["recoverySignals"] is None
    assert check["observedDays"] is None
    assert live["reason"] == "requested_preflight_not_passing"
    text = next((tmp_path / "out").glob("*/acceptance.md")).read_text(encoding="utf-8")
    assert "Recovery counts unavailable" in text
    assert "UTC date coverage unavailable" in text
    assert "The ledger recorded" not in text


@pytest.mark.parametrize(
    "args",
    [
        ["--campaign-start", "2026-12-01T00:00:00Z"],
        ["--reliability-window-days", "7"],
        [
            "--campaign-start",
            "2026-12-01T00:00:00Z",
            "--reliability-runtime-home",
            "unused",
            "--reliability-window-days",
            "7",
        ],
    ],
)
def test_reliability_flags_require_home_and_distinct_window_modes(tmp_path, args):
    with pytest.raises(SystemExit) as error:
        host.main(["--out", str(tmp_path), *args])
    assert error.value.code == 2


def test_acceptance_uses_a_single_snapshot_and_excludes_raw_event_details(tmp_path, monkeypatch):
    from app.runtime_supervisor.reliability import record_event

    home = tmp_path / "runtime"
    _write_reliability_window(home, days=7)
    record_event(home, "process.failure", component="web", detail="private diagnostic")
    original = Path.open
    reads = []

    def observed(path, *args, **kwargs):
        if path.name == "reliability.json":
            reads.append(path)
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", observed)
    result = host.evaluate_reliability(home, 7)
    assert reads == [home / "reliability.json"]
    assert result["status"] == "PASS"
    assert result["ledgerEvidence"] == "complete"
    assert result["recoverySignals"]["processFailures"] == 1
    assert "private diagnostic" not in json.dumps(result)


def test_acceptance_respects_normal_event_retention(tmp_path):
    from app.runtime_supervisor.reliability import MAX_RECENT_EVENTS, record_event

    home = tmp_path / "runtime"
    _write_reliability_window(home, days=8)
    for _ in range(MAX_RECENT_EVENTS + 2):
        record_event(home, "backup.success")
    result = host.evaluate_reliability(home, 8)
    assert result["status"] == "PASS"
    assert result["summary"]["backupSuccesses"] == MAX_RECENT_EVENTS + 2


@pytest.mark.parametrize(
    "mode", ["old_stamp", "new_stamp", "rollover", "misordered", "lost_new_day_counter"]
)
def test_saturated_tail_proves_counts_for_newer_dates(tmp_path, monkeypatch, mode):
    from datetime import UTC, datetime, timedelta

    from app.runtime_supervisor.reliability import MAX_RECENT_EVENTS, record_event

    current = datetime(2026, 12, 12, 12, tzinfo=UTC)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return current

    monkeypatch.setattr(host, "datetime", Clock)
    monkeypatch.setattr("app.runtime_supervisor.reliability.utc_now", lambda: current.isoformat())
    monkeypatch.setattr(host, "run_check", lambda *_a, **_kw: pytest.fail("live dispatch"))
    yesterday = current - timedelta(days=1)
    start = current - timedelta(days=7)
    home = tmp_path / "runtime"
    record_event(home, "supervisor.started", at=start)
    for day in range(7):
        record_event(home, "supervisor.activeDay", at=start + timedelta(days=day))
    # Seed a full tail in one snapshot. The real writer below then evicts
    # exactly one entry on the next day.
    full = record_event(home, "backup.success", at=yesterday)
    full["recentEvents"] = [full["recentEvents"][-1]] * MAX_RECENT_EVENTS
    full["days"][yesterday.date().isoformat()]["event.backup.success"] = MAX_RECENT_EVENTS
    (home / "reliability.json").write_text(json.dumps(full), encoding="utf-8")
    doc = record_event(home, "supervisor.activeDay", at=current)
    if mode in {"new_stamp", "old_stamp"}:
        doc["recentEvents"][-1] = doc["recentEvents"][0]
        doc["days"][yesterday.date().isoformat()]["event.backup.success"] = MAX_RECENT_EVENTS
    if mode == "old_stamp":
        doc["updatedAt"] = yesterday.isoformat()
    if mode == "misordered":
        doc["recentEvents"].reverse()
    if mode == "lost_new_day_counter":
        doc["days"][current.date().isoformat()]["event.process.failure.api"] = 1
    (home / "reliability.json").write_text(json.dumps(doc), encoding="utf-8")
    args = [
        "--out",
        str(tmp_path / "out"),
        "--reliability-runtime-home",
        str(home),
        "--campaign-start",
        start.isoformat(),
    ]
    if mode != "rollover":
        args += ["--local-model", "--model", "fixture"]
    assert host.main(args) == 2
    report = json.loads(next((tmp_path / "out").glob("*/acceptance.json")).read_bytes())
    expected = "PASS" if mode == "rollover" else "BLOCKED"
    assert report["checks"][0]["status"] == report["criteria"][0]["status"] == expected


@pytest.mark.parametrize(
    "offset", ["+00:99", "-01:60", "+00:01:60", "+0:60", "-00:61", "+24:00", "+09:00:99"]
)
def test_campaign_offset_is_validated_before_normalization(tmp_path, monkeypatch, offset):
    from datetime import UTC, datetime

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 12, 12, tzinfo=UTC)

    monkeypatch.setattr(host, "datetime", Clock)
    monkeypatch.setattr(host, "run_check", lambda *_a, **_kw: pytest.fail("live dispatch"))
    with pytest.raises(SystemExit) as error:
        host.main(
            [
                "--out",
                str(tmp_path / "out"),
                "--reliability-runtime-home",
                str(tmp_path),
                "--campaign-start",
                "2026-12-05T13:15:00" + offset,
                "--local-model",
                "--model",
                "fixture",
            ]
        )
    assert error.value.code == 2
    assert not (tmp_path / "out").exists()


def test_backup_counts_as_observation_without_an_active_day(tmp_path):
    from datetime import UTC, datetime, timedelta

    from app.runtime_supervisor.reliability import record_event

    now = datetime.now(UTC)
    home = tmp_path / "runtime"
    record_event(home, "supervisor.started", at=now - timedelta(days=7))
    for day in range(7, 0, -1):
        record_event(home, "supervisor.activeDay", at=now - timedelta(days=day))
    record_event(home, "backup.success", at=now)
    out = tmp_path / "out"
    assert (
        host.main(
            [
                "--out",
                str(out),
                "--reliability-runtime-home",
                str(home),
                "--campaign-start",
                (now - timedelta(days=7)).isoformat(),
            ]
        )
        == 2
    )
    report = json.loads(next(out.glob("*/acceptance.json")).read_bytes())
    check = report["checks"][0]
    assert check["status"] == "BLOCKED" and check["observedDays"] == 8
    assert check["activeDays"] == 7
    markdown = next(out.glob("*/acceptance.md")).read_text(encoding="utf-8")
    assert "Supervisor heartbeat on 7/8 UTC dates" in markdown


@pytest.mark.parametrize("mode", ["campaign", "rolling", "direct", "future", "overflow"])
def test_observe_after_snapshot_across_utc_midnight(tmp_path, monkeypatch, mode):
    from datetime import UTC, datetime, timedelta

    from app.runtime_supervisor.reliability import record_event

    start = datetime(2026, 12, 1, tzinfo=UTC)
    boundary = start + timedelta(days=7)
    current = boundary - timedelta(microseconds=1)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return current

    monkeypatch.setattr(host, "datetime", Clock)
    monkeypatch.setattr("app.runtime_supervisor.reliability.utc_now", lambda: current.isoformat())
    home = tmp_path / "runtime"
    for day in range(7):
        record_event(home, "supervisor.activeDay", at=start + timedelta(days=day))
    original = host._ledger_snapshot
    reads = []

    def read(path):
        nonlocal current
        reads.append(path)
        # A real supervisor write won the race with the single snapshot.
        current = boundary
        record_event(home, "supervisor.activeDay", at=boundary)
        record_event(home, "supervisor.started", at=boundary)
        result = original(path)
        if mode == "future":
            result[0]["updatedAt"] = (boundary + timedelta(seconds=1)).isoformat()
        return result

    monkeypatch.setattr(host, "_ledger_snapshot", read)
    if mode == "direct":
        check = host.evaluate_reliability(home, 8)
    else:
        out = tmp_path / "out"
        args = ["--out", str(out), "--reliability-runtime-home", str(home)]
        if mode == "overflow":
            with pytest.raises(SystemExit) as error:
                host.main([*args, "--campaign-start", (boundary - timedelta(days=60)).isoformat()])
            assert error.value.code == 2 and len(reads) == 1 and not out.exists()
            return
        args.extend(
            ["--reliability-window-days", "8"]
            if mode == "rolling"
            else ["--campaign-start", start.isoformat()]
        )
        assert host.main(args) == 2
        report = json.loads(next(out.glob("*/acceptance.json")).read_text())
        check = report["checks"][0]
        if mode != "rolling":
            assert check["observedAt"] == boundary.isoformat() and check["elapsedSeconds"] == 604800
            assert boundary.isoformat() in next(out.glob("*/acceptance.md")).read_text(
                encoding="utf-8"
            )
        assert report["criteria"][0]["status"] == ("PASS" if mode == "campaign" else "BLOCKED")
    assert len(reads) == 1 and check["windowDays"] == 8
    if mode == "future":
        assert check["status"] == "BLOCKED" and check["recoverySignals"] is None
    else:
        assert check["status"] == "PASS" and check["activeDays"] == 8
        assert check["recoverySignals"]["supervisorStarts"] == 1


def test_short_snapshot_preserves_concurrent_atomic_supervisor_failure(tmp_path, monkeypatch):
    import os

    from app.runtime_supervisor.reliability import record_event, reliability_path

    home = tmp_path / "runtime"
    _write_reliability_window(home, days=7)
    path = reliability_path(home)
    before = path.read_bytes()
    replace = os.replace
    observations = []
    # Hold the old generation through precisely the first replace. On
    # Windows this reproduces a real sharing failure without a timing race.
    with path.open("rb") as reader:

        def overlap(source, destination):
            try:
                return replace(source, destination)
            finally:
                if not reader.closed:
                    observations.append(reader.read())
                    reader.close()

        monkeypatch.setattr(os, "replace", overlap)
        record_event(home, "supervisor.failed")
    assert observations == [before]
    check = host.evaluate_reliability(home, 7)
    assert check["status"] == "FAIL"
    assert check["summary"]["supervisorFailures"] == 1


@pytest.mark.parametrize("offset", ["start", "now"])
def test_direct_observation_normalizes_both_dates_before_counting(tmp_path, monkeypatch, offset):
    from datetime import UTC, datetime, timedelta, timezone

    from app.runtime_supervisor.reliability import record_event

    home = tmp_path / "runtime"
    start = datetime(2026, 12, 1, 16, tzinfo=UTC)
    end = start + timedelta(days=7)
    monkeypatch.setattr("app.runtime_supervisor.reliability.utc_now", lambda: end.isoformat())
    record_event(home, "supervisor.failed", at=start)
    record_event(home, "supervisor.started", at=start + timedelta(days=1))
    for day in range(1, 8):
        record_event(home, "supervisor.activeDay", at=start + timedelta(days=day))
    east = timezone(timedelta(hours=9))
    check = host.evaluate_reliability(
        home,
        7,
        start=start.astimezone(east) if offset == "start" else start,
        now=end.astimezone(east) if offset == "now" else end,
    )
    assert check["windowDays"] == 8 and check["status"] == "FAIL"
    assert check["reportedStart"] == start.isoformat() and check["observedAt"] == end.isoformat()
    assert check["elapsedSeconds"] == 604800


@pytest.mark.parametrize("invalid", ["start", "now"])
def test_direct_observation_refuses_naive_time(tmp_path, invalid):
    import argparse
    from datetime import UTC, datetime, timedelta

    end = datetime.now(UTC)
    start = end - timedelta(days=7)
    with pytest.raises(argparse.ArgumentTypeError):
        host.evaluate_reliability(
            tmp_path,
            7,
            start=start.replace(tzinfo=None) if invalid == "start" else start,
            now=end.replace(tzinfo=None) if invalid == "now" else end,
        )


@pytest.mark.parametrize("damage", ["failure", "schema", "duplicate", "incompatible", "tail"])
def test_supervisor_never_replaces_damaged_evidence_with_a_passing_history(tmp_path, damage):
    from datetime import UTC, datetime, timedelta

    from app.runtime_supervisor.reliability import (
        MAX_RECENT_EVENTS,
        record_event,
        reliability_path,
        summarize,
    )

    home = tmp_path / "runtime"
    now = datetime.now(UTC)
    start = now - timedelta(days=7)
    record_event(home, "supervisor.started", at=start)
    record_event(home, "supervisor.failed", at=start)
    for offset in range(8):
        record_event(home, "supervisor.activeDay", at=start + timedelta(days=offset))
    doc = record_event(home, "backup.success", at=now)
    doc["days"][now.date().isoformat()]["event.backup.success"] = MAX_RECENT_EVENTS
    doc["recentEvents"] = [doc["recentEvents"][-1]] * MAX_RECENT_EVENTS
    path = reliability_path(home)
    path.write_text(json.dumps(doc), encoding="utf-8")
    assert host.evaluate_reliability(home, 8)["status"] == "FAIL"

    if damage == "failure":
        doc["days"][start.date().isoformat()]["event.supervisor.failed"] = "1"
    if damage == "schema":
        doc["schemaVersion"] = True
    if damage == "incompatible":
        doc["extra"] = 1
    if damage == "tail":
        doc["recentEvents"][-1] = {**doc["recentEvents"][-1], "kind": "backup.failure"}
    text = json.dumps(doc)
    if damage == "duplicate":
        text = '{"days":{},' + text[1:]
    before = text.encode()
    path.write_bytes(before)
    assert host.evaluate_reliability(home, 8)["status"] != "PASS"
    with pytest.raises(ValueError):
        record_event(home, "backup.success")
    assert path.read_bytes() == before
    assert host.evaluate_reliability(home, 8)["status"] != "PASS"
    assert summarize(home, window_days=8)["status"] != "pass"


@pytest.mark.parametrize(
    ("kind", "component"), [("supervisor.failed", None), ("process.terminationFailure", "api")]
)
def test_lost_critical_event_blocks_campaign_after_restart(tmp_path, monkeypatch, kind, component):
    from datetime import UTC, datetime, timedelta

    from app.runtime_supervisor import reliability
    from app.runtime_supervisor.reliability import record_event

    home = tmp_path / "runtime"
    start = datetime.now(UTC) - timedelta(days=7)
    _write_reliability_window(home, days=8)
    path = reliability.reliability_path(home)
    prior = path.read_bytes()
    assert host.evaluate_reliability(home, 8, start=start)["status"] == "PASS"

    attempts = []

    def sharing_error(destination, _value):
        attempts.append(destination)
        error = PermissionError("sharing")
        error.winerror = 32
        error.filename2 = str(destination)
        raise error

    with monkeypatch.context() as outage:
        outage.setattr(reliability, "atomic_write_json", sharing_error)
        with pytest.raises(PermissionError):
            record_event(home, kind, component=component)
    assert attempts == [path] * 5 and path.read_bytes() == prior
    # Successful writes after restart cannot repair this earlier gap.
    record_event(home, "supervisor.started")
    record_event(home, "supervisor.activeDay")
    monkeypatch.setattr(host, "run_check", lambda *a, **kw: pytest.fail("unexpected live dispatch"))
    code = host.main(
        [
            "--out",
            str(tmp_path / "out"),
            "--reliability-runtime-home",
            str(home),
            "--campaign-start",
            start.isoformat(),
            "--local-model",
            "--model",
            "fixture",
        ]
    )
    report = json.loads(next((tmp_path / "out").glob("*/acceptance.json")).read_bytes())
    check, live = report["checks"]
    assert code == 2 and check["status"] == report["criteria"][0]["status"] == "BLOCKED"
    assert check["ledgerEvidence"] == "write_gap" and check["summary"] is None
    assert live["reason"] == "requested_preflight_not_passing"
    assert reliability.summarize(home)["status"] == "blocked"


def test_gap_detection_covers_only_observed_dates_and_unreadable_markers(tmp_path, monkeypatch):
    from datetime import UTC, datetime, timedelta

    home = tmp_path / "runtime"
    _write_reliability_window(home, days=8)
    first = datetime.now(UTC).date() - timedelta(days=7)
    marker = home / f"reliability-gap-{first.isoformat()}.flag"
    marker.touch()
    assert host.evaluate_reliability(home, 8)["status"] == "BLOCKED"
    assert host.evaluate_reliability(home, 7)["ledgerEvidence"] == "complete"
    original = Path.lstat

    def inaccessible(path):
        if path.name.startswith("reliability-gap-"):
            raise PermissionError("unreadable")
        return original(path)

    monkeypatch.setattr(Path, "lstat", inaccessible)
    assert host.evaluate_reliability(home, 7)["ledgerEvidence"] == "write_gap"


@pytest.mark.parametrize(
    "content",
    [b"x", b"2026-01-01", b"2026-02-30\\n", b"0" * 65537],
    ids=["partial", "missing-eol", "invalid-date", "oversize"],
)
def test_invalid_durable_gap_dates_block_older_ledger(tmp_path, content):
    home = tmp_path / "runtime"
    _write_reliability_window(home, days=8)
    (home / "reliability-write-gaps.log").write_bytes(content)
    assert host.evaluate_reliability(home, 8)["ledgerEvidence"] == "write_gap"
