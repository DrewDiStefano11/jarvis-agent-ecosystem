# Hosted provider configuration

## Add a provider

In **Resources → Provider management**, select a provider, enter its API key,
and select **Test & Save**. Cloudflare also accepts a Workers AI Account ID in
the same form. Leave it blank when the token can list exactly one account.
If the account list is unavailable or ambiguous, enter the ID shown in the
Workers AI dashboard. Account discovery does not require broadening a scoped
token when you supply the ID directly. Workers AI read access is needed for
model discovery, and inference and account analytics have separate permissions.

Test & Save reads the documented catalog before storing a credential.
OpenRouter and Kilo can list moving aliases marked with `~`. The catalog
omits these aliases and retains canonical model IDs for qualification.
Kilo can use its optional read-only Profile scope. SambaNova's public catalog
shows model discovery, and Novita validates the key with its read-only
balance endpoint. Catalog or account access does not establish a free route.
On success, it writes the protected profile, catalog observation
and future refresh together. For an existing profile, leave the replacement
key and account fields unchanged to queue catalog discovery with the stored
key. Requests for the same queued or in-flight revision reuse that job.
Re-enter the token to verify a different Workers AI account.
A failed replacement preserves the existing
credential and profile. **Test** queues a new check for a saved revision
without changing its routing configuration. The API scheduler claims work
for the saved revision and resumes interrupted reads after the claim expires.
It refreshes catalogs daily and waits an hour after a rate limit. A rejected
key requires operator action. The dashboard reports confirmed catalogs,
available authentication and quota observations, and the last check time.

Use a saved provider's options menu to replace its key. Key replacement disables the previous route and
clears its current allowance. **Disable provider** stops routing and catalog
refresh. **Remove provider** also revokes the stored credential and removes
the profile from the active list. Its audit trail and benchmark history are
retained. Restore it from **Removed providers** with a new key.

Catalog discovery uses fixed read-only endpoints. **Test & Save** can record
the owner's consent for an exact model and saved key. Retests reuse that
consent while the credential and scope remain valid. Account-dependent billing
requires current nonbillable evidence for the exact key and route before the
worker dispatches. Earlier owner-attested Groq runs remain available in the
inspector. A new Groq run requires a current native receipt for the verified
organization and model.

Qualification can run while production routing is inactive. Every native
qualification requires the host to request `free_only` execution and set
`JARVIS_MODEL_VERIFIED_CLOUD_ENABLED=true`. Typhoon and Cloudflare qualification
also require `JARVIS_NATIVE_QUALIFICATION_ENABLED=true` and a current,
independently verified allowance for the exact account, key and model.

Each qualification authorization expires after five minutes or when the
account evidence expires. The six synthetic checks, including the planner trust-boundary case, use bounded requests and outputs. The worker rechecks the saved revision, operator permission, host
policy, emergency stop and quota before dispatch. The audit log records the
plan, per-case evidence and measured results. An interrupted dispatch is never
replayed automatically. Use `JARVIS_MODEL_QUALIFICATION_ALLOWANCES_JSON` for
current, key-bound screening allowances on Gemini, OpenRouter, Kilo, Typhoon,
Cohere, AIHubMix, AionLabs, Cloudflare or SambaNova. SambaNova screening is limited to an exact
`gpt-oss-120b` Free-plan grant with confirmed absence of a payment method.
AionLabs screening requires a verified no-top-up Free account, an exact
`aion-labs/aion-3.5-mini` scope, and a current free-token allocation.
For Cloudflare, supply a host-approved model allowance and bind the exact
Workers AI Account ID to the saved token. Each inference request checks for
sufficient fresh account neuron telemetry and a complete, authenticated,
empty subscription list. The direct Workers AI endpoint has no AI Gateway
fallback. A missing, stale or contradictory observation blocks Cloudflare
dispatch. Quota observations from a different account or without an account
binding are excluded even when the same token can read both accounts.

The Inspector derives screened roles from passed synthetic checks. An incomplete
screen can provide individual role evidence, while standing routing still
requires a passing suite, the exact saved credential and model, current quota,
and a host allowance. The routing canvas reports the capabilities that satisfy
both the host grant and the screen. Routine catalog or transport failures leave
prior qualification intact. A failed capability screen or a payment-required
response blocks subsequent standing execution under the affected grant.

Cloudflare standing routing additionally requires an explicit host allowance
for the qualified model, with no more than six bounded requests per window.
The standing route also requires a passing screen under that exact allowance.
Earlier provider-documented screens remain available as history.

The **Provider & Quota Inspector** retains measured results after an unsuccessful
retest and displays provider-reported counters separately from documented limits
and local qualification budgets. Gauges show the remaining percentage at the
last observation. Gemini's daily request exhaustion expires at the documented
Pacific midnight reset, or after one hour if a reset cannot be established.
A subsequent successful request supersedes earlier request exhaustion without
establishing the remaining balance. Gemini and Cohere screening grades bare JSON separately from
answer correctness and can rescore archived replies with a single complete
Markdown fence without making another request.

