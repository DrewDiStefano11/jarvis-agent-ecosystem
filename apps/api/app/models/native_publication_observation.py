"""Fresh operator metadata reads never reauthorize source execution."""

from datetime import datetime
from typing import Literal

from pydantic import Field

from app.models.agent_runtime import RuntimeContract
from app.models.github_publication import PullRequestObservation
from app.models.self_build import Commit, Digest, Identifier


class GitHubObservationCapacityStatus(RuntimeContract):
    status: Literal["available", "waiting", "unavailable"] = "unavailable"
    maximumConcurrentRequests: int = Field(default=1, strict=True, ge=1, le=16)
    occupiedSlots: int | None = Field(default=None, strict=True, ge=0, le=16)
    observedAt: datetime | None = None


class ObserveNativePublication(RuntimeContract):
    expected_delivery_digest: Digest


class NativePublicationObservation(RuntimeContract):
    workspace_id: Identifier
    publication_id: Identifier
    delivery_digest: Digest
    delivered_commit_sha: Commit
    observation: PullRequestObservation
    current_validation_claimed: Literal[False] = False
    execution_authorized: Literal[False] = False
    capacity_released: Literal[False] = False
    automatic_merge_allowed: Literal[False] = False
