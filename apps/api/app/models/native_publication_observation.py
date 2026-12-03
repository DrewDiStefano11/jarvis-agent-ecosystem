"""Fresh operator metadata reads never reauthorize source execution."""

from typing import Literal

from app.models.agent_runtime import RuntimeContract
from app.models.github_publication import PullRequestObservation
from app.models.self_build import Commit, Digest, Identifier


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
