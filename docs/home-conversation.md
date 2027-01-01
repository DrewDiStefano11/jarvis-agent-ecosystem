# Home conversations

## Optional qualified text request

Automatic Home chat remains local. A local model operator may separately
enable one-message requests with the exact verified free model. A chat
opt-in never authorizes task execution or a fallback.

In a new Home conversation, type a general question and choose **Check hosted
option**. The operator-only local query reads the currently qualified route
without sending your text or reserving capacity. Inspect the displayed
recipient, profile alias and model. **Send only this message** shares the current text and
the fixed chat instruction with that provider. Leave out sensitive data.
The ordinary send button and Enter stay local. A hosted answer starts a
separate saved thread. Subsequent messages use the local route. Availability
can change between the check and sending. No automatic fallback occurs.

1. Leave `JARVIS_HOME_QUALIFIED_CHAT_PROVIDER` empty unless a specific provider
   has been approved for user-supplied chat text. Follow [provider enrollment](provider-configuration.md)
   for verified free-only activation and the exact standing model. Require
   native planning, structured-output and trust-boundary screens. Recheck
   account limits and revocation before enabling this separate disclosure.
2. Set the variable to that one approved provider name in the protected host
   configuration. Use the local operator origin and the existing authenticated
   model operator with `models.configure`. Complete the separate synthetic
   Home check below. Consult the OpenAPI contract for
   `POST /api/conversations/qualified-turns`. Supply a fresh request UUID,
   exact integration, provider alias and model, non-sensitive text and
   `disclosure="share-this-message-only"`. Credential filters are incomplete
   by nature. Keep secrets and private content local.
3. Check that the saved answer names the expected `hosted://integration@provider/model`.
   Each request opens a separate thread. Only the fixed instruction and the
   submitted text go to the provider. No stored history, repository context,
   tool authority or live status accompanies it. Only a complete answer with
   the normal stop reason is saved. Partial, filtered or uncertain replies
   are refused without a second request. Use the local route for
   operational questions. The saved thread is visible to local Home readers.
4. Verify wrong origin, missing role, quota, stale profile, emergency stop,
   timeout and duplicate request behavior. An interrupted attempt cannot
   automatically resend. Home distinguishes rate limiting, quota or cost
   restrictions, timeouts and temporary provider outages. Resolve the outcome
   and check current capacity before explicitly starting a new request.
   Revoke the provider or clear the configuration and restart to disable.

The compatible provider adapter also rejects nonzero or malformed explicit
`usage.cost` on a free route. Non-Groq capacity is exhausted for the affected
window. Groq retains its uncertain-request accounting. This detects conflicting
evidence after a response. Only verified account controls can prevent billing.
Reconcile any discrepancy at the provider before renewing the allowance.
Recalculate worker and dispatch measurements after installing this adapter.

Home's Automatic mode sends ordinary messages down a local conversation path. The previous composer classified greetings and unrecognized questions as needing a mode before submitting any API request. Recognized workspace lookups use read-only answer cards even when a saved chat is open. The cards display alongside the chat without adding model turns. Clear goal submissions still use native goal intake and its planning consent. An explicit request to save a draft stays draft-only. In a chat thread, choose **Goal**, **Draft only**, **Research**, or **Monitor** to start separate work. Linked task steering remains an explicit action on a selected task.

### One synthetic Home check

After verifying the standing allowance and account limits, read
`GET /api/conversations/qualified-screen` on the approved local origin.
Inspect the recipient, exact model, system instruction, question and
limits. The read does not reserve capacity or contact the provider.
The synthetic question contains no operator text, task data or history.

With explicit permission for that one free test, copy only `integration`,
`provider`, `model` and `screenId` from the response data into a JSON object.
Set its `confirmation` to
`approve_one_synthetic_home_request_at_zero_cost` and send it once to
`POST /api/conversations/qualified-screen` as that operator. This is a
separate request after native qualification. Budget it separately and
ensure the provider still has capacity across all active windows.
The dashboard will never send the check on route inspection.

The plan identifies a specific grant, profile revision and successful
planning qualification. It covers a single model completion of at most
160 output tokens. Its conservative total is computed from the provider
payload, framing and output and must fit 2,304 tokens. The intercepted
Groq GPT-OSS 120B case with low reasoning reserves 1,945 tokens. Read the
actual plan before use. The upstream timeout is at most 30 seconds. The
operation has 45 seconds within a 60-second total attempt. The normal
opt-in message also has a 160-token output limit and must fit 7,500
combined tokens and the current provider quota. It is limited to 2,000
characters and 3,000 UTF-8 bytes. Only a completed response with bounded
usage and the exact model is eligible.

