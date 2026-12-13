"""Observed durable development reservations; no execution authority."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class DevelopmentCapacityStatus(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    status: Literal["available", "waiting", "unavailable"] = "unavailable"
    maximumActiveTasks: int = Field(default=1, strict=True, ge=1, le=4)
    admittedTasks: int | None = Field(default=None, strict=True, ge=0, le=512)
    observedAt: datetime | None = None
