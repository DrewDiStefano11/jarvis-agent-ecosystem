"""Measured host resources; readiness is not permission to increase concurrency."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

CPU_LIMIT_PERCENT = 85
MINIMUM_MEMORY_BYTES = 512 * 1024**2
MINIMUM_STORAGE_BYTES = 1024**3


class HostResourceStatus(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    status: Literal["available", "constrained", "unavailable"] = "unavailable"
    sampledAt: datetime | None = None
    cpuPercent: float | None = Field(default=None, strict=True, ge=0, le=100)
    availableMemoryBytes: int | None = Field(default=None, strict=True, ge=0)
    availableStorageBytes: int | None = Field(default=None, strict=True, ge=0)
    blockers: tuple[
        Literal["cpu_busy", "memory_low", "storage_low", "measurement_unavailable"], ...
    ] = ("measurement_unavailable",)
