"""Recorded CI failure is evidence; cancellation and root cause remain unmeasured."""

from copy import deepcopy

import pytest

from app.self_improvement.adapters import ArtifactSource
from app.self_improvement.ci_shard import CIShardSource
from app.self_improvement.engine import analyze, create_baseline, digest

SHA = "a" * 40
pytest_plugins = ["tests.test_self_improvement"]


def run_payload(conclusion="failure", *, job_conclusion=None):
    return {
        "databaseId": 123,
        "headSha": SHA,
        "status": "completed",
        "conclusion": conclusion,
        "updatedAt": "2026-10-05T20:00:00Z",
        "jobs": [
            {
                "databaseId": 456,
                "name": "backend",
                "status": "completed",
                "conclusion": job_conclusion or conclusion,
                "steps": [{"name": "untrusted provider or command text"}],
            }
        ],
    }


def collected(payload):
    return ArtifactSource("ci_run", "control-plane-ci", payload).collect()


@pytest.mark.parametrize("conclusion", ["failure", "timed_out", "startup_failure"])
def test_ci_failures_create_evidence_work_without_invented_root_cause(conclusion):
    source, observations = collected(run_payload(conclusion))
    assert source.repo_sha == SHA and not source.complete
    assert observations[0].actual == 0 and observations[0].measured
    baseline = create_baseline(
        repo_sha=SHA,
        configuration_fingerprint=digest("config"),
        safety_fingerprint=digest("safety"),
        sources=(source,),
        observations=observations,
    )
    result = analyze(baseline)
    assert len(result.weaknesses) == len(result.proposals) == 1
    assert result.proposals[0].status == "needs_evidence"
    assert result.proposals[0].experiment is None
    assert (
        "distinguish setup failure, test regression and timeout"
        in result.proposals[0].change_description
    )
    assert result.weaknesses[0].confidence == "low"


@pytest.mark.parametrize(
    "conclusion", ["cancelled", "skipped", "neutral", "action_required", "stale"]
)
def test_external_or_unmeasured_conclusions_are_not_product_failures(conclusion):
    _, observations = collected(run_payload(conclusion))
    assert observations[0].actual is None and not observations[0].measured
    assert observations[0].failure_code is None


def test_pending_jobs_are_unmeasured_and_do_not_hide_completed_failure():
    payload = run_payload()
    payload.update(status="in_progress", conclusion="")
    payload["jobs"].append(
        {"databaseId": 457, "name": "frontend", "status": "queued", "conclusion": ""}
    )
    _, facts = collected(payload)
    assert [fact.actual for fact in facts] == [0, None]


def test_ci_success_is_job_outcome_without_claiming_test_or_model_quality():
    source, facts = collected(run_payload("success"))
    assert facts[0].actual == 1 and not source.complete
    assert facts[0].inference_mode == "unknown"
    assert "test" not in facts[0].metric


@pytest.mark.parametrize(
    "change", ["duplicate", "unfinished_conclusion", "missing_conclusion", "naive_time", "too_many"]
)
def test_incoherent_or_overflowed_ci_input_fails_closed(change):
    payload = run_payload()
    if change == "duplicate":
        payload["jobs"] *= 2
    elif change == "unfinished_conclusion":
        payload["jobs"][0]["status"] = "in_progress"
    elif change == "missing_conclusion":
        payload["jobs"][0]["conclusion"] = ""
    elif change == "naive_time":
        payload["updatedAt"] = "2026-10-05T20:00:00"
    else:
        payload["jobs"] *= 257
    with pytest.raises(ValueError):
        collected(payload)


def test_discarded_steps_do_not_enter_persisted_projection_or_digest():
    payload = run_payload()
    other = deepcopy(payload)
    other["jobs"][0]["steps"] = [{"name": "different private text", "run": "secret command"}]
    first, facts = collected(payload)
    second, _ = collected(other)
    assert first.digest == second.digest
    rendered = first.model_dump_json() + "".join(fact.model_dump_json() for fact in facts)
    assert "untrusted provider" not in rendered and "secret command" not in rendered


def test_long_job_names_remain_distinct_without_truncated_scope_collision():
    payload = run_payload()
    payload["jobs"][0]["name"] = "x" * 150 + "a"
    payload["jobs"].append({**payload["jobs"][0], "databaseId": 457, "name": "x" * 150 + "b"})
    _, facts = collected(payload)
    assert facts[0].metric != facts[1].metric


