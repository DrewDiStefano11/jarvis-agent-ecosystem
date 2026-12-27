"""Finite operating policies and independently signed installed-artifact evidence."""

from datetime import timedelta
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, field_validator, model_serializer, model_validator

from app.models.agent_runtime import HeartbeatCommand
from app.models.development_validation import Gate, checked_path
from app.models.self_build import Commit, Contract, Digest, Identifier, WorkspaceIntent

PublicKey = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Signature = Annotated[str, Field(pattern=r"^[a-f0-9]{128}$")]


class ArtifactMeasurement(Contract):
    release: Commit
    host_id: Identifier
    enrollment_sha256: Digest
    controller_manifest_sha256: Digest
    controller_files: int = Field(gt=0, le=20_000, strict=True)
    guest_template_sha256: Digest
    guest_template_bytes: int = Field(gt=0, le=100_000_000_000, strict=True)
    protected_acl: Literal[True]


class VerifierTrust(Contract):
    verifier_id: Identifier
    key_id: Identifier
    public_key: PublicKey
    staging_principal_id: Identifier
    reader_script_sha256: Digest
    powershell_sha256: Digest
    approved_artifacts: ArtifactMeasurement
    standing: "StandingDevelopment | None" = None

    @model_serializer(mode="wrap")
    def preserve_existing_trust(self, handler):
        value = handler(self)
        if self.standing is None:
            value.pop("standing", None)
        return value

    @model_validator(mode="after")
    def require_separate_verifier(self):
        if self.standing is not None and (
            self.standing.reviewer_public_key == self.public_key
            or self.standing.runtime_actor_id in {self.verifier_id, self.staging_principal_id}
            or self.standing.sponsor_id == self.verifier_id
        ):
            raise ValueError("standing actors must be independent of artifact custodians")
        if self.verifier_id == self.staging_principal_id:
            raise ValueError("the verifier and stager must be distinct")
        return self


class WorkspaceTarget(Contract):
    task_id: Identifier
    run_spec_sha256: Digest


class RuntimeGrantLimits(Contract):
    lifetime_seconds: int = Field(ge=1, le=300, strict=True)
    maximum_renewals: int = Field(ge=0, le=16, strict=True)


class OperatingHyperVLimits(Contract):
    vm_id: UUID
    provisioning_sha256: Digest
    source_image_max_bytes: int = Field(ge=1, le=140_000_000, strict=True)

    @field_validator("vm_id")
    @classmethod
    def nonzero_vm(cls, value):
        if not value.int:
            raise ValueError("a specific enrolled VM is required")
        return value


class OperatingDraftLimits(Contract):
    repository_id: int = Field(gt=0, strict=True)
    base_branch: str = Field(min_length=1, max_length=200)
    branch_prefix: str = Field(
        pattern=r"^codex/(?:[a-zA-Z0-9_-]+/)*[a-zA-Z0-9_-]*$", max_length=120
    )
    publisher_policy_sha256: Digest
    lifetime_seconds: int = Field(ge=1, le=3600, strict=True)


class SourceValidationLimits(Contract):
    allowed_paths: tuple[str, ...] = Field(min_length=1, max_length=32)
    allowed_gates: tuple[Gate, ...] = Field(min_length=1, max_length=9)
    validation_policy_sha256: Digest
    lifetime_seconds: int = Field(ge=1, le=3600, strict=True)

    @field_validator("allowed_paths")
    @classmethod
    def require_exact_nonprivileged_paths(cls, values):
        checked = tuple(checked_path(path) for path in values)
        protected = (
            ".github/",
            "scripts/",
            "agents/",
            "apps/api/migrations/",
            "apps/api/app/agent_runtime/",
            "apps/api/app/core/",
            "apps/api/app/db/",
            "apps/api/app/identity/",
            "docs/operating-release-acceptance.md",
            "docs/code-review-checklist.md",
            "docs/routine-operation.md",
            "apps/api/app/routine_",
            "apps/api/app/source_mutation/",
            "apps/api/app/operating_",
            "apps/api/app/operational_",
            "apps/api/app/installed_artifact_verifier",
            "apps/api/app/remote_control/",
            "apps/api/app/repositories/",
            "apps/api/app/runtime_supervisor/",
            "apps/api/app/self_build/",
            "apps/api/app/validation_journal/",
            "apps/api/app/validation_runner/",
            "apps/api/app/development_agent/",
            "apps/api/app/development_validation/",
            "apps/api/app/github_publication/",
            "apps/api/app/provider_configuration/",
            "apps/api/app/tool_execution/",
            "apps/api/app/self_improvement/",
            "apps/api/app/models/operational_authorization",
        )
        for path in checked:
            lower = path.casefold()
            parts = lower.split("/")
            if (
                len(parts) < 2
                or lower.startswith(protected)
                or any(part.startswith(".") for part in parts)
                or parts[-1] in {"agents.md", "package.json", "pnpm-lock.yaml", "pyproject.toml"}
            ):
                raise ValueError("protected authorization or infrastructure path")
        if len({path.casefold() for path in checked}) != len(checked):
            raise ValueError("duplicate source paths")
        return checked


