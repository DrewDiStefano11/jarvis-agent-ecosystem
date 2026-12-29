# Model provider routing foundation

## Purpose and boundary

`apps/api/app/model_providers` defines the provider-independent foundation used by the explicitly
authorized Phase 2C local planning worker. It provides contracts, adapter mappings,
registration, deterministic routing, retry/fallback policy, per-execution budgets, safe error
normalization, and configuration factories.

Legacy construction remains side-effect-free and does not create an HTTP client or contact a provider.
The opt-in Campaign D factory initializes verified shared quota rows through an
explicit transaction; it still makes no network request during construction.
Application startup builds safe provider metadata and a router; only the separate, explicitly
enabled autonomous worker invokes it. Ordinary API handlers, the simulator, tools, and the office
do not generate model traffic.

The public provider interface does **not** add:

- OpenHands
- vision payload mapping
- streamed responses to callers (subscription SSE is collected internally)
- persistent cross-process token or dollar budget accounting (shared free request
  reservations are durable)
- general-purpose autonomous orchestration
- office integration
- memory integration

## Current phase gate

Campaign D adds explicit `free_only` execution with account-specific nonbillable
evidence, persistent shared quotas, subscription/free integrations and safe pause.
Execution remains disabled by default. See [zero-cost AI](zero-cost-ai.md).
Pricing and task budgets never establish spending authority.

`JARVIS_MODEL_EXECUTION_MODE` is `disabled` by default. In that mode:

- adapter execution raises `ProviderExecutionDisabledError` before client creation;
- provider health and model-list network access return configuration-only/unknown results;
- lowest-level network helpers independently enforce the same phase gate before client creation;
- enabling provider configuration registers safe metadata only; and
- application startup does not contact a provider.

The legacy `local_only` mode requires a structurally loopback provider, disables
redirect following and proxy-environment inheritance in production clients, and is usable only
through the disabled-by-default autonomous worker. Remote URLs, private LAN hosts, Docker names,
and deceptive localhost names remain ineligible; `JARVIS_MODEL_ALLOW_REMOTE` does not override
the worker boundary. Health and model-list traffic use the same gate. Tests use controlled mock
transports and never require a live provider.

## Contracts

`ModelExecutionRequest` accepts exactly one of:

- `prompt`, which is normalized into one `user` message; or
- `messages`, using `system`, `user`, `assistant`, or `tool` roles.

Requests may select a model, temperature, maximum output tokens, timeout, task/correlation IDs,
required capability, and bounded metadata. Streaming is rejected. The capability vocabulary also
contains `tool_calling` and future `vision` values. Built-in adapters now map native
tool requests when explicitly configured with `tool_calling`; `vision` remains rejected. `structured_output`
can be explicitly declared for a compatible local server supporting JSON-schema response
formatting; default compatible capabilities remain unchanged.