def test_empty_job_export_does_not_create_success_measurements():
    payload = run_payload("success")
    payload["jobs"] = []
    source, facts = collected(payload)
    assert facts == () and not source.complete


def test_cli_persists_ci_observations_and_rejects_wrong_commit(database, tmp_path, capsys):
    import json

    from sqlalchemy import select

    from app.self_improvement.cli import main
    from app.self_improvement.repository import ImprovementRecordRow

    sessions, _, url = database
    artifact = tmp_path / "ci.json"
    artifact.write_text(json.dumps(run_payload()), encoding="utf-8")
    arguments = [
        "--database-url",
        url,
        "analyze",
        "--evidence",
        f"ci_run:control-plane-ci:{artifact}",
        "--repo-sha",
        SHA,
        "--configuration-fingerprint",
        digest("config"),
        "--safety-fingerprint",
        digest("safety"),
        "--json",
    ]
    assert main(arguments) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["proposals"][0]["status"] == "needs_evidence"
    with sessions() as session:
        rows = session.scalars(select(ImprovementRecordRow)).all()
        assert len(rows) == 1
        assert rows[0].payload["baseline"]["sources"][0]["source_type"] == "ci_run"
        assert "untrusted provider" not in json.dumps(rows[0].payload)
    arguments[arguments.index(SHA)] = "b" * 40
    assert main(arguments) == 2
    output = capsys.readouterr()
    assert output.out == "" and "untrusted provider" not in output.err
    with sessions() as session:
        assert len(session.scalars(select(ImprovementRecordRow)).all()) == 1


def shard_input():
    export = {
        "run": run_payload() | {"repositoryId": 789, "runAttempt": 2},
        "source": {
            "repository_id": 789,
            "run_id": 123,
            "run_attempt": 2,
            "checkout_sha": "b" * 40,
            "checkout_tree_sha": "c" * 40,
            "event_sha": "b" * 40,
            "pr_head_sha": SHA,
        },
        "shard": "models",
        "jobId": 456,
    }
    export["run"]["jobs"][0]["name"] = "backend-tests-models"
    diagnosis = {
        "source": deepcopy(export["source"]),
        "status": "test_failure",
        "mode": "execution",
        "shard": "models",
        "collected": 3,
        "runner_exitstatus": 1,
        "session_exitstatus": 1,
        "timeout_location": None,
        "test_counts": {"failed": 2, "passed": 1, "skipped": 0},
        "failure_count": 3,
        "failures": [
            {"phase": "setup", "nodeid": "private-setup"},
            {"phase": "call", "nodeid": "private-call"},
            {"phase": "teardown", "nodeid": "private-call"},
        ],
        "issues": [],
        "last_active_test": "private-current",
    }
    return export, diagnosis


def test_exact_shard_diagnosis_preserves_only_aggregate_nonpassing_evidence():
    export, report = shard_input()
    source, facts = CIShardSource(export, report).collect()
    assert source.repo_sha == SHA and not source.complete
    assert source.source_id == "ci-shard-789-123-2-456"
    assert {fact.metric: fact.actual for fact in facts} == {
        "ci_shard_failed_tests": 2,
        "ci_shard_failed_phases": 3,
        "ci_shard_setup_failures": 1,
        "ci_shard_call_failures": 1,
        "ci_shard_teardown_failures": 1,
    }
    alternate = deepcopy(report)
    alternate["failures"][0]["nodeid"] = "different private test"
    alternate["last_active_test"] = "another private label"
    assert CIShardSource(export, alternate).collect() == (source, facts)
    assert "private" not in source.model_dump_json()
    assert all("private" not in fact.model_dump_json() for fact in facts)
    result = analyze(
        create_baseline(
            repo_sha=SHA,
            configuration_fingerprint=digest("config"),
            safety_fingerprint=digest("safety"),
            sources=(source,),
            observations=facts,
        )
    )
    assert result.proposals
    assert {proposal.status for proposal in result.proposals} == {"needs_evidence"}
    assert all(proposal.experiment is None for proposal in result.proposals)


