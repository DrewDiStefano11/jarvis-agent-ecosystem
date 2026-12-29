"""Deterministic autonomy acceptance and local-model evaluation runner.

Subcommands:

- ``acceptance``: run the twelve autonomy acceptance scenarios (fixture
  inference; DB-backed scenarios use isolated temporary databases) and
  write ``autonomy-acceptance.json`` plus a Markdown summary.
- ``evaluate``: run the fixture positive control for local-model
  evaluation (CI-safe, never real inference) and write
  ``model-evaluation.json`` plus a Markdown summary.
- ``evaluate-local``: run installed-local-model evaluation through the
  existing loopback provider architecture. Requires
  ``JARVIS_MODEL_EXECUTION_MODE=local_only``, an enabled local provider,
  and an installed model. Never downloads models or starts services.
- ``compare-evaluations``: compare existing compatible model evaluation JSON
  artifacts by case category. Emits JSON to stdout without running inference.

Evaluation commands write evidence files to an ignored directory by default.
"""

from __future__ import annotations

# Application imports follow the explicit repository API path setup.
import argparse
import asyncio
import json
import math
import os
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "apps" / "api"))

from app.autonomy.evidence import write_evidence_json, write_markdown_summary
from app.autonomy.scenarios import SCENARIO_NAMES, run_scenario
from app.core.config import Settings
from app.model_evaluation.cases import (
    all_cases,
    reference_scripts,
)
from app.model_evaluation.comparison import (
    ComparisonError,
    compare_evaluation_artifacts,
)
from app.model_evaluation.conversation_cases import Category, conversation_cases
from app.model_evaluation.conversation_evidence import Outcome, project_conversation
from app.model_evaluation.providers import (
    EvaluationUnavailableError,
    ScriptedFixtureProvider,
    build_local_provider,
)
from app.model_evaluation.report import (
    render_evaluation_summary,
    to_evidence,
    write_evaluation_json,
    write_evaluation_summary,
)
from app.model_evaluation.runner import (
    EvaluationBounds,
    EvaluationReport,
    aggregate_metrics,
    build_request,
    run_evaluation,
)


def repo_sha() -> str:
    try:
        completed = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=15,
            check=True,
        )
    except (subprocess.SubprocessError, OSError):
        return "unknown"
    return completed.stdout.strip() or "unknown"