Requests may carry a bounded, application-supplied `output_schema` and a
`prefer_no_reasoning` preference. Ollama maps these to `format` and `think: false`.
Compatible adapters send `response_format` only when configured with `structured_output`;
they omit the nonportable reasoning preference. These are generation aids, not permission or
validation bypasses. Final output still passes canonical Pydantic validation and deterministic
review, with existing token, time and request limits. See the
[Ollama chat contract](https://docs.ollama.com/api/chat) and
[thinking behavior](https://docs.ollama.com/capabilities/thinking).

`ModelExecutionResponse` contains generated text or validated native tool requests, provider and model names, normalized token
usage and quality, latency, finish reason, identifiers, optional exact-price cost estimate, and
sanitized provider/routing metadata. It never contains a raw provider response.
See [structured model tool requests](structured-model-tool-calling.md) for strict schemas,
bounds, identities, trust separation, recovery requirements and opt-in live acceptance testing.

The provider protocol exposes stable identity/type/locality/capabilities/default-model fields,
health and model-availability checks, normalized execution, and a secret-safe summary.

## Adapters

### Ollama

`OllamaProvider` maps future non-streaming chat requests to relative `/api/chat` and model
enumeration to `/api/tags`. Temperature maps to `options.temperature`; the output-token limit
maps to `options.num_predict`. Usage and finish reason are normalized and malformed values fail
closed.

Locality is derived from the parsed hostname. Only `localhost` (with an optional terminal dot)
and IP addresses classified as loopback are local. Private LAN addresses, public names, Docker
service names, `host.docker.internal`, and names such as `localhost.example.com` are remote.

### OpenAI-compatible HTTP

`OpenAICompatibleProvider` uses `httpx` directly and posts to relative `chat/completions`, so
versioned prefixes such as `/v1` and `/v1beta/openai` remain intact. It sends only mapped fields
and bearer authorization from `SecretStr` configuration. Custom headers must be explicit and
cannot override secret-bearing header names. Plain HTTP is accepted only for structurally
loopback endpoints; remote keyed providers require HTTPS.

Health strategies are:

- `models`: call relative `models` and check exact model IDs;
- `root`: call the configured service root; and
- `configuration`: validate local configuration without a network request.

Health checks never generate text. The generic interface is compatible with a future local
LiteLLM proxy, but this repository adds no LiteLLM dependency, container, connection, URL,
credential, or runtime integration.

## Normalized errors

Provider-independent categories cover:

- provider unavailable
- authentication failure
- temporary rate limit
- hard quota exhausted
- timeout
- invalid model request
- model unavailable
- budget exceeded
- malformed provider response
- unknown or duplicate provider
- provider configuration failure
- execution disabled by phase policy
- transient provider/server failure

HTTP status translation distinguishes authentication, invalid requests, unavailable endpoints or
models, timeouts, temporary throttling, bounded structured hard-quota signals, and transient
server errors. Remote bodies are not retained or returned. Numeric `Retry-After` is bounded by
the retry maximum. Normalized errors do not retain credential-bearing HTTP exceptions or request
objects in their cause/context chains.

## Retry versus fallback

Retry repeats the same provider operation. It is bounded (maximum ten configured attempts), uses
deterministic exponential backoff, honors bounded numeric `Retry-After`, and has injectable sleep
for deterministic tests. Every attempt consumes request budget. Only network/unavailable,
timeout, temporary rate-limit, and transient-server errors retry.

Fallback moves to the next statically eligible provider. It is separately enabled and bounded.
Authentication, invalid request, budget, malformed response, and phase-policy failures do not
fall back. Hard quota falls back only when explicitly allowed. There are no background retries
or unbounded loops.

## Routing precedence

Registry insertion order is stable. Configured priority reorders only known enabled providers;
unlisted providers remain in stable registration order.

Eligibility is evaluated deterministically:

1. establish requested-provider/fallback scope;
2. apply capability, allowlist, denylist, and local/remote policy;
3. resolve the model in order from routing `preferred_model`, an explicit request
   model, the caller's configured stage assignment where declared, the required
   capability assignment, the configured provider default, and the adapter default;
4. require current nonbillable eligibility for that exact model for Campaign D
   hosted providers before health-checking survivors;
5. check exact model availability for every survivor, reusing the same routing pass's
   loopback Ollama health observation when it covers the exact default model; and
6. prefer local survivors when requested and no provider was explicitly selected.

Unknown availability remains eligible for legacy adapters because not all compatible services enumerate models.
Campaign D hosted adapters require exact verified models and available durable capacity.
Known unavailability removes the candidate. Each fallback uses its own default when neither
routing nor request selects a model and it has no matching assignment.

Native team capability classification uses a configured `structured_output`
assignment. Task decomposition and independent critic requests use a configured
`reasoning` assignment. Each applies only when the provider declares that
capability and the operator has configured its assignment. Calls still require
chat, preserve explicit model pins, and keep their existing request budgets and
dispatch fences. A configured model that fails verification or availability checks
does not silently switch to another model on the provider.

Successful router responses record the provider, response model, routed model, locality,
fallback count, attempted providers and normalized failure categories. The
`model_selection_source` identifies which precedence rule chose the routed model. The
possible values are `preferred_model`, `request_model`, `stage_assignment`,
`capability_assignment`, `default_assignment`, and `provider_default`. The router emits
the explanation from its own routing state without copying prompt or response content.

Installed qualification ranking reads one fresh Ollama catalog per provider and compares
all eligible pinned profiles against that snapshot. Missing, duplicate, remote-backed and
invalid entries cannot establish a local digest. Dispatch re-reads the exact selected model
and checks the current pin and qualification.

## Budgets and pricing

`TaskBudget` applies to one router execution and may cap:

- provider requests;
- input tokens;
- output tokens;
- total tokens; and
- estimated cost.

Failed attempts consume request budget. Explicit output requests are checked before the call
where possible. Unknown usage is never treated as zero when a relevant token cap is active.

When a cost cap is active, the exact routed model must have explicit pricing before execution,
and the response must contain complete input/output usage. A returned model alias must have its
own exact price. No fuzzy matching, free defaults, or unknown-cost acceptance occurs. Without a
cost cap, unpriced models and unknown usage may produce an unknown estimate.

Token and dollar accounting is deliberately in memory for one call. Campaign D
free request reservations are persistent and atomic across processes; they do
not replace provider-enforced billing safeguards.

## Secrets and metadata

API keys come only from environment-backed settings and use `SecretStr`. There is no real
default. Provider `repr`, summaries, normalized errors, logs, responses, and routing metadata do
not expose keys.

Metadata rejects secret-bearing keys recursively, including variants of `api_key`,
`authorization`, `token`, `password`, `secret`, and `credential`. Key count, serialized bytes,
and nesting depth are bounded with recursive-container protection. Exception sanitization
redacts bearer tokens and key/value assignments.

Logs contain only safe operational identifiers: task/correlation IDs, provider, model, latency,
normalized category, and attempt number. Prompts, outputs, headers, raw bodies, keys, private
paths, and public tracebacks are excluded.

## Configuration

All providers are disabled by default:

| Variable | Default | Purpose |
| --- | --- | --- |
| `JARVIS_MODEL_EXECUTION_MODE` | `disabled` | Explicit `local_only` or verified `free_only` opt-in |
| `JARVIS_MODEL_VERIFIED_CLOUD_ENABLED` | `false` | Separate owner activation after independent verification; quotas alone cannot enable hosted routing |
| `JARVIS_MODEL_FREE_ALLOWANCES_JSON` | `[]` | Private operator-owned nonbillable evidence; no automatic verification |
| `JARVIS_MODEL_OLLAMA_ENABLED` | `false` | Register Ollama metadata |
| `JARVIS_MODEL_OLLAMA_NAME` | `ollama` | Stable registry name |
| `JARVIS_MODEL_OLLAMA_BASE_URL` | loopback placeholder | Future endpoint |
| `JARVIS_MODEL_OLLAMA_MODEL` | `configure-a-model` | Default model |
| `JARVIS_MODEL_OLLAMA_TIMEOUT_SECONDS` | `30` | Request timeout |
| `JARVIS_MODEL_OLLAMA_CAPABILITIES` | `chat,text_generation` | Honest capabilities |
| `JARVIS_MODEL_OPENAI_COMPATIBLE_ENABLED` | `false` | Register compatible metadata |
| `JARVIS_MODEL_OPENAI_COMPATIBLE_NAME` | `openai-compatible` | Stable registry name |
| `JARVIS_MODEL_OPENAI_COMPATIBLE_BASE_URL` | `https://example.invalid/v1` | Placeholder endpoint |
| `JARVIS_MODEL_OPENAI_COMPATIBLE_API_KEY` | unset | Required secret when enabled |
| `JARVIS_MODEL_OPENAI_COMPATIBLE_MODEL` | `configure-a-model` | Default model |
| `JARVIS_MODEL_OPENAI_COMPATIBLE_TIMEOUT_SECONDS` | `30` | Request timeout |
| `JARVIS_MODEL_OPENAI_COMPATIBLE_CAPABILITIES` | `chat,text_generation` | Honest capabilities |
| `JARVIS_MODEL_OPENAI_COMPATIBLE_HEALTH_STRATEGY` | `models` | `models`, `root`, or `configuration` |
| `JARVIS_MODEL_PROVIDER_PRIORITY` | `ollama,openai-compatible` | Stable priority |
| `JARVIS_MODEL_ALLOW_REMOTE` | `false` | Default remote routing policy |
| `JARVIS_MODEL_PREFER_LOCAL` | `true` | Default local preference |
| `JARVIS_MODEL_RETRY_MAXIMUM_ATTEMPTS` | `2` | Bounded attempts |
| `JARVIS_MODEL_RETRY_INITIAL_BACKOFF_SECONDS` | `0.25` | Initial delay |
| `JARVIS_MODEL_RETRY_MAXIMUM_BACKOFF_SECONDS` | `5` | Delay and `Retry-After` bound |
| `JARVIS_MODEL_DEFAULT_MAXIMUM_REQUESTS` | `2` | Default request cap; must cover retries |
| `JARVIS_MODEL_DEFAULT_MAXIMUM_INPUT_TOKENS` | unset | Optional input cap |
| `JARVIS_MODEL_DEFAULT_MAXIMUM_OUTPUT_TOKENS` | unset | Optional output cap |
| `JARVIS_MODEL_DEFAULT_MAXIMUM_TOTAL_TOKENS` | unset | Optional total cap |
| `JARVIS_MODEL_DEFAULT_MAXIMUM_COST_USD` | unset | Optional cost cap |
| `JARVIS_MODEL_PRICING_JSON` | `{}` | Exact provider-and-model pricing map |

Pricing JSON is strict:

```json
{
  "example-provider": {
    "example-model": {
      "input_per_million_usd": 0.0,
      "output_per_million_usd": 0.0
    }
  }
}
```

This placeholder illustrates schema only. Real local URLs, keys, `.env` contents, passwords, and
developer-specific configuration must not be committed.

## Adding a future provider

1. Implement the provider protocol and `ProviderBase` safe summary.
2. Declare only capabilities mapped through both request and response contracts.
3. Normalize all provider data and typed failures; retain no raw response objects.
4. Put the phase gate before client creation and every network operation.
5. Add disabled-by-default, secret-safe settings and a side-effect-free factory entry.
6. Add only mocked transport tests for success, malformed data, security, health, availability,
   retry, fallback, and budget interaction.
7. Update this document and seek an explicit repository-policy change before enabling traffic.

## Deferred work

Live hosted-account acceptance, streamed responses to callers, vision, persistent
token/dollar accounting, general autonomous scheduling and external gateway
operations remain pending. See `docs/autonomous-worker.md` for the existing local
execution path and [zero-cost AI](zero-cost-ai.md) for gated hosted planning.
