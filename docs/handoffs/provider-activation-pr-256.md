# PR #256 provider acceptance

## Prepare the host

Use the exact reviewed candidate after integration and follow the permanent-host
session's release process. Keep verified cloud execution disabled during release
validation. Start with the local Ollama route and confirm local planning, restart
recovery and emergency stop.

Use a dedicated provider account or project whose billing controls reject usage
beyond its free entitlement. Check the exact account ID, credential fingerprint,
model, available quota, billing, recharge and credit settings against provider
records. Store account evidence privately with its observation time, expiry and
quota reset. The API key stays in protected provider storage. A public catalog,
successful authentication and synthetic-test consent are insufficient evidence.

Set `JARVIS_MODEL_EXECUTION_MODE=free_only` and
`JARVIS_MODEL_VERIFIED_CLOUD_ENABLED=true` only after owner activation approval
and the account checks above. For screening-only providers use
`JARVIS_MODEL_QUALIFICATION_ALLOWANCES_JSON` with the exact verified allowance.
Typhoon and Workers AI screening additionally require
`JARVIS_NATIVE_QUALIFICATION_ENABLED=true`. For standing routes, use
`JARVIS_MODEL_FREE_ALLOWANCES_JSON` and list the exact saved profile names in
`JARVIS_MODEL_AUTO_QUALIFIED_PROVIDERS`. OpenRouter requires
`JARVIS_MODEL_QUALIFIED_OPENROUTER_BYOK_DISABLED=true` and verification that the
workspace has no upstream provider keys. Retain local fallback. See the
[provider configuration guide](../provider-configuration.md) and
[Campaign D activation runbook](../campaign-d-activation.md).

## Provider matrix

| Provider | Discovery and authentication in JARVIS | Evidence and quota | Qualification and routing |
| --- | --- | --- | --- |
| Groq | Bearer, OpenAI-compatible `/openai/v1/models` and chat | Independent receipt for the exact organization, key and model. Durable request and token counters from the four provider rate-limit dimensions. | Native five-case screen and standing route for the supported exact `openai/gpt-oss-120b`. Owner-only historical receipts grant no authority. |
| Gemini | Google API key, cursor-paginated Gemini `/v1beta/models`, compatible chat | Verify the exact free project and billing status independently. Project rate limits and reported exhaustion are observations. Daily request quota resets at midnight Pacific. | Explicit allowance, five-case screen and standing routing. Reverify billing and model before activation and whenever project configuration changes. |
| OpenRouter | Bearer, `/api/v1/key`, `/models` and exact `/model/{id}` lookup, compatible chat | Verify account and BYOK settings independently. Daily free request counters are available when reported by the key endpoint. | Exact canonical free model, zero-price dispatch constraints, explicit allowance and standing qualification. |
| Cloudflare Workers AI | Bearer token, account-bound model search with bounded pagination and direct compatible chat | Verify exact Workers Free account, exact model and no gateway credits. Fresh GraphQL daily neuron balance and an authenticated complete empty subscription list are required before each request. | Explicit qualification allowance. Standing requires a separate host-authorized route under which the exact model was screened. Five requests per configured standing window at most. |
| Typhoon | Public research `/v1/models`, bearer compatible research chat | Public catalogs and documented request limits are informational. Verify the exact research account, key and model and that charges are disabled. | Explicit screening allowance for a supported research model. Keep standing routes disabled. |
| Cohere | Bearer model catalog with cursor pagination, compatible chat for the allowed model | Verify current trial billing and quota independently. Response counters and known trial limits are informational. | Scoped qualification with an explicit supported allowance. Keep standing disabled. |
| Kilo | Public gateway `/api/v1/models`, optional authenticated Profile check, compatible chat | Exact free variant and independently demonstrated absence of external billing. Reject auto aliases. | Scoped qualification only with matching evidence. Keep standing disabled. |
| AIHubMix | Public `/api/v1/models`, compatible chat | Trial and gateway counters may be visible. Verify exact trial account, model, and no fallback or top-up. | Scoped qualification only with matching evidence. Keep standing disabled. |
| AionLabs and SambaNova | Public `/v1/models`, compatible chat | Explicit, exact free-account evidence. AionLabs also requires available free tokens. SambaNova requires absence of a payment method. | Scoped qualification only with matching evidence. Keep standing disabled. |
| Mistral, SiliconFlow, Hyperbolic | Credentialed model reads, canonical model IDs | Mistral spending-limit reason and catalog authentication are metadata. Current nonbillable inference is unverified. | Keep inference disabled. |
| Novita, Pollinations, OpenCode, NVIDIA NIM, Chutes, SentioGate | Public catalogs. Key validation where the provider exposes a supported read-only endpoint. | Some balance or limit data are informational. Current nonbillable inference is unverified. | Keep inference disabled. |

