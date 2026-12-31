"""Protected development admission and dispatch evidence. No mutation authority."""

import re
from datetime import UTC, datetime
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, field_validator, model_serializer, model_validator

from app.model_providers.contracts import (
    ModelExecutionRequest,
    ModelExecutionResponse,
    validate_safe_identifier,
)
from app.models.development_agent import ContextSelection, RepositoryContext
from app.models.development_publication import PublicationSourceAnchor
from app.models.development_validation import Contract, Digest
from app.models.improvement_backlog import ImprovementDevelopmentEvidence
from app.models.self_build import Identifier
from app.models.source_change import source_path


class DevelopmentLimits(Contract):
    provider: Identifier
    model: str = Field(pattern=r"^[A-Za-z0-9_.:/@-]{1,200}$")
    local_endpoint: str | None = Field(default=None, min_length=1, max_length=300, repr=False)
    hosted_route_digest: Digest | None = None
    coding_profile_sha256: Digest | None = None
    coding_qualification_sha256: Digest | None = None
    completion_criteria: tuple[str, ...] = Field(min_length=1, max_length=16, repr=False)
    maximum_dispatches: int = Field(default=2, ge=1, le=8, strict=True)
    maximum_reserved_output_tokens: int = Field(default=8192, ge=1, le=131072, strict=True)
    output_tokens_per_dispatch: int = Field(default=4096, ge=1, le=16384, strict=True)
    maximum_seconds: int = Field(default=600, ge=1, le=3600, strict=True)
    allow_delete: bool = Field(default=False, strict=True)
    queued_for_worker: bool = Field(default=False, strict=True)
    # This path is part of the exact admission. The response stays byte-exact.
    final_lf_for_new_file: str | None = None

    _safe_identifiers = field_validator("provider", "model")(validate_safe_identifier)

    @field_validator("local_endpoint")
    @classmethod
    def local_endpoint_origin(cls, value):
        if value is None:
            return None
        from app.model_providers.http import is_loopback_endpoint

        try:
            parsed = urlsplit(value)
            port = parsed.port
        except ValueError:
            raise ValueError("DEVELOPMENT_LOCAL_ENDPOINT_INVALID") from None
        if (
            parsed.scheme not in {"http", "https"}
            or not is_loopback_endpoint(value)
            or parsed.username
            or parsed.password
            or (port is not None and not 1 <= port <= 65535)
            or value != value.strip()
            or parsed.netloc.endswith(":")
            or parsed.query
            or parsed.fragment
            or parsed.path not in {"", "/"}
            or any(ord(character) < 32 or ord(character) == 127 for character in value)
        ):
            raise ValueError("DEVELOPMENT_LOCAL_ENDPOINT_INVALID")
        return value.rstrip("/")

    @model_serializer(mode="wrap")
    def original_shape(self, handler):
        value = handler(self)
        if value.get("local_endpoint") is None:
            value.pop("local_endpoint", None)
        if value.get("hosted_route_digest") is None:
            value.pop("hosted_route_digest", None)
        if self.coding_profile_sha256 is None:
            value.pop("coding_profile_sha256", None)
        if self.coding_qualification_sha256 is None:
            value.pop("coding_qualification_sha256", None)
        if not self.queued_for_worker:
            value.pop("queued_for_worker", None)
        if self.final_lf_for_new_file is None:
            value.pop("final_lf_for_new_file", None)
        return value

    @model_validator(mode="after")
    def bounded(self):
        if self.final_lf_for_new_file is not None:
            source_path(self.final_lf_for_new_file)
            if (
                not self.final_lf_for_new_file.endswith(".py")
                or self.provider != "ollama"
                or self.local_endpoint is None
                or self.coding_profile_sha256 is None
                or self.maximum_dispatches != 1
                or self.allow_delete
            ):
                raise ValueError("DEVELOPMENT_LIMITS_INVALID")
        if (
            self.output_tokens_per_dispatch > self.maximum_reserved_output_tokens
            or (
                self.hosted_route_digest is None
                and not re.fullmatch(r"[A-Za-z0-9_.:-]{1,200}", self.model)
            )
            or (self.local_endpoint is not None and self.hosted_route_digest is not None)
            or (
                self.coding_qualification_sha256 is not None
                and (self.hosted_route_digest is None or self.coding_profile_sha256 is not None)
            )
            or any(not text.strip() for text in self.completion_criteria)
            or len("\n".join(self.completion_criteria)) > 2000
        ):
            raise ValueError("DEVELOPMENT_LIMITS_INVALID")
        return self


class AssemblyLimits(Contract):
    maximum_sources: int = Field(ge=1, strict=True)
    maximum_tokens: int = Field(ge=1, strict=True)
    maximum_total_characters: int = Field(ge=1, strict=True)
    cross_project_context_allowed: bool = Field(strict=True)

    @classmethod
    def capture(cls, assembler):
        return cls(**{name: getattr(assembler, name) for name in cls.model_fields})


