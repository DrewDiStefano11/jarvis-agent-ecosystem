"""Opt-in projection of independently bound offline shard diagnosis evidence."""

from collections import Counter
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.models.ci_evidence import CIRunEvidence
from app.models.self_improvement import SourceProvenance
from app.self_improvement.adapters import observation
from app.self_improvement.engine import digest

Commit = Annotated[str, Field(pattern=r"^[a-f0-9]{40}$")]
NativeId = Annotated[int, Field(strict=True, gt=0, le=2**63 - 1)]
Count = Annotated[int, Field(strict=True, ge=0, le=80_000)]
Phase = Literal["setup", "call", "teardown"]
Shard = Literal["runtime", "autonomy", "models", "system", "check"]


class SourceIdentity(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    repository_id: NativeId
    run_id: NativeId
    run_attempt: NativeId
    checkout_sha: Commit
    checkout_tree_sha: Commit
    event_sha: Commit
    pr_head_sha: Commit | None


class IdentifiedRun(CIRunEvidence):
    repositoryId: NativeId
    runAttempt: NativeId


class RunExport(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    run: IdentifiedRun
    source: SourceIdentity
    shard: Shard
    jobId: NativeId


class PhaseFailure(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True, hide_input_in_errors=True)

    phase: Phase
    nodeid: str = Field(min_length=1, max_length=4096, repr=False)


class TestCounts(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    passed: Count
    skipped: Count
    failed: Count


class ShardDiagnosis(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True, hide_input_in_errors=True)

    source: SourceIdentity
    status: Literal[
        "passed",
        "test_failure",
        "all_skipped",
        "runner_inactivity_timeout",
        "incomplete",
        "abnormal_exit",
        "collection_only",
    ]
    mode: Literal["execution", "collection"] | None
    shard: Shard | None
    runner_exitstatus: int | None = Field(strict=True, ge=-(2**31), le=2**32 - 1)
    session_exitstatus: int | None = Field(strict=True, ge=0, le=5)
    timeout_location: (
        Literal[
            "setup", "call", "teardown", "before_sessionfinish", "after_sessionfinish", "unknown"
        ]
        | None
    )
    collected: Count | None
    test_counts: TestCounts | None
    failure_count: Count
    failures: tuple[PhaseFailure, ...] = Field(max_length=32, repr=False)
    issues: tuple[
        Literal[
            "runner_artifact_missing",
            "runner_artifact_invalid",
            "progress_artifact_missing",
            "progress_artifact_invalid",
            "artifacts_inconsistent",
        ],
        ...,
    ] = Field(max_length=5)

    @model_validator(mode="after")
    def coherent_diagnosis(self):
        if (
            len(self.failures) != min(32, self.failure_count)
            or len({(item.nodeid, item.phase) for item in self.failures}) != len(self.failures)
            or (self.status == "runner_inactivity_timeout") != (self.timeout_location is not None)
            or (self.test_counts is not None)
            != (self.status in {"passed", "test_failure", "all_skipped"})
        ):
            raise ValueError("Inconsistent shard diagnosis")
        if self.test_counts is not None:
            counts = self.test_counts
            required_exit = int(self.status == "test_failure")
            if (
                self.mode != "execution"
                or self.issues
                or self.runner_exitstatus != required_exit
                or self.session_exitstatus != required_exit
                or not self.collected
                or self.collected != counts.passed + counts.skipped + counts.failed
                or (self.status == "test_failure") != bool(counts.failed)
                or counts.failed > self.failure_count
                or self.failure_count > counts.failed * 3
                or (self.status == "passed" and not counts.passed)
                or (self.status == "all_skipped" and counts.passed)
            ):
                raise ValueError("Inconsistent completed shard observations")
        if self.status == "runner_inactivity_timeout" and (
            self.mode is None
            or self.runner_exitstatus is None
            or "artifacts_inconsistent" in self.issues
            or (self.timeout_location == "unknown") != bool(self.issues)
            or (
                not self.issues
                and (self.timeout_location == "after_sessionfinish")
                != (self.session_exitstatus is not None)
            )
        ):
            raise ValueError("Inactivity requires a recorded runner outcome")
        return self


class CIShardSource:
    def __init__(self, export, diagnosis):
        self.export, self.diagnosis = export, diagnosis

    def collect(self):
        export = RunExport.model_validate(self.export)
        diagnosis = ShardDiagnosis.model_validate(self.diagnosis)
        source, run, shard = export.source, export.run, export.shard
        name = "backend-static" if shard == "check" else "backend-tests-" + shard
        jobs = [job for job in run.jobs if job.name == name]
        if (
            source != diagnosis.source
            or source.run_id != run.databaseId
            or source.repository_id != run.repositoryId
            or source.run_attempt != run.runAttempt
            or (source.pr_head_sha or source.event_sha) != run.headSha
            or source.checkout_sha != source.event_sha
            or len(jobs) != 1
            or jobs[0].databaseId != export.jobId
            or (diagnosis.shard is not None and diagnosis.shard != shard)
            or (diagnosis.test_counts is not None and diagnosis.shard != shard)
            or (
                diagnosis.mode is not None
                and (diagnosis.mode == "collection") != (shard == "check")
            )
        ):
            raise ValueError(
                "Shard diagnosis differs from the independently supplied run and source"
            )

        job = jobs[0]
        negative = diagnosis.status in {"test_failure", "runner_inactivity_timeout"}
        if negative and (
            job.status != "completed" or job.conclusion not in {"failure", "timed_out", "cancelled"}
        ):
            raise ValueError("Shard diagnosis differs from the recorded job conclusion")

        measurements = {}
        if diagnosis.status == "test_failure":
            measurements = {
                "failed_tests": diagnosis.test_counts.failed,
                "failed_phases": diagnosis.failure_count,
            }
            if diagnosis.failure_count == len(diagnosis.failures):
                for phase, count in sorted(
                    Counter(item.phase for item in diagnosis.failures).items()
                ):
                    measurements[f"{phase}_failures"] = count
        elif diagnosis.status == "runner_inactivity_timeout":
            measurements[f"runner_inactivity_{diagnosis.timeout_location}"] = 1
        elif diagnosis.status in {"incomplete", "abnormal_exit"}:
            measurements[diagnosis.status] = 1

        subject = f"ci-job-{job.databaseId}"
        observed = SourceProvenance(
            source_type="ci_run",
            source_id=f"ci-shard-{source.repository_id}-{source.run_id}-{source.run_attempt}-{job.databaseId}",
            digest=digest(
                [
                    "ci-shard-observation-1",
                    source.model_dump(mode="json"),
                    shard,
                    job.databaseId,
                    measurements,
                ]
            ),
            schema_version="github-actions-shard-observation-1",
            repo_sha=run.headSha,
            case_ids=(subject,),
            complete=False,
        )
        return observed, tuple(
            observation(
                observed,
                run.updatedAt,
                subject,
                "ci_shard",
                "ci_shard_" + metric,
                value,
                expected=0,
                direction="lower",
                category="system_runtime",
                role="ci_shard",
                failure_code="ci_shard_" + metric,
            )
            for metric, value in sorted(measurements.items())
        )