Endpoint and policy references
[Cloudflare Workers AI pricing](https://developers.cloudflare.com/workers-ai/platform/pricing/),
[Cloudflare account subscriptions](https://developers.cloudflare.com/api/accounts/subscriptions/methods/get/),
[Gemini quotas](https://ai.google.dev/gemini-api/docs/rate-limits),
[OpenRouter limits](https://openrouter.ai/docs/api_reference/limits),
[OpenRouter BYOK](https://openrouter.ai/docs/guides/overview/auth/byok),
and [Typhoon research API](https://docs.opentyphoon.ai/en/faq/).


## Dispatch paths reviewed

| Path | Admission and repeat checks |
| --- | --- |
| Credential and catalog discovery | Fixed metadata endpoints, saved revision and operator permissions. Cloudflare's GraphQL POST is an account analytics read. Discovery grants no inference authority. |
| Saved-provider qualification and retesting | Persisted test intent and claim, operator permission, host flags, emergency stop, current allowance, exact key and model, durable quota reservations and per-case dispatch checks. A test interrupted after admission stays uncertain. |
| Groq one-request acceptance | Independent account evidence, exact approved request and actor, isolated operation, host activation and durable admission before transport. |
| Isolated Resources planning, coding and benchmark tests | Separate host activation, current account evidence and exact short-lived approved request. Quota and saved profile are checked again for each dispatch. |
| Standing and enabled production routes | Retain the current route, profile, credential binding and account evidence. Standing routes require exact qualification. Cloudflare rechecks billing and account headroom in the common adapter for production and evaluation. OpenRouter sends zero-price limits and disables upstream fallback. |
| Production planning, coding and fallback | Reuses verified provider adapters and route checks. Local fallback remains subject to its existing routing controls. Native capacity quarantine and durable quota reservations cover uncertain transport outcomes. |

This repair establishes fixture-tested authorization and accounting. Live
account evidence, provider billing outcomes and route acceptance remain
host-side results.

On December 24, 2026 UTC, read-only public catalog checks returned
`google/gemma-4-31b-it:free` with zero listed prompt and completion prices and
`typhoon-v2.5-30b-a3b-instruct` on the Typhoon research endpoint. These are
catalog candidates. [OpenRouter catalog](https://openrouter.ai/api/v1/models) ·
[Typhoon research catalog](https://api.opentyphoon.ai/v1/models)

## Live acceptance

1. With cloud activation disabled, add or retest the exact profile. Confirm
   catalog and authentication state separately. Verify no inference request is
   dispatched and the provider has no active standing roles.
2. Bind independently verified evidence and confirm the provider-side hard limit.
   For Groq, use its existing one-request receipt and rate-ledger procedure.
   Groq acceptance requires `free_only` and the verified cloud host flag while
   ongoing cloud routes remain inactive.
   For Cloudflare, require the correct account, analytics and subscriptions read
   scopes, and sufficient neurons. A subscription response with ambiguous
   pagination or a balance that cannot be read remains blocked.
3. With owner approval, enable the host gates and select **Test** for the saved
   revision. Confirm the recorded authorization, the five case outcomes, measured
   latency, attributed token usage where supplied, and the final evidence expiry.
   Inspect provider usage and billing for the exact synthetic run.
4. Assign planning, coding and review only when the relevant case passed and the
   explicit standing grant permits that capability. Prefer Groq and a separately
   verified Gemini or OpenRouter account as candidate routes. Use an independent
   provider for review where it qualifies. Keep local Ollama available. Embeddings
   and summarization have no dedicated role qualification in this five-case suite.
5. Test expired evidence, revoked operator permission, credential replacement,
   emergency stop, exhaustion and restart. Confirm new dispatches are blocked
   immediately, quota debits survive restart, and uncertain requests are never
   replayed. Check that account A's Cloudflare counters cannot appear for account B
   with the same token. Reconcile provider usage before allowing a new manual test
   after an uncertain dispatch.

If billing or quota evidence changes, stop inference, disable the affected saved
route, and restore local routing. Revoke the affected allowance and restart the
runtime with verified cloud disabled when host changes are required. Inspect the
append-only audit and usage history before re-verifying the account or testing it
again. The permanent-host session owns live acceptance, activation and rollback.