class StandingDevelopment(Contract):
    """Protected startup authority. A worker cannot submit or expand this scope."""

    sponsor_id: Identifier
    reviewer_public_key: PublicKey
    runtime_actor_id: Identifier
    repository_id: Identifier
    repository_policy_digest: Digest
    base_sha: Commit
    integration_scope_sha256: Digest | None = None
    deployment_scope_sha256: Digest | None = None
    coding_profiles: tuple[Digest, ...] = Field(default=(), max_length=8)
    remote_coding_bindings: tuple[Digest, ...] = Field(default=(), max_length=4)
    runtime_grants: RuntimeGrantLimits
    source_validation: SourceValidationLimits
    hyper_v: OperatingHyperVLimits | None = None
    native_commit_lifetime_seconds: int | None = Field(default=None, ge=1, le=3600, strict=True)
    draft_publication: OperatingDraftLimits | None = None

    @model_serializer(mode="wrap")
    def preserve_existing_standing_scope(self, handler):
        value = handler(self)
        if not self.remote_coding_bindings:
            value.pop("remote_coding_bindings", None)
        return value

    @model_validator(mode="after")
    def narrow_scope(self):
        from app.routine_changes import routine_path

        draft = self.draft_publication
        if (
            self.sponsor_id == self.runtime_actor_id
            or (self.integration_scope_sha256 is not None and draft is None)
            or (self.deployment_scope_sha256 is not None and self.integration_scope_sha256 is None)
            or (not self.coding_profiles and not self.remote_coding_bindings)
            or len(set(self.coding_profiles)) != len(self.coding_profiles)
            or len(set(self.remote_coding_bindings)) != len(self.remote_coding_bindings)
            or not all(routine_path(path) for path in self.source_validation.allowed_paths)
            or (
                draft is not None
                and (
                    self.native_commit_lifetime_seconds is None
                    or draft.base_branch != "main"
                    or draft.branch_prefix != "codex/jarvis-"
                )
            )
        ):
            raise ValueError("invalid standing development scope")
        return self


class StandingIntent(WorkspaceIntent):
    expected_plan_hash: Digest
    worker_id: Identifier
    lease_token: str = Field(min_length=1, max_length=200, repr=False)


VerifierTrust.model_rebuild()


class MachineInstallationTrust(Contract):
    """Public pins from a protected installation. No user SID or interactive exchange."""

    mode: Literal["installed-controller-v1"]
    key_id: Identifier
    public_key: PublicKey
    reader_script_sha256: Digest
    powershell_sha256: Digest
    approved_artifacts: ArtifactMeasurement
    standing: StandingDevelopment
    activation_digest: Digest | None = None

    @property
    def verifier_id(self):
        return self.mode

    @model_validator(mode="after")
    def scoped_installation(self):
        if self.standing.reviewer_public_key == self.public_key:
            raise ValueError("review and installation require distinct signing keys")
        if self.mode in {self.standing.runtime_actor_id, self.standing.sponsor_id}:
            raise ValueError("reserved installation identity")
        if (self.standing.hyper_v is None) != (self.activation_digest is None):
            raise ValueError("Hyper-V requires an independently enrolled activation profile")
        return self


InstallationTrust = MachineInstallationTrust | VerifierTrust


