"""One bounded CI investigation proposal per protected native delivery."""

from datetime import datetime
from typing import Literal

from pydantic import Field

from app.models.agent_runtime import RuntimeContract
from app.models.native_publication_watch import (
    NativePublicationWatchFailure,
    NativePublicationWatchTarget,
)
from app.models.self_build import Commit, Digest, Identifier


class ProposeNativePublicationCorrection(RuntimeContract):
    delivery_digest: Digest
    expected_observation_digest: Digest


class ApproveNativePublicationCorrection(ProposeNativePublicationCorrection):
    expected_proposal_digest: Digest


class NativePublicationCorrectionProposal(RuntimeContract):
    schema_version: Literal["1.0"] = "1.0"
    action: Literal["investigate_ci"] = "investigate_ci"
    task_id: Identifier
    target: NativePublicationWatchTarget
    repository_id: int = Field(strict=True, gt=0)
    pr_number: int = Field(strict=True, gt=0)
    delivered_commit_sha: Commit
    approved_base_sha: Commit
    observation_digest: Digest
    failure: NativePublicationWatchFailure
    operator_id: Identifier
    proposed_at: datetime
    proposal_digest: Digest
    execution_authorized: Literal[False] = False


class NativePublicationCorrectionApproval(RuntimeContract):
    proposal_digest: Digest
    observation_digest: Digest
    operator_id: Identifier
    approved_at: datetime
    approval_digest: Digest
    execution_authorized: Literal[False] = False


class NativePublicationCorrection(RuntimeContract):
    proposal: NativePublicationCorrectionProposal
    approval: NativePublicationCorrectionApproval | None = None
