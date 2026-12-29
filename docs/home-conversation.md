# Home conversations

## Optional qualified text request

Automatic Home chat remains local. A local model operator may separately
enable one-message requests with the exact verified free model. A chat
opt-in never authorizes task execution or a fallback.

In a new Home conversation, type a general question and choose **Check hosted
option**. The operator-only local query reads the currently qualified route
without sending your text or reserving capacity. Inspect the displayed
provider and model. **Send only this message** shares the current text and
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
   model operator with `models.configure`. Consult the OpenAPI contract for
   `POST /api/conversations/qualified-turns`. Supply a fresh request UUID,
   exact provider and model, non-sensitive text and
   `disclosure="share-this-message-only"`. Credential filters are incomplete
   by nature. Keep secrets and private content local.
3. Check that the saved answer names the expected `hosted://provider/model`.
   Each request opens a separate thread. Only the fixed instruction and the
   submitted text go to the provider. No stored history, repository context,
   tool authority or live status accompanies it. Use the local route for
   operational questions. The saved thread is visible to local Home readers.
4. Verify wrong origin, missing role, quota, stale profile, emergency stop,
   timeout and duplicate request behavior. An interrupted attempt cannot
   automatically resend. Resolve its outcome before making a new request.
   Revoke the provider or clear the configuration and restart to disable.

The compatible provider adapter also rejects nonzero or malformed explicit
`usage.cost` on a free route. Non-Groq capacity is exhausted for the affected
window. Groq retains its uncertain-request accounting. This detects conflicting
evidence after a response. Only verified account controls can prevent billing.
Reconcile any discrepancy at the provider before renewing the allowance.
Recalculate worker and dispatch measurements after installing this adapter.

Home's Automatic mode sends ordinary messages down a local conversation path. The previous composer classified greetings and unrecognized questions as needing a mode before submitting any API request. Recognized workspace lookups use read-only answer cards even when a saved chat is open. The cards display alongside the chat without adding model turns. Clear goal submissions still use native goal intake and its planning consent. An explicit request to save a draft stays draft-only. In a chat thread, choose **Goal**, **Draft only**, **Research**, or **Monitor** to start separate work. Linked task steering remains an explicit action on a selected task.

## Runtime and authority

- The loopback API verifies the configured dashboard origin. A conversation accepts only user text, a thread identifier, the expected turn count and a retry identifier.
- Home uses the configured Ollama adapter only after verifying the exact installed local manifest. The shared native inference capacity applies, and emergency stop is checked before model dispatch and before saving a reply.
- Model requests contain no tools and the service never enters goal intake, worker execution or repository mutation. Replies display as plain text. An action suggested in a reply requires a separate operator decision through the normal controls.
- The model receives bounded recent dialogue. Operational questions have a separate answer path. The model selects or orders verified facts, and the server renders those facts without publishing unchecked model claims. Questions about the assistant's own web, online-search, tool, file, or execution ability use that grounded capabilities path, including when a follow-up sentence follows the question. Explanation or help requests that merely mention those topics stay on the ordinary conversation path. If an otherwise ordinary reply claims unavailable capabilities or says it already used web, tool, file, or execution access, the server replaces that prose with the same grounded limitation. The facts come from durable task records, the agent roster, approval queue, planning and worker status, the configured model registry, the local Ollama catalog and measured host resources. Catalog entries and configured routes are labeled separately. The Home chat route uses local inference even when the runtime also has verified cloud providers.
- Conversation turns use the workspace database, with separate storage from goal messages. Successful turns remain available after restart. Home shows the latest 40 turns and the model receives up to four recent pairs under a character limit. The request identifier deduplicates successful retries, and a pending turn is never automatically replayed.

## Isolated acceptance

Run the existing FastAPI and Vite entry points in a separate worktree with separate loopback ports and a disposable database. Set `WEB_ORIGIN=http://127.0.0.1:5517`, `JARVIS_MODEL_EXECUTION_MODE=local_only`, `JARVIS_MODEL_VERIFIED_CLOUD_ENABLED=false`, `JARVIS_MODEL_OLLAMA_ENABLED=true`, and `JARVIS_MODEL_OLLAMA_MODEL` to an installed local chat model. Set `JARVIS_MODEL_OLLAMA_BASE_URL` to the isolated loopback Ollama listener. Disable the autonomous worker, remote control and simulator auto-resume for this test. Use API port `8517` and UI port `5517`, with matching `VITE_API_BASE_URL` and `VITE_WS_URL`. Set `VITE_HOME_ACCEPTANCE=true` to label live local inference, isolated runtime measurements, simulated records and unavailable production data.

From `apps/web`, run `node e2e/home-conversation.mjs` with Playwright Chromium available. On Windows, `JARVIS_BROWSER_CHANNEL=msedge` uses installed Edge. The test sends the six Home acceptance prompts and a two-turn recall check against the local model, reopens the conversation after reload, and verifies that chat left the task inventory unchanged.

The existing Campaign D cloud exception covers separately activated verified text planning. Hosted Home chat requires an explicit authorized scope and a qualified, current nonbillable route before it can be enabled. Provider acceptance remains in the separate provider workstream.

The Home and provider migrations converge at one Alembic revision. Upgrading a database that already ran either revision applies the other branch and preserves existing records.
