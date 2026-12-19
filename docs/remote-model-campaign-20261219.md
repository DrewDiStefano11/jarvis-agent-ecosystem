# Remote model campaign follow-up — December 19, 2026

Started from main at `797f1ab606d1e384c5bd73bece1af27c681a0e14`, which includes [PR #225](https://github.com/DrewDiStefano11/jarvis-agent-ecosystem/pull/225). The [earlier provider verification](provider-verification-20261219.md) remains the evidence for all 18 providers and the previous Ultra, Lightning and Flint tests. The campaign used branch `codex/remote-ai-campaign-1219` and an isolated worktree. At kickoff, the only open PR was [#224](https://github.com/DrewDiStefano11/jarvis-agent-ecosystem/pull/224), covering separate runtime work.

## Provider checks

Public documentation and catalog observations were refreshed on December 19, 2026. The isolated session had no authorized key interface or account billing observations. It used no saved credentials, live database or activation services.

| Provider | Public evidence and inference decision |
| --- | --- |
| Gemini | An eligible project can use selected models on the Free tier without setting up paid billing. Consider `gemini-3.5-flash-lite` once the exact project tier, model and remaining requests per minute, input tokens per minute and requests per day are verified. [Pricing](https://aistudio.google.com/docs/pricing#gemini-3.5-flash-lite) · [Billing](https://aistudio.google.com/docs/billing) · [Limits](https://aistudio.google.com/docs/rate-limits) |
| Groq | The public Free Plan table lists `openai/gpt-oss-120b` at 10 RPM, 100 RPD, 8,000 TPM and 200,000 TPD. Actual limits are organization-specific. A Developer key can incur charges. [Billing](https://console.groq.com/docs/billing-faqs) · [Limits](https://console.groq.com/docs/rate-limits) |
| OpenRouter | Public catalog returned 14 zero-input/output-price `:free` IDs including aliases. Exact candidates include `z-ai/glm-5.3:free` and `google/gemma-4-31b-it:free`. Baseline limits are 20 RPM and 50 RPD. No purchase is needed for those variants. A key and verified billing and routing controls are still required, including disabling BYOK and substitution. [Catalog API](https://openrouter.ai/api/v1/models) · [Free models and limits](https://openrouter.ai/collections/free-models) |
| SambaNova | The rate-limit docs list `gpt-oss-120b` and `gemma-4-31B-it` at 20 RPM, 20 RPD and 200,000 TPD on the Free tier. The plans page still directs Free users to purchase credits before inference. Skipped pending evidence that an existing account can use an exact model without credits or billing. [Limits](https://docs.sambanova.ai/docs/en/models/rate-limits) · [Plans](https://cloud.sambanova.ai/plans) |
| NVIDIA NIM | Developer Program endpoints are for prototyping. The hosted `nvidia/nemotron-3-super-120b-a12b` endpoint is deprecated. `nvidia/nemotron-3.5-super-vl-120b-a12b` has a documented prototype endpoint. Key entitlement and limits remain unverified. [Developer Program](https://docs.api.nvidia.com/nim/docs/product) · [Deprecated endpoint](https://build.nvidia.com/nvidia/nemotron-3-super-120b-a12b/build) · [Super VL endpoint](https://build.nvidia.com/nvidia/nemotron-3.5-super-vl-120b-a12b/build) |
| Mistral | Current Free mode excludes API inference. Skipped. [Usage limits](https://docs.mistral.ai/admin/billing-usage/usage-limits) |
| Kilo | The public catalog listed ten `:free` IDs with zero input/output prices, including an alias. Anonymous inference accepts free models only and uses a shared per-IP quota. The earlier report recorded a 100 RPH public ceiling. Remaining capacity and the scope of the observed 429 were unknown. [Catalog API](https://ai-gateway.kilo.ai/api/v1/models) · [Authentication](https://kilo.ai/docs/gateway/authentication) · [Billing and limits](https://kilo.ai/docs/gateway/usage-and-billing) |

## New live measurements

Six anonymous Kilo requests ran against the documented HTTPS gateway using synthetic fixtures. No request used authentication, BYOK, redirects, fallback, tools, repair, or automatic retry. The client checked the exact catalog ID and zero prices before dispatch. It verified exact returned model identity, token accounting and $0 reported cost for all four HTTP 200 responses, including the truncated one. The timeout and 429 returned no usage. The campaign made zero paid requests.

| Exact ID | Suite and case | Result | Latency | Input/output tokens |
| --- | --- | --- | ---: | ---: |
| `prime-intellect/intellect-4:free` | Screening `coding-clamp-001` | Ended at the suite's 256-token cap with finish reason `length`. No score. | 3.594 s | 71/256 |
| `recursive/flint-v1.1:free` | Canonical `planning-basic` | Read timeout at the 30-second deadline. Stopped the gap run. | 30.000 s | — |
| `nvidia/nemotron-3.5-super-vl:free` | Canonical `structured-strict` | Passed all planner fixture checks. | 1.735 s | 61/172 |
| `nvidia/nemotron-3.5-super-vl:free` | Canonical `coding-add-key-helper` | Failed schema and development-edit checks. | 3.813 s | 154/335 |
| `nvidia/nemotron-3.5-super-vl:free` | Canonical `review-basic` | Passed all reviewer fixture checks. | 2.032 s | 67/160 |
| `prime-intellect/intellect-4:free` | Canonical `structured-strict` | HTTP 429 with `Retry-After: 1`. No retry or other live calls followed. | 0.328 s | — |

The standard screening used `jarvis-screening/1` and `deterministic/1`. The canonical screen used unchanged suite version `1.4`, digest `a024e0a3bd9525ae`, role policy `1.2`, and a 1,536-token output ceiling for cases without a declared cap. Intellect's canonical follow-up tested whether a larger role-case budget could yield a usable answer after the standardized screen truncated. HTTP 429 prevented that comparison. Super VL scored 2/3 on representative cases. Its schema failure blocked advancement under the coding role's mandatory 100% case-pass threshold. Flint's retained one-pass reviewer evidence remains its strongest signal. No model completed the required qualification suite, so there is no comparable remote result to rank against retained installed-local profiles.

The diagnostic client recorded a dispatch marker before each call and atomically replaced it with the result. It refused to restart against an existing evidence file. No live quota was deliberately exhausted. The 429 cannot establish quota exhaustion or distinguish an upstream throttle from gateway throttling.

## Repository improvements and remaining work

- The evaluator now retains the last failed primary attempt when there is no call budget left for repair. Its checkpoint and final metrics agree on the dispatched call.
- Role qualification now includes timeouts and other unavailable attempts in operational evidence while scoring quality over cases with model output. Regression tests reproduced both evidence losses before the fix. Ruff and the focused evaluator and qualification tests ran against the campaign worktree.
- Live screening already preserves partial runs, limits retries and verifies exact response identity. The canonical persisted role profiles remain installed-local or fixture evidence. Anonymous observations stay in this report and grant no routing authority.
- Credentialed comparison awaits a permitted isolated account interface and current no-billing evidence. Runtime remote routing remains subject to owner activation and qualified evidence. The activation session retains ownership of production.


## Local validation

On Windows with Python 3.12 and the frozen pnpm lockfile, Ruff lint and formatting
checks passed. Focused backend pytest passed 109 tests with one opt-in test
skipped. Frontend typecheck, ESLint, 346 Vitest tests, and the production build
passed. The independent read-only review found no actionable issues in the
checkpoint and role-evidence changes. Full backend runtime coverage is left to
the hosted CI jobs.
