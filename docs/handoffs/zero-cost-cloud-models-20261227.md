# Zero-cost model eligibility and qualification

Gemini research from 2026-12-27, reconciled with main `c48c9e14` and [the optional hosted Home candidate](https://github.com/DrewDiStefano11/jarvis-agent-ecosystem/pull/279) on December 29. Treat the catalog names as software inputs to verify. This handoff creates no grants and makes no inference requests.

The hosted exception in [AGENTS.md](../../AGENTS.md) covers only bounded text planning after separate activation. Hosted coding and hosted Home have software support under evaluation. Each needs separate applicable authority before live use. These candidates do not change the exception or expand the data that may leave the machine.

## Decide whether a route is usable

A provider can appear in Resources without being usable. Read these layers in order.

1. **Account and data terms.** Match the endpoint, account, project, credential fingerprint, model, selected upstream and allowed context. Verify ongoing nonbillable use, billing off, no recharge, no consumed credits and no paid fallback. Reject promotional balances, unclear terms and unknown account limits. A free price in a catalog or a 429 response cannot prove billing configuration.
2. **Grant.** Identify the approved single model, finite validity, capability list, allowance and shared account or quota bucket. Use the host's protected credential flow. The account proof, current allowance, manual qualification permission and standing permission each have a separate purpose.
3. **Qualification.** Bind the current profile revision, credential, model and qualification event. Require the applicable screen and capabilities, including structured output and trust-boundary coverage. Record context limits, reasoning controls and the measured results. Keep rejected, truncated and interrupted results visible.
4. **Capacity.** Check model and request fit using the adapter's actual serialization, maximum completion, safety margin and every active account window. Recheck after waiting for the process slot. Reserve before sending and reconcile the same request's usage. Lost acknowledgements can leave a hold. Never retry an uncertain physical request or treat a new grant as a reset of the same account's budget.
5. **Role and task authority.** Reconfirm the exact dispatch role, authorized inputs, active task, stop state and expiry. A successful test cannot approve a different operation, subject, account or data disclosure. Evaluate the utility of the actual deliverable as well as latency and schema validity.

The implementation separates [manual and standing grants](../../apps/api/app/provider_configuration/standing.py) from [owner qualification candidates](../../apps/api/app/provider_configuration/owner_qualification.py). The standing provider list is Groq, Gemini, OpenRouter and Cloudflare. Every standing grant requires explicit configuration, a current binding, exactly one model and the `chat` capability, **including coding grants**. The table lists the role-specific grant and measurement requirements on top of these shared prerequisites.

| Role | Grant and measured capabilities | Required screen results |
| --- | --- | --- |
| Planning | `chat` and `structured_output` | `planning`, `structured_output`, `trust_boundary` |
| Coding | `code_generation` and `structured_output` | `coding`, `structured_output` |

Treat classification, decomposition, assignment, summarization, synthesis and review as distinct evidence requirements. Bounded planning may include some of these activities. No separate hosted role is authorized by that fact. A `reviewing` benchmark score cannot confer independent reviewer authority or approve a change.

## Routes worth checking first

| Route | Software scope and evidence | Decision before use |
| --- | --- | --- |
| Local Ollama | Default Home path. Qualification artifacts can contain several evaluated roles. Each approval belongs to a specific role and digest. | Confirm the installed model manifest and endpoint, task fit and resource availability. Prefer it when the context cannot leave the host. Check that actual answers satisfy the request. |
| Groq `openai/gpt-oss-120b` | The [model card](https://console.groq.com/docs/model/openai/gpt-oss-120b) and [structured output documentation](https://console.groq.com/docs/structured-outputs) describe the upstream model. The adapter uses low reasoning for this exact route. The prior six-case pass is historical. | Verify [billing](https://console.groq.com/docs/billing-faqs) and [actual limits](https://console.groq.com/docs/rate-limits) again. The observed account ceiling was 10 requests/minute, 100 requests/day, 8,000 tokens/minute and 200,000 tokens/day. The account windows can be far smaller than the context window. Use the native acceptance and renewal flow and persistent four-limit ledger. |
| OpenRouter `google/gemma-4-31b-it:free` | The prior bounded screen encountered rate limiting. A current catalog entry cannot restore qualification. | Verify [current limits](https://openrouter.ai/docs/api-reference/limits) and the exact [provider routing policy](https://openrouter.ai/docs/guides/routing/provider-selection). Confirm BYOK disabled, free model, zero price ceilings, required parameter support and no fallback. Account for failed attempts and distinguish a minute block from daily exhaustion. |
| Gemini `gemini-3.5-flash-lite` | This is the software's candidate identifier. Verify availability in the exact project and support for the request's [structured output](https://ai.google.dev/gemini-api/docs/structured-output) and [compatible endpoint](https://ai.google.dev/gemini-api/docs/openai). | Check the [model-specific pricing and data terms](https://ai.google.dev/gemini-api/docs/pricing) and [active quota](https://ai.google.dev/gemini-api/docs/rate-limits), including daily reset. Require explicit data authorization. Retire an absent or changed identifier until independently requalified. |
| Workers AI `@cf/openai/gpt-oss-20b` | The current grant filter restricts this screening candidate to at most six remaining requests. Request support limits input to 4,096 UTF-8 bytes and output to 256 tokens. | Check the [Workers AI pricing and account allowance](https://developers.cloudflare.com/workers-ai/platform/pricing/), other usage and the native preflight. Exclude requests that cannot fit, including larger planning or coding payloads. |

A new account grant, changed model identity, replaced credential, disabled route or stale qualification can invalidate eligibility. Record the exact rejection and do not silently substitute a similar model. A larger provider context or a file-size heuristic cannot override the actual request and quota checks.

## Other existing adapters

| Provider | Current boundary |
| --- | --- |
| Mistral | Check [organization usage limits](https://docs.mistral.ai/admin/billing-usage/usage-limits) and the native billing-block detector. The standing and manual qualification allowlists above exclude this integration. |
| Cohere | `command-r7b-12-2024` is an owner-screening candidate subject to the exact [key type and permitted usage](https://docs.cohere.com/docs/rate-limits). A trial key does not establish standing authority. |
| AIHubMix | `gemma-4-31b-it-free` is a bounded manual candidate. Check the actual source, account, terms and quota. A trial notice must stop the route. Do not infer free eligibility from a suffix. |
| SiliconFlow | Verify the exact [product and region](https://docs.siliconflow.com/en/userguide/introduction), account balance rules and model before any later evaluation. No standing or native qualification grant in this list. |
| Typhoon | `typhoon-v2.5-30b-a3b-instruct` is a bounded manual candidate. Verify [current rate limits](https://docs.opentyphoon.ai/en/rate-limits/) and permitted usage before an approved check. |
| Kilo | `minimax/minimax-m2.1:free` is the software's manual candidate. Require the exact [model and provider](https://kilo.ai/docs/gateway/models-and-providers). Automatic model rotation cannot satisfy a fixed model binding. |
| SambaNova | The manual allowance requires the exact account and model. [Published rate limits](https://docs.sambanova.ai/docs/en/models/rate-limits) alone cannot prove a nonbillable deployment. |
| NVIDIA NIM | [Product availability](https://docs.api.nvidia.com/nim/docs/product) and a successful catalog request do not grant standing or manual qualification here. |
| Aion Labs | The manual allowance is separate from the four-provider standing list. Keep disabled without qualified account and model evidence. |

## Operator sequence

- **Local**. Use the [qualification procedure](../model-qualification.md) for the exact installed model, for example `python scripts/model_qualify.py --provider ollama --model <installed-tag> --role planner --role coding`. Select only roles to evaluate. Review the unchanged profile, stage it as `model-qualification/pending/<lowercase-sha256>.json` and approve each eligible role separately under **Local model qualifications**. Check the stored `model-qualification/approved/<role>/` entry. Pin the planner profile or pool in the schedule and the coding profile in development admission. A reviewer measurement in a coding artifact still needs its own supported approval, independent subject and task scope.
- **Hosted**. Use protected account enrollment, the smallest bounded permission for the diagnostic, and a distinct current qualification result before any standing route. For Groq, account acceptance or renewal can consume a request before the six cases. Preserve all rolling debits. A prior test of one model is insufficient for another. Local fallback must have its own approval and must never replay an ambiguous operation.
- **Home**. Main supports local Ollama. The #279 candidate adds an explicitly selected one-message hosted path. A planning pass alone is insufficient. Require a fresh separate synthetic plain-text check for the exact configured binding. Preview its system text, test prompt and live budget before accepting it. The candidate limits that check to one request, up to 160 output tokens, a 30-second upstream timeout, 45-second operation timeout and 60-second attempt. An intercepted Groq rehearsal reserved 1,945 total tokens using a conservative serialization. Recompute the actual reservation. A real message requires its own disclosure, current role and capacity, with an upper bound of 7,500 total tokens. No history, attachment or tool authority accompanies it. Keep workspace facts local. A hosted turn remains identifiable when later replies use local inference.

Keep provider-account evidence and real task results separate from synthetic or intercepted tests. The [acceptance guide](independent-reliability-and-acceptance-guide-20261227.md) describes the evidence required before claiming success.
