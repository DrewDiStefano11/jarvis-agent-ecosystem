"""Owner-controlled configuration for the stock read-only GitHub observer."""

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Annotated

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.errors import DomainError
from app.github_publication.transport import RepositoryTarget
from app.github_publication.windows_credential_reader import WindowsCredentialBroker

if TYPE_CHECKING:
    from app.github_publication.status_channel import StatusClient

PositiveId = Annotated[int, Field(strict=True, gt=0)]


class GitHubObservationProfileSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    repository_id: PositiveId
    owner: str
    name: str
    base_branch: str
    branch_prefix: str
    publisher_ids: tuple[PositiveId, ...] = Field(min_length=1, max_length=256)
    credential_target: str = Field(max_length=200)

    @field_validator("credential_target")
    @classmethod
    def protected_target(cls, value: str) -> str:
        if not re.fullmatch(
            r"Jarvis/GitHub/[A-Za-z0-9][A-Za-z0-9._-]*(?:/[A-Za-z0-9][A-Za-z0-9._-]*)*", value
        ):
            raise ValueError("Observation requires a Jarvis/GitHub Windows credential target")
        return value

    def repository_target(self) -> RepositoryTarget:
        return RepositoryTarget(
            self.repository_id, self.owner, self.name, self.base_branch, self.branch_prefix
        )

    @model_validator(mode="after")
    def observation_scope(self):
        if len(set(self.publisher_ids)) != len(self.publisher_ids):
            raise ValueError("Observation publisher identities must be unique")
        try:
            self.repository_target()
        except DomainError as error:
            raise ValueError("Invalid GitHub observation repository scope") from error
        return self


@dataclass(frozen=True)
class ReadOnlyObservationProfile:
    """The collector's input, with no publication or native validation operations."""

    target: RepositoryTarget
    publisher_ids: tuple[int, ...]
    broker: "WindowsCredentialBroker | StatusClient"
    configuration_guard: Callable[[], None]
