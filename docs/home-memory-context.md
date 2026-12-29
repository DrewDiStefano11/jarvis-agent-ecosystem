# Local Home memory context

The Home context builder is ready to call from the ordinary conversational path
after that path verifies its configured model is installed locally. The integration
point is after model digest verification, before the local text request is
constructed. Pass the ID from the user submission for a follow-up, or no ID for
the first turn. The first turn can use opted-in workspace memory. Existing threads
use their saved project scope and recall setting. Keep the existing emergency-stop
checks and capacity admission around the call.

This module accepts only the configured loopback Ollama chat model and rejects
cloud model names before reading memory. Do not call it from operational fact
ranking, structured replies, or qualified hosted chat. Saved records are JSON
reference data with source labels. They appear before the current text in the
final user-role message. Automatic recall excludes saved instructions before
ranking candidates and applying recall limits. The memory manager and manual
preview still include saved instructions. The fixed system prompt governs the
response and the current user message is always last.

The builder caps UTF-8 message content at 10,000 bytes, including the system
prompt and the current message. Saved memory, including serialization, uses at
most 1,600 bytes. History uses recent complete user/assistant pairs, up to six,
with each message limited to 1,200 bytes. The input cap measures content bytes.
Ollama's model-specific token window and output reserve still govern inference.

Live Home wiring follows reconciliation of #276 and #279. Until then this
module makes no provider requests and is not used by the live chat route.
