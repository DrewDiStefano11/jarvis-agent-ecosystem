# Competitive memory evaluation

## Decision under the previous selection threshold

The subsequent integration request removed the 85-point requirement. See the
[Mem0 integration and validation](mem0-memory-integration.md) for the current
optional framework path and wider candidate results.

Retain the native SQLite-backed JARVIS memory implementation and the existing
opt-in Ollama recall. No measured external component met 85/100 or improved
retrieval under the same candidate and privacy constraints. A native full-scope
diagnostic recovered the same older facts as either external vector component.
This evaluation adds a reusable benchmark and no application runtime dependency.
The earlier [eight-question pilot](memory-retrieval-evaluation.md) remains
separate preliminary evidence.

## Eligibility and resource comparison

Eligibility applies to a specific integration surface. A local install or a
documented delete endpoint alone does not establish parity with JARVIS's
operator authorization, source ownership, revision handling, and long-term
deletion. A component can qualify for benchmarking while the full framework
requires additional evidence.

| Candidate | Surface, license, and local dependency | Eligibility and evidence |
| --- | --- | --- |
| JARVIS native | Existing SQLite, Alembic and optional loopback Ollama. Reuses existing Home and Personal Memory. | Baseline. Measured scoped recall, record lifecycle and database reopen. |
| Hindsight | MIT memory service. Native Windows installation with embedded PostgreSQL/pgvector, local Ollama and optional reranking. The slim test environment with pg0 installed contained 199 Python distributions, including tooling. | Upstream rank fusion eligible as a selective component and measured. The Windows command policy rejected the isolated server launch. The full retain/reflect package would introduce a second durable memory bank, and JARVIS correction/delete parity and service consumption remain unverified. [License](https://github.com/hindsightai/hindsight/blob/main/LICENSE), [installation](https://hindsight.ai/oss/developer/installation), [storage](https://github.com/hindsightai/hindsight/blob/main/hindsight-docs/docs/developer/storage.md) |
| Mem0 | Apache-2.0 memory library. Configurable Ollama extraction/embeddings and vector store. The tested component is its in-process dense Qdrant adapter with telemetry disabled. | Dense adapter eligible and measured inside JARVIS's eligibility and revision policy. Full Mem0's write and history lifecycle would need reconciliation with JARVIS, including approved corrections and deletion of derived data. Generative extraction remains unverified. [License](https://github.com/mem0ai/mem0/blob/main/LICENSE), [local configuration](https://github.com/mem0ai/mem0/blob/main/docs/cookbooks/companions/local-companion-ollama.mdx) |
| Honcho | AGPL-3.0 memory and peer-modeling service. Requires PostgreSQL with pgvector and feature-specific inference configuration. Upstream documents conclusion and source-session deletion. | Full service did not qualify for a local run. The Docker engine was unavailable on this host, and the screened configuration would require a separate database plus a peer/session and derived-conclusion lifecycle. License suitability and parity for exact-record edits remain unverified. [License](https://github.com/plastic-labs/honcho/blob/main/LICENSE), [setup](https://github.com/plastic-labs/honcho/blob/main/README.md), [deletion changes](https://github.com/plastic-labs/honcho/blob/main/CHANGELOG.md) |
| Graphiti | Apache-2.0 temporal graph library. Supports OpenAI-compatible local inference, structured extraction and a separate graph backend. | No eligible integration identified. The reference server has no authentication. An embedded library approach would still require a graph backend and proof that source-turn edits and deletion reconcile graph-derived facts across project scopes. [License](https://github.com/getzep/graphiti/blob/main/LICENSE), [library](https://github.com/getzep/graphiti), [reference server](https://github.com/getzep/graphiti/blob/main/server/README.md) |
| Cognee | Apache-2.0 graph memory SDK. An embedded deployment can use SQLite, LanceDB and Ladybug files, with separate relational, vector and graph layers. | No eligible integration identified. The local setup is plausible, but the evaluated topology duplicates derived state and no adapter verified atomic scope, updates and deletion across those stores. [License](https://github.com/topoteretes/cognee/blob/main/LICENSE), [storage and deployment](https://docs.cognee.ai/how-to-guides/cognee-sdk/deployment/index) |
| Letta | Apache-2.0 stateful agent runtime with local mode and an App Server. Memory blocks and archival recall operate within Letta's agent model. | Full runtime excluded because it would duplicate Home orchestration and memory lifecycle. No standalone measured component showed a benefit over JARVIS's bounded prompt and archive search. [License](https://github.com/letta-ai/letta/blob/main/LICENSE), [self-hosting](https://docs.letta.com/self-hosting), [archival memory](https://docs.letta.com/v1-sdk/memory/archival-memory) |
| Supermemory | MIT public SDKs and components. The separately distributed local server supports local inference and has a free Lite allowance for up to 10,000 documents. | Excluded from open-source engine selection. The vendor describes the downloadable memory engine as built from a non-public codebase. SDK availability does not provide an open engine. [Repository license](https://github.com/supermemoryai/supermemory/blob/main/LICENSE), [local engine](https://supermemory.ai/docs/self-hosting/overview) |
| sqlite-vec | Apache-2.0 option, loadable native SQLite extension with a Windows Python wheel. No model, service or extraction dependency. | Eligible as a selective ranker. The test loads it only into a disposable in-memory database and uses identical eligible candidate vectors. A durable vector index would require additional synchronization validation. [License](https://github.com/asg017/sqlite-vec/blob/main/LICENSE-APACHE), [extension](https://github.com/asg017/sqlite-vec) |

## Reusable benchmark

The fixture contains six synthetic projects and 126 checks. It includes 78
recall queries and 48 lifecycle checks. The latter exercise topic conflicts,
normalized duplicates, correction and stale revisions, exact turn provenance
beyond the Home display window, uncertain suggestions before and after review,
deletion, per-conversation opt-out and instruction exclusion, and reopening the
same migrated SQLite database. The expiry cases place a stored record beyond its
validity period. The multi-step cases require both the roster and contact records
in the top three. They test source selection for a reasoning task.

Each positive case passes when all expected records are in the first three.
Each negative case passes when recall returns an empty list. Precision averages
the fraction of relevant items among up to three returned items across the
positive cases, counting an empty result as zero. Ranking and controls are
scored separately, and the JSON includes each project and scenario result.

The shared vectors used `all-minilm:latest`, 384 dimensions and manifest
`1b226e2802dbb772b5fc32a58f103ca1804ef7501331012de126ab22f67475ef`.
Ollama 0.40.23 ran on a separate, cloud-disabled loopback listener, with CPU
inference and two model threads. The host reported about 31.6 GiB total RAM and
10.7 GiB available to that process at startup. Embedding 175 unique benchmark
inputs in batches took 2.28 and 4.56 seconds in two runs. This is aggregate
offline inference time. The rankers replay the same vectors, the same scope
checks, the same minimum cosine score, and the same candidate budget. Hindsight
1.4.1's upstream reciprocal-rank implementation combined the existing JARVIS
keyword and semantic arms. Its graph, temporal arm, server, and extraction path
were outside that component measurement.

| Configuration | Passed recall cases | Top-1 positives | Relevant records found at 3 | Mean precision at 3 | Correct abstentions |
| --- | ---: | ---: | ---: | ---: | ---: |
| Substring matching reference with current lifecycle | 54/78 | 48/66 | 54/72 | 56.57% | 6/12 |
| Current exact-word keyword fallback | 60/78 | 48/66 | 54/72 | 59.09% | 12/12 |
| Current native hybrid | 67/78 | 55/66 | 61/72 | 69.44% | 12/12 |
| sqlite-vec 0.1.6 cosine plugged into the same ranker | 67/78 | 55/66 | 61/72 | 69.44% | 12/12 |
| Mem0 2.2.1 Qdrant dense component in the same ranker | 67/78 | 55/66 | 61/72 | 69.44% | 12/12 |
| Hindsight 1.4.1 reciprocal-rank fusion | 67/78 | 55/66 | 61/72 | 69.44% | 12/12 |

Median scoring-only times in the final run were 2.27 ms for native Python,
0.06 ms for sqlite-vec, and 2.41 ms for Mem0 dense. The upstream Hindsight
fusion step took 0.04 ms after the existing keyword and semantic scores.
sqlite-vec saved about 2.2 ms with prepared vectors. These timings exclude
the Ollama request, SQLite candidate selection, and initialization.

| Scenario group | Native hybrid passes |
| --- | ---: |
| Basic fact, cross-conversation, historical decisions, changing fact, expiry, project scope, procedures, multi-step source selection, irrelevant rejection, and large exact lookup | 6/6 each |
| Long-term preference paraphrase | 4/6 |
| Related fact paraphrase | 3/6 |
| Old paraphrase in an extended collection | 0/6 |
| Lifecycle controls, including SQLite integrity and foreign-key checks after reopening | 48/48 plus clean integrity checks |

All three cosine backends recovered the old paraphrase in **6/6** cases when
given all 66 eligible records per extended project. This diagnostic bypassed
the 24-candidate production limit using prepared synthetic vectors. It isolates
a shortlist coverage gap shared by the tested configurations. It does not
validate a production-ready full scan or a durable index, and the repeated
extended-case wording limits generalization.

## Weighted ranking

Scores apply to the tested configuration inside JARVIS, so a retrieval
component inherits only the lifecycle capabilities supplied by JARVIS. Unverified
capabilities earn zero verified credit. Unmeasured full frameworks have no
numeric score. Scores use the 100-point weighting from the request.

| Criterion and evidence rule | Weight | JARVIS | Hindsight RRF extracted | sqlite-vec | Mem0 dense |
| --- | ---: | ---: | ---: | ---: | ---: |
| Retrieval accuracy, 10 × 61/72 record Recall@3 + 5 × 55/66 first rank | 15 | 12.64 | 12.64 | 12.64 | 12.64 |
| Long-term memory, cross-thread, historical, large exact, large paraphrase, and reopen checks · 24/30 | 10 | 8.00 | 8.00 | 8.00 | 8.00 |
| Extraction and consolidation, 2 for tested user-reviewed excerpts and 3 for exact duplicate controls. Automatic extraction and semantic consolidation unverified | 10 | 5.00 | 5.00 | 5.00 | 5.00 |
| Temporal updates, 3 each for latest value and expiry, 2 for same-topic conflict. General as-of reasoning unverified | 10 | 8.00 | 8.00 | 8.00 | 8.00 |
| Context relevance, 5 × 0.6944 mean precision + 5 × 12/12 abstention | 10 | 8.47 | 8.47 | 8.47 | 8.47 |
| Personalization and relationships, 5 × 4/6 preference + 3 × 6/6 two-source retrieval. Relationship inference unverified | 10 | 6.33 | 6.33 | 6.33 | 6.33 |
| Persistence, 3 for reopen and 2 for integrity and foreign keys | 5 | 5.00 | 5.00 | 5.00 | 5.00 |
| Correction, deletion and source provenance, 2/1.5/1.5 from lifecycle checks | 5 | 5.00 | 5.00 | 5.00 | 5.00 |
| Efficiency, 4 for the measured CPU path, 3 for bounded ranking in the interactive budget, 3 for no extra inference service in the tested component deployment | 10 | 10.00 | 10.00 | 10.00 | 10.00 |
| Integration, 4 for one durable record owner, 3 for compatible scope and record contracts, 3 for no extra runtime dependency. The extracted RRF column grants the last 3 optimistically for a dependency-free implementation | 10 | 10.00 | 10.00 | 7.00 | 7.00 |
| Maintainability, 2 for repeatable versions/evidence, 2 for coverage by existing boundaries, up to 1 for upkeep. Upstream fusion and the extension add upkeep. The Mem0 adapter also adds an SDK/vector dependency surface | 5 | 5.00 | 4.00 | 4.00 | 3.00 |
| **Total** | **100** | **83.44** | **82.44** | **79.44** | **78.44** |

The evidence does not support crossing the 85-point threshold with any tested
option. The component experiments also had no five-point gain or unique
critical improvement. Full framework behavior for Honcho, Graphiti, Cognee,
Letta, Supermemory and the Hindsight/Mem0 end-to-end write and reasoning paths
remains unverified. Generated-answer accuracy and independent deployment
latency/resource trials are outside this benchmark.

## Reproduce

Run from `apps/api` with the normal API development environment. The default
run uses only synthetic data, an isolated migrated database, and local keyword
ranking. Alembic receives an explicit temporary DB URL.

```powershell
python -m app.model_evaluation.memory_benchmark
```

For the vector comparison, use a separate Ollama listener containing the
specified embedding model and a scratch evaluation environment. Optional
evaluation-only distributions are `sqlite-vec==0.1.6`, `mem0ai==2.2.1`, and
`hindsight-api-slim==1.4.1`. Add them only to the benchmark environment. Set
`MEM0_TELEMETRY=false` and `MEM0_DIR` to a fresh scratch directory before loading
Mem0. The Hindsight comparator calls only its fusion function.

```powershell
python -m app.model_evaluation.memory_benchmark `
  --ollama-endpoint http://127.0.0.1:17690 `
  --embedding-model all-minilm:latest `
  --embedding-digest 1b226e2802dbb772b5fc32a58f103ca1804ef7501331012de126ab22f67475ef `
  --compare sqlite-vec mem0 hindsight-rrf
```

This evaluation builds on `15ad36a4` in `codex/long-term-memory-1231`. The
tested branch contains current remote main `70a20a18` and supervised activation
source revision `ab269f85`. This establishes source ancestry. Production
deployment and live activation acceptance were outside the isolated run.

Backend Ruff and 35 focused tests passed, including the offline benchmark and
the Home memory-path tests. The component run was repeated on the final
benchmark code and reproduced the recall results. The previous worktree
validation recorded 524 Vitest passes plus frontend typecheck, ESLint and
build. This evaluation adds no frontend changes on top of that result. Hosted
CI and external review await authorization to publish the branch.
