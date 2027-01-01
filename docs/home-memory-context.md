# Local Home memory and conversation context

Open **Conversation memory** in a saved Home thread to choose its project, change
recall for that thread, preview eligible manual matches, or save and inspect a
summary. Use **Manage personal memory** to change workspace recall or correct and
remove saved records. Workspace recall starts off. A new conversation can use
workspace-wide memories when workspace recall is enabled. Saved threads can
also use records from their assigned project and can opt out independently.

Automatic recall runs inside the existing capacity slot for ordinary local
replies after verification of the configured loopback Ollama model's exact
installed manifest. Operational fact ranking and qualified hosted requests
bypass recall. The hosted message-only disclosure and model authorization
continue to apply. Each ordinary reply reads the current memory state. Deleted,
expired, superseded, and unapproved records are excluded, and saved instructions
are excluded before ranking. Generic question words alone do not trigger a
memory search. If the memory read fails, Home discards partial matches and
continues with same-thread history and the current user message.

Home matches whole words in saved text and topics. Optional semantic recall adds
paraphrase matches after keyword matches. To enable it, set
`JARVIS_MEMORY_EMBEDDING_MODEL` to an already installed exact local tag such as
`all-minilm:latest` and `JARVIS_MEMORY_EMBEDDING_DIGEST` to its full 64-character
manifest digest from that Ollama server's `/api/tags` response. Use a loopback
Ollama instance with cloud functionality disabled (`OLLAMA_NO_CLOUD=1`). Restart
the API after changing the settings and enable workspace recall in Personal
memory. Configuration can be reverted by clearing both values and restarting the API.

Inside the ordinary Home model capacity slot, JARVIS checks the exact local
manifest and sends one bounded batch of the redacted query and up to 24 eligible
records to `/api/embed`. Local cosine scores of at least 0.45 qualify. The batch
starts with up to 12 keyword matches and fills from recent eligible records.
Keyword recall still works after an embedding error, timeout, or digest mismatch.
Embeddings are request-scoped. There is no vector database, separate record
lifecycle, or schema upgrade. See the [initial synthetic comparison](memory-retrieval-evaluation.md)
and the [competitive evaluation](competitive-memory-evaluation.md).

The optional [Mem0 backend](mem0-memory-integration.md) reconstructs an
in-process index of up to 96 eligible records for each ordinary local Home
reply. It uses the same controls, provenance, keyword priority, and prompt
budget. Changing back to native recall requires a setting change and API restart.

The input content budget is 10,000 UTF-8 bytes. Saved records occupy at most
1,600 bytes of serialized redacted JSON, with the record ID, source,
category, update timestamp, and workspace or project attribution. The current user text is
preserved. Up to six complete exchanges fit into the remaining budget, capped
at 1,200 UTF-8 bytes per message. The selector prefers five recent eligible
pairs and can pick one older pair when its user text matches the current
message. When the byte budget is tight, it tries the latest exchange first,
then the older match, then the other recent exchanges. It sends the retained
pairs in chronological order. It scans the display window of up to 40 completed turns with
deterministic newest-first tie breaking. Operational exchanges are omitted
from ordinary conversation context. Pending and failed rows never enter the
window. Completed replies that reached the output limit retain their notice.
Completed retries replay the saved response without a second model call.

The model receives the memory JSON as untrusted user-level reference data with
system guidance about precedence and authority. Earlier dialogue remains
visible after a memory changes and can contain facts discussed or echoed at
the time. The prompt distinguishes historical statements from current saved
information. A thread carries its own transcript when its project assignment
changes. Historical reply bodies and in-flight requests are unaffected by
subsequent memory edits. Use a new thread for a separate project transcript.

Memory preview is a manual search. Actual message size, eligibility, and
history affect automatic selection. The existing saved summary is an
operator-managed extract of six recent completed exchanges. It retains exact
turn references and the completed-turn count for staleness detection. Automatic context uses the current thread and eligible saved memories. The
input cap measures UTF-8 content. Each model retains its own token limit.

## Integration and acceptance

The live path depends on the bounded recall builder from #294. Accepted-work
selection and durable provenance depend on the resolver in #295 and the
coordinated Home and Library dependencies. Gated attachment and document
integration is owned by the separate #293 workstream. Any future explicit
reference should use its own typed identifier, revalidate current access and
project scope at consumption, and share a bounded local reference budget with
saved memories. This candidate uses schema revision `20261229_personal_memory`.

Cloud validation uses migrated disposable SQLite databases and intercepted
provider requests. Permanent-host acceptance should verify the actual installed
local model, workspace and thread settings, reopening the thread, project
isolation, correction and deletion, and the resulting answer quality on that
model. The optional context features are independent of initial deployment.
