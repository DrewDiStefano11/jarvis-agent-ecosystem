# Internal durable workspace preparation

`WorkspaceCreationService` is an internal composition of the existing workspace reservation, measured Git inspection and native task/runtime authority. It is not registered as a model tool or HTTP mutation capability. It does not create a checkout or execute development code.

Preview produces an immutable exact plan. A separately authenticated configured operator approves its hash. Preparation requires the original live task lease and running owned attempt, current permissions, pinned policy/inspection and an inactive emergency stop. Private ownership intent is persisted on the existing workspace row with transactional audit/outbox evidence. The existing runtime records its checkpoint under an execution fence and a commit guard. A verified acknowledgement is then linked to the projection.

Retries across intent/checkpoint/acknowledgement crash gaps reuse the same operation and private nonce. Tampered intent, mismatched native checkpoint, approval for a changed plan or successor owner fail closed. If an approval expires during a checkpoint crash gap, the configured separate operator may renew approval for the exact same current plan. Recovery revalidates that fresh approval and the original lease/attempt/worker, while preserving the intent's original approval ID, operation, nonce and checkpoint identity. Historical reads remain available with mutation disabled. Migration 13 refuses downgrade while any creation intent is present.

The internal namespace and native process cleanup primitives are tested foundations for the next checkout driver. Ownership markers and process cleanup grant no authority or arbitrary-code confinement. See [the implementation handoff](handoffs/self-build-checkout.md) for validation and remaining production work.

Abandonment previews bind the digest of the complete current private creation
projection. Creating intent or acknowledging its checkpoint invalidates older
abandonment approvals without changing the reserved plan/version used by creation.
Fresh operator approval can explicitly tombstone that exact prepared state while
preserving its recovery evidence. The digest exposes no private nonce or lease token.

Private namespace helpers on Windows atomically claim and pin an empty generated
target with a durable native identity marker. Matching owner text cannot adopt
a directory that appeared concurrently or replaced the original. Production
preparation does not invoke this filesystem primitive; the dependent checkout
capability must supply Git registration validation and preserve uncertain crash
gaps for explicit operator recovery.

## Windows checkout admission

The application registers a checkout admission wrapper around the existing
native creation service. Set `JARVIS_SELF_BUILD_GIT_CREATION_MAX_CONCURRENCY`
to one through four per runtime database and restart the API. The default is
one. Busy checkout capacity returns `SELF_BUILD_GIT_CREATION_CAPACITY_BUSY`
(429) before persisting
creation intent, recording its checkpoint, or starting a Git process. The
original operator approval, live lease, source checks and recovery rules still
govern the underlying operation.

The slot covers the synchronous Windows checkout, owned Git process cleanup
and durable acknowledgement. An unacknowledged process exit keeps its claim
while the original API process lives. A transient database failure releasing a
settled claim is retried on the next acquisition. Capacity never grants
execution authority or recovers unfinished source effects.

Historical reads and preparation retain their original admission behavior.
Read-only Git inspection, protected integrity validation and native commit
execution still require their own admission integration.
