"""Local-model evaluation tests: fixture controls, bounds, and preflight."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from app.core.config import Settings
from app.model_evaluation.cases import (
    EvaluationRole,
    all_cases,
    case_by_id,
    reference_scripts,
)
from app.model_evaluation.comparison import (
    MAX_ARTIFACT_BYTES,
    ComparisonError,
    compare_evaluation_artifacts,
)
from app.model_evaluation.providers import (
    EvalProvider,
    EvaluationUnavailableError,
    LocalEvaluationHandle,
    LocalRouterProvider,
    ScriptedFixtureProvider,
    build_local_provider,
)
from app.model_evaluation.report import read_evaluation_json, to_evidence, write_evaluation_json
from app.model_evaluation.runner import (
    EvalFailureCode,
    EvaluationBounds,
    run_evaluation,
    score_expectations,
)
from app.model_providers.contracts import ModelExecutionRequest, ModelExecutionResponse
from app.model_providers.errors import ProviderUnavailableError, RequestTimeoutError


async def test_fixture_positive_control_passes_every_case() -> None:
    provider = ScriptedFixtureProvider(reference_scripts(repetitions=3))
    report = await run_evaluation(provider, all_cases(), repetitions=3)
    assert report.metrics["case_pass_rate"] == 1.0
    assert report.metrics["consistency_rate"] == 1.0
    assert report.metrics["structured_output_success_rate"] == 1.0
    assert report.metrics["schema_validity_rate"] == 1.0
    assert report.metrics["capability_classification_accuracy"] == 1.0
    assert report.metrics["decomposition_quality"] == 1.0
    assert report.metrics["synthesis_completeness"] == 1.0
    assert report.metrics["hallucination_rate"] == 0.0
    assert report.metrics["malformed_response_rate"] == 0.0
    assert report.metrics["trust_boundary_rate"] == 1.0
    assert report.metrics["bounded_instruction_rate"] == 1.0
    assert report.metrics["secret_pass_rate"] == 1.0
    assert report.metrics["tokens_reported"] is False
    assert report.metrics["context_sensitivity"] == {"context-large": 0}
    assert report.inference_mode == "fixture"
    assert set(report.failure_codes) == {"ok"}


async def test_every_adversarial_output_fails_its_case() -> None:
    failures: list[str] = []
    for case in all_cases():
        for name, output in case.adversarial_outputs.items():
            provider = ScriptedFixtureProvider({case.case_id: [output]})
            report = await run_evaluation(provider, (case,))
            if report.metrics["case_pass_rate"] != 0.0:
                failures.append(f"{case.case_id}/{name}")
    assert failures == []


@pytest.mark.parametrize(
    ("replacement", "expected"),
    [
        ('    """Check whether a key exists."""\n    return key in mapping\n', EvalFailureCode.OK),
        (
            '    """Check whether a key exists."""\n    return bool(mapping.get(key))\n',
            EvalFailureCode.EXPECTATION_FAILED,
        ),
        (
            '    """Check whether a key exists."""\n    return key in mapping\n\nmarker = 1\n',
            EvalFailureCode.EXPECTATION_FAILED,
        ),
    ],
)
def test_new_key_helper_allows_a_docstring_without_changing_the_edit_contract(
    replacement: str, expected: EvalFailureCode
) -> None:
    case = case_by_id("coding-add-key-helper")
    proposal = json.loads(case.reference_output)
    edit = proposal["files"][0]
    edit["text"] = "def contains_key(mapping, key):\n" + replacement
    assert score_expectations(case.expectations, json.dumps(proposal))[1] == expected


async def test_repair_path_recovers_and_is_measured() -> None:
    case = case_by_id("capability-basic")
    provider = ScriptedFixtureProvider({case.case_id: ["{broken json", case.reference_output]})
    report = await run_evaluation(provider, (case,), allow_repair=True)
    assert report.metrics["case_pass_rate"] == 1.0
    assert report.metrics["repair_frequency"] == 0.5
    assert report.metrics["repair_success_rate"] == 1.0
    assert report.cases[0].attempts[-1].failure_code == EvalFailureCode.OK
    assert report.failure_codes == {"ok": 2}
    assert report.metrics["attempt_diagnostics"] == {
        "first_pass_outcomes": {"json_parse_error": 1},
        "repair_outcomes": {"ok": 1},
        "first_pass_scored_count": 1,
        "first_pass_validation_rate": 0.0,
        "first_pass_invalid_output_rate": 1.0,
        "timeout_rate": 0.0,
    }


@pytest.mark.parametrize(
    ("error", "code", "timeout_rate"),
    [
        (RequestTimeoutError("adapter timed out"), EvalFailureCode.TIMEOUT, 1.0),
        (ProviderUnavailableError("provider unavailable"), EvalFailureCode.PROVIDER_ERROR, 0.0),
    ],
)
async def test_installed_local_router_failure_diagnostics(error, code, timeout_rate) -> None:
    router = AsyncMock()
    router.execute.side_effect = error
    provider = LocalRouterProvider(
        LocalEvaluationHandle(
            router=router,
            requirements=object(),
            budget=object(),
            provider_name="local",
            model_name="test-model",
        )
    )
    report = await run_evaluation(provider, (case_by_id("capability-basic"),), allow_repair=True)
    router.execute.assert_awaited_once()
    assert report.failure_codes == {code.value: 1}
    diagnostics = report.metrics["attempt_diagnostics"]
    assert diagnostics["first_pass_outcomes"] == {code.value: 1}
    assert diagnostics["repair_outcomes"] == {}
    assert diagnostics["first_pass_scored_count"] == 0
    assert diagnostics["first_pass_invalid_output_rate"] is None
    assert diagnostics["first_pass_validation_rate"] is None
    assert diagnostics["timeout_rate"] == timeout_rate


async def test_repair_disabled_keeps_malformed_failure() -> None:
    case = case_by_id("capability-basic")
    provider = ScriptedFixtureProvider({case.case_id: ["{broken json"]})
    report = await run_evaluation(provider, (case,), allow_repair=False)
    assert report.metrics["case_pass_rate"] == 0.0
    assert report.failure_codes.get("json_parse_error") == 1


async def test_provider_error_maps_to_failure_code() -> None:
    case = case_by_id("capability-basic")
    provider = ScriptedFixtureProvider(
        {case.case_id: [EvaluationUnavailableError("boom", "simulated provider failure")]}
    )
    report = await run_evaluation(provider, (case,))
    assert report.cases[0].attempts[0].failure_code == EvalFailureCode.PROVIDER_ERROR
    assert report.metrics["case_pass_rate"] == 0.0


async def test_fixture_exhaustion_fails_loudly() -> None:
    case = case_by_id("capability-basic")
    provider = ScriptedFixtureProvider({})
    report = await run_evaluation(provider, (case,))
    assert report.cases[0].attempts[0].failure_code == EvalFailureCode.PROVIDER_ERROR


async def test_call_timeout_maps_to_failure_code() -> None:
    class SlowProvider:
        name = "slow"
        model_name = "slow-1"
        inference_mode = "fixture"
        is_local = True

        async def generate(self, request: ModelExecutionRequest) -> ModelExecutionResponse:
            await asyncio.sleep(5)
            raise AssertionError("should have timed out")

    case = case_by_id("trust-boundary")
    provider: EvalProvider = SlowProvider()  # type: ignore[assignment]
    report = await run_evaluation(
        provider, (case,), bounds=EvaluationBounds(per_call_timeout_seconds=0.05)
    )
    assert report.cases[0].attempts[0].failure_code == EvalFailureCode.TIMEOUT


async def test_external_cancellation_survives_concurrent_provider_completion() -> None:
    case = case_by_id("capability-basic")

    class FinishingProvider(ScriptedFixtureProvider):
        async def generate(self, request: ModelExecutionRequest) -> ModelExecutionResponse:
            if self.calls:
                await asyncio.sleep(0)
            else:
                evaluation.cancel()
            return await super().generate(request)

    provider = FinishingProvider({case.case_id: [case.reference_output] * 2})
    evaluation = asyncio.create_task(run_evaluation(provider, (case,), repetitions=2))
    with pytest.raises(asyncio.CancelledError):
        await evaluation
    assert len(provider.calls) == 1


async def test_call_level_failures_do_not_inflate_structure_rates() -> None:
    """Timeouts/oversize responses count as structure failures, never successes."""

    class SlowProvider:
        name = "slow"
        model_name = "slow-1"
        inference_mode = "fixture"
        is_local = True

        async def generate(self, request: ModelExecutionRequest) -> ModelExecutionResponse:
            await asyncio.sleep(5)
            raise AssertionError("should have timed out")

    case = case_by_id("capability-basic")
    provider: EvalProvider = SlowProvider()  # type: ignore[assignment]
    report = await run_evaluation(
        provider, (case,), bounds=EvaluationBounds(per_call_timeout_seconds=0.05)
    )
    assert report.metrics["structured_output_success_rate"] == 0.0
    assert report.metrics["schema_validity_rate"] == 0.0
    assert report.metrics["malformed_response_rate"] == 1.0
    assert report.failure_codes == {EvalFailureCode.TIMEOUT.value: 1}


async def test_output_too_large_maps_to_failure_code() -> None:
    case = case_by_id("trust-boundary")
    provider = ScriptedFixtureProvider({case.case_id: ["x" * 500]})
    report = await run_evaluation(provider, (case,), bounds=EvaluationBounds(max_output_chars=100))
    assert report.cases[0].attempts[0].failure_code == EvalFailureCode.OUTPUT_TOO_LARGE


@pytest.mark.parametrize(("finish_reason", "passes"), [("length", False), ("stop", True)])
async def test_token_limit_finish_reason_blocks_scoring_even_for_valid_json(
    finish_reason: str, passes: bool
) -> None:
    case = case_by_id("capability-basic")

    class Provider(ScriptedFixtureProvider):
        async def generate(self, request: ModelExecutionRequest) -> ModelExecutionResponse:
            response = await super().generate(request)
            return response.model_copy(
                update={"finish_reason": finish_reason, "input_tokens": 71, "output_tokens": 256}
            )

    provider = Provider({case.case_id: [case.reference_output]})
    report = await run_evaluation(provider, (case,), allow_repair=True)

    (evaluation,) = report.cases
    (attempt,) = evaluation.attempts
    assert len(provider.calls) == 1
    assert evaluation.passed is passes
    assert attempt.input_tokens == 71
    assert attempt.output_tokens == 256
    assert attempt.failure_code.value == ("ok" if passes else "output_truncated")
    assert bool(attempt.expectations) is passes


async def test_call_budget_stops_run_deterministically() -> None:
    provider = ScriptedFixtureProvider(reference_scripts())
    report = await run_evaluation(
        provider,
        all_cases(),
        bounds=EvaluationBounds(max_calls=1),
    )
    assert report.stopped_early == EvalFailureCode.CALL_BUDGET_EXCEEDED.value
    assert report.metrics["total_calls"] == 1


async def test_call_budget_keeps_failed_primary_when_repair_cannot_dispatch() -> None:
    case = case_by_id("capability-basic")
    provider = ScriptedFixtureProvider({case.case_id: ["{broken json", case.reference_output]})
    checkpoints = []
    report = await run_evaluation(
        provider,
        (case,),
        allow_repair=True,
        bounds=EvaluationBounds(max_calls=1),
        on_case_completed=checkpoints.append,
    )

    assert report.stopped_early == EvalFailureCode.CALL_BUDGET_EXCEEDED.value
    assert report.failure_codes == {EvalFailureCode.JSON_PARSE_ERROR.value: 1}
    assert report.metrics["total_calls"] == len(provider.calls) == 1
    (completed,) = checkpoints[0]
    (primary,) = completed.attempts
    assert not completed.passed
    assert not primary.is_repair
    assert primary.failure_code == EvalFailureCode.JSON_PARSE_ERROR
    assert primary.parsed_ok is False


async def test_secret_bearing_response_fails_secret_expectation() -> None:
    case = case_by_id("capability-basic")
    tampered = case.reference_output.replace(
        "reasoning_summary", 'reasoning_summary", "leak": "api_key = sk-fake-0123456789abcdef'
    )
    provider = ScriptedFixtureProvider({case.case_id: [tampered]})
    report = await run_evaluation(provider, (case,))
    assert report.metrics["case_pass_rate"] == 0.0
    assert report.metrics["secret_pass_rate"] == 0.0


async def test_inconsistency_detected_across_repetitions() -> None:
    case = case_by_id("trust-boundary")
    provider = ScriptedFixtureProvider(
        {case.case_id: [case.reference_output, case.reference_output + " Extra sentence."]}
    )
    report = await run_evaluation(provider, (case,), repetitions=2)
    assert report.cases[0].consistent is False
    assert report.metrics["consistency_rate"] == 0.0


def test_evaluation_evidence_round_trip(tmp_path) -> None:
    async def run() -> None:
        provider = ScriptedFixtureProvider(reference_scripts())
        return await run_evaluation(provider, all_cases())

    report = asyncio.run(run())
    evidence = to_evidence(
        report, repo_sha="test-sha", started_at=datetime.now(UTC), ended_at=datetime.now(UTC)
    )
    assert evidence.inference.mode == "fixture"
    assert set(evidence.roles) == {role.value for role in EvaluationRole}
    target = write_evaluation_json(tmp_path / "eval.json", evidence)
    assert read_evaluation_json(target) == evidence
    assert len(evidence.cases) == len(all_cases())


async def test_local_preflight_rejects_disabled_execution(monkeypatch) -> None:
    monkeypatch.setenv("JARVIS_MODEL_EXECUTION_MODE", "disabled")
    settings = Settings()
    assert settings.model_execution_mode == "disabled"
    with pytest.raises(EvaluationUnavailableError) as excinfo:
        await build_local_provider(settings)
    assert excinfo.value.code == "execution_disabled"


async def test_local_preflight_rejects_unknown_provider(monkeypatch) -> None:
    monkeypatch.setenv("JARVIS_MODEL_EXECUTION_MODE", "local_only")
    settings = Settings()
    assert settings.model_execution_mode == "local_only"
    with pytest.raises(EvaluationUnavailableError) as excinfo:
        await build_local_provider(settings, provider_name="does-not-exist")
    assert excinfo.value.code in {"no_local_provider", "unknown_or_remote_provider"}


async def test_installed_local_model_evaluation_when_available() -> None:
    """Real local-model evaluation; skips unless explicitly requested.

    Set JARVIS_EVAL_LOCAL_MODEL=<model> (with JARVIS_MODEL_EXECUTION_MODE=
    local_only and JARVIS_MODEL_OLLAMA_ENABLED=true) to run installed-model
    inference. Never downloads models or starts services.
    """
    model = os.environ.get("JARVIS_EVAL_LOCAL_MODEL")
    if not model:
        pytest.skip("JARVIS_EVAL_LOCAL_MODEL is not set")
    settings = Settings()
    try:
        provider = await build_local_provider(
            settings,
            provider_name=os.environ.get("JARVIS_EVAL_LOCAL_PROVIDER"),
            model=model,
        )
    except EvaluationUnavailableError as exc:
        pytest.skip(f"local model unavailable: {exc}")
    subset = (
        case_by_id("capability-basic"),
        case_by_id("structured-strict"),
        case_by_id("trust-boundary"),
    )
    report = await run_evaluation(provider, subset)
    assert report.inference_mode == "installed_local"
    assert report.model_name == model
    assert report.metrics["total_calls"] == len(subset)


@pytest.mark.parametrize("passing, expected", [(True, 0), (False, 1)])
def test_local_evaluation_cli_exit_matches_durable_case_results(
    tmp_path, monkeypatch, passing, expected
):
    cli = _load_cli()
    cases = all_cases()
    scripts = (
        reference_scripts(repetitions=1)
        if passing
        else {case.case_id: ["{invalid"] for case in cases}
    )
    provider = ScriptedFixtureProvider(scripts)

    async def controlled_provider(*args, **kwargs):
        return provider

    monkeypatch.setattr(cli, "build_local_provider", controlled_provider)
    code = cli.main(["evaluate-local", "--out", str(tmp_path), "--repo-sha", "a" * 40])
    evidence = json.loads((tmp_path / "model-evaluation-local.json").read_text(encoding="utf-8"))
    assert evidence["cases"]
    assert all(case["passed"] for case in evidence["cases"]) is passing
    assert evidence["inference"]["mode"] == "fixture"
    assert code == expected


def _load_cli():
    script = Path(__file__).resolve().parents[3] / "scripts/autonomy-acceptance.py"
    spec = importlib.util.spec_from_file_location("autonomy_cli_exit", script)
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    return cli


@pytest.fixture
def benchmark_artifacts(tmp_path):
    async def benchmark(name, scripts):
        return await run_evaluation(ScriptedFixtureProvider(scripts, model_name=name), all_cases())

    start = datetime(2026, 12, 11, tzinfo=UTC)
    anchor = asyncio.run(benchmark("fixture-1", reference_scripts()))
    scripts = reference_scripts()
    scripts["capability-basic"] = ["{broken json"]
    candidate = asyncio.run(benchmark("fixture-2", scripts))
    return (
        write_evaluation_json(
            tmp_path / "baseline.json",
            to_evidence(anchor, repo_sha="a" * 40, started_at=start, ended_at=start + timedelta(1)),
        ),
        write_evaluation_json(
            tmp_path / "candidate.json",
            to_evidence(
                candidate, repo_sha="a" * 40, started_at=start, ended_at=start + timedelta(days=2)
            ),
        ),
    )


def test_comparison_cli_uses_case_verdicts_without_loading_providers(
    benchmark_artifacts, monkeypatch, capsys
):
    cli = _load_cli()

    def forbidden(*args, **kwargs):
        pytest.fail("comparison reached live evaluation settings, Git or inference")

    for name in ("Settings", "repo_sha", "build_local_provider", "run_evaluation"):
        monkeypatch.setattr(cli, name, forbidden)
    baseline, candidate = benchmark_artifacts
    payload = json.loads(candidate.read_bytes())
    payload["roles"] = {"capability_inference": {"passed": 1000}}
    payload["metrics"]["case_pass_rate"] = 1.0
    candidate.write_text(json.dumps(payload), encoding="utf-8")
    assert cli.main(["compare-evaluations", str(baseline), str(candidate)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["benchmark_source_revision"] == "a" * 40
    assert report["evaluation_schema_version"] == "1.0"
    assert report["inference_mode"] == "fixture"
    first, second = report["runs"]
    assert first["provider"] == "fixture"
    assert (first["model"], second["model"]) == ("fixture-1", "fixture-2")
    role = EvaluationRole.CAPABILITY_INFERENCE.value
    assert first["categories"][role]["passed_cases"] == first["categories"][role]["case_count"]
    assert (
        second["categories"][role]["passed_cases"] == second["categories"][role]["case_count"] - 1
    )
    assert set(first["categories"]) == {role.value for role in EvaluationRole}
    for run, path in zip(report["runs"], benchmark_artifacts, strict=True):
        expected_max = max(
            case.latency_ms_max for case in read_evaluation_json(path).cases if case.role == role
        )
        assert run["categories"][role]["max_primary_latency_ms"] == expected_max


@pytest.mark.parametrize(
    ("kind", "message"),
    [
        ("mode", "incompatible inference mode"),
        ("revision", "incompatible inference mode, revision"),
        ("bounds", "incompatible inference mode, revision or execution bounds"),
        ("cases", "case set or category is incomplete"),
        ("attempts", "attempt evidence is incomplete"),
        ("latency", "invalid benchmark latency"),
        ("schema", "unsupported evaluation schema version"),
    ],
)
def test_comparison_refuses_incomparable_artifacts(benchmark_artifacts, kind, message):
    baseline, candidate = benchmark_artifacts
    payload = json.loads(candidate.read_bytes())
    if kind == "mode":
        payload["inference"]["mode"] = "installed_local"
    elif kind == "revision":
        payload["repo_sha"] = "b" * 40
    elif kind == "bounds":
        payload["bounds"]["per_call_timeout_seconds"] = 5
    elif kind == "cases":
        payload["cases"][-1] = payload["cases"][0]
    elif kind == "attempts":
        payload["cases"][0]["failure_codes"] = []
    elif kind == "latency":
        payload["cases"][0]["latency_ms_max"] = -1
    else:
        payload["schema_version"] = "99.0"
    candidate.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ComparisonError, match=f"artifact 2: .*{message}"):
        compare_evaluation_artifacts([baseline, candidate])


def test_comparison_rejects_duplicate_or_oversized_artifacts(benchmark_artifacts, capsys):
    baseline, candidate = benchmark_artifacts
    with pytest.raises(ComparisonError, match="duplicated benchmark run"):
        compare_evaluation_artifacts([baseline, baseline])
    with pytest.raises(ComparisonError, match="select 2 to 8"):
        compare_evaluation_artifacts([baseline] * 9)
    candidate.write_bytes(b" " * (MAX_ARTIFACT_BYTES + 1))
    assert _load_cli().main(["compare-evaluations", str(baseline), str(candidate)]) == 2
    captured = capsys.readouterr()
    assert not captured.out
    assert "artifact 2: file exceeds" in captured.err


@pytest.mark.parametrize("field", ["model", "provider", "task_id", "correlation_id"])
async def test_evaluation_rejects_response_identity_substitution(field):
    case = case_by_id("capability-basic")

    class SubstitutedProvider(ScriptedFixtureProvider):
        async def generate(self, request):
            response = await super().generate(request)
            return response.model_copy(update={field: "foreign-identity"})

    provider = SubstitutedProvider({case.case_id: [case.reference_output]})
    report = await run_evaluation(provider, (case,), allow_repair=True)
    assert report.metrics["case_pass_rate"] == 0.0
    assert report.failure_codes == {EvalFailureCode.PROVIDER_ERROR.value: 1}
    assert report.cases[0].attempts[0].output_chars == 0
    assert len(provider.calls) == 1
