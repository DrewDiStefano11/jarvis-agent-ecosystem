# Jarvis Resources benchmark

Open **AI providers** in Jarvis, then **Operator Config** in Resources. Select or configure a local model operator. Save a disabled Groq profile and enter its key in the API key password field. Leave the field blank to preserve a saved key, or select **Remove stored credential** to clear it. **Check Groq model access** tests authentication and exact-model discovery without sending a generation request.

## Groq smoke test

Before preparing a request, verify the intended organization and project in Groq Console. Check the organization's Free plan and billing controls, including that inference cannot bill, spend credits or recharge. Verify the key belongs to that organization and project, the exact model is permitted, and the organization and project limits support the requested inference. Use the effective current RPM, RPD, TPM and TPD limits. Historic screenshots and public defaults cannot establish current account eligibility.

Supply fresh evidence through **One-request Groq acceptance** as described in [provider configuration](provider-configuration.md). Review the exact request and approve the displayed hash. The existing acceptance flow reserves capacity before sending, permits one physical request, and records unknown outcomes without retrying. It does not require Ollama. An invalid or missing response can leave the result unscored.

Open **Benchmark results** and select **Refresh benchmark results** to see the most recent 50 accepted, incomplete or failed smoke runs for the native instance. Each scored run measures the fixed, model-only instruction-following task `instruction-json-001` in `groq-smoke/1`. The validator requires one completed choice for the exact model, valid usage within the reservation, and a JSON object with only the field `ok` set to boolean true. The validated answer earns 1 point. Old acceptance rows without captured measurements remain unscored. Quota initialization is reported independently from quality. Latency measures time from dispatch through the response body, excluding validation and persistence.

Use **Export JSON** for the full result projection or **Export CSV** for summary rows. The exports omit account evidence, credential fingerprints, credentials and provider error bodies. The only captured answer is the validated JSON value. Provider usage appears only when validated. The zero-dollar paid ceiling records authorization and is not a provider billing receipt.

## Deployment audit

- PR #202 targets `main` at head `4aff0f7cb31448bbce19d81f241a90a6d68344de`. Draft PR #203 targets its branch at head `09554463f35a3eaf9d20fa5cd7f5746eaf62456a`.
- The existing Jarvis UI is `apps/web`; `apps/api` owns native configuration, audit, quota and inference. The Vercel project has ready previews, but the showcase uses read-only data. The visible Render service tracks the separate historical provider-capacity branch and runs its earlier Provider Lab.
- Native profile configuration registers 18 integrations. Some support catalog access and fewer have fixed runtime adapters. Catalog status, account evidence and native acceptance each establish different facts. Remote credential entry in the existing Jarvis dashboard still needs an authenticated deployment boundary and isolated, expiring Linux credential protection. The host uses DPAPI.
- The evaluator under `app/model_evaluation` already provides deterministic fixtures, local-only model routing, comparison and reports. This first smoke result reuses native Groq dispatch instead of admitting cloud providers into the local evaluator. Screening, multi-model comparison and tool-assisted evaluation have no measured results yet.

[Groq organization limits](https://console.groq.com/settings/organization/limits) · [Groq rate limit documentation](https://console.groq.com/docs/rate-limits)


## Test an individual model

Resources offers an individual prompt alongside the standardized screenings.
Choose a saved disabled Groq, Gemini, or OpenRouter profile with an exact model.
Select current verified account evidence, enter a prompt of up to 2,000 characters,
and prepare the one-request plan. Approve the exact plan to dispatch. Review the
response, latency, and reported token usage or the normalized provider error.
The API consumes approval before dispatch and shares quota with live screening.
It stores neither the prompt nor the answer in benchmark history. Only the plan
digest and the consumed marker are retained for replay protection.

The separate benchmark continues to measure standardized cases. A manual answer
and a screening result confer no runtime role or provider activation.


### Kilo manual tests

Select a named `provider/model:free` from the Kilo catalog. Kilo auto-routing
aliases are excluded. Provide current account and model evidence matching the
saved key fingerprint, a verified request window, and the
`resources-screening:kilo` quota scope. Kilo evidence must include
`"external_billing_enabled": false` after checking the account for connected
upstream provider keys and linked billing. The catalog confirms model
visibility. Account eligibility and available quota are separate checks.

The request uses the fixed Kilo Gateway endpoint and requires the response
to identify the exact requested model. Kilo is available only in the manual
test flow. See the [Kilo model catalog and routing policy](https://kilo.ai/docs/gateway/models-and-providers)
and [upstream billing rules](https://kilo.ai/docs/gateway/authentication#bring-your-own-key-byok).


### Typhoon, Cohere, and AIHubMix manual tests

Typhoon accepts only the two documented free research chat models. Cohere
uses its OpenAI compatibility endpoint and requires `key_tier` of `trial` or
`evaluation` in the evidence for the saved key. Its trial allowance cannot
exceed 1,000 calls in the observed monthly window.

AIHubMix supports the no-top-up trial. Evidence must include the current
remaining request units, the chosen model's request weight, and
`fallback_disabled: true` after verifying key-level fallback and mapping
settings. All models on the verified account share the trial bucket. The
fixed ledger window defaults to `1970-01-01T00:00:00Z` through
`2100-01-01T00:00:00Z` and never admits a rolling reset. Use a fresh
`verified_at` and `valid_until` for each account observation. The provider's
HTTP 200 depleted-trial notice closes the bucket as a quota error.

These paths provide individual prompt responses. They do not add production
routing roles or standardized benchmark eligibility.

## Conversational evaluation

The existing acceptance CLI also runs versioned, synthetic conversation scenarios and compares installed-local model results offline. See the [conversation evaluation and permanent-host procedure](conversation-evaluation.md).
