"""Finite operating policies and independently signed installed-artifact evidence."""

from datetime import timedelta
from typing import Annotated, Literal

from pydantic import AwareDatetime, Field, model_serializer, model_validator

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

    @model_validator(mode="after")
    def require_separate_verifier(self):
        if self.verifier_id == self.staging_principal_id:
            raise ValueError("the verifier and stager must be distinct")
        return self


class WorkspaceTarget(Contract):
    task_id: Identifier
    run_spec_sha256: Digest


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
    additional_targets: tuple[WorkspaceTarget, ...] = Field(default=(), max_length=7)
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
        return self

    @model_serializer(mode="wrap")
    def preserve_single_task_policy_identity(self, handler):
        payload = handler(self)
        if not self.additional_targets:
            payload.pop("additional_targets", None)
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


class WorkspacePolicyEvaluation(Contract):
    eligible: bool
    reason_code: Identifier
    policy_sha256: Digest
    plan_hash: Digest


class PolicyRevocation(Contract):
    policy_id: Identifier
    policy_sha256: Digest
    revocation_id: Identifier
