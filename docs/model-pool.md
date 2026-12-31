# Model pool

The existing Models and hosted Resources provider management views show an
inventory through the authorized, non-cacheable profiles read. The projection
uses saved profiles, adapter registrations, catalog observations, profile-bound screening evidence, and
durable native and manual-test records. It performs no provider requests, starts
no scheduler, and has no role in dispatch or allowance enforcement.

| Capability | Status and evidence |
| --- | --- |
| Provider adapters, discovery, configuration and qualification | Implemented. The inventory reuses the existing operator boundary, profile and catalog, and shows screening passes separately from account evidence and activation. An older pass remains historical when the associated configuration reports expired evidence. |
| Task-based routing and optimization | Implemented for existing paths. Exact choices, capability and authorization gates, verified free capacity, explicit fallback policy, native qualification ranking and inference slots remain authoritative. The pool shows saved assignments, adapter capabilities and route checks still required. Request-specific eligibility, context fit and selection explanations remain with dispatch. |
| Model-level usage and performance | Partially implemented. Daily and weekly activity covers native execution and the signed-in operator's manual tests. Existing standardized benchmark, qualification and acceptance reports remain accessible in their respective sections. |
| Quota and availability | Partially implemented. Quota observations retain source, scope, unit, freshness and reset information. Shared scope figures can cover multiple models and should never be summed across rows. The catalog check is an observation of visibility. Current provider health and account billing are unknown. |
| Qualified Home and reported-cost reconciliation | The exact-model hosted Home route and the free adapter's reported-cost checks are implemented. Home uses the existing provider allowance and its own conversation history. The pool's native and manual activity figures do not include Home turns or establish account totals. |
| Cross-source account totals and new routing weights | Missing. There is no verified complete billing or request stream across all routes. Manual tests, native activity, acceptance and benchmark history have distinct coverage and may refer to related inference. Avoid combining them as account totals. |

The rolling native windows use the ledger's record update time. An exact
persisted result settles one request for that provider and model. Explicit
rejection evidence settles an earlier slot when its identity and outcome agree.
Transport uncertainty, missing identity, inconsistent settlement and legacy
multi-call totals stay unattributed. Multi-call token and latency totals cannot
be assigned to the last model. Recorded native token fields lack per-request
usage provenance. Manual records use their start time and expose reported and
estimated token figures separately when the measurement marks their provenance.
An approved but unmeasured manual test stays unsettled, including after the
approval deadline. Null fields mean evidence is unavailable. The activity counts
describe included application records and do not imply provider billing.

Local configuration and durable history are available in the native view.
Host-side installed model discovery, qualification and authorization still
require the regular Windows evidence and acceptance flow. Cloud validation uses
fixtures and intercepted responses. It does not consume free quota or activate
any route.

In AI providers → Operator Config, expand a model row to see the saved profile
selection, quota provenance and activity. Quota and provider-test details
require a matching integration, profile revision and exact model. A saved
selection identifies a profile setting. Dispatch eligibility is displayed
separately. The usage shown alongside a quota comes from the same observation.
The activity failure rate uses failed and successful records for that source
and window. Unsettled records have their own count, and the rate is unknown
when the window has no settled observations. The pool does not include Home
conversation usage.
