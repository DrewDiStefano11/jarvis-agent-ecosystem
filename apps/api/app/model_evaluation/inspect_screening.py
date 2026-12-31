"""Replay exported screening answers with Inspect AI without provider access."""

import argparse
import json
from collections import Counter
from pathlib import Path

from dotenv import find_dotenv

from app.model_evaluation.runner import score_expectations
from app.model_evaluation.screening import screening_result_code
from app.model_evaluation.screening_cases import SCREENING_CASES
from app.models.screening_benchmark import LiveScreeningRecord, ScreeningComparison

_MAX_EXPORT_BYTES = 1024 * 1024
_CASES = {item.case.case_id: item.case for item in SCREENING_CASES}


def replay_screening(export, log_dir):
    """Write a local Inspect log with check outcomes and original measurement provenance."""
    if find_dotenv(usecwd=True):
        raise ValueError("Run the offline replay from a directory outside a .env tree.")

    from inspect_ai import Task, eval
    from inspect_ai.dataset import Sample
    from inspect_ai.scorer import CORRECT, INCORRECT, Score, accuracy, scorer

    samples = []
    answers = {}

    def add(run_id, source, dataset, scoring, result, failures):
        for task in result.tasks:
            if task.task_id not in _CASES:
                raise ValueError("Export contains an unsupported screening case.")
            for attempt in task.attempts:
                if len(samples) >= 36 or len(attempt.response or "") > 2048:
                    raise ValueError("Export exceeds screening bounds.")
                sample_id = f"{run_id}/{result.model}/{task.task_id}/{attempt.repetition}"
                if sample_id in answers:
                    raise ValueError("Export contains duplicate screening attempts.")
                answers[sample_id] = (task.task_id, attempt)
                # Keep prompts, raw responses, auth and signed request bodies out of Inspect logs.
                samples.append(
                    Sample(
                        id=sample_id,
                        input=task.task_id,
                        target="recorded checks",
                        metadata={
                            "source": source,
                            "dataset_version": dataset,
                            "scoring_version": scoring,
                            "result": attempt.result,
                            "provider_error": failures.get(task.task_id),
                            "recorded_latency_ms": attempt.latency_ms,
                            "recorded_input_tokens": attempt.input_tokens,
                            "recorded_output_tokens": attempt.output_tokens,
                            "usage_quality": attempt.usage_quality,
                        },
                    )
                )

    if isinstance(export, list):
        if not 1 <= len(export) <= 4:
            raise ValueError("Select up to four live screening records.")
        for item in export:
            record = LiveScreeningRecord.model_validate(item)
            report = record.report
            if report is None:
                continue
            if (
                record.summary.run_id != report.plan.run_id
                or report.result.model != report.plan.model
            ):
                raise ValueError("Live screening identities differ within the export.")
            add(
                report.plan.run_id,
                report.source,
                report.plan.dataset_version,
                report.plan.scoring_version,
                report.result,
                report.failure_categories,
            )
    else:
        fixture = ScreeningComparison.model_validate(export)
        for result in fixture.results:
            add(
                fixture.run_id,
                fixture.source,
                fixture.dataset_version,
                fixture.scoring_version,
                result,
                {},
            )

    if not samples:
        raise ValueError("The export has no recorded attempts to replay.")

    @scorer(metrics=[accuracy()])
    def screening_check_replay():
        async def score(state, target):
            case_id, attempt = answers[state.sample_id]
            if attempt.response is None:
                return Score.unscored(reason=attempt.result)
            checks, failure = score_expectations(_CASES[case_id].expectations, attempt.response)
            recorded = [(check.name, check.passed) for check in attempt.checks]
            replayed = [(check.name, check.passed) for check in checks]
            result = screening_result_code(failure, checks)
            matched = recorded == replayed and attempt.result == result
            return Score(
                value=CORRECT if matched else INCORRECT,
                metadata={"replayed_checks": dict(replayed), "replayed_result": result},
            )

        return score

    # No model or solver is configured, so only the scorer runs.
    return eval(
        Task(dataset=samples, solver=[], scorer=screening_check_replay()),
        model=None,
        model_roles={},
        log_dir=str(log_dir.resolve()),
        log_format="json",
        display="none",
        max_samples=1,
        log_model_api=False,
        notification=False,
    )[0]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("export", type=Path)
    parser.add_argument("--log-dir", type=Path, required=True)
    args = parser.parse_args()
    try:
        with args.export.open("rb") as stream:
            data = stream.read(_MAX_EXPORT_BYTES + 1)
        if len(data) > _MAX_EXPORT_BYTES:
            raise ValueError("Screening export exceeds the 1 MiB limit.")
        log = replay_screening(json.loads(data), args.log_dir)
    except ImportError:
        parser.exit(2, "Install the optional apps/api[inspect] extra before replay.\n")
    except (ValueError, OSError):
        parser.exit(2, "Could not read or validate the screening export or write the local log.\n")
    if log.status != "success":
        parser.exit(2, "Inspect replay failed. See the local evaluation log.\n")
    counts = Counter(
        str(sample.scores["screening_check_replay"].value) for sample in log.samples or []
    )
    print(f"Inspect log: {log.location}")
    print(
        f"Recorded checks matched: {counts['C']}; mismatched: {counts['I']}; unscored: {counts.total() - counts['C'] - counts['I']}"
    )
    return int(counts["I"] > 0)


if __name__ == "__main__":
    raise SystemExit(main())
