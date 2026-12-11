"""Protected service messages; no public importer, enrollment or execution authority."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import Field, model_serializer, model_validator

from app.models.development_validation import Contract, Digest, Gate
from app.models.validation_execution import Identifier
from app.models.validation_journal import JournalOwner


class GuestCommandBinding(Contract):
    enrollment_id: Identifier
    vm_id: UUID
    boot_id: UUID
    owner: JournalOwner
    journal_id: Identifier
    started_digest: Digest
    capsule_digest: Digest
    execution_plan_hash: Digest
    command_run_id: Identifier
    gate: Gate
    invocation_digest: Digest


class SignedGuestCommand(Contract):
    schema_version: Literal["1.0"] = "1.0"
    action: Literal["execute_gate"] = "execute_gate"
    key_id: Identifier
    binding: GuestCommandBinding
    issued_at: datetime
    expires_at: datetime
    execution_deadline: datetime | None = None
    authentication_tag: Digest

    @model_serializer(mode="wrap")
    def legacy_payload(self, handler):
        value = handler(self)
        if self.execution_deadline is None:
            value.pop("execution_deadline", None)
        return value

    @model_validator(mode="after")
    def bounded_lifetime(self):
        if any(
            t.tzinfo is None or t.utcoffset() is None for t in (self.issued_at, self.expires_at)
        ):
            raise ValueError("command timestamps require timezone")
        if not 0 < (self.expires_at - self.issued_at).total_seconds() <= 30:
            raise ValueError("command lifetime exceeds delivery bound")
        if self.execution_deadline is not None and (
            self.execution_deadline.tzinfo is None
            or self.execution_deadline.utcoffset() is None
            or not 0 < (self.execution_deadline - self.issued_at).total_seconds() <= 3600
            or self.expires_at > self.execution_deadline
        ):
            raise ValueError("command execution deadline exceeds native bound")
        return self


class NativeInvocationObservation(Contract):
    unit: str = Field(pattern=r"^jarvis-validation-[a-f0-9]{32}\.service$")
    invocation_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    pid: int = Field(strict=True, ge=1, le=2**31 - 1)
    exit_code: int | None = Field(default=None, strict=True, ge=0, le=255)
    native_result: Literal[
        "success",
        "exit-code",
        "signal",
        "core-dump",
        "timeout",
        "watchdog",
        "oom-kill",
        "resources",
        "protocol",
        "start-limit-hit",
        "exec-condition",
    ]
    cpu_time_ms: int = Field(strict=True, ge=0, le=360000000)
    peak_memory_bytes: int = Field(strict=True, ge=0, le=2**63 - 1)
    populated: int = Field(strict=True, ge=0, le=1)
    oom_kill: int = Field(strict=True, ge=0, le=2**63 - 1)
    process_limit_events: int = Field(strict=True, ge=0, le=2**63 - 1)
    stdout_digest: Digest
    stderr_digest: Digest
    output_bytes: int = Field(strict=True, ge=0, le=1048576)


class SignedGuestObservation(Contract):
    schema_version: Literal["1.0"] = "1.0"
    key_id: Identifier
    binding: GuestCommandBinding
    observations: tuple[NativeInvocationObservation, ...] = Field(min_length=1, max_length=2)
    authentication_tag: Digest


class GuestCommandRecoveryStatus(Contract):
    workspace_id: Identifier
    task_id: Identifier
    journal_id: Identifier
    command_run_id: Identifier
    gate: Gate
    state: Literal[
        "no_dispatch_claim",
        "dispatch_claimed",
        "receipt_requires_reconciliation",
        "terminal_receipt_pending_checkpoint",
        "terminal_receipt_acknowledged",
    ]
    started_digest: Digest | None = None
    claim_event_id: Identifier | None = None
    guest_binding_digest: Digest | None = None
    receipt_digest: Digest | None = None
    receipt_checkpoint_id: Identifier | None = None
    physical_capacity_released: Literal[False] = False