class OperatingPolicy(Contract):
    schema_version: Literal["1.0"] = "1.0"
    operation: Literal["workspace.reserve"] = "workspace.reserve"
    task_id: Identifier
    runtime_actor_id: Identifier
    repository_id: Identifier
    repository_policy_digest: Digest
    base_sha: Commit
    # The immutable native run specification includes any selected model.
    run_spec_sha256: Digest
    standing_evidence_sha256: Digest | None = None
    additional_targets: tuple[WorkspaceTarget, ...] = Field(default=(), max_length=7)
    runtime_grants: RuntimeGrantLimits | None = None
    source_validation: SourceValidationLimits | None = None
    hyper_v: OperatingHyperVLimits | None = None
    native_commit_lifetime_seconds: int | None = Field(default=None, ge=1, le=3600, strict=True)
    draft_publication: OperatingDraftLimits | None = None
    artifacts: ArtifactMeasurement
    verifier_trust_sha256: Digest
    starts_at: AwareDatetime
    expires_at: AwareDatetime
    decision_lifetime_seconds: int = Field(ge=1, le=300, strict=True)

    @model_validator(mode="after")
    def require_finite_window(self):
        if not timedelta(0) < self.expires_at - self.starts_at <= timedelta(days=7):
            raise ValueError("policy lifetime must be positive and at most seven days")
        if len({target.task_id for target in self.targets()}) != len(self.additional_targets) + 1:
            raise ValueError("each task may appear only once in the policy")
        if self.source_validation is not None and self.runtime_grants is None:
            raise ValueError("source validation requires an explicit runtime grant scope")
        if self.hyper_v is not None and self.source_validation is None:
            raise ValueError("Hyper-V requires an explicit protected source validation scope")
        if self.native_commit_lifetime_seconds is not None and self.source_validation is None:
            raise ValueError("native commit requires an explicit protected source validation scope")
        if self.draft_publication is not None and self.source_validation is None:
            raise ValueError("draft publication requires an explicit protected source scope")
        return self

    @model_serializer(mode="wrap")
    def preserve_single_task_policy_identity(self, handler):
        payload = handler(self)
        if self.standing_evidence_sha256 is None:
            payload.pop("standing_evidence_sha256", None)
        if not self.additional_targets:
            payload.pop("additional_targets", None)
        if self.runtime_grants is None:
            payload.pop("runtime_grants", None)
        if self.source_validation is None:
            payload.pop("source_validation", None)
        if self.hyper_v is None:
            payload.pop("hyper_v", None)
        if self.native_commit_lifetime_seconds is None:
            payload.pop("native_commit_lifetime_seconds", None)
        if self.draft_publication is None:
            payload.pop("draft_publication", None)
        return payload

    def targets(self):
        return (
            WorkspaceTarget(task_id=self.task_id, run_spec_sha256=self.run_spec_sha256),
            *self.additional_targets,
        )


class ApproveOperatingPolicy(Contract):
    policy: OperatingPolicy
    expected_policy_sha256: Digest


class ApprovedOperatingPolicy(Contract):
    policy_id: Identifier
    policy_sha256: Digest
    approved_by: Identifier
    approved_at: AwareDatetime
    challenge: Digest
    policy: OperatingPolicy


class RevokeOperatingPolicy(Contract):
    expected_policy_sha256: Digest


class ArtifactReadback(Contract):
    schema_version: Literal["1.0"] = "1.0"
    policy_id: Identifier
    policy_sha256: Digest
    challenge: Digest
    verifier_id: Identifier
    key_id: Identifier
    observed_at: AwareDatetime
    measurement: ArtifactMeasurement


class SignedArtifactReadback(Contract):
    readback: ArtifactReadback
    signature: Signature


class AcceptedArtifactReadback(Contract):
    receipt_id: Identifier
    readback: ArtifactReadback


class PolicyWorkspaceRequest(WorkspaceIntent):
    policy_id: Identifier
    receipt_id: Identifier
    expected_plan_hash: Digest
    worker_id: Identifier
    lease_token: str = Field(min_length=1, max_length=200, repr=False)
    runtime_grant_id: Identifier | None = None


class RuntimeGrantIntent(WorkspaceIntent):
    policy_id: Identifier
    receipt_id: Identifier
    expected_plan_hash: Digest
    worker_id: Identifier
    lease_token: str = Field(min_length=1, max_length=200, repr=False)


