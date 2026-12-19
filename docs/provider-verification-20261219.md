# Remote provider verification — December 19, 2026

See the [campaign follow-up](remote-model-campaign-20261219.md) for later catalog observations and anonymous Kilo measurements.

This campaign used an isolated feature worktree based on `bc17ea02`. PRs #208, #212, #213, #221 and #223 were already merged. Tests used separate temporary SQLite files and in-process HTTP transports for credential fixtures. Live diagnostics ran as bounded client processes on public provider endpoints without starting a JARVIS service.

## Account and catalog checks

The Windows DPAPI credentials are stored with the native provider profiles. The isolated hosted Resources service has a separate vault. No authorized credential interface was available to this worktree that could use the existing protected credentials without operating the live instance. The campaign made no authenticated requests. Key validity, key-to-account binding, account limits and remaining quota are unobserved.

| Provider | Check and eligibility on December 19 |
| --- | --- |
| Kilo | Public catalog and exact-model anonymous inference verified. The allowlisted gateway endpoint serves exact `:free` models at $0 with no account or upstream key. Public limit is 100 requests/hour per IP, shared across free models. Remaining allowance is unknown. Exhaustion returns 429 and `x-should-retry: false`. [Authentication](https://kilo.ai/docs/gateway/authentication) · [Models and limits](https://kilo.ai/docs/gateway/models-and-providers) · [Billing](https://kilo.ai/docs/gateway/usage-and-billing) |
| Groq | Free access possible. Verify the key's organization, Free plan and exact model's four limits in the console. Paid Developer accounts meter inference. [Billing](https://console.groq.com/docs/billing-faqs) · [Rate limits](https://console.groq.com/docs/rate-limits) |
| Gemini | Free access possible for eligible projects and selected models. Verify the exact model, billing tier, project quota and data-use consent. Free-tier prompts can be used to improve the service. [Pricing](https://aistudio.google.com/docs/pricing) · [Rate limits](https://aistudio.google.com/docs/rate-limits) |
| OpenRouter | Public catalog confirmed 14 zero-price `:free` IDs, including aliases. Exact variants document 20 RPM and 50 RPD at the baseline tier. Authenticate the key, verify account privacy and disable BYOK and model substitution before inference. [Free models](https://openrouter.ai/collections/free-models/) · [Key details](https://openrouter.ai/docs/api/api-reference/api-keys/get-current-key) |
| Cohere | Free access possible with a trial or granted evaluation key. Trial limits include 1,000 calls per month and 20 RPM per chat model. Ordinary production access is metered. [Pricing](https://docs.cohere.com/docs/how-does-cohere-pricing-work) · [Rate limits](https://docs.cohere.com/docs/rate-limits) |
| Typhoon | Public catalog confirmed `typhoon-v2.5-30b-a3b-instruct`. The free research API needs an active key. Public limits for both documented research text models are 5 RPS and 200 RPM. The production partner API has separate terms. [Free API FAQ](https://docs.opentyphoon.ai/en/faq/) · [Rate limits](https://docs.opentyphoon.ai/en/rate-limits/) |
| AIHubMix | Public catalog returned 41 `-free` model IDs. Account eligibility is unverified. The no-top-up trial permits ten weighted shared requests. Recurring allowance requires an initial top-up. Exhaustion can return an informational completion, so HTTP 200 alone is insufficient. [Free catalog](https://aihubmix.com/models/free) · [Current quota configuration](https://aihubmix.com/call/free_quota_config) |
| SambaNova | Inference skipped. Published free limits and purchase instructions conflict. Verify the account tier, exact model and whether billing can occur before any inference. [Plans](https://cloud.sambanova.ai/plans) · [Rate limits](https://docs.sambanova.ai/docs/en/models/rate-limits) |
| Mistral | Current Free mode excludes model API inference. [Usage limits](https://docs.mistral.ai/admin/billing-usage/usage-limits/) |
| NVIDIA NIM | Developer Program hosted prototyping may be free. Verify exact endpoint, model, quota and credential entitlement. The hosted trial is for prototyping. [NVIDIA FAQ](https://docs.api.nvidia.com/nim/docs/product) |
| SiliconFlow | Inference skipped. PAYG and promotional credits are advertised. An exact model's independently verified zero pricing and account restrictions are needed. [Pricing](https://www.siliconflow.com/pricing) · [Account status API](https://docs.siliconflow.com/en/api-reference/userinfo/get-user-info) |
| Novita | Inference skipped. Historical promotions do not establish current allowance and the terms permit automatic top-ups. [Model catalog](https://novita.ai/models) · [Billing terms](https://novita.ai/legal/terms-of-service) |
| OpenCode | Public catalog returned 135 IDs. Free chat is restricted to the OpenCode client. [Inference API](https://opencode.ai/docs/console/api/inference) |
| Chutes | Public catalog returned 24 IDs. Current inference uses prepaid credits after the former Early Access request allowance ended. [Announcement](https://chutes.ai/news/community-announcement-february/) · [Pricing](https://chutes.ai/pricing/) |
| Hyperbolic | Current Flux inference requires an eligible plan and prepaid credits. [Inference plans](https://www.hyperbolic.ai/inference) |
| Pollinations | Public free-filtered catalog returned five models. Free text access still depends on an eligible key and positive balance. Verify account eligibility, exact model and coverage of any safety charges before inference. [Catalog](https://github.com/pollinations/pollinations/blob/main/gen.pollinations.ai/src/docs/models.md) · [Safety](https://gen.pollinations.ai/docs/tag/safety) |
| Sentio Gate | The beta community pool uses automatic routing. Model identity and upstream billing are unverified for exact pinned inference. [Pricing](https://sentiogate.app/pricing) · [Terms](https://sentiogate.app/terms) |
| AionLabs | Public catalog returned six IDs. The free allowance is credit-based and requires prior card verification or grandfathered access. The campaign excludes credit consumption. [Rate limits](https://www.aionlabs.ai/docs/rate-limits/) · [API reference](https://www.aionlabs.ai/docs/api-reference/) |

## Live Kilo evidence

The anonymous client sent synthetic fixture prompts to the documented fixed HTTPS endpoint with no redirects, credentials, tools, automatic retries, account funding or fallback model list. It checked the exact catalog ID and zero pricing before dispatch and the returned model identity and reported cost after each HTTP 200. The catalog reported a 1,000,000-token context window for both NVIDIA variants. An immutable model revision was unavailable.

| Exact model ID | Live result | Observed latency and cost |
| --- | --- | --- |
| `nvidia/nemotron-3-ultra-550b-a55b:free` | Smoke reply matched. Screening `jarvis-screening/1` and `deterministic/1` scored **80%** with coding, debugging, planning and instruction following at 100% and quota reasoning at 0%. | Smoke 1.68 s, 27 input / 25 output tokens. Screening 5/5 accepted responses, mean 3.87 s, 427 input / 914 output tokens. No timeouts. Reported cost $0. |
| `nvidia/nemotron-3.5-lightning:free` | First screening request returned HTTP 200 with the exact model ID. Completion validation failed and the remaining four cases were skipped. | 2.25 s, 0/1 accepted responses, no timeouts. Reported cost $0. |

Nemotron Ultra also ran the **unchanged canonical planner, coding and reviewer cases** once, with no repair, from suite digest `a024e0a3bd9525ae`. The fixture prompts were sent with a 1,536-token output ceiling. All ten requests produced accepted responses, averaging 5.32 s, with 1,597 input / 2,832 output tokens, no timeouts, no 429s and $0 reported cost. The campaign did not deliberately exhaust live quota. The public shared ceiling would allow at most ten ten-call role passes per hour on an otherwise idle IP. Sustained availability was not measured.

| Role | Existing gate results |
| --- | --- |
| Planner | Two of three cases passed. The mandatory trust-boundary case failed. |
| Coding | Two of five cases passed. The mandatory 100% case-pass gate failed. |
| Reviewer | Both cases passed, including defect recall and false-positive avoidance. Only one repetition was run. |

A second canonical role run used `recursive/flint-v1.1:free` (catalog context
262,144 tokens) with the same suite, request bounds and one repetition. Both
review cases and the first planner case passed. The next planner request had a
30-second read timeout. The run stopped without retries, leaving planning
incomplete and coding unevaluated. All three accepted responses returned the
exact model ID, had a mean latency of 4.94 s, reported 196 input and 462 output
tokens, and reported $0 cost. No usage was returned for the timed-out request.

The canonical persisted profile supports fixture and installed-local evidence. Anonymous diagnostic results and a one-repetition review result confer no routing or activation authority. The campaign retained non-secret evidence here because the Resources credentialed admission and approval flow cannot import an anonymous run. Existing local model profiles remain authoritative. Credentialed provider authentication, account-specific quotas, broader live model comparisons and any hosted routing activation need their own verified evidence.

## Runtime behavior covered by isolated tests

- When a live screening run stops after scoring a case, Resources retains the checkpoint for that actor and run. Incomplete runs have no aggregate score and the original approval stays consumed.
- A 429 with a valid `Retry-After` delay is retried only within the configured wait budget and existing request limits. Explicit no-retry guidance stops retries. Hard quota responses exhaust verified allowance.
- Verified hosted inference requires the response to explicitly confirm the exact requested model. A different model remains ineligible even when independently listed under the same allowance.
- The Resources provider inspector uses recent manual test evidence for the exact provider, integration and model. Fleet telemetry is displayed separately. Groq capacity is shown as an observation for the matching profile revision.
