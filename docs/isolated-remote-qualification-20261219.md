# Isolated remote qualification progress

Campaign started December 19, 2026 at GitHub main
`38954d019bacccb1df58307359dfd2c400850386`, including PRs #225–#230. The
canonical suite digest is `a024e0a3bd9525ae`. See the [all-provider
inventory](provider-verification-20261219.md) for exact tested IDs, historical
scores, published limits and blockers for all 18 providers. The [previous
campaign](remote-model-campaign-20261219.md) records the later anonymous
measurements and the remaining qualification gaps.

## Isolated account authorization

The native service protects saved keys with Windows DPAPI and binds their use
to native provider records. The isolated Resources deployment has its own
encrypted vault, operator access, disabled profiles, fixed provider operations,
current key-bound evidence, exact approvals and durable history when configured
with a separate persistent volume. The operator can remove the stored key from
the profile and revoke it at the provider. Reading or exporting a native key
would cross the production boundary reserved for Session 1. The supported path
is to provision a provider-issued, dedicated test key directly into an
operator-approved isolated Resources deployment.

Proposed approval for the first run:

> Authorize the isolated Resources operator to test only Google Gemini, using
> one named Free project and one exact supported free text model confirmed in
> that project's AI Studio console. Supply the deployment and share no key or
> sign-in token in chat. Enter the revocable test key through Resources.
> Record the non-secret project and model reference, verification time,
> quota limits and reset, usable remaining allowance, and a key fingerprint.
> Require the project to have paid billing disabled and approve use of
> synthetic prompts under the Free-tier data terms. Permit the fixed catalog
> check, one exact approved manual test with up to 256 output tokens, and,
> if it succeeds and the remaining quota supports it, a separately approved
> five-case screening run with the same per-case cap, concurrency one and a
> zero paid ceiling. Revoke the key after the agreed test window.

Choose the project and exact model before preparing any plan. For Groq, use
the organization-specific Free plan, all four rate windows and the existing
one-request acceptance. For OpenRouter, verify the chosen workspace and
exact `:free` ID, disable upstream keys and require the existing zero-price
and no-fallback request controls. Full credentialed role qualification still
needs a path that produces canonical role evidence. The five-case Resources
screening result cannot confer routing eligibility.

## December 19 observations

| Provider | Current finding |
| --- | --- |
| Gemini | Selected models have free input and output. Project-level paid billing, available model and remaining quota still require verification. [Pricing](https://aistudio.google.com/docs/pricing) · [Rate limits](https://aistudio.google.com/docs/rate-limits) |
| Groq | Public Free-plan limits are model-specific. `openai/gpt-oss-120b` is listed at 10 RPM, 100 RPD, 8,000 TPM and 200,000 TPD. The key's organization remains unverified. [Rate limits](https://console.groq.com/docs/rate-limits) |
| OpenRouter | The text catalog returned 479 entries and 12 exact zero-price candidates after filtering. The baseline free allowance is 50 requests/day without the qualifying credit purchase. Workspace configuration remains unverified. [Catalog](https://openrouter.ai/api/v1/models?output_modalities=text) · [Free limits](https://openrouter.ai/docs/faq) |
| SambaNova | The current Free plan instructs users to add payment and buy credits to run requests. Account-specific zero-cost access is unverified. [Plans](https://cloud.sambanova.ai/plans) |
| NVIDIA NIM | Hosted prototyping and trial entitlements are separate from production use. No suitable account entitlement or credit-free quota was observed. [General FAQ](https://docs.api.nvidia.com/nim/docs/product) · [Trial terms](https://assets.ngc.nvidia.com/products/api-catalog/legal/NVIDIA%20API%20Trial%20Terms%20of%20Service.pdf) |
| Mistral | Free mode excludes API inference. Chat completions with a Free-mode key return HTTP 402. [Usage limits](https://docs.mistral.ai/admin/billing-usage/usage-limits/) |
| Kilo | Public catalog returned 474 entries and nine exact zero-price candidates after filtering. Anonymous free inference shares a per-IP quota. [Models](https://kilo.ai/docs/gateway/models-and-providers) · [Billing](https://kilo.ai/docs/gateway/usage-and-billing) |

The public catalog observations ran at 22:00 UTC. The single anonymous Kilo
request targeted `prime-intellect/intellect-4:free` and the canonical
`structured-strict` planner case with a 1,536-token output cap. It returned
HTTP 429 after 578 ms with `Retry-After: 1`. It returned no usage or response
model. The client stopped without retrying. The request used no account, key,
BYOK, fallback models or paid credits. Provider-specific throttle scope and
remaining request capacity are unknown. The earlier truncation at 256 tokens
therefore remains unresolved. There is no new model qualification or comparable
remote-versus-local quality result.

### Additional provider decisions

Public documentation was checked again on December 19. These providers remain
blocked for live inference in this session.

| Provider | Reason |
| --- | --- |
| Cohere | Trial access is documented at 1,000 calls/month and 20 chat requests/minute per model. The trial or evaluation entitlement of a specific key needs verification. [Limits](https://docs.cohere.com/docs/rate-limits) |
| Typhoon | Both documented research text models allow 5 RPS and 200 RPM. Verify active research-key access and the exact model. [Limits](https://docs.opentyphoon.ai/en/rate-limits/) |
| AIHubMix | Ten no-top-up trial units are shared and may be weighted. Verify the selected account's remaining trial balance and disable key-level fallback and remapping. [Free models](https://aihubmix.com/models/free) |
| SiliconFlow | PAYG rates and starter credits are advertised. A verified exact-model, zero-price account path without credit consumption is missing. [Pricing](https://www.siliconflow.com/pricing) |
| Novita | Terms allow automatic top-ups. The selected account's billing controls and an exact free model have yet to be verified. [Terms](https://novita.ai/legal/terms-of-service) |
| OpenCode | The free chat API is restricted to the OpenCode client. [Inference API](https://opencode.ai/docs/console/api/inference) |
| Chutes | The published inference plan uses prepaid credits with per-model rates. [Pricing](https://chutes.ai/pricing/) |
| Hyperbolic | The public Flux text catalog uses per-token pricing. [Inference](https://www.hyperbolic.ai/inference) |
| Pollinations | Current docs list required safety checks on some models and separate safety fees. Exact-model and full request cost need verification. [Catalog](https://gen.pollinations.ai/docs) � [Safety pricing](https://gen.pollinations.ai/docs/tag/safety) |
| Sentio Gate | The free community pool advertises a shared rolling allowance. A pinned exact-model route with no upstream charges is unverified. [Pricing](https://sentiogate.app/pricing) |
| AionLabs | Free access requires a previously verified card or grandfathered access. Public Free limits are 15 RPM and 20,000 tokens per minute and per day. Actual eligibility and credit use are unverified. [Limits](https://www.aionlabs.ai/docs/rate-limits/) |

No account-specific access was verified during this campaign. Production routing
and activation remain under Session 1.

## Repository evidence

The quota regression reproduces a five-case run that would dispatch while the
shared ledger falls to four remaining units immediately before the first debit.
The repaired run checks the remaining suite against the same atomic update
that debits the next request. It retains a quota failure and sends zero requests.
The isolated ASGI tests use separate migrated databases
and intercepted provider traffic.
