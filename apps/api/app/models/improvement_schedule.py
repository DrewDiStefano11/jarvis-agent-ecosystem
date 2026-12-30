"""Operator policy and immutable advisory scheduler evidence, never execution grants."""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import Field, model_serializer, model_validator

from app.models.improvement_backlog import ImprovementBacklogSelection
from app.models.self_improvement import (
    Contract,
    Digest,
    EvaluationObservation,
    Identifier,
    SourceProvenance,
)

Revision = Annotated[str, Field(pattern=r"^[a-f0-9]{40}$")]


class ImprovementSchedulePolicy(Contract):
    enabled: bool = False
    actor_id: Identifier = "unconfigured"
    interval_seconds: int = Field(default=3600, ge=300, le=86400)
    lookback_seconds: int = Field(default=3600, ge=300, le=86400)
    repo_sha: Revision | None = None
    configuration_fingerprint: Digest | None = None
    safety_fingerprint: Digest | None = None
    auto_admit: bool = False
    queue_planning: bool = False
    local_runtime_assignment_id: str | None = Field(
        default=None, pattern=r"^aperm-[a-zA-Z0-9_-]{1,74}$"
    )
    hold_unstarted_task_id: str | None = Field(default=None, pattern=r"^task-improve-[a-f0-9]{32}$")
    planner_profile_sha256: Digest | None = None
    planner_profile_pool: tuple[Digest, ...] = Field(default=(), max_length=4)
    remote_planner_provider: Identifier | None = None
    remote_planner_model: str | None = Field(default=None, max_length=200)
    remote_planner_binding_sha256: Digest | None = None
    remote_context_authorized: bool = False
    maximum_admissions_per_cycle: int = Field(default=32, ge=1, le=32, strict=True)
    maximum_active_tasks: int = Field(default=1, ge=1, le=4, strict=True)
    maximum_review_pending_drafts: int = Field(default=0, ge=0, le=8, strict=True)

    @model_serializer(mode="wrap")
    def preserve_existing_policy_identity(self, handler):
        data = handler(self)
        if self.local_runtime_assignment_id is None:
            data.pop("local_runtime_assignment_id", None)
        if self.hold_unstarted_task_id is None:
            data.pop("hold_unstarted_task_id", None)
        if self.maximum_review_pending_drafts == 0:
            data.pop("maximum_review_pending_drafts", None)
        if self.remote_planner_provider is None:
            data.pop("remote_planner_provider", None)
        if self.remote_planner_model is None:
            data.pop("remote_planner_model", None)
        if self.remote_planner_binding_sha256 is None:
            data.pop("remote_planner_binding_sha256", None)
        if self.remote_context_authorized is False:
            data.pop("remote_context_authorized", None)
        return data

    @model_validator(mode="after")
    def activation(self):
        remote = (
            self.remote_planner_provider,
            self.remote_planner_model,
            self.remote_planner_binding_sha256,
        )
        if any(remote) and not all(remote):
            raise ValueError("Remote planning requires provider, model and binding together")
        if self.remote_context_authorized and not all(remote):
            raise ValueError("Remote context authorization requires an explicit remote planner")
        if all(remote) and (self.planner_profile_sha256 is not None or self.planner_profile_pool):
            raise ValueError("Choose one local planner pin or one remote planner binding")
        if self.planner_profile_pool and self.planner_profile_sha256 is not None:
            raise ValueError("Choose one pinned planner profile or a planner profile pool")
        if len(set(self.planner_profile_pool)) != len(self.planner_profile_pool):
            raise ValueError("Planner profile pool pins must be distinct")
        if self.queue_planning and not (self.enabled and self.auto_admit):
            raise ValueError("Scheduled planning requires enabled automatic admission")
        if self.hold_unstarted_task_id and not self.local_runtime_assignment_id:
            raise ValueError("Holding a prior admission requires the local planning policy")
        if self.local_runtime_assignment_id and not (
            self.queue_planning
            and self.planner_profile_sha256
            and self.interval_seconds >= 3600
            and self.maximum_active_tasks == self.maximum_admissions_per_cycle == 1
        ):
            raise ValueError(
                "Standing local planning requires one pinned planner and one hourly slot"
            )
        if self.enabled and (
            self.actor_id == "unconfigured"
            or self.actor_id != self.actor_id.strip()
            or not self.repo_sha
            or not self.configuration_fingerprint
            or not self.safety_fingerprint
        ):
            raise ValueError(
                "Scheduling requires exact operator identity and evidence fingerprints"
            )
        return self


class ImprovementScheduleCapture(Contract):
    schema_version: Literal["1.0"] = "1.0"
    id: Digest
    policy_digest: Digest
    window_end: datetime
    provenance: SourceProvenance
    observations: tuple[EvaluationObservation, ...] = Field(max_length=4096)
    snapshot_digest: Digest

    @model_validator(mode="after")
    def identity(self):
        from app.self_improvement.engine import digest

        if self.window_end.tzinfo is None:
            raise ValueError("schedule window requires a timezone")
        if self.id != digest(
            ["improvement-schedule-v1", self.policy_digest, int(self.window_end.timestamp())]
        ):
            raise ValueError("schedule capture identity differs")
        if self.snapshot_digest != digest(
            [
                self.provenance.model_dump(mode="json"),
                [item.model_dump(mode="json") for item in self.observations],
            ]
        ):
            raise ValueError("schedule snapshot differs")
        return self


class ImprovementScheduleResult(Contract):
    schema_version: Literal["1.0"] = "1.0"
    capture_id: Digest
    baseline_id: Digest
    outcome: Literal["analyzed", "selected", "empty", "blocked"]
    task_id: Identifier | None = None

    @model_validator(mode="after")
    def selected(self):
        if (self.outcome == "selected") != (self.task_id is not None):
            raise ValueError("selected outcome requires its native task reference")
        return self


class ImprovementScheduleRefillIntent(Contract):
    schema_version: Literal["1.0"] = "1.0"
    capture_id: Digest
    baseline_id: Digest
    ordinal: int = Field(ge=1, le=32, strict=True)


class ImprovementScheduleRefill(ImprovementScheduleRefillIntent):
    selection: ImprovementBacklogSelection


class ImprovementAdmissionCapacity(Contract):
    """Current work limits for the authorized status read, independent of cycle history."""

    work_slots_used: int = Field(ge=0, strict=True)
    drafts_pending_review: int | None = Field(ge=0, strict=True)
    blocker: Literal["work_limit", "draft_limit"] | None


class ImprovementScheduleStatus(Contract):
    enabled: bool
    auto_admit: bool
    queue_planning: bool = False
    interval_seconds: int = Field(ge=300, le=86400)
    capture_id: Digest | None = None
    window_end: datetime | None = None
    result: ImprovementScheduleResult | None = None
    maximum_admissions_per_cycle: int = Field(default=32, ge=1, le=32)
    maximum_active_tasks: int = Field(default=1, ge=1, le=4, strict=True)
    maximum_review_pending_drafts: int = Field(default=0, ge=0, le=8, strict=True)
    refills: tuple[ImprovementScheduleRefill, ...] = Field(default=(), max_length=32)
    pending_refill: ImprovementScheduleRefillIntent | None = None
    admission_capacity: ImprovementAdmissionCapacity | None = None
