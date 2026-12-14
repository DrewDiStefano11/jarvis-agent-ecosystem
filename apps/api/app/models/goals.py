"""Durable intake; text grants no authority, and optional consent is captured separately."""

from datetime import datetime
from typing import Literal

from pydantic import Field, field_validator, model_serializer

from app.models.domain import ContractModel, RequestContractModel
from app.models.goal_planning import GoalPlanningConsent, GoalPlanningLink


class CreateGoalRequest(RequestContractModel):
    request: str = Field(min_length=3, max_length=2000)
    planningConsent: GoalPlanningConsent | None = None
    projectId: str | None = Field(default=None, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,119}$")
    continuedFromGoalId: str | None = Field(
        default=None, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,79}$"
    )

    @model_serializer(mode="wrap")
    def preserve_draft_body(self, handler):
        result = handler(self)
        if self.projectId is None:
            result.pop("projectId", None)
        if self.planningConsent is None:
            result.pop("planningConsent", None)
        if self.continuedFromGoalId is None:
            result.pop("continuedFromGoalId", None)
        return result

    @field_validator("request")
    @classmethod
    def nonblank_request(cls, value: str) -> str:
        if len(value.strip()) < 3:
            raise ValueError("Describe an outcome in at least three nonblank characters.")
        return value


class GoalMessage(ContractModel):
    id: str
    role: Literal["user"] = "user"
    content: str
    createdAt: datetime


class PreviousGoal(ContractModel):
    id: str
    taskId: str
    request: str


class Goal(ContractModel):
    id: str
    conversationId: str
    taskId: str
    title: str
    disposition: Literal["draft"] = "draft"
    createdAt: datetime
    messages: list[GoalMessage]
    planning: GoalPlanningLink | None = None
    continuedFromGoalId: str | None = None
    previousGoals: list[PreviousGoal] = Field(default_factory=list)
    historyTruncated: bool = False

    @model_serializer(mode="wrap")
    def preserve_draft_response(self, handler):
        result = handler(self)
        if self.planning is None:
            result.pop("planning", None)
        if self.continuedFromGoalId is None:
            for field in ("continuedFromGoalId", "previousGoals", "historyTruncated"):
                result.pop(field, None)
        return result