@pytest.mark.parametrize(
    "field,value",
    [
        ("repository_id", 790),
        ("run_id", 124),
        ("run_attempt", 1),
        ("checkout_sha", "1" * 40),
        ("checkout_tree_sha", "2" * 40),
        ("event_sha", "3" * 40),
        ("pr_head_sha", "4" * 40),
    ],
)
def test_shard_rejects_each_changed_source_identity(field, value):
    export, report = shard_input()
    report["source"][field] = value
    with pytest.raises(ValueError):
        CIShardSource(export, report).collect()


@pytest.mark.parametrize(
    "field,value",
    [("repositoryId", 790), ("databaseId", 124), ("runAttempt", 3), ("headSha", "d" * 40)],
)
def test_matching_report_and_source_cannot_override_github_run_identity(field, value):
    export, report = shard_input()
    export["run"][field] = value
    with pytest.raises(ValueError):
        CIShardSource(export, report).collect()


def test_non_pr_shard_requires_the_event_head_and_exact_named_job():
    export, report = shard_input()
    export["run"]["headSha"] = export["source"]["event_sha"]
    export["source"]["pr_head_sha"] = report["source"]["pr_head_sha"] = None
    assert CIShardSource(export, report).collect()[0].repo_sha == export["source"]["event_sha"]
    for field, value in (("jobId", 999), ("shard", "system")):
        with pytest.raises(ValueError):
            CIShardSource(export | {field: value}, report).collect()
    export["run"]["jobs"][0]["conclusion"] = "success"
    with pytest.raises(ValueError):
        CIShardSource(export, report).collect()


def test_truncated_phase_list_does_not_produce_partial_phase_totals():
    export, report = shard_input()
    report.update(
        collected=35,
        test_counts={"failed": 33, "passed": 1, "skipped": 1},
        failure_count=33,
        failures=[{"nodeid": str(index), "phase": "setup"} for index in range(32)],
    )
    _, facts = CIShardSource(export, report).collect()
    assert {fact.metric for fact in facts} == {"ci_shard_failed_tests", "ci_shard_failed_phases"}


@pytest.mark.parametrize(
    "status,expected",
    [
        ("incomplete", "ci_shard_incomplete"),
        ("abnormal_exit", "ci_shard_abnormal_exit"),
        ("runner_inactivity_timeout", "ci_shard_runner_inactivity_after_sessionfinish"),
    ],
)
def test_partial_reports_produce_only_their_observed_evidence_marker(status, expected):
    export, report = shard_input()
    report.update(
        status=status,
        test_counts=None,
        timeout_location="after_sessionfinish" if status == "runner_inactivity_timeout" else None,
    )
    _, facts = CIShardSource(export, report).collect()
    assert [fact.metric for fact in facts] == [expected]
    if status == "runner_inactivity_timeout":
        with pytest.raises(ValueError):
            CIShardSource(export, report | {"runner_exitstatus": None}).collect()


def test_passing_shard_never_creates_success_observations():
    export, report = shard_input()
    report.update(
        status="passed",
        failure_count=0,
        failures=[],
        runner_exitstatus=0,
        session_exitstatus=0,
        test_counts={"failed": 0, "passed": 3, "skipped": 0},
    )
    source, facts = CIShardSource(export, report).collect()
    assert facts == () and not source.complete


def test_cli_imports_separate_shard_artifacts_and_requires_baseline_head(
    database, tmp_path, capsys
):
    import json

    from app.self_improvement.cli import main

    _, _, url = database
    export, report = shard_input()
    export_path, report_path = tmp_path / "export.json", tmp_path / "diagnosis.json"
    export_path.write_text(json.dumps(export), encoding="utf-8")
    report_path.write_text(json.dumps(report), encoding="utf-8")
    args = [
        "--database-url",
        url,
        "analyze",
        "--ci-shard",
        str(export_path),
        str(report_path),
        "--repo-sha",
        SHA,
        "--configuration-fingerprint",
        digest("config"),
        "--safety-fingerprint",
        digest("safety"),
        "--json",
    ]
    assert main(args) == 0
    captured = capsys.readouterr()
    assert "private" not in captured.out and "private" not in captured.err
    assert (
        json.loads(captured.out)["baseline"]["sources"][0]["source_id"] == "ci-shard-789-123-2-456"
    )
    args[args.index(SHA)] = report["source"]["checkout_sha"]
    assert main(args) == 2
    assert capsys.readouterr().out == ""
