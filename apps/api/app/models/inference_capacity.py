"""Native router admission observations; neither quota nor execution authority."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class InferenceCapacityStatus(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    status: Literal["available", "waiting", "unavailable"] = "unavailable"
    maximumConcurrentRequests: int = Field(default=1, ge=1, le=1024)
    occupiedSlots: int | None = Field(default=None, ge=0, le=1024)
    observedAt: datetime | None = None
