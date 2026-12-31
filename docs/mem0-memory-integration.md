# Mem0 in local Home memory

JARVIS uses Mem0 OSS 2.2.1 as an optional recall backend. Its public
`Memory.add` and `Memory.search` methods build and query a temporary in-process
Qdrant collection. The SDK's history uses in-memory SQLite. Each request closes
both. The JARVIS database owns durable records, provenance, review, corrections
and deletion.

Hindsight's documented Windows and embedded Python deployment methods use
PostgreSQL, including pg0 for the embedded installation. Windows command policy
rejected the earlier isolated server launch. Mem0's Python library fits the
existing single-process recall path and requires no additional listener,
PostgreSQL instance or background worker. [Hindsight installation](https://hindsight.ai/oss/developer/installation),
[Mem0 OSS configuration](https://github.com/mem0ai/mem0/blob/main/docs/open-source/configuration.mdx),
[Mem0 license](https://github.com/mem0ai/mem0/blob/main/LICENSE)

## Enable and roll back

1. Install the optional SDK in the API environment with
   `python -m pip install -e "./apps/api[memory]"` from the repository root.
2. Set `JARVIS_MEMORY_RECALL_BACKEND=mem0` and configure the exact installed
   embedding tag and digest from the cloud-disabled loopback Ollama server.
   [Home memory settings](home-memory-context.md)
3. Set `MEM0_TELEMETRY=false` and `MEM0_DIR` to an absolute dedicated local
   directory in the API **process environment**. Install the minimal SDK.
   JARVIS falls back if fastembed or spaCy is present because those extras can
   trigger model downloads.
4. Restart the API and enable workspace recall in Personal Memory. Conversation
   recall and project controls continue to apply.

To roll back, set `JARVIS_MEMORY_RECALL_BACKEND=native` and restart the API.
The browser contract and database schema support both settings. Home memory
saving and Personal Memory inspection, search, correction and deletion use
the same records. The manual preview continues to show keyword matches.

## Lifecycle and privacy

JARVIS selects approved, unexpired records from the project and eligible
workspace defaults. Project topic overrides and exclusion of instructions apply
before indexing. It embeds the redacted query and up to 96 redacted candidates
with the digest-verified local model in batches of up to 25. The Mem0 vector
request budget is seven seconds. On failure, native recall uses its existing
24-record shortlist and keyword fallback.

Mem0 receives only the snapshot and prepared vectors. Its inference client is
disabled, and JARVIS supplies the keyword arm. Home creates bounded context
from the original JARVIS records, including provenance. Edits and deletion apply
on subsequent requests because each snapshot is rebuilt. JARVIS retains exact
deduplication, topic-conflict checks, source-turn validation and approval
for uncertain suggestions. Automatic extraction, consolidation and inferred
relationships are outside the initial integration.

## Isolated validation

| Metric on the 126-scenario suite | Native | Integrated Mem0 |
| --- | ---: | ---: |
| Recall cases passed | 67/78 | 73/78 |
| Correct first results on positive cases | 55/66 | 61/66 |
| Relevant records in the first three | 61/72 | 67/72 |
| Mean precision in the first three | 69.44% | 78.54% |
| Older paraphrases with 66 eligible records | 0/6 | 6/6 |
| Correct abstentions | 12/12 | 12/12 |
| Canonical lifecycle checks on shared SQLite records | 48/48 | 48/48 |

The run evaluated the actual production adapter and Mem0 SDK with identical
prepared local Ollama vectors. It recorded zero fallbacks. The recall gain
comes from the expanded candidate pool. Median ranking time was 2.70 ms for
native scoring and 28.94 ms for Mem0 with snapshot construction in the first
run, and 1.32 ms and 16.24 ms in the final repeat. These timings exclude
embedding. The 96-record cap still limits larger collections.

In a separate loopback test using actual Ollama calls, native recall over
24 documents took a warm median of 1.18 seconds and Mem0 over 96 documents
took 2.13 seconds. Mem0 returned the oldest target in all five calls. The
test process's resident set measured 47.8 MiB after native recall and
127.8 MiB after loading and running the SDK. The figures include process
dependencies and exclude Ollama's own process memory.

Use `--compare mem0-integrated` with the
[competitive benchmark](competitive-memory-evaluation.md) to reproduce the
comparison. The isolated run used synthetic data, a copied installed embedding
model, cloud-disabled loopback Ollama, and no paid services.
