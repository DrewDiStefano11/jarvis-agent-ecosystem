# Measured host resource status

The shared System status now exposes `hostResources`: sample time, CPU utilization,
available memory, available storage and resource admission blockers. HTTP and the
existing initial/resync WebSocket snapshots carry the same typed object into the
existing frontend AppStore. System displays measured capacity separately from
the explicitly labelled demonstration resources.

CPU uses a bounded 100ms native sample. Storage is measured on the configured
runtime data directory's volume; no host path or exception detail enters status.
Status reads share a thread-protected two-second cache and sample outside the API
event loop. Initial WebSocket sampling finishes before client registration, so
domain events cannot overtake its first synchronization snapshot during sampling.

The existing improvement admission gate uses a fresh sample, independent of the
status cache. Its thresholds are unchanged: CPU below 85%, at least 512MiB available
memory and 1GiB free storage. Unknown, nonfinite, invalid or failed readings defer
admission and display unavailable measurements rather than invented zeros.
Sampler/model source changes participate in the existing improvement policy digest.

This is host resource telemetry and admission deferral, not automatic concurrency
allocation or a performance benchmark. Development/inference/protected-testing/
outstanding-PR limits, provider quotas, measured model throughput, completion
rates and durable throughput metrics still need coordinated composition. Worker
defaults and ceilings are unchanged: default 1, initial maximum 4, operator approval
before raising the development maximum beyond 4. No authority, scheduler, service,
provider activation, spending policy or production deployment is added.

Measurements describe the machine running the API. Development-machine readings
cannot establish permanent-laptop capacity or validate protected isolation.
