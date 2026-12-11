"""Protected native creation registrations, never candidate deletion authority."""

from datetime import datetime
from typing import Literal

from pydantic import Field, field_validator, model_validator

from app.development_validation.planner import digest
from app.models.development_validation import Contract, Digest
from app.models.hyper_v_control import HyperVBinding, HyperVObservation
from app.models.validation_execution import Identifier
from app.models.validation_journal import JournalOwner
from app.tool_execution.filesystem import relative_parts


class StorageIdentity(Contract):
    volume_id: int = Field(strict=True, ge=0)
    file_id: int = Field(strict=True, ge=1)


class OwnedStorageEntry(Contract):
    path: str
    kind: Literal["file", "directory"]
    identity: StorageIdentity

    @field_validator("path")
    @classmethod
    def safe(cls, value):
        segments = relative_parts(value)
        if not segments or len(segments) > 8:
            raise ValueError("CLEANUP_PATH_INVALID")
        return value


class StorageRegistration(Contract):
    binding: HyperVBinding
    owner: JournalOwner
    journal_digest: Digest
    # Native IDs are recorded at creation in protected durable storage. A JSON
    # supplied by candidate code is not a registration, even with valid hashes.
    dedicated_root_identity: StorageIdentity
    allocation_identity: StorageIdentity
    allocation_name: str = Field(pattern=r"^jarvis-validation-[a-f0-9]{32}$")
    service_sid: str = Field(max_length=184, pattern=r"^S-1-5-(?:[0-9]+-){0,14}[0-9]+$")
    entries: tuple[OwnedStorageEntry, ...] = Field(max_length=128)
    execution_authorized: Literal[False] = False

    @model_validator(mode="after")
    def inventory(self):
        names = [item.path for item in self.entries]
        folded = {name.casefold() for name in names}
        if names != sorted(names) or len(folded) != len(names):
            raise ValueError("CLEANUP_INVENTORY_INVALID")
        by_name = {item.path: item for item in self.entries}
        for name in names:
            parts = name.split("/")
            for index in range(1, len(parts)):
                parent = by_name.get("/".join(parts[:index]))
                if parent is None or parent.kind != "directory":
                    raise ValueError("CLEANUP_PARENT_UNREGISTERED")
        return self


class RegisteredValidationVm(Contract):
    """Returned only by the protected native registry dependency, never a request grant."""

    registration: StorageRegistration
    journal_id: Identifier


class MaintenanceRequest(Contract):
    task_id: Identifier
    run_id: Identifier
    worker_id: Identifier
    lease_token: str = Field(min_length=1, max_length=200, repr=False)


class MaintenanceOwner(Contract):
    task_id: Identifier
    run_id: Identifier
    attempt_id: Identifier
    actor_id: Identifier
    worker_id: Identifier
    lease_fingerprint: Digest


class ContainmentPlan(Contract):
    schema_version: Literal["1.0"] = "1.0"
    registration_id: Identifier
    source: RegisteredValidationVm
    source_actor_id: Identifier
    execution_plan_hash: Digest
    owner: MaintenanceOwner
    deadline: datetime
    policy_digest: Digest
    native_policy_digest: Digest
    operation: Literal["stop_vm"] = "stop_vm"
    plan_hash: Digest
    execution_authorized: Literal[False] = False

    @model_validator(mode="after")
    def identity(self):
        if self.deadline.tzinfo is None or self.deadline.utcoffset() is None:
            raise ValueError("CONTAINMENT_DEADLINE_INVALID")
        if self.plan_hash != digest(self.model_dump(mode="json", exclude={"plan_hash"})):
            raise ValueError("CONTAINMENT_PLAN_INVALID")
        return self


class ContainmentApproval(Contract):
    approval_id: Identifier
    plan: ContainmentPlan
    approved_by: Identifier


class ContainmentEntry(Contract):
    effect_id: Identifier
    approval_id: Identifier
    plan_hash: Digest
    sequence: int = Field(strict=True, ge=1, le=4)
    previous_digest: Digest
    kind: Literal["intent", "claimed", "uncertain", "observed", "reconciled"]
    timestamp: datetime
    observation: HyperVObservation | None = None
    entry_digest: Digest
    # A measured VM-off observation is not guest success or a completed runtime ack.
    capacity_released: Literal[False] = False
    runtime_completion_acknowledged: Literal[False] = False
    execution_authorized: Literal[False] = False

    @model_validator(mode="after")
    def identity(self):
        if self.timestamp.tzinfo is None or self.timestamp.utcoffset() is None:
            raise ValueError("CONTAINMENT_TIME_INVALID")
        if (self.kind in {"observed", "reconciled"}) != (self.observation is not None):
            raise ValueError("CONTAINMENT_OBSERVATION_INVALID")
        if self.entry_digest != digest(self.model_dump(mode="json", exclude={"entry_digest"})):
            raise ValueError("CONTAINMENT_ENTRY_INVALID")
        return self
