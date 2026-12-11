"""Stage one historical CI investigation against an independently protected plan."""

from datetime import datetime
from typing import Literal

from app.models.development_review import ApproveDevelopmentAdmission
from app.models.native_publication_watch import NativePublicationWatchTarget
from app.models.self_build import Commit, Contract, Digest, Identifier


class StageCiCorrectionAdmission(ApproveDevelopmentAdmission):
    source: NativePublicationWatchTarget
    expected_investigation_approval_digest: Digest


class ApproveStagedCiCorrectionAdmission(StageCiCorrectionAdmission):
    expected_stage_digest: Digest


class CiCorrectionAdmissionStage(Contract):
    schema_version: Literal["1.0"] = "1.0"
    source: NativePublicationWatchTarget
    source_task_id: Identifier
    source_commit_sha: Commit
    investigation_approval_digest: Digest
    task_id: Identifier
    workspace_id: Identifier
    plan_hash: Digest
    execution_actor_id: Identifier
    staged_by: Identifier
    staged_at: datetime
    stage_digest: Digest
    execution_authorized: Literal[False] = False


class CiCorrectionAdmissionBinding(Contract):
    schema_version: Literal["1.0"] = "1.0"
    stage_digest: Digest
    task_id: Identifier
    workspace_id: Identifier
    plan_hash: Digest
    admission_approval_id: Identifier
    admission_digest: Digest
    approved_by: Identifier