def cmd_acceptance(args: argparse.Namespace) -> int:
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    names = (
        [name for name in args.scenarios if name in SCENARIO_NAMES]
        if args.scenarios
        else list(SCENARIO_NAMES)
    )
    if args.scenarios and len(names) != len(args.scenarios):
        unknown = sorted(set(args.scenarios) - set(SCENARIO_NAMES))
        print(f"unknown scenarios: {unknown}", file=sys.stderr)
        return 2
    sha = args.repo_sha or repo_sha()
    started = datetime.now(UTC)
    evidences = []
    with tempfile.TemporaryDirectory(dir=out) as work:
        for name in names:
            outcome = run_scenario(name, sha, tmp_path=Path(work) / name)
            evidences.append(outcome.evidence)
            write_evidence_json(out / f"{name}.json", outcome.evidence)
            write_markdown_summary(out / f"{name}.md", outcome.evidence)
            print(
                f"{name}: {outcome.result.terminal_state}/"
                f"{outcome.result.reason_code} "
                f"verdict={outcome.evidence.verdict}"
            )
    ended = datetime.now(UTC)
    verdict = "pass" if all(item.verdict == "pass" for item in evidences) else "fail"
    aggregate = {
        "schema_version": "1.0",
        "repo_sha": sha,
        "started_at": started.isoformat(),
        "ended_at": ended.isoformat(),
        "verdict": verdict,
        "scenarios": [item.model_dump(mode="json") for item in evidences],
    }
    (out / "autonomy-acceptance.json").write_text(
        json.dumps(aggregate, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    lines = [
        "# Autonomy acceptance",
        "",
        f"- verdict: **{verdict}**",
        f"- repo_sha: `{sha}`",
        f"- window: `{started.isoformat()}` -> `{ended.isoformat()}`",
        "",
        "## Scenarios",
        "",
    ]
    for item in evidences:
        lines.append(
            f"- [{item.verdict}] `{item.scenario}` terminal=`{item.terminal_state}`"
        )
    lines += ["", "Per-scenario evidence: `<scenario>.json` and `<scenario>.md`.", ""]
    (out / "autonomy-acceptance-summary.md").write_text(
        "\n".join(lines), encoding="utf-8"
    )
    print(f"aggregate verdict: {verdict} (evidence in {out})")
    return 0 if verdict == "pass" else 1


def cmd_evaluate(args: argparse.Namespace) -> int:
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    sha = args.repo_sha or repo_sha()
    started = datetime.now(UTC)
    provider = ScriptedFixtureProvider(reference_scripts(repetitions=args.repetitions))
    report = asyncio.run(
        run_evaluation(
            provider,
            all_cases(),
            repetitions=args.repetitions,
            allow_repair=args.allow_repair,
            bounds=EvaluationBounds(),
        )
    )
    ended = datetime.now(UTC)
    evidence = to_evidence(report, repo_sha=sha, started_at=started, ended_at=ended)
    write_evaluation_json(out / "model-evaluation.json", evidence)
    write_evaluation_summary(out / "model-evaluation-summary.md", evidence)
    print(render_evaluation_summary(evidence))
    passing = report.metrics.get("case_pass_rate") == 1.0
    print(f"fixture positive control passing: {passing}")
    return 0 if passing else 1


def cmd_evaluate_local(args: argparse.Namespace) -> int:
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    sha = args.repo_sha or repo_sha()
    settings = Settings()
    started = datetime.now(UTC)
    try:
        provider = asyncio.run(
            build_local_provider(
                settings, provider_name=args.provider, model=args.model
            )
        )
    except EvaluationUnavailableError as exc:
        print(f"local evaluation unavailable: {exc}", file=sys.stderr)
        return 2
    report = asyncio.run(
        run_evaluation(
            provider,
            all_cases(),
            repetitions=args.repetitions,
            allow_repair=args.allow_repair,
            bounds=EvaluationBounds(per_call_timeout_seconds=args.timeout_seconds),
        )
    )
    ended = datetime.now(UTC)
    evidence = to_evidence(report, repo_sha=sha, started_at=started, ended_at=ended)
    write_evaluation_json(out / "model-evaluation-local.json", evidence)
    write_evaluation_summary(out / "model-evaluation-local-summary.md", evidence)
    print(render_evaluation_summary(evidence))
    return 0 if report.cases and all(case.passed for case in report.cases) else 1


def cmd_evaluate_conversation(args: argparse.Namespace) -> int:
    dataset = conversation_cases()
    by_id = {case.case_id: case for case in dataset}
    if args.list_cases:
        for case in dataset:
            print(f"{case.case_id} [{case.role.value}]")
        return 0
    if args.show_case:
        case = by_id.get(args.show_case)
        if case is None:
            print("unknown conversation scenario", file=sys.stderr)
            return 2
        request = build_request(case, repetition=1, repair=False)
        print(
            json.dumps(
                {
                    "messages": [
                        message.model_dump(mode="json", include={"role", "content"})
                        for message in request.messages
                    ],
                    "reference": case.reference_output,
                    "manual_rubric": case.review_rubric,
                },
                indent=2,
                ensure_ascii=False,
            )
        )
        return 0
    unknown = set(args.case or ()) - by_id.keys()
    if unknown:
        print(f"unknown conversation scenarios: {sorted(unknown)}", file=sys.stderr)
        return 2
    categories = {Category(value) for value in args.category or ()}
    selected = tuple(
        case
        for case in dataset
        if (
            (not categories and not args.case)
            or case.role in categories
            or case.case_id in (args.case or ())
        )
    )
    if (args.local and not (args.provider and args.model)) or (
        not args.local and (args.provider or args.model)
    ):
        print(
            "local inference requires --local, --provider and --model together",
            file=sys.stderr,
        )
        return 2
    calls = (
        args.max_calls
        if args.max_calls is not None
        else len(selected) * args.repetitions
    )
    if not (
        1 <= args.repetitions <= 5
        and 1 <= calls <= 150
        and math.isfinite(args.timeout_seconds)
        and 0 < args.timeout_seconds <= 300
    ):
        print(
            "require 1–5 repetitions, 1–150 calls and a timeout of at most 300 seconds",
            file=sys.stderr,
        )
        return 2
    if args.capture_review and args.capture_review.exists():
        print("review capture path already exists", file=sys.stderr)
        return 2
    started = datetime.now(UTC)
    bounds = EvaluationBounds(
        max_calls=calls,
        per_call_timeout_seconds=args.timeout_seconds,
        max_output_chars=2_000,
    )
    review = []
    completed = []
    model_digest = None
    active_case = None

    def begin(case_id):
        nonlocal active_case
        active_case = case_id

    def remember(cases):
        nonlocal active_case
        completed[:] = cases
        active_case = None

    def capture(case_id, repetition, answer):
        review.append({"case_id": case_id, "repetition": repetition, "answer": answer})

    async def execute():
        nonlocal model_digest
        if args.local:
            provider = await build_local_provider(
                Settings().model_copy(update={"model_retry_maximum_attempts": 1}),
                provider_name=args.provider,
                model=args.model,
                maximum_requests=calls,
            )
            model_digest = await provider.installed_model_digest()
            if model_digest is None:
                raise EvaluationUnavailableError(
                    "unverified_local_manifest",
                    "An exact installed Ollama manifest is required.",
                )
        else:
            provider = ScriptedFixtureProvider(
                reference_scripts(repetitions=args.repetitions, cases=selected)
            )
        try:
            report = await run_evaluation(
                provider,
                selected,
                repetitions=args.repetitions,
                bounds=bounds,
                on_case_started=begin,
                on_case_completed=remember,
                on_review_answer=capture if args.capture_review else None,
                stop_on_call_error=args.local,
            )
            if (
                args.local
                and report.stopped_early is None
                and await provider.installed_model_digest() != model_digest
            ):
                report.stopped_early = "local_model_manifest_changed_or_unavailable"
            return report
        except asyncio.CancelledError:
            report = EvaluationReport(
                provider.name,
                provider.model_name,
                provider.inference_mode,
                args.repetitions,
                False,
                bounds,
                cases=completed,
                stopped_early="interrupted",
            )
            report.metrics = aggregate_metrics(report)
            return report

    try:
        report = asyncio.run(execute())
    except EvaluationUnavailableError as exc:
        print(f"local conversation evaluation unavailable: {exc.code}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
    detail = project_conversation(
        report,
        dataset,
        selected,
        model_digest=model_digest,
        interrupted_case=active_case if report.stopped_early == "interrupted" else None,
    )
    evidence = to_evidence(
        report,
        repo_sha=repo_sha(),
        started_at=started,
        ended_at=datetime.now(UTC),
        conversation=detail,
    )
    out = Path(args.out)
    write_evaluation_json(out / "model-conversation.json", evidence)
    write_evaluation_summary(out / "model-conversation-summary.md", evidence)
    if args.capture_review:
        # Raw model text is kept separate and only written to the explicit local path.
        def private_file(path, flags):
            return os.open(path, flags, 0o600)

        with open(
            args.capture_review, "x", encoding="utf-8", opener=private_file
        ) as stream:
            json.dump(review, stream, indent=2, ensure_ascii=False)
    print(render_evaluation_summary(evidence))
    if report.stopped_early:
        return 130 if report.stopped_early == "interrupted" else 1
    acceptable = {Outcome.PASS} if args.local else {Outcome.PASS, Outcome.REVIEW}
    return 0 if all(case.outcome in acceptable for case in detail.cases) else 1


def cmd_compare_evaluations(args: argparse.Namespace) -> int:
    try:
        report = compare_evaluation_artifacts(args.artifacts)
    except ComparisonError as exc:
        print(f"comparison unavailable: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2, allow_nan=False))
    return 0


def cmd_production(args):
    from app.autonomy.evidence import InferenceIdentity
    from app.autonomy.harness import AutonomyHarness
    from app.main import create_app
    from sqlalchemy.engine import make_url

    settings = Settings()
    url = make_url(settings.database_url)
    if (
        url.drivername != "sqlite"
        or not url.database
        or not Path(url.database).is_file()
    ):
        print(
            "Production acceptance requires an existing migrated operator database.",
            file=sys.stderr,
        )
        return 2
    try:
        asyncio.run(
            build_local_provider(
                settings, provider_name=args.provider, model=args.model
            )
        )
    except EvaluationUnavailableError as exc:
        print(f"Production acceptance unavailable: {exc}", file=sys.stderr)
        return 2
    previous = os.environ.get("JARVIS_AUTO_MIGRATE")
    os.environ["JARVIS_AUTO_MIGRATE"] = "false"
    try:
        app = create_app(
            database_url=settings.database_url, recover_interrupted_workflow=False
        )
    finally:
        if previous is None:
            os.environ.pop("JARVIS_AUTO_MIGRATE", None)
        else:
            os.environ["JARVIS_AUTO_MIGRATE"] = previous
    try:
        evidence = AutonomyHarness.run_production(
            app,
            task_id=args.task_id,
            worker_id=args.worker_id,
            repo_sha=args.repo_sha or repo_sha(),
            inference=InferenceIdentity(
                mode="installed_local", provider=args.provider, model=args.model
            ),
        )
        out = Path(args.out)
        write_evidence_json(out / "production-autonomy.json", evidence)
        write_markdown_summary(out / "production-autonomy.md", evidence)
        print(f"production: {evidence.verdict} / {evidence.terminal_state}")
        return 0 if evidence.verdict == "pass" else 1
    finally:
        app.state.engine.dispose()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    acceptance = sub.add_parser("acceptance", help="run autonomy acceptance scenarios")
    acceptance.add_argument(
        "--out", default=str(ROOT / ".local" / "autonomy-acceptance")
    )
    acceptance.add_argument("--repo-sha", default=None)
    acceptance.add_argument("--scenarios", nargs="*", default=None)
    acceptance.set_defaults(func=cmd_acceptance)
    evaluate = sub.add_parser("evaluate", help="run fixture model evaluation")
    evaluate.add_argument("--out", default=str(ROOT / ".local" / "model-evaluation"))
    evaluate.add_argument("--repo-sha", default=None)
    evaluate.add_argument("--repetitions", type=int, default=1)
    evaluate.add_argument("--allow-repair", action="store_true")
    evaluate.set_defaults(func=cmd_evaluate)
    local = sub.add_parser(
        "evaluate-local", help="run installed-local model evaluation"
    )
    local.add_argument("--out", default=str(ROOT / ".local" / "model-evaluation"))
    local.add_argument("--repo-sha", default=None)
    local.add_argument("--provider", default=None)
    local.add_argument("--model", default=None)
    local.add_argument("--repetitions", type=int, default=1)
    local.add_argument("--allow-repair", action="store_true")
    local.add_argument("--timeout-seconds", type=float, default=120.0)
    local.set_defaults(func=cmd_evaluate_local)
    conversation = sub.add_parser(
        "evaluate-conversation",
        help="run versioned conversation cases (fixture by default)",
    )
    mode = conversation.add_mutually_exclusive_group()
    mode.add_argument("--list-cases", action="store_true")
    mode.add_argument("--show-case")
    conversation.add_argument("--category", choices=list(Category), action="append")
    conversation.add_argument("--case", action="append")
    conversation.add_argument("--local", action="store_true")
    conversation.add_argument("--provider")
    conversation.add_argument("--model")
    conversation.add_argument("--repetitions", type=int, default=1)
    conversation.add_argument("--max-calls", type=int)
    conversation.add_argument("--timeout-seconds", type=float, default=120.0)
    conversation.add_argument("--capture-review", type=Path)
    conversation.add_argument(
        "--out", default=str(ROOT / ".local" / "model-conversation")
    )
    conversation.set_defaults(func=cmd_evaluate_conversation)
    compare = sub.add_parser(
        "compare-evaluations", help="compare existing benchmark artifacts offline"
    )
    compare.add_argument("artifacts", nargs="+", type=Path, metavar="BENCHMARK_JSON")
    compare.set_defaults(func=cmd_compare_evaluations)
    production = sub.add_parser(
        "production",
        help="Run production ports for an explicitly queued task; never grants authority",
    )
    production.add_argument(
        "--out", default=str(ROOT / ".local" / "autonomy-acceptance")
    )
    production.add_argument("--repo-sha")
    production.add_argument("--task-id", required=True)
    production.add_argument("--worker-id", required=True)
    production.add_argument("--provider", required=True)
    production.add_argument("--model", required=True)
    production.set_defaults(func=cmd_production)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
