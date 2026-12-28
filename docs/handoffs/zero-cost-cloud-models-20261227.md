# Zero-Cost Cloud Intelligence & Provider Qualification Research Handoff

Date: 2026-12-27  
Author: Gemini (Independent Research & Architecture Workstream)  
Baseline `main`: `5a4dc8b7c8eea7d6ef04b9446356c0410b385e39` (post-PR #265 & PR #266; pairs with PR #270 runtime capability fixes)

This maintained handoff fulfills **Priority 2** (*Zero-cost cloud intelligence research*). It evaluates realistically usable models across JARVIS's integrated providers (`app.model_providers`, `app.provider_configuration`) using primary provider documentation and retained repository diagnostics. **No stored JARVIS credentials were read or exercised, and no live paid or promotional inference was run.**

---

## 1. Non-Negotiable Zero-Cost Safeguards in JARVIS

Under `app.model_providers.free_capacity` (`PAID_INFERENCE_CEILING_USD = 0`) and `app.provider_configuration.standing` (`autonomous_role_ready`):
- Every remote standing route requires `nonbillable=True`, `billing_enabled=False`, `automatic_recharge=False`, and `credit_consumption=False`.
- Autonomous **planning** requires `capabilities >= {"chat", "structured_output"}` and `screened_roles >= {"planning", "structured_output", "trust_boundary"}` on the 6-case `jarvis-screening/2` suite.
- Autonomous **coding** requires `capabilities >= {"code_generation", "structured_output"}` and `screened_roles >= {"coding", "structured_output"}` on `jarvis-screening/2`, and single-attempt (`maximum_attempts=1`) proposal execution with strict Pydantic `DevelopmentProposal` schema enforcement.
- Uncertain, promotional, one-time credit, or billing-card-required tiers are **excluded from permanent standing routing** below.

---

## 2. Ranked Zero-Cost Cloud Model Candidates (Small, High-Signal Pool)

These four cloud candidates complement pinned local Ollama. Limits and prices are research snapshots. Verify current terms, model availability, account billing and native qualification before assigning any standing role.

| Rank | Provider (`HostedIntegration`) | Exact Model Identifier | Context Window | Verified Free Limits & Reset | Exhaustion Behavior (Charge Risk) | Structured Output & Reasoning Support | Recommended JARVIS Role Assignment |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **1** | **Google Gemini** (`gemini`) | `gemini-3.5-flash-lite` *(currently pinned in `owner_qualification.MODELS["gemini"]`; also evaluate `gemini-2.5-flash` on AI Studio Free Tier)* | Up to 1,000,000 tokens (JARVIS bounds context to 8,192–65,536 tokens) | Per-project AI Studio Free Tier (no billing account linked): model-specific RPM / TPM / RPD; daily RPD resets at **00:00 America/Los_Angeles (Pacific Time)** (`gemini_daily_reset`). | **Hard HTTP 429 (`RESOURCE_EXHAUSTED`)** with `google.rpc.QuotaFailure` violations when no Cloud Billing account is linked to the project. **$0.00 charge risk** if project stays unbilled. | Native schema state-machine (`json_schema`) and `json_object` via `https://generativelanguage.googleapis.com/v1beta/openai/`. Fast latency (~1–3s). **Data caveat:** Free-tier prompts/responses may be used by Google to improve products (`remote_context_authorized` redaction policy mandatory!). | **Primary Cloud Autonomous Planner** & **Secondary Cloud Coder** (only on repositories/paths approved for Free-tier data terms). |
| **2** | **Groq** (`groq`) | `openai/gpt-oss-120b` *(pinned as `GROQ_REASONING_DIAGNOSTIC_MODEL` in `standing.approved_grants`)* | 128,000 tokens (Free Plan constrained by **8,000 TPM**) | Organization **Free Plan** (no card linked): **10 RPM, 100 RPD, 8,000 TPM, 200,000 TPD** (tracked natively by `GroqCapacityStore` four-limit ledger + `x-ratelimit-*` headers). | **Hard HTTP 429** on Free Plan (`$0.00` charge risk **only** if organization is verified on Free Plan, never Developer PAYG!). | Native OpenAI-compatible `response_format: {"type": "json_schema"}` + `"reasoning_effort": "low"` (~500 tok/s LPU latency). **Critical limit:** 8,000 TPM caps single-call `prompt + max_completion_tokens + margin` below 8,000 tokens! | **Fast Cloud Autonomous Planner**, **Independent Reviewer**, and **Small-File Cloud Coder** (keep `output_tokens_per_dispatch <= 2048` and selected file bytes `< 12 KB` to stay within 8,000 TPM; requires PR #270 `groq_low_reasoning` fix). |
| **3** | **OpenRouter** (`openrouter`) | `google/gemma-4-31b-it:free` *(pinned in `MODELS["openrouter"]`)* and `z-ai/glm-5.3:free` | 128,000+ tokens (provider-dependent per `:free` route) | **20 RPM** across `:free` variants; **50 RPD** baseline ($0 balance, no purchase required). *(Note: OpenRouter raises RPD to 1,000 after a historical $10 deposit, but JARVIS requires `credit_consumption=False` and `max_price: {0,0,0}`.)* **Failed requests still count against RPD.** | **Hard HTTP 429** (`free-models-per-min` or `free-models-per-day`) when `provider: {allow_fallbacks: false, require_parameters: true, max_price: {prompt: 0, completion: 0, request: 0}}` and workspace BYOK disabled (`JARVIS_MODEL_QUALIFIED_OPENROUTER_BYOK_DISABLED=true`). **$0.00 charge risk.** | Supports `json_schema` (enforced via `require_parameters: true` so non-supporting upstreams are rejected rather than degraded) and `reasoning: {effort: "none"}` on `google/gemma-4-31b-it:free`. Requires PR #270 so 20-RPM 429s do not wipe daily RPD. | **Secondary Cloud Coder** (`z-ai/glm-5.3:free` / `google/gemma-4-31b-it:free`) & **Fallback Cloud Planner** (verify upstream provider data-logging policy in OpenRouter privacy settings before enabling `remote_context_authorized`). |
| **4** | **Cloudflare Workers AI** (`cloudflare`) | `@cf/openai/gpt-oss-20b` *(pinned as `CLOUDFLARE_NATIVE_SCREENING_MODEL`)* | Bounded in JARVIS to **<= 4,096 UTF-8 input bytes** and **<= 256 output tokens** | **10,000 Neurons / day** shared across Workers Free account; resets **00:00 UTC**. Preflight (`verify_workers_capacity`) checks GraphQL neuron balance (`>= 500 * requests`) and verifies zero `workers-paid` subscriptions before every call! | **Hard rejection** on Workers Free plan once 10,000 Neurons are consumed (and JARVIS preflight blocks below 500 remaining Neurons). **$0.00 charge risk** when `has_no_workers_subscriptions` is `True` and AI Gateway credit fallback is off. | Supports `json_schema` + `"reasoning_effort": "low"` (preserved at runtime by PR #270). Cannot emit large multi-file proposals due to the 256-token safety cap. | **Bounded Triage, Classification, & Lightweight Smoke/Diagnostic Route** (filtered out of >256-token planning/coding calls by PR #270 `supports_request`). |

---

## 3. Provider-by-Provider Audit of Other Integrated & Prioritized Platforms

| Provider | JARVIS Integration Status | Free-Tier Verification & Exact Limitation | Recommendation |
| --- | --- | --- | --- |
| **Mistral La Plateforme** (`mistral`) | Catalog & billing-block detector implemented (`mistral_api_budget_reason`) | Official docs (`https://docs.mistral.ai/admin/billing-usage/usage-limits`) confirm **Free mode excludes API inference** (returns HTTP `402`, code `2314` / `no_api_budget_configured` until PAYG or prepaid credits are added). | **Do not activate.** Keep JARVIS's existing `mistral_no_api_budget` blocker intact. |
| **Cohere** (`cohere`) | Manual/Qualification supported (`CohereManualAllowance`, `command-r7b-12-2024`; V2 catalog also serves `command-a-03-2025`) | Free **Trial key** requires no credit card: **20 RPM**, **1,000 calls/month** shared across trial models (`https://docs.cohere.com/docs/rate-limits`). Strong V2 JSON Schema structured outputs. Trial terms prohibit commercial production hosting; evaluation/personal research only. | **Keep in `QUALIFICATION_SUPPORTED` / manual screening pool.** Keep trial keys in evaluation. Standing production use requires a plan that explicitly permits that use and meets the nonbillable policy. |
| **NVIDIA NIM** (`nvidia_nim`) | Public catalog check implemented (`https://integrate.api.nvidia.com/v1/models`) | Hosted NVIDIA Developer Program (`build.nvidia.com`) is documented strictly for **prototyping**, uses credit/entitlement pools whose exhaustion semantics and model lifecycle (`nemotron-3-super-120b-a12b` deprecated; `nvidia/nemotron-3.5-super-vl-120b-a12b` failed 100% coding schema gate on Dec 19) are not contractually permanent free tiers. | **Do not promote to standing autonomous routing.** Access `nemotron` weights only via zero-price `:free` OpenRouter/Kilo diagnostic screens if needed, never as unverified NIM credit keys. |
| **SambaNova** (`sambanova`) | Manual/Qualification supported (`SambaNovaManualAllowance`) | Rate-limit docs list Free-tier limits (`gpt-oss-120b`, `gemma-4-31B-it` at 20 RPM / 20 RPD / 200,000 TPD), **but** `cloud.sambanova.ai/plans` directs Free accounts to purchase credits before API inference (`sambanova_free_account_unverified`). | **Hold disabled** unless Codex/Drew captures live zero-balance, zero-card account evidence confirming hard 429 rejection without credit purchase. |
| **Cerebras** *(not currently in `HostedIntegration`)* | Not integrated | Introductory access uses a **30-day expiring promotional credit ($5)** requiring a **verified payment method** on file (~5 RPM free trial, aggressive up-front `max_completion_tokens` reservation). Violates permanent zero-cost / no-credit-consumption rules. | **Do not integrate.** Promotional credit + card requirement violates JARVIS's nonbillable policy. |
| **Kilo AI Gateway** (`kilo`) | Manual/Qualification supported (`KiloManualAllowance`) | Serves `:free` models at `$0` (100 RPH shared per IP; returns HTTP 429 + `x-should-retry: false`). Dec 19 live tests showed `prime-intellect/intellect-4:free` truncating/429ing, `recursive/flint-v1.1:free` timing out at 30s on planning, and `nemotron-3.5-super-vl:free` passing planner/reviewer fixtures but failing coding schema. | **Retain for zero-cost benchmark/reviewer diagnostics only**; shared per-IP 100 RPH ceiling is too volatile for unattended standing coding. |
| **Typhoon** (`typhoon`) | Manual/Qualification supported (`TyphoonManualAllowance`, `typhoon-v2.5-30b-a3b-instruct`) | Research API offers **5 RPS / 200 RPM** with active free research key (`https://docs.opentyphoon.ai/en/rate-limits/`). | **Optional secondary manual/qualification candidate** if Drew holds an active Research API key. |
| **AIHubMix, SiliconFlow, Novita, Hyperbolic, Chutes, OpenCode, Pollinations, SentioGate, AionLabs** | Catalog / manual-only guards implemented | Either credit-based, top-up gated, client-restricted (`OpenCode`), auto-routed without pinned model identity (`SentioGate`), or auto-top-up / trial-only (`Novita`, `AIHubMix` 10-call lifetime trial). | **Keep blocked from standing autonomous execution.** |

---

## 4. Recommended Role Assignments & Expected Fallback Hierarchy

JARVIS's `ModelRouter` intentionally disables silent mid-task cross-provider fallback on autonomous scheduled planning and development coding (`allow_fallback=False`) so every admission is deterministically bound to one cryptographically pinned qualification digest (`planner_profile_sha256` / `remote_planner_binding_sha256` / `coding_profile_sha256` / `coding_qualification_sha256`). Fallback therefore operates **between admissions / across operator-selected pools**:

1. **Tier 0 — Default Unattended Backbone (Zero External Quota, Full Repository Privacy):**
   - **Installed Local Ollama (`local_only` or hybrid `free_only` with `model_prefer_local=True`):**
   - **Roles:** Home Conversation (`ConversationService` is strictly local Ollama), Primary Repository-Level Coding (no external source upload, no 8,000 TPM ceiling), Primary Scheduled Planning (`planner_profile_pool` / `coding_profile_pool`).
2. **Tier 1 — High-Intelligence Zero-Cost Cloud Acceleration (Opt-in `JARVIS_MODEL_VERIFIED_CLOUD_ENABLED=true`, `JARVIS_MODEL_EXECUTION_MODE=free_only`):**
   - **Autonomous Planning (`ImprovementSchedulePolicy.remote_planner_*` & bounded user Goal Planning):**
     1. **Google Gemini** (`gemini-3.5-flash-lite` or `gemini-2.5-flash` once 6-case native qualification passes on unbilled AI Studio project) — best schema reliability and generous context, restricted to `SYSTEM_POLICY` + `OPERATOR_INSTRUCTION` + `TASK_REQUEST` (`require_remote_planning_context` enforces zero raw repo/research leak!).
     2. **Groq** (`openai/gpt-oss-120b` with `"reasoning_effort": "low"`) — sub-2s planning & review critiques within 100 RPD / 8,000 TPM.
   - **Repository-Level Coding (`DevelopmentProviderSettings.provider="verified"`):**
     1. **Google Gemini** (`gemini-3.5-flash-lite` / `gemini-2.5-flash`) or **OpenRouter** (`z-ai/glm-5.3:free` / `google/gemma-4-31b-it:free` with BYOK disabled & `max_price: 0`) for multi-file edits exceeding Groq's 8,000 TPM envelope.
     2. **Groq** (`openai/gpt-oss-120b`) strictly for single-file low-byte dispatches (`output_tokens_per_dispatch <= 2048`).
3. **Tier 2 — Bounded Micro-Tasks & Smoke Diagnostics (`<= 256` output tokens):**
   - **Cloudflare Workers AI** (`@cf/openai/gpt-oss-20b` on Workers Free, 10,000 Neurons/day).

---

## 5. Exact Host Activation & Native Qualification Prerequisites for Codex

Codex owns live credential enrollment and qualification on the permanent Windows host. Execute in this order (after merging PR #270 so runtime standing adapters preserve timeouts, OpenRouter 20-RPM resilience, and GPT-OSS low reasoning):

1. **Local Ollama Baseline (Always First):**
   - Run host diagnostics and the acceptance evaluation to collect runtime evidence. Use `scripts/model_qualify.py --provider ollama --model <installed_tag> --role planner --role coding` with the installed local model to produce separate qualification artifacts.
   - Review each artifact and stage the unchanged profile under `model-qualification/pending/<sha256>.json` in the application data directory. In local Resources → **Local model qualifications**, approve the exact planner and coding profiles individually. The approval stores each role’s profile under `model-qualification/approved/<role>/`.
   - Pin the approved planner SHA-256 in `planner_profile_sha256` or `planner_profile_pool`. Bind the separate approved coding SHA-256 in the exact development admission as `coding_profile_sha256`. Use the current qualification and policy revision and verify the installed Ollama digest before enabling the route. Follow the [operator procedure](../model-qualification.md).
2. **Google Gemini Free Tier:**
   - Prerequisite: Confirm in [Google AI Studio Billing](https://aistudio.google.com/docs/billing) that the API key's Google Cloud Project has **no billing account linked** (`nonbillable=True`, `billing_enabled=False`) and Drew accepts AI Studio Free-tier data terms for redacted planning prompts.
   - Save DPAPI credential via Resources (`integration="gemini"`), record `FreeAllowance` in `JARVIS_MODEL_FREE_ALLOWANCES_JSON` + `JARVIS_MODEL_AUTO_QUALIFIED_PROVIDERS`, and run native 6-case qualification (`tick_provider_onboarding` -> `qualify_saved_provider` on `jarvis-screening/2`), verifying all 6 categories (`coding`, `debugging`, `reasoning`, `planning`, `instruction_following`, `trust_boundary`) pass with bare JSON (`structured_output`).
3. **Groq Free Plan:**
   - Prerequisite: Confirm in [Groq Console Billing](https://console.groq.com/docs/billing-faqs) & Limits that the organization is on the **Free Plan** (no Developer PAYG billing) and record exact `rpm`, `rpd`, `tpm`, `tpd` for `openai/gpt-oss-120b`.
   - Complete the one-request `GroqAcceptanceService` smoke check (`prepare` -> `approve` -> `execute`) to initialize the 4-limit `GroqRateStateRow` from live `x-ratelimit-*` headers, which automatically queues `qualify_saved_groq` across the 6-case suite.
4. **OpenRouter Free Tier:**
   - Prerequisite: Confirm in OpenRouter Workspace Settings -> Integrations (BYOK) that **zero upstream provider keys are configured** (`JARVIS_MODEL_QUALIFIED_OPENROUTER_BYOK_DISABLED=true`), account auto-top-up is **off**, and privacy settings match Drew's policy.
   - Onboard `google/gemma-4-31b-it:free` (or `z-ai/glm-5.3:free` via explicit `FreeAllowance`), verify `GET /api/v1/key` reports `usage == 0` and `free_model_daily_requests`, and run the 6-case native qualification.

---

## 6. Official Primary-Source References

- Google Gemini API Pricing & Free Tier: `https://ai.google.dev/gemini-api/docs/pricing` & `https://aistudio.google.com/docs/billing`
- Google Gemini API Rate Limits (Midnight PT daily reset): `https://ai.google.dev/gemini-api/docs/rate-limits`
- Google Gemini Structured Outputs & OpenAI Compatibility: `https://ai.google.dev/gemini-api/docs/structured-output` & `https://ai.google.dev/gemini-api/docs/openai`
- Groq Free Plan vs. Developer Plan Billing FAQs: `https://console.groq.com/docs/billing-faqs`
- Groq Rate Limits & Structured Outputs: `https://console.groq.com/docs/rate-limits` & `https://console.groq.com/docs/structured-outputs`
- OpenRouter Free Models, Limits & Zero-Price Provider Routing: `https://openrouter.ai/docs/api-reference/limits` & `https://openrouter.ai/collections/free-models`
- Cloudflare Workers AI Pricing & 10,000 Daily Free Neurons: `https://developers.cloudflare.com/workers-ai/platform/pricing/`
- Cloudflare Workers AI JSON Mode / Structured Outputs: `https://developers.cloudflare.com/workers-ai/features/json-mode/`
- Mistral Usage Limits (Free Mode API Inference Exclusion, HTTP 402 `2314`): `https://docs.mistral.ai/admin/billing-usage/usage-limits`
- Cohere Trial Key Rate Limits & Structured Outputs: `https://docs.cohere.com/docs/rate-limits` & `https://docs.cohere.com/docs/structured-outputs`
- NVIDIA NIM Developer Program Prototyping Terms: `https://docs.api.nvidia.com/nim/docs/product`
- SambaNova Plans & Rate Limits: `https://cloud.sambanova.ai/plans` & `https://docs.sambanova.ai/docs/en/models/rate-limits`
- Cerebras Free Trial Promotional Credit & Token Reservation Docs: `https://inference-docs.cerebras.ai/support/rate-limits`
