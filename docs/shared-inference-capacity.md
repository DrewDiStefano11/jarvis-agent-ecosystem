# Shared native inference admission

Native application routers and derived local/verified development routers share
persistent slots in the existing idempotency store. No new table, scheduler or
background dispatcher. JARVIS_MODEL_INFERENCE_MAX_CONCURRENCY defaults1 and accepts
1..4 independently of development worker count. Values above4 are rejected until
an operator-authorized ceiling change. The reservation algorithm supports a larger
ceiling without a replacement architecture; no automatic scale-up is implemented.
JARVIS_MODEL_INFERENCE_WAIT_SECONDS defaults30 (1..300). The total admission wait
includes the native CPU sample; the one-second minimum accommodates its100-ms
measurement. If resource sampling exceeds the admission deadline, the caller receives
`inference_capacity_busy`. The late sample cannot reserve a slot or dispatch inference.

Fresh existing host CPU/available RAM/storage admission can pause new calls; an
unknown sample fails closed. Capacity waiting precedes native physical-request
checkpointing and provider quota reservations. It never selects a different model,
allows fallback, refunds quota or changes zero-cost policy. Native callbacks still
check original approval/lease/plan and emergency stop immediately before dispatch.
Derived development routes use the same gate, even when provider adapters differ.

Requests use the adapter's effective per-request timeout, then provider default,
then30 seconds for adapters without a timeout attribute. The gate enforces that
hard bound. Success releases the exact token. Concrete native adapters also release
after a definite preflight refusal before entering HTTP transport, so quota races
and configuration refusal do not prevent already-authorized retries/fallback.
This uses private execution-local native dispatch state, never error categories,
HTTP status, response metadata or model text. Cancellation, timeout, uninstrumented
providers and errors after entering transport retain conservative quarantine.
Ended uncertain failure/cancellation holds a
bounded reservation through its deadline plus5-second grace. On expiry a still-live
started owner's native PID/creationtime prevents replacement; elapsed wall time alone
cannot prove a process stopped its call. After owner exit, expired reservations are
reclaimed without replaying requests. At the admission deadline, the caller
cancels its attempt and releases any unused reservation under the database write
lock before returning the capacity error. The original expiration is a recovery
backstop. Earlier caller cancellation releases its unused claim when the
database attempt completes.
DB ownership or dialect corruption fails closed. Automatic worker/process termination is not supplied here.

System status and the existing shared AppStore show configured/held slots; held
includes uncertain requests awaiting safe recovery. These are client-call admission
reservations, not proof that a remote server stopped computation or that protected
execution is available. Current provider-specific account/model quota reservations,
credential handling, exact-model approvals and disabled activation controls remain.

Development admission remains one. Separate development/protected-test/PR limits,
dependency-aware refill, throughput-based automatic allocation and complete parallel
self-development acceptance remain unfinished. No cloud account, live model,
generated candidate code, VM, paid service or production authority was activated.

Local deterministic acceptance uses migrated disposable SQLite, independent engines,
actual native child-process lifetime, fixture providers and the native disposable
Git→loopback HTTP proposal→exact source approval/replay workflow. This does not
establish permanent-laptop containment or model-quality acceptance.
