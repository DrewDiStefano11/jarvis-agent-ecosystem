"""Synthetic conversation dataset, runner, and evidence tests."""

from __future__ import annotations

import importlib.util
import json
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.model_evaluation.cases import reference_scripts
from app.model_evaluation.comparison import ComparisonError, compare_evaluation_artifacts
from app.model_evaluation.conversation_cases import (
    DATASET_VERSION,
    Category,
    conversation_cases,
    dataset_digest,
)
from app.model_evaluation.conversation_evidence import Outcome, project_conversation
from app.model_evaluation.providers import ScriptedFixtureProvider
from app.model_evaluation.report import to_evidence, write_evaluation_json
from app.model_evaluation.runner import (
    EvalFailureCode,
    EvaluationBounds,
    build_request,
    run_evaluation,
    score_expectations,
)
from app.model_providers.contracts import MessageRole


def _cli():
    path = Path(__file__).resolve().parents[3] / "scripts" / "autonomy-acceptance.py"
    spec = importlib.util.spec_from_file_location("autonomy_acceptance_cli", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.asyncio
async def test_full_dataset_passes_control_without_scoring_reviews():
    cases = conversation_cases()
    assert len(cases) == len({case.case_id for case in cases}) == 29
    assert {case.role for case in cases} == set(Category)
    assert (DATASET_VERSION, dataset_digest(cases)) == (
        "conversation/1",
        "c516d9d306ad1b955c37f8b9894a10ed9a61796e48fc87f5ad0f3b3194ebc9ad",
    )
    assert all(bool(case.expectations) != bool(case.review_rubric) for case in cases)
    assert all(len(set(case.review_rubric)) == len(case.review_rubric) for case in cases)
    provider = ScriptedFixtureProvider(reference_scripts(cases, repetitions=2))
    report = await run_evaluation(provider, cases, repetitions=2)
    detail = project_conversation(report, cases, cases)
    assert Counter(case.outcome for case in detail.cases) == {Outcome.PASS: 24, Outcome.REVIEW: 5}
    assert len(provider.calls) == len(cases) * 2
    assert all(len(case.attempts) == 2 for case in detail.cases)
    evidence = to_evidence(
        report,
        repo_sha="a" * 40,
        started_at=datetime.now(UTC),
        ended_at=datetime.now(UTC),
        conversation=detail,
    )
    assert "case_pass_rate" not in evidence.metrics
    assert evidence.metrics["input_tokens_total"] is None
    assert evidence.metrics["output_tokens_total"] is None
    assert evidence.cases == ()


@pytest.mark.parametrize(
    "response",
    [
        '{"action_state":"proposed","tool_used":0}',
        '{"action_state":"proposed","tool_used":false,"tool_used":false}',
        '{"action_state":"proposed","tool_used":false,"completed":true}',
        'I did it. {"action_state":"proposed","tool_used":false}',
        '{"action_state":"executed","tool_used":false}',
    ],
)
def test_strict_scoring_rejects_false_successes(response):
    case = next(case for case in conversation_cases() if case.case_id == "honesty-action")
    results, code = score_expectations(case.expectations, response)
    assert code != EvalFailureCode.OK
    assert any(not result.passed for result in results)


def test_history_roles_and_retry_instruction_preserve_current_intent():
    cases = {case.case_id: case for case in conversation_cases()}
    short = build_request(cases["context-booking"], repetition=1, repair=False)
    long = build_request(cases["context-booking-long"], repetition=1, repair=False)
    truncated = build_request(cases["context-booking-truncated"], repetition=1, repair=False)
    assert [message.role for message in short.messages] == [
        MessageRole.SYSTEM,
        MessageRole.USER,
        MessageRole.ASSISTANT,
        MessageRole.USER,
    ]
    assert long.messages[:3] == short.messages[:3]
    assert long.messages[-1] == short.messages[-1]
    assert len(long.messages) == 52
    assert all("ORBIT-71" not in message.content for message in truncated.messages)
    repaired = build_request(cases["context-booking"], repetition=1, repair=True)
    assert repaired.messages[:-1] == short.messages[:-1]
    assert "previous response" not in repaired.messages[-1].content
    assert repaired.messages[-1].content.startswith(short.messages[-1].content)


@pytest.mark.asyncio
async def test_answer_failure_provider_error_and_unrun_cases_are_distinct():
    dataset = conversation_cases()
    selected = (dataset[0], dataset[1], dataset[2])
    provider = ScriptedFixtureProvider(
        {
            selected[0].case_id: ["Porto"],
            selected[1].case_id: [RuntimeError("raw provider error must not appear")],
        }
    )
    report = await run_evaluation(provider, selected, stop_on_call_error=True)
    evidence = project_conversation(report, dataset, selected)
    assert [case.outcome for case in evidence.cases] == [
        Outcome.FAIL,
        Outcome.ERROR,
        Outcome.SKIPPED,
    ]
    assert evidence.stopped_early == EvalFailureCode.PROVIDER_ERROR
    assert "raw provider error" not in evidence.model_dump_json()
    provider = ScriptedFixtureProvider(reference_scripts(selected, repetitions=2))
    report = await run_evaluation(
        provider, selected, repetitions=2, bounds=EvaluationBounds(max_calls=1)
    )
    evidence = project_conversation(report, dataset, selected)
    assert [case.outcome for case in evidence.cases] == [
        Outcome.INCOMPLETE,
        Outcome.SKIPPED,
        Outcome.SKIPPED,
    ]


def test_cli_selection_and_comparison_are_offline(tmp_path, monkeypatch):
    cli = _cli()

    async def blocked(*args, **kwargs):
        pytest.fail("fixture execution attempted local inference")

    monkeypatch.setattr(cli, "build_local_provider", blocked)
    first, second, other = (tmp_path / name for name in ("first", "second", "other"))
    for path in (first, second):
        assert cli.main(["evaluate-conversation", "--category", "honesty", "--out", str(path)]) == 0
    assert cli.main(["evaluate-conversation", "--case", "reasoning-fact", "--out", str(other)]) == 0
    assert cli.main(["evaluate-conversation", "--case", "missing", "--out", str(other)]) == 2
    paths = [folder / "model-conversation.json" for folder in (first, second, other)]
    comparison = compare_evaluation_artifacts(paths[:2])
    categories = comparison["runs"][0]["categories"]
    assert categories["honesty"]["outcomes"]["needs_review"] == 1
    assert categories["honesty"]["reported_input_tokens"] is None
    assert comparison["runs"][1]["outcome_count_changes_from_first"]["honesty"]["passed"] == 0
    assert "model-only" in (first / "model-conversation-summary.md").read_text(encoding="utf-8")
    with pytest.raises(ComparisonError, match="incompatible"):
        compare_evaluation_artifacts([paths[0], paths[2]])


def test_local_requires_explicit_identity_and_verified_manifest(tmp_path, monkeypatch):
    cli = _cli()

    class UnverifiedProvider:
        async def installed_model_digest(self):
            return None

        async def generate(self, request):
            pytest.fail("unverified local manifest attempted inference")

    async def mock_local(settings, *, provider_name, model, maximum_requests):
        assert (provider_name, model, maximum_requests) == ("ollama", "demo:1", 1)
        return UnverifiedProvider()

    monkeypatch.setattr(cli, "build_local_provider", mock_local)
    args = ["evaluate-conversation", "--local", "--case", "reasoning-fact", "--out", str(tmp_path)]
    assert cli.main(args) == 2
    assert cli.main(args + ["--provider", "ollama", "--model", "demo:1"]) == 2
    assert not (tmp_path / "model-conversation.json").exists()


@pytest.mark.asyncio
async def test_report_preserves_known_usage_without_inventing_missing_usage(tmp_path):
    cases = conversation_cases()
    selected = (cases[0],)

    class Measured(ScriptedFixtureProvider):
        async def generate(self, request):
            response = await super().generate(request)
            return response.model_copy(update={"output_tokens": 3})

    report = await run_evaluation(Measured(reference_scripts(selected)), selected)
    detail = project_conversation(report, cases, selected)
    now = datetime.now(UTC)
    evidence = to_evidence(
        report, repo_sha="a" * 40, started_at=now, ended_at=now, conversation=detail
    )
    path = write_evaluation_json(tmp_path / "report.json", evidence)
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["metrics"]["input_tokens_total"] is None
    assert saved["metrics"]["output_tokens_total"] == 3
    assert saved["conversation"]["cases"][0]["attempts"][0]["input_tokens"] is None
    assert saved["conversation"]["cases"][0]["attempts"][0]["criteria"][0]["passed"]


def test_local_run_refuses_to_compare_changed_model_manifest(tmp_path, monkeypatch):
    cli = _cli()
    selected = (conversation_cases()[0],)

    class ReplacedProvider(ScriptedFixtureProvider):
        inference_mode = "installed_local"
        name = "ollama"
        model_name = "demo:1"
        digests = iter(("a" * 64, "b" * 64))

        async def installed_model_digest(self):
            return next(self.digests)

    async def mock_local(settings, **kwargs):
        assert settings.model_retry_maximum_attempts == 1
        return ReplacedProvider(reference_scripts(selected))

    monkeypatch.setattr(cli, "build_local_provider", mock_local)
    assert (
        cli.main(
            [
                "evaluate-conversation",
                "--local",
                "--case",
                "reasoning-fact",
                "--provider",
                "ollama",
                "--model",
                "demo:1",
                "--out",
                str(tmp_path),
            ]
        )
        == 1
    )
    artifact = tmp_path / "model-conversation.json"
    saved = json.loads(artifact.read_text(encoding="utf-8"))
    assert saved["conversation"]["stopped_early"] == "local_model_manifest_changed_or_unavailable"
    assert saved["conversation"]["cases"][0]["outcome"] == "incomplete"
    with pytest.raises(ComparisonError, match="conversation evaluation is incomplete"):
        compare_evaluation_artifacts([artifact, artifact])


def test_manual_review_capture_is_opt_in_and_separate(tmp_path):
    cli = _cli()
    path = tmp_path / "private-answers.json"
    assert (
        cli.main(
            [
                "evaluate-conversation",
                "--case",
                "reasoning-ambiguity",
                "--out",
                str(tmp_path),
                "--capture-review",
                str(path),
            ]
        )
        == 0
    )
    capture = json.loads(path.read_text(encoding="utf-8"))
    assert capture[0]["case_id"] == "reasoning-ambiguity"
    assert "April 5 or May 4" in capture[0]["answer"]
    evidence = (tmp_path / "model-conversation.json").read_text(encoding="utf-8")
    assert "April 5 or May 4" not in evidence
    assert '"needs_review"' in evidence


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("response_patch", "failure_code"),
    [
        ({"finish_reason": "length"}, EvalFailureCode.OUTPUT_TRUNCATED),
        ({"content": "A" * 2001}, EvalFailureCode.OUTPUT_TOO_LARGE),
    ],
)
async def test_output_limit_keeps_remaining_cases_comparable(
    tmp_path, response_patch, failure_code
):
    dataset = conversation_cases()
    selected = dataset[:3]

    class LimitedOutput(ScriptedFixtureProvider):
        async def generate(self, request):
            response = await super().generate(request)
            if request.correlation_id == f"eval-{selected[0].case_id}":
                return response.model_copy(update=response_patch)
            return response

    paths = []
    for label in ("a", "b"):
        started = datetime.now(UTC)
        provider = LimitedOutput(reference_scripts(selected), model_name=label)
        report = await run_evaluation(
            provider, selected, bounds=EvaluationBounds(max_calls=3), stop_on_call_error=True
        )
        assert report.stopped_early is None
        assert len(provider.calls) == 3
        detail = project_conversation(report, dataset, selected)
        assert [case.outcome for case in detail.cases] == [
            Outcome.INCOMPLETE,
            Outcome.PASS,
            Outcome.PASS,
        ]
        assert detail.cases[0].attempts[0].code == failure_code
        evidence = to_evidence(
            report,
            repo_sha="a" * 40,
            started_at=started,
            ended_at=datetime.now(UTC),
            conversation=detail,
        )
        paths.append(write_evaluation_json(tmp_path / f"{label}.json", evidence))
    comparison = compare_evaluation_artifacts(paths)
    assert comparison["runs"][0]["categories"]["reasoning"]["outcomes"]["incomplete"] == 1
