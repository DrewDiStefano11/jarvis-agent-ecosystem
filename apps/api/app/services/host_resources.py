"""Bounded native samples shared by status reporting and existing admission policy."""

import shutil
from datetime import UTC, datetime
from threading import Lock
from time import monotonic

import psutil

from app.models.host_resources import (
    CPU_LIMIT_PERCENT,
    MINIMUM_MEMORY_BYTES,
    MINIMUM_STORAGE_BYTES,
    HostResourceStatus,
)


def sample_host_resources(directory):
    """Unknown readings fail closed. Never return host paths or exception contents."""
    now = datetime.now(UTC)
    try:
        cpu = psutil.cpu_percent(interval=0.1)
        memory = psutil.virtual_memory().available
        storage = shutil.disk_usage(directory).free
        blockers = tuple(
            code
            for code, blocked in (
                ("cpu_busy", cpu >= CPU_LIMIT_PERCENT),
                ("memory_low", memory < MINIMUM_MEMORY_BYTES),
                ("storage_low", storage < MINIMUM_STORAGE_BYTES),
            )
            if blocked
        )
        return HostResourceStatus(
            status="constrained" if blockers else "available",
            sampledAt=now,
            cpuPercent=cpu,
            availableMemoryBytes=memory,
            availableStorageBytes=storage,
            blockers=blockers,
        )
    except (OSError, psutil.Error, TypeError, ValueError):
        return HostResourceStatus(sampledAt=now)


class HostResourceProbe:
    """Read-through status cache; admission always uses a separate fresh sample.

    No background task or durable authority. Call sample() in a thread so native
    CPU sampling and concurrent status requests never block the API event loop.
    """

    def __init__(self, directory):
        self.directory = directory
        self.current = HostResourceStatus()
        self.sampled = float("-inf")
        self.lock = Lock()

    def sample(self):
        with self.lock:
            if monotonic() - self.sampled >= 2:
                self.current = sample_host_resources(self.directory)
                self.sampled = monotonic()
            return self.current
