# Model intelligence and inference efficiency

The review started at main revision `c84f07f64b9ec07e8da27865e53ae9a9e046b365`.
[#256](https://github.com/DrewDiStefano11/jarvis-agent-ecosystem/pull/256),
[#265](https://github.com/DrewDiStefano11/jarvis-agent-ecosystem/pull/265), and
[#266](https://github.com/DrewDiStefano11/jarvis-agent-ecosystem/pull/266) were
already present. The two drafts below were open at the ownership check.

| Area | Status at the ownership check |
| --- | --- |
| Adapter, discovery, configuration | Implemented. Ollama and the compatible adapter have discovery paths. Provider configuration saves and retests catalogs, assignments and provider profiles. A discovered model needs its own qualification and route evidence. |
| Qualification, acceptance, benchmarks | Implemented. Separate fixture, manual, provider screening and installed role qualification paths record different evidence. Models already exposes screening and benchmark history. |
| Capacity, rate limits and zero-cost controls | Implemented for supported routes. Durable request budgets, account allowances, provider quota observations, retry bounds and explicit fallback policy govern inference. Settings links to Models. Shared slot counts indicate held capacity, including uncertain calls. Provider quota coverage and freshness vary. |
| Unified pool and usage history | Pending in [#290](https://github.com/DrewDiStefano11/jarvis-agent-ecosystem/pull/290). The draft extends Models and hosted Resources with search, filters, model details, quota provenance and separate 24-hour and seven-day ledgers. Some native attempts lack exact identity or outcome. |
| Qualified Home and reported cost | Pending in [#279](https://github.com/DrewDiStefano11/jarvis-agent-ecosystem/pull/279). The draft owns qualified Home dispatch and reported free-cost checks. |
| Task-specific selection | Partially implemented. Explicit requests, configured capability assignments, role evidence, local preference, context checks on supported planning paths and exact hosted allowance checks already apply. The router now records the rule that chose the routed model. There is no general context-fit and load-aware ranking across providers. |
| Full model telemetry and operator preferences | Missing in the reviewed pool. Per-task-category totals, comprehensive per-model live activity, a provider-billing ledger and model favorites are not available. Existing assignments are the operative model preferences. Cross-route totals need compatible request identity and settlement evidence. |

This branch changes three model-owned paths on main. It batches installed
qualification checks into one catalog read per provider, reuses exact default-model
observations within a loopback Ollama routing pass, and bounds slow host resource
sampling during admission. The router adds model selection provenance to existing
response metadata. The scheduling fixture checks the stale-pin and manifest-drift
cases, and HTTP fixtures exercise missing default models and alternate-model probes.

The branch has no source-path overlap with #279 or #290. It shares existing test
files with #284, #286 and #287. The capacity regression is separate from the
parallel-router fixture those drafts update.
