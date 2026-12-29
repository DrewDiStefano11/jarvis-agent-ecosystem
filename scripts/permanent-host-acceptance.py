"""Permanent-host acceptance orchestration; no inference without explicit flags."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
CRITERIA = {
    "A": "Recoverable 24/7 runtime",
    "B": "Autonomous task execution",
    "C": "Authenticated remote operation",
    "D": "Evidence-driven self-debugging",
    "E": "Verified sandbox development",
    "F": "Scheduled controlled self-improvement",
}


def run_check(name: str, arguments: list[str], out: Path, timeout: float) -> dict:
    """Run a fixed repository entry point; exit status never proves broad readiness."""
    log = out / f"{name}.log"
    with log.open("w", encoding="utf-8") as stream:
        try:
            result = subprocess.run(
                [sys.executable, *arguments],
                cwd=ROOT,
                stdout=stream,
                stderr=subprocess.STDOUT,
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return {
                "name": name,
                "status": "FAIL",
                "reason": "deadline_exceeded",
                "log": log.name,
            }
        except OSError:
            return {
                "name": name,
                "status": "BLOCKED",
                "reason": "process_unavailable",
                "log": log.name,
            }
    status = (
        "PASS"
        if result.returncode == 0
        else "BLOCKED"
        if result.returncode == 2
        else "FAIL"
    )
    return {
        "name": name,
        "status": status,
        "exit_code": result.returncode,
        "log": log.name,
    }


def validate_model_evidence(
    check: dict, path: Path, *, provider: str, model: str
) -> dict:
    """Require fresh real-inference identity and all case verdicts, not just exit 0."""
    sys.path.insert(0, str(ROOT / "apps/api"))
    from app.model_evaluation.cases import all_cases

    if check["status"] != "PASS":
        return check
    try:
        evidence = json.loads(path.read_text(encoding="utf-8"))
        inference = evidence["inference"]
        case_ids = [case["case_id"] for case in evidence["cases"]]
        expected_ids = {case.case_id for case in all_cases()}
        valid = (
            inference
            == {"mode": "installed_local", "provider": provider, "model": model}
            and len(case_ids) == len(expected_ids)
            and set(case_ids) == expected_ids
            and all(case["passed"] is True for case in evidence["cases"])
        )
    except (OSError, ValueError, KeyError, TypeError):
        valid = False
    if not valid:
        return {**check, "status": "FAIL", "reason": "missing_or_invalid_live_evidence"}
    return {**check, "evidence": str(path.relative_to(path.parents[1]))}


def validate_production_evidence(
    check: dict, path: Path, *, provider: str, model: str, task_id: str
) -> dict:
    """Translate only fresh, identity-bound native evidence, never a timeout or crash."""
    sys.path.insert(0, str(ROOT / "apps/api"))
    from app.autonomy.evidence import read_evidence_json

    if check.get("exit_code") not in {0, 1}:
        return check
    try:
        evidence = read_evidence_json(path)
        if (
            evidence.scenario != "production_golden_path"
            or evidence.inference.mode != "installed_local"
            or evidence.inference.provider != provider
            or evidence.inference.model != model
            or evidence.ids.task_ids != (task_id,)
        ):
            raise ValueError("unexpected production evidence identity")
    except (OSError, ValueError, KeyError, TypeError):
        return {
            **check,
            "status": "FAIL",
            "reason": "missing_or_invalid_production_evidence",
        }
    status = "FAIL"
    if (
        check["exit_code"] == 0
        and evidence.verdict == "pass"
        and evidence.terminal_state == "completed"
        and evidence.final_result
        and evidence.checks
        and all(item.passed for item in evidence.checks)
    ):
        status = "PASS"
    elif (
        check["exit_code"] == 1
        and evidence.verdict == "fail"
        and (
            evidence.terminal_state
            in {"blocked", "paused", "awaiting_approval", "cancelled"}
            or (
                evidence.terminal_state in {"queued", "in_progress"}
                and evidence.failure_reason
                in {"planning_pending", "active", "synthesizing", "completing"}
            )
        )
    ):
        status = "BLOCKED"
    return {
        **check,
        "status": status,
        "evidence": str(path.relative_to(path.parents[1])),
    }


def _ledger_snapshot(path: Path):
    from app.runtime_supervisor.reliability import ledger_snapshot

    return ledger_snapshot(path)


def _timestamp(value):
    # Only acceptance runs that request reliability need the supervisor.
    if str(ROOT / "apps/api") not in sys.path:
        sys.path.insert(0, str(ROOT / "apps/api"))
    from app.runtime_supervisor.reliability import ledger_timestamp

    return ledger_timestamp(value)


def evaluate_reliability(
    runtime_home: Path, window_days: int, *, now=None, start=None
) -> dict:
    """Aggregate the supervisor's durable runtime ledger into an acceptance check."""
    if str(ROOT / "apps/api") not in sys.path:
        sys.path.insert(0, str(ROOT / "apps/api"))
    from app.runtime_supervisor.reliability import (
        has_write_gap,
        ledger_integrity,
        reliability_path,
        summarize_ledger,
    )

    document, problem = _ledger_snapshot(reliability_path(runtime_home))
    # Capture one observation after acquisition. The supervisor may update
    # the file while we start up, even across the UTC date boundary.
    if now is None:
        now = datetime.now(UTC)
    try:
        if now.utcoffset() is None or (start is not None and start.utcoffset() is None):
            raise argparse.ArgumentTypeError(
                "observation and start require a UTC offset"
            )
        now = now.astimezone(UTC)
        if start is not None:
            start = start.astimezone(UTC)
    except OverflowError as error:
        raise argparse.ArgumentTypeError(
            "observation outside supported UTC range"
        ) from error
    if start is not None:
        if start > now:
            raise argparse.ArgumentTypeError("campaign start must be nonfuture")
        window_days = (now.date() - start.date()).days + 1
        if not 1 <= window_days <= 60:
            raise argparse.ArgumentTypeError(
                "reliability window must be between 1 and 60 days"
            )
    # The same immutable read backs every result. Never copy raw event details
    # into a portable acceptance report.
    summary = summarize_ledger(
        {"days": document.get("days")}, window_days=window_days, now=now
    )
    valid, confirmed_failure = ledger_integrity(document, summary, now)
    if valid and has_write_gap(runtime_home, summary):
        problem = "write_gap"
        valid = False
    if confirmed_failure or summary["status"] == "fail":
        status = "FAIL"
    elif valid and summary["status"] == "pass":
        status = "PASS"
    else:
        status = "BLOCKED"
    evidence = problem or (
        "invalid"
        if not valid
        else "complete"
        if summary["activeDays"] == window_days
        else "partial"
    )
    interval = {}
    if start is not None:
        elapsed = (now - start).total_seconds()
        interval = {
            "reportedStart": start.isoformat(),
            "observedAt": now.isoformat(),
            "elapsedSeconds": elapsed,
            "minimumElapsed": elapsed >= 168 * 3600,
        }
        if not interval["minimumElapsed"] and status == "PASS":
            status = "BLOCKED"
    return {
        **interval,
        "name": "reliability-window",
        "status": status,
        "windowMode": "elapsed_campaign" if start is not None else "rolling_dates",
        "continuousUptimeEstablished": False,
        "ledgerEvidence": evidence,
        "recoverySignals": None
        if not valid
        else {
            "supervisorStarts": summary["supervisorStarts"],
            "uncleanShutdownsDetected": summary["uncleanShutdownsDetected"],
            "processFailures": sum(summary["processFailures"].values()),
            "startupTimeouts": sum(summary["startupTimeouts"].values()),
            "workerLivenessRecoveries": summary["workerLivenessRecoveries"],
        },
        "windowDays": summary["windowDays"],
        "observedDays": summary["observedDays"] if valid else None,
        "activeDays": summary["activeDays"] if valid else None,
        "windowComplete": evidence == "complete",
        "summary": summary if valid else None,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out", type=Path, default=ROOT / ".local/permanent-host-acceptance"
    )
    parser.add_argument(
        "--reliability-runtime-home",
        type=Path,
        default=None,
        help="Aggregate the supervisor reliability ledger from this runtime home",
    )
    window = parser.add_mutually_exclusive_group()
    window.add_argument(
        "--campaign-start",
        type=_timestamp,
        help="Reported start with UTC offset. Include every touched UTC date and require 168 elapsed hours.",
    )
    window.add_argument(
        "--reliability-window-days",
        type=int,
        default=None,
        help="Rolling UTC-day window for reliability evidence (7 days by default)",
    )
    parser.add_argument(
        "--fixture-controls",
        action="store_true",
        help="Run labelled deterministic autonomy controls",
    )
    parser.add_argument(
        "--local-model",
        action="store_true",
        help="Opt in to installed-local model evaluation; never downloads/starts models",
    )
    parser.add_argument(
        "--discover",
        action="store_true",
        help="Read installed local model inventory without inference",
    )
    parser.add_argument(
        "--runtime-diagnostics",
        action="store_true",
        help="Read current runtime diagnostics",
    )
    parser.add_argument("--provider", default="ollama")
    parser.add_argument("--model")
    parser.add_argument(
        "--task-id",
        help="Execute existing explicitly queued authorized production task",
    )
    parser.add_argument("--worker-id")
    parser.add_argument("--timeout-seconds", type=float, default=120)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not 1 <= args.timeout_seconds <= 600:
        parser.error("timeout must be between 1 and 600 seconds")
    if args.local_model and not args.model:
        parser.error("--local-model requires an explicit --model")
    if args.task_id and not (args.local_model and args.worker_id):
        parser.error("--task-id requires --local-model and --worker-id")
    if args.worker_id and not args.task_id:
        parser.error("--worker-id requires --task-id")
    start = args.campaign_start
    if args.reliability_window_days is None:
        args.reliability_window_days = 7
    elif args.reliability_runtime_home is None:
        parser.error("a rolling window requires a runtime home")
    if start is not None:
        if not args.reliability_runtime_home or start.utcoffset() is None:
            parser.error(
                "campaign start requires a runtime home and a nonfuture timestamp with offset"
            )
        try:
            start = start.astimezone(UTC)
        except OverflowError:
            parser.error("campaign start outside supported UTC range")
    if not 1 <= args.reliability_window_days <= 60:
        parser.error("reliability window must be between 1 and 60 days")
    checks = []
    reliability_check = None
    if args.reliability_runtime_home:
        try:
            reliability_check = evaluate_reliability(
                args.reliability_runtime_home.resolve(),
                args.reliability_window_days,
                start=start,
            )
        except argparse.ArgumentTypeError as error:
            parser.error(str(error))
        checks.append(reliability_check)
    # A new directory prevents a previous run's green artifact from satisfying this run.
    out = args.out / (
        datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:12]
    )
    out.mkdir(parents=True, exist_ok=False)
    if args.discover:
        checks.append(
            run_check(
                "installed-model-discovery",
                [
                    str(ROOT / "scripts/model_qualify.py"),
                    "--discover",
                    "--provider",
                    args.provider,
                    "--json",
                ],
                out,
                120,
            )
        )
    if args.runtime_diagnostics:
        checks.append(
            run_check(
                "runtime-doctor",
                [str(ROOT / "scripts/jarvis_doctor.py"), "--deep", "--json"],
                out,
                120,
            )
        )
    if args.fixture_controls:
        checks.append(
            run_check(
                "fixture-autonomy",
                [
                    str(ROOT / "scripts/autonomy-acceptance.py"),
                    "acceptance",
                    "--out",
                    str(out / "fixtures"),
                ],
                out,
                300,
            )
        )
    if args.local_model and any(check["status"] != "PASS" for check in checks):
        # A requested diagnostic is part of this run's preflight. Preserve
        # its failure and never advance to live inference or task execution.
        checks.append(
            {
                "name": "installed-local-evaluation",
                "status": "BLOCKED",
                "reason": "requested_preflight_not_passing",
            }
        )
    elif args.local_model:
        check = run_check(
            "installed-local-evaluation",
            [
                str(ROOT / "scripts/autonomy-acceptance.py"),
                "evaluate-local",
                "--provider",
                args.provider,
                "--model",
                args.model,
                "--timeout-seconds",
                str(args.timeout_seconds),
                "--out",
                str(out / "model"),
            ],
            out,
            args.timeout_seconds * 16 + 60,
        )
        checks.append(
            validate_model_evidence(
                check,
                out / "model/model-evaluation-local.json",
                provider=args.provider,
                model=args.model,
            )
        )
    if args.task_id:
        if checks[-1]["status"] == "PASS":
            checks.append(
                run_check(
                    "authorized-production-task",
                    [
                        str(ROOT / "scripts/autonomy-acceptance.py"),
                        "production",
                        "--task-id",
                        args.task_id,
                        "--worker-id",
                        args.worker_id,
                        "--provider",
                        args.provider,
                        "--model",
                        args.model,
                        "--out",
                        str(out / "production"),
                    ],
                    out,
                    args.timeout_seconds * 16 + 60,
                )
            )
            checks[-1] = validate_production_evidence(
                checks[-1],
                out / "production/production-autonomy.json",
                provider=args.provider,
                model=args.model,
                task_id=args.task_id,
            )
        else:
            checks.append(
                {
                    "name": "authorized-production-task",
                    "status": "BLOCKED",
                    "reason": "model_preflight_not_passing",
                }
            )
    overall = (
        "FAIL"
        if any(c["status"] == "FAIL" for c in checks)
        else "BLOCKED"
        if any(c["status"] == "BLOCKED" for c in checks)
        else "NOT TESTED"
    )
    runtime_status = reliability_check["status"] if reliability_check else "NOT TESTED"
    if runtime_status == "PASS" and start is None:
        runtime_status = "BLOCKED"
    criteria = [
        {
            "id": key,
            "name": name,
            "status": runtime_status if key == "A" else "NOT TESTED",
        }
        for key, name in CRITERIA.items()
    ]
    report = {
        "schema_version": "1.0",
        "captured_at": datetime.now(UTC).isoformat(),
        "overall": overall,
        "production_ready": False,
        "checks": checks,
        "criteria": criteria,
        "limitations": [
            "Fixture controls cannot establish production readiness.",
            "Reboot recovery, separate-device TLS, isolation, sustained workload and controlled repair/improvement require separate host evidence.",
            "Reliability evidence is only PASS after the supervisor recorded every UTC day of the requested window without supervisor or termination failures.",
            "Criterion A also requires a reported campaign start and at least 168 elapsed hours. Daily observations cannot establish continuous uptime.",
        ],
    }
    (out / "acceptance.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )
    lines = [
        "# Permanent-host acceptance",
        "",
        f"Overall: {overall}. Production readiness is not established.",
        "",
    ]
    lines += [f"- {check['name']}: {check['status']}" for check in checks]
    if reliability_check is not None:
        if reliability_check["observedDays"] is None:
            lines.append("- UTC date coverage unavailable.")
        else:
            lines.append(
                f"- reliability window observed: {reliability_check['observedDays']}/"
                f"{reliability_check['windowDays']} UTC days"
            )
            lines.append(
                f"- Supervisor heartbeat on {reliability_check['activeDays']}/"
                f"{reliability_check['windowDays']} UTC dates."
            )
        signals = reliability_check["recoverySignals"]
        if signals is None:
            lines.append(
                f"- Recovery counts unavailable. The reliability ledger is {reliability_check['ledgerEvidence']}."
            )
        else:
            if reliability_check["ledgerEvidence"] == "partial":
                lines.append(
                    "- Partial UTC coverage. Counts apply only to recorded observations."
                )
            counts = [
                f"{signals[key]} {singular if signals[key] == 1 else plural}"
                for key, singular, plural in (
                    ("supervisorStarts", "supervisor start", "supervisor starts"),
                    (
                        "uncleanShutdownsDetected",
                        "unclean shutdown",
                        "unclean shutdowns",
                    ),
                    ("processFailures", "process failure", "process failures"),
                    ("startupTimeouts", "startup timeout", "startup timeouts"),
                    (
                        "workerLivenessRecoveries",
                        "worker recovery attempt",
                        "worker recovery attempts",
                    ),
                )
            ]
            lines.append("- The ledger recorded " + ", ".join(counts) + ".")
        if start is None:
            lines.append(
                "- Rolling UTC dates cannot establish 168 elapsed hours or continuous uptime. "
                "Supply --campaign-start with the recorded offset-aware start for Criterion A."
            )
        if start is not None:
            lines.extend(
                [
                    f"- Reported start {start.isoformat()}, observed at {reliability_check['observedAt']}",
                    f"- Elapsed seconds {reliability_check['elapsedSeconds']} of 604800 required",
                    "- Whole UTC dates include boundary hours. Verify timestamped logs separately.",
                    "- This check does not establish continuous uptime, productivity or improvement.",
                ]
            )
    lines += [
        "",
        *[f"- {item['id']}: {item['name']} — {item['status']}" for item in criteria],
    ]
    (out / "acceptance.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Acceptance evidence: {out}")
    if any(check["status"] == "FAIL" for check in checks):
        return 1
    # 2 denotes incomplete acceptance, even when individual controls pass.
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