### Quota sources

The inspector distinguishes provider counters, documented limits, estimated
upper bounds based on JARVIS usage, and local qualification budgets. It shows
a percentage only when both a total and a remaining value are available.
Requests, reported tokens, and quota observations are associated with the
saved credential. Estimates can miss usage from other applications and never
grant permission to run inference.

| Provider | Quota coverage |
| --- | --- |
| Groq | Persisted daily request and minute token headers, plus documented limits from the exact account receipt. |
| Gemini | Exact free-project quota violations when the API reports them, plus recorded requests and input/output tokens. Standard keys do not expose the active project limits shown in [AI Studio](https://ai.google.dev/gemini-api/docs/rate-limits). |
| Cohere | Confirmed trial key scopes get the published monthly ceiling and a per-model minute estimate based on local traffic. Use a dashboard snapshot for monthly remaining, since the [trial limits](https://docs.cohere.com/docs/rate-limits) do not establish the key's current period or usage elsewhere. |
| Typhoon | Documented rolling request rates for the [exact supported text models](https://docs.opentyphoon.ai/en/rate-limits/), estimated headroom and observed token consumption. The local daily test budget is separate. |
| AIHubMix | [Live trial policy](https://aihubmix.com/call/free_quota_config), paired gateway headers and provider trial-exhaustion replies. The policy endpoint exposes limits and weights for several tiers. Only the confirmed no-top-up scope supplies a trial estimate. |
| OpenRouter | The [current key](https://openrouter.ai/docs/api_reference/limits) exposes the account's free-model daily requests. |
| SambaNova | Per-minute and per-day request headers on eligible calls. |
| Novita | [Model-specific RPM and TPM limits](https://docs.novita.ai/api-reference/quota-list) for the selected exact model and key. Its cash balance is not a free allowance. |
| Pollinations | The [balance endpoint](https://gen.pollinations.ai/docs/tag/account) exposes Quest credits with account usage permission. A key budget or paid balance does not supply a free quota. |
| Cloudflare | With the exact account already bound to its saved key and [Account Analytics Read](https://developers.cloudflare.com/analytics/graphql-api/getting-started/authentication/api-token-auth/), a metadata check reads Workers AI daily neurons and the published UTC-reset free allocation. |
| Mistral, Hyperbolic, Chutes | Spending limits or balances are distinct from a free inference allowance. A usable free-only counter has not been established for the saved credentials. |
| SiliconFlow | The public [balance API was retired](https://docs.siliconflow.com/en/usercases/how-to-use-magpie-with-siliconflow-apis). |
| NVIDIA NIM, OpenCode, Kilo, AionLabs | Preview caps, console usage exports, shared IP limits, or published plan defaults do not establish an exact account's remaining free allowance. |
| SentioGate | The [FinOps MCP ledger](https://sentiogate.app/docs) exposes the community pool. The provider REST catalog does not expose its remaining balance. |

When an account dashboard has the only actual free allowance, the host can
supply `JARVIS_MODEL_QUOTA_BASELINES_JSON` with the provider name, integration,
credential fingerprint, optional exact model, unit, window, limit, remaining
balance, observation time, and next reset. These snapshots expire at their
recorded reset time and are used only for display. For request and token
limits, JARVIS subtracts its own recorded consumption after the snapshot.
Credit and neuron snapshots retain their original measurement. Do not paste
API keys into this setting.

For ordinary bounded text planning, the owner can list profile names in
`JARVIS_MODEL_AUTO_QUALIFIED_PROVIDERS` and supply current, independently verified
exact-model allowances in the existing `JARVIS_MODEL_FREE_ALLOWANCES_JSON`.
Standing routing supports Groq, Google Gemini and OpenRouter. It requires
`free_only` execution and `JARVIS_MODEL_VERIFIED_CLOUD_ENABLED=true`. OpenRouter
also requires the owner to independently verify that upstream keys are disabled
and set `JARVIS_MODEL_QUALIFIED_OPENROUTER_BYOK_DISABLED=true`.
JARVIS activates each covered model after a passing screen on the same key and
profile revision. Credential changes, removal, emergency stop, expired evidence
and exhausted quota make the route unavailable. Groq production still requires
the independently verified native receipt for its canonical account.

Autonomous planning and coding are separate from that bounded text route. A
standing grant may include `structured_output`, but the route stays ineligible
for those roles unless the grant names the required capabilities and the current
screen measured both the matching role and structured output. Chat success,
an isolated benchmark or a manual allowance cannot qualify either role.
Scheduled remote planning additionally requires an explicit
`remote_planner_provider`, exact namespaced `remote_planner_model`,
`remote_planner_binding_sha256` and `remote_context_authorized=true` on the
improvement schedule policy. Standing cloud coding requires
`remote_coding_bindings` on the signed standing scope plus
`JARVIS_DEVELOPMENT_PROVIDER=verified` and the exact hosted provider and model.
Both remain disabled until those pins match current nonbillable evidence.

On an already active verified native route, **Test** can also run the existing
single synthetic planning check. Hosted Resources uses its existing approved
exact screening plans.

Gemini uses the [native model listing](https://ai.google.dev/api/models)
with the API key in the request header. Gemini and [Cohere](https://docs.cohere.com/v2/reference/list-models)
use their documented cursors with a bounded page count. SambaNova, NVIDIA
NIM, Kilo, Typhoon, AIHubMix, AionLabs, SentioGate, Pollinations and Chutes
appear in the standard catalog picker. Public model listings for these
integrations establish discovery only. Pollinations also provides a
[read-only key-scoped usage endpoint](https://gen.pollinations.ai/docs/tag/account).

## Public candidate evidence — December 3, 2026

This is public documentation research, not verified account allowance or activation
authority. No provider calls, account access, subscriptions or credit consumption
were used. Existing fixed adapters cover Ollama, Groq, Gemini, OpenRouter and
Cloudflare; a new adapter is not required merely to list another candidate.

| Candidate | Public evidence | Required decision before activation |
| --- | --- | --- |
| Ollama local | [FAQ](https://docs.ollama.com/faq): local prompts remain local; `OLLAMA_NO_CLOUD=1` disables cloud features after restart. Context depends on installed model and configuration. | Accept exact local model/license, installed identity, available RAM/VRAM and measured quality/latency on the permanent host. |
| Groq | [Limits](https://console.groq.com/docs/rate-limits): Free plan and model-specific RPM/RPD/TPM/TPD. Public GPT-OSS 120B/20B examples currently list 30 RPM, 1,000 RPD, 8,000 TPM and 200,000 TPD. Organization-specific console limits prevail. | Existing native one-request bootstrap, current account/key/model evidence and four independent durable quota windows remain mandatory. |
| Gemini | [Pricing](https://ai.google.dev/gemini-api/docs/pricing) offers selected free models; free-tier content may be used to improve products. [Rate limits](https://ai.google.dev/gemini-api/docs/rate-limits) vary by project/model and must be read in AI Studio. | Verify exact eligible model, project limits, privacy consent and no automatic paid use. Account acceptance composition remains incomplete. |
| OpenRouter | [Free variants](https://openrouter.ai/collections/free-models): `:free` variants currently allow 20 RPM and 50 RPD without qualifying credit purchases; failed attempts count. Higher public allowances requiring purchased credits are excluded. | Pin the exact approved model and provider route; verify account privacy, quotas and billing restrictions. Random free routing does not grant authority. |
| Cloudflare Workers AI | [Pricing](https://developers.cloudflare.com/workers-ai/platform/pricing/): Free allowance of 10,000 neurons/day, resetting at 00:00 UTC. Paid accounts can bill excess; some models require paid billing or prepaid credits. | Verify Free account and exact free-eligible model, conservative neuron accounting and refusal at exhaustion. |
| Cerebras | [Official FAQ](https://inference-docs.cerebras.ai/support/rate-limits) says no permanently free tier; trial credits require a verified payment method and expire. | Excluded under the no-credit-consumption rule. Do not add an adapter for trial use. |
| Hugging Face Inference Providers | [Pricing](https://huggingface.co/docs/inference-providers/main/pricing) currently lists no monthly inference credits for Free users. Free CPU Spaces are a separate product. | Excluded as a new zero-cost hosted inference candidate; do not infer entitlement from a free account. |
| GitHub Models | [Official documentation](https://docs.github.com/en/github-models) states retirement on July 30, 2026, including inference and catalog access. | Unavailable; do not implement a retired integration or substitute paid product authority. |

Public limits can change and do not establish current remaining quota. For all
hosted models, account access, monthly restrictions, context/output allowance,
structured-output reliability, coding/reasoning success, latency and availability
remain unverified or unmeasured here. Leave performance metrics unknown until
actual authorized acceptance. Do not convert provider benchmarks into Jarvis results.

Privacy also requires exact-route review: [Groq data policy](https://console.groq.com/docs/your-data),
[OpenRouter collection/provider settings](https://openrouter.ai/docs/guides/privacy/data-collection)
and [Cloudflare data usage](https://developers.cloudflare.com/workers-ai/platform/data-usage/)
describe differing defaults and feature/legal exceptions. Public research never
replaces the native nonbillable evidence, task privacy requirements or separate
owner activation approval described below. All external inference remains disabled.

## Configure a disabled profile

Open **AI providers** in the local dashboard. Choose **Configure and select model
operator** to create or reuse a narrowly scoped configuration identity. Existing
denials and inactive identities remain in force. Select the planning worker again
in Planning when operating tasks; the configuration identity has no runtime or
workspace-tool authority.

Groq is the selected first hosted acceptance target. Add an exact model, provider
priority and optional implemented text-category assignments. Enter the API key
only in the local password field, never in chat. Windows DPAPI protects stored key
bytes for the current Windows user; plaintext persistence is unavailable on other
platforms. A blank password preserves the current key. The remove checkbox clears
it. Keys clear from the form on submission and never enter shared state, browser
storage, response views, audit or outbox events.
The operator view exposes only the credential's SHA-256 fingerprint to bind
independently verified evidence without reopening or copying the secret key.

Saving a profile makes no provider request. **Check Groq model access** and
**Check Google Gemini model access** each make one authenticated GET to the matching
provider's official model catalog. The result shows catalog access, discovered
model IDs and whether the exact configured model was listed. Inference and
nonbillable eligibility require separate verification. An interrupted check
requires a new operator request. The dashboard displays only normalized status
and validated model IDs.
[Groq model catalog](https://console.groq.com/docs/api-reference#models)
[Gemini model catalog](https://ai.google.dev/gemini-api/docs/openai#list-models)

Before enabling a profile, attach current independently verified account/model
allowance JSON matching `FreeAllowance` in OpenAPI. Account IDs, exact models,
capabilities, credential fingerprint and evidence references must
correspond to the actual account. Public pricing pages, an API key, available quota
or a free label alone are insufficient. The account must prohibit billing, credit
consumption, automatic recharge and paid fallback. Reattach current evidence for
each enabled change. Never put API keys in the evidence file.

For Groq only, `window_start`, `resets_at` and `remaining_requests` may all be
omitted or null: account evidence does not establish remaining quota. Supplying
only part of this trio is rejected. The native accepted-response ledger is still
mandatory before enablement. Other integrations still require all three verified
quota observations. Do not derive an account's window start from a public limit.

Separate owner approval is still required before setting
`JARVIS_MODEL_EXECUTION_MODE=free_only` and
`JARVIS_MODEL_VERIFIED_CLOUD_ENABLED=true`. A saved profile or completed acceptance
does not grant that approval. This cloud-only acceptance session keeps Ollama
disabled on this machine; existing local and hybrid support remains available. Restart
API/worker/supervisor after configuration changes; saved keys and verified evidence
load from the native database, without exporting keys to environment variables.
Changed/disabled profiles immediately fence older provider instances. Explicit
task/development model choices take precedence over category defaults. Source/tool
permissions and exact development admission remain independently required.

The full aggregate startup Settings contract is checked before each save. Profile
names cannot shadow local or subscription integrations; account rotation and
overlarge combined priority/evidence configurations are rejected atomically.
Backups retain encrypted credential bytes; restoring under another Windows user
does not make those credentials usable. Migration downgrade refuses to discard a
populated profile store.

The dashboard does not yet change the global execution mode/activation flags.
**Check OpenRouter model access** uses the current key endpoint for authentication
and provider-reported cumulative key usage in USD. It then looks up the exact
configured model by author and slug. A successful key response can coexist
with an unavailable, missing or rate-limited model response. When the current
key response includes a consistent free-model daily counter, Resources shows
the reported remaining requests and daily limit with the observation time.
The counter follows the UTC day and can change outside Resources. The metadata
audit retains the bounded counts and time. The observation grants no inference
authority. Verify billing and upstream key settings separately before approving
a request. The Cloudflare catalog check remains unavailable.
[OpenRouter rate limits](https://openrouter.ai/docs/api_reference/limits)
[OpenRouter current key](https://openrouter.ai/docs/api/api-reference/api-keys/get-current-key)
[OpenRouter model lookup](https://openrouter.ai/docs/api/api-reference/models/get-model) No live
provider acceptance, generated-code containment or 24/7 production readiness is
claimed by this setup feature.

## Groq first-request bootstrap

Use `openai/gpt-oss-120b` for the first model. Save its protected credential with
the profile disabled and the allowance upload empty. The separate **One-request
Groq acceptance** form accepts `GroqAccountEvidence`, whose exact JSON schema is
published in OpenAPI. It requires the canonical account ID, exact model, stored-key
fingerprint and confirmed key/account association; `plan: "Free"`; explicit
nonbillable/billing/credit/recharge flags; independent `rpm`, `rpd`, `tpm`, `tpd`
limits; timezone-aware `verified_at`/`valid_until`; and evidence references/digest.
Verification must be no older than fifteen minutes at each authorization fence. Do not supply guessed
remaining counts or reset times. Public rate limits do not establish the account's
Free plan or the saved key's association with it.

Preparation makes no provider request and grants no inference permission. Review
the exact fixed payload, endpoint, source policy digest, profile revision, request
limit, token reservation and five-minute plan expiry. Explicit approval of that
plan hash grants only one scoped request: POST to Groq's fixed chat-completions
endpoint, strict JSON `{"ok":true}`, at most 512 completion tokens, no tools, no
fallback, $0 paid ceiling. The disabled profile, cloud flag, worker state and
startup registration are unchanged. An atomic native dispatch intent precedes
HTTP; concurrent calls, replay, revocation and uncertain outcomes cannot send a
second request. An uncertain/failed result requires operator review.

A successful response initializes RPD/TPM tracking only from valid provider
response headers. Its first observed counts and reset times are visible in the
recorded result; neither unused RPM nor unused TPD is inferred. RPM/RPD/TPM/TPD
are enforced independently against durable application reservations; Groq remains
authoritative for usage from other clients. Missing/malformed/older headers,
uncertainty, clock rollback and conflicting native history fail closed. Concurrent
429 responses preserve the longest active Retry-After deadline, and Groq requests
are never transparently retried. Ordinary calls reserve conservative UTF-8 input
and framing bounds plus bounded completion tokens (default 512); known unused
tokens can be refunded without exceeding the latest applicable header snapshot.

Groq profile enablement additionally requires current native capacity and current
nonbillable account evidence. The legacy `FreeAllowance` upload does not bypass
the native ledger. Its old single quota-window expiry cannot refill or replace
the four-limit ledger. Global activation and each task's native runtime/workspace
permissions remain separately required. No live acceptance is claimed by
intercepted tests. Older valid profile/quota projections cannot roll back their
append-only native proof history, and emergency stop is rechecked before dispatch.

Official Groq references: [model catalog](https://console.groq.com/docs/api-reference#models),
[billing](https://console.groq.com/docs/billing-faqs), and
[organization rate limits](https://console.groq.com/docs/rate-limits).

## Local and hybrid planning

Local-only execution and the existing Ollama integrations remain supported.
Approved cloud planning requires `free_only`, explicit verified-cloud activation,
current nonbillable account evidence, and each provider's native admission checks.
When both are available, `JARVIS_MODEL_PREFER_LOCAL=true` keeps local preference;
explicit provider/model choices retain precedence. Planning stages do not add
automatic cross-provider fallback. In router calls explicitly allowing quota
fallback, a profile found ineligible at the dispatch recheck does not consume
a fallback attempt. The request budget and provider policy still govern the
next eligible candidate. Code generation keeps its separately selected
local or verified provider and exact native development approval; a mixed registry
does not turn a local development router into a cloud router.

### Public availability checked December 11, 2026

Public documentation helps identify candidates. Enablement requires current
account and exact-model evidence under the existing policy.

- OpenRouter lists fixed `:free` variants that require no credit purchase.
  Its Free plan lists 50 requests per day and the free variants have a 20 RPM
  cap. Evaluate a verified fixed model using the existing adapter.
  [OpenRouter free model policy](https://openrouter.ai/collections/free-models)
- Cloudflare Workers Free includes 10,000 Neurons per day. Its current pricing
  page lists models that require a paid billing method. Compare the exact model
  and account plan before considering the existing adapter.
  [Workers AI pricing](https://developers.cloudflare.com/workers-ai/platform/pricing/)
- GitHub retired the Models inference API in July 2026. Hugging Face's current
  Inference Providers table lists zero included credit for Free users. Cerebras
  lists a one-time introductory credit on a pay-as-you-go service. These
  options do not provide a continuing nonbillable account allowance.
  [GitHub Models](https://docs.github.com/en/github-models)
  [Hugging Face pricing](https://huggingface.co/docs/inference-providers/en/pricing)
  [Cerebras pricing](https://www.cerebras.ai/pricing)

On the permanent host, compare installed models first. If additional local
candidates are needed, the Ollama catalog lists 4B variants of Qwen3 and Gemma 3.
Compare exact installed variants using the same benchmark cases, then measure
latency, memory and workload throughput on the host before assigning roles.
[Qwen3 catalog](https://ollama.com/library/qwen3)
[Gemma 3 catalog](https://ollama.com/library/gemma3)

Team selection, decomposition, specialist execution and independent review share
this routing policy. Cloud-capable dispatches recheck current native authority
after awaited provider selection. Planning dispatch intents enter the native audit
and transactional outbox before the call. Concurrent/interrupted copies of the
same planning request cannot issue it again; a lost result requires reconciliation.
Known invalid decomposition output permits at most one bounded repair request.

`JARVIS_DECOMPOSITION_MAXIMUM_OUTPUT_TOKENS` retains the existing 4096-token default
and accepts 128–4096. An operator may explicitly lower it (for example 512) for a
small bounded cloud task without changing local defaults. Input/context plus this
completion reservation must still fit all four Groq limits; reducing a completion
cap does not create available quota. No setting here activates inference or startup.


## Hosted integrations in Resources

The authorized profile response includes `integrations`, the server catalog used
by the live Resources form. The form accepts a credential before an exact model
is selected. A saved integration is immutable so a stored credential cannot be
sent to a different provider by editing its profile. To replace a key, enter
the new one on the existing profile. To remove it, select Remove stored
credential and save. Removal disables the profile. Existing audit records and
the original DPAPI store remain in place. An installation using a different
database or Windows protection context has its own credential state.

| Provider | Credential management | Model and connection checks | Inference code |
| --- | --- | --- | --- |
| Groq | DPAPI | Credentialed catalog | Existing, exact Groq acceptance and capacity gates |
| Google Gemini | DPAPI | Credentialed catalog | Existing, evidence and activation gated |
| OpenRouter | DPAPI | Key authentication and exact model | Existing, evidence and activation gated |
| Mistral | DPAPI | Authenticated catalog | Unavailable |
| NVIDIA NIM | DPAPI | Public NVIDIA Build catalog | Unavailable |
| SambaNova | DPAPI | Credentialed catalog | Unavailable |
| Cohere | DPAPI | Authenticated chat model catalog, first page | Manual tests with a verified trial or evaluation key |
| Kilo | DPAPI | Public catalog | Manual tests of exact free variants through authenticated Resources |
| OpenCode | DPAPI | Public catalog | Unavailable |
| Novita AI | DPAPI | Authenticated catalog | Unavailable |
| Hyperbolic | DPAPI | Authenticated catalog | Unavailable |
| Chutes | DPAPI | Public catalog | Unavailable |
| AionLabs | DPAPI | Public catalog | Unavailable |
| Typhoon | DPAPI | Public model catalog | Manual tests on the documented free text endpoint |
| SiliconFlow | DPAPI | Authenticated international chat model catalog | Unavailable |
| AIHubMix | DPAPI | Public catalog | Manual tests against its bounded no-top-up trial |
| Pollinations | DPAPI | Public catalog | Unavailable |
| Sentio Gate | DPAPI | Credentialed catalog | Unavailable |

Cloudflare and local Ollama retain their existing configuration paths. Public
catalog requests omit the saved credential. The catalog adapter uses bounded
GETs to fixed endpoints and never follows redirects. A credentialed catalog
reflects use of a key on the request. A successful response establishes
authentication only for an endpoint documented to require a key. Model discovery
and authentication confer no inference permission or zero-cost eligibility.
The existing allowance contract excludes the added integrations, so setting
`enabled` cannot activate one through a fabricated or mismatched grant.

Catalog contracts reviewed against [Mistral](https://docs.mistral.ai/api/endpoint/models),
[SambaNova](https://docs-prod.sambanova.ai/docs/api-reference/endpoints/model-list),
[Cohere](https://docs.cohere.com/reference/list-models),
[Kilo](https://kilo.ai/docs/gateway/api-reference),
[OpenCode](https://opencode.ai/docs/console/api/models),
[Chutes](https://chutes.ai/terms/),
[Novita AI](https://docs.novita.ai/api-reference/model-apis-llm-list-models),
[SiliconFlow International](https://docs.siliconflow.com/en/api-reference/models/get-model-list),
[AIHubMix public catalog](https://skills.aihubmix.com/en/s/aihubmixApi/),
[Hyperbolic](https://www.hyperbolic.ai/docs/inference/text-apis#list-models),
[NVIDIA Build](https://docs.nvidia.com/nemo-helix/latest/documentation/models-and-inference),
[Typhoon public model catalog](https://api.opentyphoon.ai/v1/models),
[Aion Labs](https://api.aionlabs.ai/docs/api-reference/),
[Pollinations](https://gen.pollinations.ai/docs) and
[SentioGate](https://sentiogate.app/guides/opencode-claude-code-llm-router-sentiogate).


## Persistent hosted Resources storage

The authenticated Resources deployment can use an existing persistent volume.
Set `JARVIS_RESOURCES_STATE_DIRECTORY` to a dedicated absolute directory on
that volume and supply a separate 256-bit hex value through the deployment
secret `JARVIS_RESOURCES_STORAGE_KEY`. The isolated `resources.db` database
retains encrypted provider credentials and quota state. Keep the storage key
stable across restarts and separate from the operator sign-in token. Configure
both settings together. With neither setting, the existing temporary mode
uses a process key that expires after eight hours.

The deployment requires a dedicated volume and the same authenticated HTTPS
ingress. Existing host and native JARVIS databases belong outside that volume.
Switching the storage key makes credentials encrypted under the previous key
unavailable. Provider keys can still be replaced or deleted through Resources.
Manual testing becomes available for a repaired profile while unrelated
credentials still need replacement. The selected credential must be readable,
and the prompt and response are checked against readable saved credentials.

For OpenRouter, save the profile with an empty exact model and run the metadata
check to browse bounded text-model candidates ending in `:free`. Once a model
is selected the check verifies that exact identifier. The [OpenRouter catalog API](https://openrouter.ai/docs/api/api-reference/models/get-models)
provides discovery. Account-specific zero-cost eligibility and quota evidence
are required separately.

Resources rejects a newly entered or readable stored API key in profile
metadata, including edits that leave the API key field blank. Enter or replace
the key in its dedicated credential field.


## Manual inference compatibility

The Resources catalog accepts credentials for the 18 providers below. Each
enabled manual path still requires current account and exact-model evidence
and separate one-use approval. Compatibility was checked against provider
documentation on 2026-12-18. Protocol compatibility is independent of
billing eligibility. No live credentials or provider inference were used
to verify the batch.

| Provider | API family and authentication | Manual inference and billing boundary |
| --- | --- | --- |
| Groq | OpenAI Chat Completions, bearer | Existing manual path, current native acceptance and rate-window evidence required. |
| Google Gemini | Gemini OpenAI compatibility, bearer | Existing manual path on the compatibility endpoint, exact model and verified free account required. |
| OpenRouter | OpenAI Chat Completions, bearer | Existing manual path for exact `:free` IDs, upstream keys disabled and zero-price routing enforced. |
| Kilo | OpenAI Chat Completions, bearer | Existing manual path for exact `:free` IDs, upstream billing disabled. |
| Typhoon | [OpenAI Chat Completions, bearer](https://docs.opentyphoon.ai/en/api-reference/) | Added for the two [free research text models](https://docs.opentyphoon.ai/en/models/). Excludes the paid partner API, OCR and ASR. |
| Cohere | [OpenAI compatibility API, bearer](https://docs.cohere.com/docs/compatibility-api) | Added with [free trial or evaluation key](https://docs.cohere.com/v2/docs/rate-limits) evidence. The native v2 chat protocol is different. The compatibility endpoint avoids a dedicated wire adapter. |
| AIHubMix | [OpenAI Chat Completions, bearer](https://docs.aihubmix.com/en/quick-start) | Added for exact `-free` IDs on the [no-top-up trial](https://aihubmix.com/models/free). Shared lifetime quota is weighted. Key-level model mapping and fallbacks must be disabled. |
| NVIDIA NIM | [OpenAI-compatible hosted endpoint, bearer](https://docs.nvidia.com/nemo/microservices/25.10.0/design-synthetic-data-from-scratch-or-seeds/configure-models.html) | Catalog only. [Build evaluation can consume credits](https://docs.nvidia.com/learning/physical-ai/getting-started-with-isaac-sim/latest/generating-synthetic-data-for-perception-in-isaac-sim/O7-captioning-frames-with-a-vlm.html). A credit-independent hosted text entitlement is unverified. |
| SambaNova | OpenAI-compatible API, bearer | Catalog only. The [current Free plan](https://cloud.sambanova.ai/plans) directs users to purchase credits before sending requests. |
| Mistral | [OpenAI compatibility API](https://docs.mistral.ai/inference/conversations/chat-completion), bearer | Catalog only. [Free mode excludes model API usage](https://docs.mistral.ai/admin/billing-usage/usage-limits/). |
| SiliconFlow | OpenAI-compatible international API, bearer | Catalog only. The [international pricing page](https://www.siliconflow.com/pricing) describes usage-based billing and introductory credits. A credit-independent text allowance on the configured endpoint remains unverified. |
| Novita | OpenAI-compatible LLM API, bearer | Catalog only. [LLM pricing](https://novita.ai/pricing) is usage-based. Trial credits and sandbox allowances do not establish credit-independent text inference. |
| Chutes | [OpenAI-compatible model endpoint, bearer](https://chutes.ai/docs/api-reference/overview/) | Catalog only. [Current inference pricing](https://chutes.ai/pricing/) requires prepaid balance for metered models. Legacy allowances remain unverified. |
| Hyperbolic | OpenAI-compatible inference, bearer | Catalog only. [Current inference pricing](https://www.hyperbolic.ai/inference) is metered per token. |
| OpenCode | [Multiple protocol endpoints](https://opencode.ai/docs/console/harnesses), bearer | Catalog only. [Free chat is restricted to the OpenCode client](https://opencode.ai/docs/console/api/inference). |
| Pollinations | [OpenAI Chat Completions, bearer secret key](https://gen.pollinations.ai/docs/tag/text/POST/v1/chat/completions) | Catalog only. [Free models depend on eligible balance](https://gen.pollinations.ai/docs/tag/models) and [required safety checks can charge](https://gen.pollinations.ai/docs/tag/safety). Needs a provider-specific admission check that prevents all charge paths for the exact model and key. |
| Sentio Gate | [OpenAI-compatible gateway, bearer](https://sentiogate.app/faq) | Catalog only. The documented free community path uses `auto` with variable model identity. Exact named access uses upstream keys and can incur upstream billing. |
| AionLabs | [OpenAI Chat Completions, bearer](https://www.aionlabs.ai/docs/) | Catalog only. The [free plan uses a daily credit allowance](https://www.aionlabs.ai/pricing/). The current no-credit-consumption gate excludes it. |

The batch reuses OpenAI Chat Completions for Typhoon, Cohere, and AIHubMix.
Standardized screening uses the same seven isolated provider adapters. Its
six-request plan requires enough verified remaining quota for the entire run,
including each model's AIHubMix request weight. The native activation allowlist
remains independent. Pollinations and Sentio Gate share JSON formats
with the adapter, but require different checks before any inference request
can satisfy Resources' zero-cost and exact-model rules.

### Manual test history and benchmark comparison

After an approved manual test, the Resources page displays the response in the
current session. **Load manual tests** reads the most recent 50 runs belonging
to the signed-in operator. The application database retains the provider and
exact model, status, timestamps, latency, reported token use, and error category
across restarts. Prompt and response text, keys, and approval signatures are
excluded from the history. An interrupted request retains its consumed approval.
Refresh the history to see its final state. **Export manual tests JSON** saves
the loaded measurements as a versioned evidence file. On an isolated lab with
temporary storage, save this file before the instance is replaced. The export
contains run summaries and measurements only, with no credentials, request
body, approval, or response text.

Gemini model discovery reports bare chat model IDs even when Google's catalog
returns resource names prefixed with `models/`. This comparison applies to
metadata only. The approved request and response identity checks continue to
use the exact configured model.

In **Live benchmark approval**, shortlist up to four saved provider/model profiles.
Prepare and approve each model's run separately using its own current account evidence.
Some accounts have enough quota for a single request but too little for the six-request suite.
In **Live benchmark history**, select up to four saved runs to compare quality,
per-task scores, response times, and reported token use. Runs must share the
same dataset and scoring versions for side-by-side comparison. Each new live
benchmark requires its own exact zero-cost approval.

For integrations using the shared request ledger, Resources checks that its
durable balance can cover the remaining cases before each dispatch. If the
ledger has fewer units than the remaining cases require, the run records a
quota failure and sends no further requests. This includes weighted trial
requests. Earlier manual tests and screening attempts debit the same ledger.
Groq continues to enforce its native request and token windows per dispatch.

Live benchmark history displays the recorded reason for invalid response
formats. Markdown-fenced answers still fail the strict JSON checks, even when
the JSON inside the fence would pass. The diagnostic text does not alter
scores, version identifiers, or earlier records.

Resources records each scored live benchmark case before dispatching the next.
If the run ends early, the existing history entry retains completed cases under
a partial result without an overall score. A run that ends before any case is
recorded appears as interrupted. Neither state can replay the spent approval.

For `gemini-3.5-flash-lite`, the optional two-case structured JSON diagnostic
repeats the original coding and debugging prompts with a fixed response schema.
The diagnostic has its own dataset version and requires separate approval.
The same strict parser and private checks score the returned answers. Its
results appear in live history and carry no qualification or routing authority.
[Gemini structured output](https://aistudio.google.com/docs/openai#structured-output)

For `openai/gpt-oss-120b`, the optional one-case low-reasoning diagnostic
repeats the quota calculation with `reasoning_effort` set to `low`. It keeps
the same prompt, 256-token cap and scoring checks. It requires an initialized
Groq quota ledger and its own exact approval. The result remains separate from
the six-case screening used in role rankings.
[Groq reasoning settings](https://console.groq.com/docs/reasoning)

See the [December 19 remote provider verification](provider-verification-20261219.md)
for public catalog checks, account-specific blockers and bounded live model evidence.


### Public candidate discovery

Use the isolated API development environment to collect exact-ID candidate
observations from the public Kilo and OpenRouter model catalogs.

```powershell
python -m app.model_qualification.public_catalog |
    Set-Content -Encoding utf8 .local/catalog-current.json
python -m app.model_qualification.public_catalog --previous .local/catalog-current.json |
    Set-Content -Encoding utf8 .local/catalog-next.json
```

Create the ignored `.local` directory before saving a snapshot. The command
makes one bounded catalog GET per provider and emits a timestamped JSON report
with exact model IDs and advertised context and parameter metadata. Candidates
require a canonical-shaped `:free` ID and explicit zero prices for input and
output tokens and every other reported price. Provider aliases that cannot be
pinned and models declared without text support are filtered out. A catalog
claim is preliminary evidence for candidate selection. Current account
eligibility, quotas, model identity at inference, and qualification still
require independent verification.

For repeat observations, supply a saved snapshot with a successful result
from the same provider endpoint. A successful comparison identifies new
candidates, candidates that no longer match the filter, and changes in
advertised metadata. A candidate can disappear from the result because it was
delisted or because its price or metadata changed. Keep the latest successful
baseline for each provider. Repeat `--previous` in newest-first order when
providers last succeeded in different snapshots. Each provider uses the first
successful snapshot from its current endpoint. Invalid catalogs and unavailable
endpoints produce no removal signal when compared. The command consumes no credentials,
sends no inference requests and creates no scheduling or routing records.

[Kilo catalog documentation](https://kilo.ai/docs/gateway/models-and-providers)
and [OpenRouter catalog documentation](https://openrouter.ai/docs/api/api-reference/models/list-all-models-and-their-properties).

### Model inspection preferences and measurements

Expand a saved provider to inspect model identifiers from configuration, the
saved catalog, or the operator's manual test history. Native operators can
favorite models, put favorites first, and resume the last inspected model in
the same browser. Favorites and inspection preferences are scoped by local
operator, provider profile name, and integration. Hosted Resources offers
session-local inspection. The controls perform no provider requests and do
not change assigned roles, activation, routing or fallback policy.

The details view matches manual measurements on provider, integration and
exact model identifier. It separates completed, failed, interrupted and
running records and shows the five latest matching records from the existing
bounded history. Median successful-request latency excludes failed attempts and
missing measurements. The 95th percentile uses the nearest-rank method and is
shown with at least 20 successful measurements. Reported output tokens per
second divides reported output by summed request elapsed time over successful
tests with exact token usage and positive latency. Catalog presence describes
the last saved observation for the current profile revision. The routing
inspector displays manual mean latency separately from any exact-model
qualification or inference summary.