class AdmissionPlan(Contract):
    schema_version: Literal["1.0"] = "1.0"
    task_id: Identifier
    task_fingerprint: Digest
    runtime_run_id: Identifier
    attempt_id: Identifier
    workspace_id: Identifier
    creation_operation_id: Identifier
    creation_plan_hash: Digest
    workspace_plan_hash: Digest
    workspace_approval_id: Identifier
    actor_id: Identifier
    worker_id: Identifier
    lease_fingerprint: Digest
    initial_context_hash: Digest
    selection: ContextSelection
    limits: DevelopmentLimits
    assembly_limits: AssemblyLimits
    policy_digest: Digest
    plan_hash: Digest
    origin_admission_digest: Digest | None = None
    baseline_id: Digest | None = None
    baseline_snapshot_hash: Digest | None = None
    repair_selection: ContextSelection | None = None
    publication_source: PublicationSourceAnchor | None = None
    improvement_evidence: ImprovementDevelopmentEvidence | None = None

    @model_serializer(mode="wrap")
    def original_shape(self, handler):
        value = handler(self)
        for key in (
            "origin_admission_digest",
            "baseline_id",
            "baseline_snapshot_hash",
            "repair_selection",
            "publication_source",
            "improvement_evidence",
        ):
            if value[key] is None:
                value.pop(key)
        return value

    @model_validator(mode="after")
    def complete_lineage(self):
        path = self.limits.final_lf_for_new_file
        if path is not None and (path not in self.selection.paths or self.baseline_id is not None):
            raise ValueError("DEVELOPMENT_LIMITS_INVALID")
        values = (
            self.origin_admission_digest,
            self.baseline_id,
            self.baseline_snapshot_hash,
            self.repair_selection,
        )
        if (
            any(value is not None for value in values) or self.publication_source is not None
        ) and any(value is None for value in values):
            raise ValueError("DEVELOPMENT_LINEAGE_REFERENCE_INVALID")
        return self


def utc(value):
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("DEVELOPMENT_TIMESTAMP_INVALID")
    return value.astimezone(UTC)


class DevelopmentAdmission(Contract):
    plan: AdmissionPlan
    approval_id: Identifier
    approved_by: Identifier
    admitted_at: datetime

    _utc = field_validator("admitted_at")(utc)


class DispatchReservation(Contract):
    schema_version: Literal["1.0"] = "1.0"
    dispatch_id: Digest
    command_id: Identifier
    ordinal: int = Field(ge=1, le=8, strict=True)
    admission_digest: Digest
    context: RepositoryContext = Field(repr=False)
    request: ModelExecutionRequest = Field(repr=False)
    context_manifest: dict = Field(repr=False)
    request_digest: Digest
    audit_id: Identifier
    reserved_at: datetime

    _utc = field_validator("reserved_at")(utc)


class DispatchFailure(Contract):
    category: Literal[
        "provider_unavailable",
        "authentication_failure",
        "temporary_rate_limit",
        "hard_quota_exhausted",
        "timeout",
        "invalid_model_request",
        "model_unavailable",
        "budget_exceeded",
        "malformed_provider_response",
        "unknown_provider",
        "provider_configuration_failure",
        "provider_execution_disabled",
        "transient_provider_failure",
        "authority_lost",
        "cancelled",
        "internal_error",
    ]
    observed_at: datetime
    audit_id: Identifier
    outcome: Literal["unknown"] = "unknown"

    _utc = field_validator("observed_at")(utc)


class EditingBinding(Contract):
    editing_record_id: Digest
    editing_plan_hash: Digest
    response_digest: Digest
    audit_id: Identifier


class DevelopmentIteration(Contract):
    schema_version: Literal["1.0"] = "1.0"
    task_id: Identifier
    runtime_run_id: Identifier
    attempt_id: Identifier
    workspace_id: Identifier
    dispatch_id: Digest
    ordinal: int = Field(ge=1, le=8)
    provider: Identifier
    requested_model: str
    actual_model: str
    context_hash: Digest
    response_digest: Digest
    editing_record_id: Digest
    editing_plan_hash: Digest
    state: Literal["awaiting_source_approval", "source_recovery_required", "mutation_recorded"] = (
        "awaiting_source_approval"
    )
    current_source_measured: Literal[False] = False


class DevelopmentDispatch(Contract):
    reservation: DispatchReservation
    response: ModelExecutionResponse | None = Field(default=None, repr=False)
    response_audit_id: Identifier | None = None
    failure: DispatchFailure | None = None
    editing_binding: EditingBinding | None = None

    @model_validator(mode="after")
    def response_shape(self):
        if (self.response is None) != (self.response_audit_id is None):
            raise ValueError("DEVELOPMENT_RESPONSE_INCOMPLETE")
        if (self.failure is not None and self.response is not None) or (
            self.editing_binding is not None and self.response is None
        ):
            raise ValueError("DEVELOPMENT_DISPATCH_STATE_INVALID")
        return self