Read the plan again after an interruption. `ready` permits an authorized
attempt. `held` includes pending or uncertain outcomes. A `failed` case
or a held attempt cannot be submitted again under that binding. Preserve
the receipt and investigate before a new qualification. A `passed` result
checks one plain-text answer only. It neither grants permission to send
private data nor authorizes a development or independent review role.
A new qualification or grant requires its own current check.

## Runtime and authority

Questions about recent completions use up to five durable completed tasks ordered by completion time. Missing timestamps, queued tasks and active work are excluded. A task record cannot establish who performed the work or whether a release reached production.

- The loopback API verifies the configured dashboard origin. Ordinary chat accepts user text, a thread identifier, the expected turn count and a retry identifier. Home also accepts scoped [Library document attachments](document-library.md) on the local route.
- Ordinary local Home uses the configured Ollama adapter only after verifying the exact installed local manifest. The shared native inference capacity applies, and emergency stop is checked before model dispatch and before saving a reply.
- An explicit unfinished Ollama response fails the turn and stays out of saved history. A completed response with a length limit can still be saved with a visible truncation notice. After an interrupted request, wait for the existing capacity hold to clear and send again to start a new request.
- Model requests contain no tools and the service never enters goal intake, worker execution or repository mutation. Replies display as plain text. An action suggested in a reply requires a separate operator decision through the normal controls.
- Ordinary replies can use [bounded dialogue and saved memories](home-memory-context.md). Operational questions have a separate answer path. The model selects or orders verified facts, and the server renders those facts without publishing unchecked model claims. Questions about the assistant's own web, online-search, tool, file, booking, home monitoring, or execution ability use that grounded capabilities path, including when a follow-up sentence follows the question. Explanation or help requests that merely mention those topics stay on the ordinary conversation path. If an otherwise ordinary reply claims unavailable capabilities or says it already used web, tool, file, or execution access or made an appointment or courier booking, or monitored the user's home, the server replaces that prose with the same grounded limitation. The facts come from durable task records, the agent roster, approval queue, planning and worker status, the configured model registry, the local Ollama catalog and measured host resources. Catalog entries and configured routes are labeled separately. The Home chat route uses local inference even when the runtime also has verified cloud providers.
- Explicit web research and common time-sensitive public questions use a server-rendered availability reply. It says whether external sources were checked. Home can read pasted articles and compare prices or other time-sensitive facts reported in excerpts. Those requests follow the ordinary conversation path and use its existing local or qualified hosted settings. The availability turn sends a fixed ranking prompt to local Ollama without the current user query, earlier messages or saved memory. The original turn remains in Home history. Explicit requests to look up information in the conversation use ordinary dialogue and the existing recall permissions. See the [research capability and acceptance handoff](handoffs/external-knowledge.md).
- Conversation turns use the workspace database, with separate storage from goal messages. Successful turns remain available after restart. Home shows the latest 40 completed turns. Ordinary replies prioritize up to six eligible exchange pairs under a UTF-8 content budget. The request identifier deduplicates successful retries, and a pending turn is never automatically replayed.
- Document-grounded turns use scoped evidence and can be cancelled from the composer. Their questions and answers stay outside ordinary chat history sent to the model. After attachments are removed, ordinary chat can use approved memory under the conversation’s existing recall settings.

## Isolated acceptance

Run the existing FastAPI and Vite entry points in a separate worktree with separate loopback ports and a disposable database. Set `WEB_ORIGIN=http://127.0.0.1:5517`, `JARVIS_MODEL_EXECUTION_MODE=local_only`, `JARVIS_MODEL_VERIFIED_CLOUD_ENABLED=false`, `JARVIS_MODEL_OLLAMA_ENABLED=true`, and `JARVIS_MODEL_OLLAMA_MODEL` to an installed local chat model. Set `JARVIS_MODEL_OLLAMA_BASE_URL` to the isolated loopback Ollama listener. Disable the autonomous worker, remote control and simulator auto-resume for this test. Use API port `8517` and UI port `5517`, with matching `VITE_API_BASE_URL` and `VITE_WS_URL`. Set `VITE_HOME_ACCEPTANCE=true` to label live local inference, isolated runtime measurements, simulated records and unavailable production data.

From `apps/web`, run `node e2e/home-conversation.mjs` with Playwright Chromium available. On Windows, `JARVIS_BROWSER_CHANNEL=msedge` uses installed Edge. The test sends the six Home acceptance prompts and a two-turn recall check against the local model, reopens the conversation after reload, and verifies that chat left the task inventory unchanged.

The existing Campaign D cloud exception covers separately activated verified text planning. Hosted Home chat requires an explicit authorized scope and a qualified, current nonbillable route before it can be enabled. Provider acceptance remains in the separate provider workstream.

The Home and provider migrations converge at one Alembic revision. Upgrading a database that already ran either revision applies the other branch and preserves existing records.

For a bounded daily workload and permanent-host check, see [free-only inference readiness](free-only-inference-readiness.md).