class RuntimeGrantRequest(RuntimeGrantIntent):
    expected_grant_plan_sha256: Digest
    previous_grant_id: Identifier | None = None


RuntimeGrantUse = Literal[
    "runtime.read",
    "runtime.heartbeat",
    "workspace.reserve",
    "workspace.develop",
    "source.validate",
    "git.commit",
    "github.draft",
]


class RuntimeGrantPlan(Contract):
    schema_version: Literal["1.0"] = "1.0"
    operation: Literal["runtime.grant"] = "runtime.grant"
    policy_id: Identifier
    policy_sha256: Digest
    approved_by: Identifier
    receipt_id: Identifier
    workspace_plan_sha256: Digest
    task_id: Identifier
    run_id: Identifier
    runtime_actor_id: Identifier
    native_attempt_id: Identifier
    worker_id: Identifier
    lease_attempt: int = Field(ge=1, strict=True)
    lease_sha256: Digest
    uses: tuple[RuntimeGrantUse, ...] = Field(min_length=3, max_length=7)
    lifetime_seconds: int = Field(ge=1, le=300, strict=True)
    maximum_renewals: int = Field(ge=0, le=16, strict=True)


class RuntimeGrantPreview(Contract):
    plan: RuntimeGrantPlan
    plan_sha256: Digest


class RuntimeGrantRecord(Contract):
    plan: RuntimeGrantPlan
    plan_sha256: Digest
    previous_grant_id: Identifier | None
    renewal_number: int = Field(ge=0, le=16, strict=True)
    issued_at: AwareDatetime
    expires_at: AwareDatetime


class RuntimeGrant(Contract):
    grant_id: Identifier
    record: RuntimeGrantRecord


class UseRuntimeGrant(RuntimeGrantIntent):
    grant_id: Identifier


class ApproveOperatingNativeCommit(UseRuntimeGrant):
    command_id: Identifier
    preparation_command_id: Identifier
    inspection_approval_id: Identifier
    expected_inspection_plan_hash: Digest
    expected_native_plan_hash: Digest


class NativeCommitDecision(WorkspaceIntent):
    policy_id: Identifier
    policy_sha256: Digest
    approved_by: Identifier
    receipt_id: Identifier
    expected_plan_hash: Digest
    worker_id: Identifier
    runtime_grant_plan_sha256: Digest
    command_id: Identifier
    workspace_id: Identifier
    native_plan_hash: Digest
    issued_at: AwareDatetime
    expires_at: AwareDatetime


class ApproveOperatingDraft(UseRuntimeGrant):
    command_id: Identifier
    native_command_id: Identifier
    validation_journal_id: Identifier
    expected_publication_plan_hash: Digest


class DraftPublicationDecision(WorkspaceIntent):
    policy_id: Identifier
    policy_sha256: Digest
    approved_by: Identifier
    receipt_id: Identifier
    expected_plan_hash: Digest
    worker_id: Identifier
    runtime_grant_plan_sha256: Digest
    command_id: Identifier
    publication_plan_hash: Digest
    issued_at: AwareDatetime
    expires_at: AwareDatetime


class OperatingHeartbeatRequest(UseRuntimeGrant):
    command: HeartbeatCommand


class ApproveOperatingSourceValidation(UseRuntimeGrant):
    queue_id: Digest
    expected_execution_plan_hash: Digest
    committed_head: bool = Field(default=False, strict=True)


class SourceValidationBinding(WorkspaceIntent):
    policy_id: Identifier
    policy_sha256: Digest
    approved_by: Identifier
    receipt_id: Identifier
    workspace_id: Identifier
    expected_plan_hash: Digest
    worker_id: Identifier
    runtime_grant_plan_sha256: Digest
    execution_plan_hash: Digest
    queue_id: Digest
    committed_head: bool = Field(default=False, strict=True)


class WorkspacePolicyEvaluation(Contract):
    eligible: bool
    reason_code: Identifier
    policy_sha256: Digest
    plan_hash: Digest


class PolicyRevocation(Contract):
    policy_id: Identifier
    policy_sha256: Digest
    revocation_id: Identifier
