# Home memory retrieval evaluation

The implementation starts from `15ad36a4`, the local intelligence continuity
revision based on `origin/main` at `70a20a18`. The earlier conversation benchmark
evaluates chat behavior and model qualifications. Personal memory and Home tests
already cover migration, project boundaries, durable corrections, expiration,
deletion, and opt-in recall. They did not measure paraphrase retrieval.

## Synthetic comparison

The comparison used six saved user statements and eight subsequent questions.
The same corpus and `all-minilm:latest` Ollama vectors were used for each
semantic ranker. The baseline used Home's stop-word filtering and substring
ranking from `15ad36a4`. Each positive query has one expected record. Two
unrelated questions have no expected results. Top-1 counts correct abstentions.
Recall@3 counts expected records in the first three results for positive queries.

| Recall method | Top-1 including abstentions | Recall@3 on positives | Correct abstentions |
| --- | ---: | ---: | ---: |
| Previous Home substring matching | 4/8 | 3/6 | 1/2 |
| Whole-word keyword fallback | 4/8 | 2/6 | 2/2 |
| Whole-word keywords plus local embeddings | 7/8 | 5/6 | 2/2 |
| sqlite-vec 0.1.6 cosine ranking | 7/8 | 5/6 | 2/2 |
| Mem0 OSS 2.2.1 Qdrant adapter, local dense search | 7/8 | 5/6 | 2/2 |

| Saved statement | Follow-up question |
| --- | --- |
| I prefer silent notifications. | Should alerts make a sound? |
| Northstar uses PostgreSQL for durable event storage. | Which database persists the audit trail? |
| Design review was moved to Thursday. | When is the design review? |
| I am vegetarian when ordering lunch. | What meals suit my meat-free diet? |
| Backups are retained for thirty days. | How long can snapshots be recovered? |
| The office printer uses cyan cartridges. | Which color cartridges does the office printer use? |
| No relevant record | How do I reseal a leaking window? |
| No relevant record | How tall are the Alps? |

The database question still missed. Its intended record scored 0.352 and an
unrelated backups record scored 0.365, below the 0.45 threshold. Lowering the
threshold alone would retrieve the wrong record first. Whole-word ranking
removed spurious matches on the article “a” and on “use” inside “uses”.
The earlier matcher happened to return the right alert preference first on a
broad tie while also selecting five unrelated records.

The comparison ran against a separate loopback Ollama 0.40.23 instance using a
copy of the installed embedding model, with cloud disabled. Two warm calls
through the production adapter scored six candidates in 1.92 and 3.87 seconds
under concurrent validation load, including model catalog verification
and local inference. The evaluation measures retrieved records. Generated
reply accuracy and production latency require separate evaluation.

## Integration decision

- Mem0's OSS design separates extraction, embeddings, and vector storage. The
  experiment used its Qdrant retrieval component with local in-memory storage
  and telemetry disabled. Mem0's Ollama embedding adapter can pull a missing
  model. JARVIS keeps its existing approval and SQLite record lifecycle and uses
  a digest-pinned Ollama adapter that falls back to keywords when the model is
  absent. The Home editor uses a reviewable excerpt of the user turn. Mem0's
  model-based extraction was outside this benchmark. [Mem0 local Ollama cookbook](https://github.com/mem0ai/mem0/blob/main/docs/cookbooks/companions/local-companion-ollama.mdx)
- sqlite-vec matched the local cosine ranking on this corpus. Each candidate
  batch is capped at 24 rows, and the current design computes fresh vectors so
  edits, deletions, and expiration need no index synchronization. An extension
  and its deployment lifecycle would add dependencies without improving this
  benchmark. [sqlite-vec project](https://github.com/asg017/sqlite-vec)
- Letta distinguishes pinned memory blocks and tool-accessed archival search.
  Pinning these six synthetic records would also include all of them for both
  unrelated questions. Adopting Letta's agent and archive tool lifecycle would
  duplicate JARVIS's existing Home runtime and source controls. This was an
  architecture comparison. [Letta memory blocks](https://docs.letta.com/v1-sdk/memory/memory-blocks), [Letta archival memory](https://docs.letta.com/v1-sdk/memory/archival-memory)

Source capture tests exercise a preference, an explicit remember request, a
first-person project statement, and questions that leave the editor blank.
The API fixtures verify project scope, opt-out, approved sources, fallback,
correction, deletion, and the content actually sent to a local Home model.

## Local validation

- Backend Ruff and CI test-file assignment passed. The memory, Home, and
  conversation-evaluation suites passed 424 tests during implementation.
  A focused rerun on the final backend changes passed 34 tests.
- Frontend typecheck, ESLint, and production build passed. The full Vitest
  rerun passed 524 tests with two workers and a 15-second test timeout after
  the default parallel run hit timing failures on this host.
- The full serial backend suite was stopped after the relevant suites passed.
  The feature branch is in the isolated worktree and awaits publication
  authorization.
