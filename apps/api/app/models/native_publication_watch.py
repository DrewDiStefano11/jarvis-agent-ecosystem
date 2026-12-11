"""Trusted post-delivery watch configuration and bounded observation receipts."""

from datetime import datetime, timedelta
from typing import Literal

from pydantic import Field, field_validator, model_validator

from app.models.agent_runtime import RuntimeContract
from app.models.github_publication import CheckState
from app.models.self_build import Commit, Digest, Identifier

MAXIMUM_WATCH_LIFETIME = timedelta(days=7)


class NativePublicationWatchTarget(RuntimeContract):
    workspace_id: Identifier
    publication_id: Identifier
    delivery_digest: Digest


class NativePublicationWatchPolicy(RuntimeContract):
    enabled: bool = Field(default=False, strict=True)
    operator_id: Identifier | None = None
    targets: tuple[NativePublicationWatchTarget, ...] = Field(default=(), max_length=8)
    interval_seconds: int = Field(default=300, strict=True, ge=60, le=86_400)
    expires_at: datetime | None = None

    @field_validator("expires_at")
    @classmethod
    def expires_in_utc(cls, value):
        if value is not None and value.utcoffset() != timedelta(0):
            raise ValueError("Watch expiration requires a UTC timestamp")
        return value

    @model_validator(mode="after")
    def exact_targets(self):
        if self.enabled and (
            self.operator_id is None or not self.targets or self.expires_at is None
        ):
            raise ValueError("Watch activation requires an operator, targets and expiration")
        if len({(item.workspace_id, item.publication_id) for item in self.targets}) != len(
            self.targets
        ):
            raise ValueError("Each publication may appear only once in the watch policy")
        return self


class NativePublicationWatchCheckCount(RuntimeContract):
    state: CheckState
    count: int = Field(strict=True, ge=1, le=2048)


class NativePublicationWatchFailure(RuntimeContract):
    evidence_digest: Digest
    failed: int = Field(strict=True, ge=0, le=32)
    timed_out: int = Field(strict=True, ge=0, le=32)
    startup_failure: int = Field(strict=True, ge=0, le=32)

    @model_validator(mode="after")
    def bounded_failures(self):
        if not 1 <= self.failed + self.timed_out + self.startup_failure <= 32:
            raise ValueError("Correction evidence requires one to 32 exact failed checks")
        return self


class NativePublicationWatchReceipt(RuntimeContract):
    schema_version: Literal["1.0"] = "1.0"
    target: NativePublicationWatchTarget
    operator_id: Identifier
    window_started_at: datetime
    window_ends_at: datetime
    observed_at: datetime
    observation_digest: Digest
    repository_id: int = Field(strict=True, gt=0)
    pr_number: int = Field(strict=True, gt=0)
    delivered_commit_sha: Commit
    approved_base_sha: Commit
    observed_base_sha: Commit
    pr_state: Literal["open", "closed", "merged"]
    complete: bool
    protection_known: bool
    check_counts: tuple[NativePublicationWatchCheckCount, ...] = Field(max_length=10)
    failure: NativePublicationWatchFailure | None = None
    execution_authorized: Literal[False] = False
