# JARVIS intelligence follow-up · December 31, 2026

## Integration candidate

The work started at main revision 1c8e80311abbba010b39f255b70eab5460396908.
The candidate was rebased onto fef95550ce88ee3ee1b56bb4b020358ab947879e after
#315 merged. The frontend files match the revision used for the full web suite.
All new application validation uses a disposable SQLite database and loopback
listeners. No hosted inference was sent. The local benchmark and browser tests
used synthetic inputs. Publication and permanent-host acceptance remain with the
repository's existing review and release process.

## What changed

| Area | Before | Candidate |
| --- | --- | --- |
| Home context | The service could find a relevant older exchange yet omit it when newer pairs filled the prompt budget. The reproduced example lost an earlier reservation code behind seven unrelated exchanges. | The latest exchange gets first claim on the budget, followed by one older lexical match and then the other recent exchanges. Selected pairs go to the model in chronological order. The API regression checks the original reservation, latest exchange and unchanged current message within the 10,000-byte limit. |
| Home authority | A model-only scenario claimed it had arranged a courier pickup. The baseline Home guard saved the claim. An isolated live Home greeting also claimed to have watched the house. | The existing grounded response path handles these first-person claims. Regression cases replay the observed outputs through the normal API and verify the persisted answer describes the actual limitation. Drafting help and ordinary explanations remain eligible for a conversational answer. |
| Model Pool | Model details could display a quota observation with the same alias and model after the profile revision or integration changed. Missing quota labels were described as free. | Profile evidence must match the integration, revision and exact model. The panel shows saved selection, observed usage when present, and the recorded failure rate among settled requests per source and window. It identifies Home chat usage as unavailable. The activity table uses the width of the detail panel and is keyboard-scrollable at narrow viewports. |

## Evidence reused and outstanding functionality

| Capability | Prior implementation and validation | Outstanding work |
| --- | --- | --- |
| Home chat, context and memory | #294 and #302 added bounded local recall, opt-out, scope, provenance, corrections and thread continuity. #307 handles incomplete replies and hosted errors. Normal Home replies are saved as plain text. | Streamed replies, general chat regeneration and general-chat cancellation are outside this candidate. Home recall currently uses lexical search and current memory records. There is no embedding retrieval in this path. |
| Documents and file handling | #293 implements bounded local PDF, DOCX, XLSX, CSV, Markdown, text and JSON extraction, private originals, source locations and local questions with citations in Library. Fixture tests cover parsing errors, scope and evidence limits. | #313 owns direct Home attachments and grounded answers. Image OCR, arbitrary code file formats and full-document reasoning beyond extraction limits have no acceptance evidence. |
| Research | #308 grounds unsupported web requests. #309 added opt-in SearXNG and a bounded, injected public transport contract. #312 documents the Windows procedure. Separate GitHub research has its own native approvals. | #314 restores Research draft and tests the cited workflow with injected providers. Production dispatch, native approval binding, a pinned general public transport and host acceptance remain dependencies. |
| Productivity | #305 provides editable native task templates. #306 provides durable reminders and briefings. #304 retains accepted work. A separate earlier Qwen run verified native planning and restart recovery. | No external calendar, email or background reminder delivery is implied. Generated checklists, drafts or comparative reports must go through their existing user-reviewed path to become durable work. |
| Inference, routing and usage | #256, #266 and #279 own exact-route qualification, approved planning and opt-in hosted Home. #290 added the Model Pool and #292 records routing provenance. Existing route selection uses explicit pins, capabilities, mode and admission limits. | Home per-model consumption and a complete provider billing ledger are unavailable. Production selection and scheduling remain under the existing policies. |

[Home](../home-conversation.md) · [Memory](../home-memory-context.md) ·
[Documents](../document-library.md) · [Research](../public-research-adapters.md) ·
[Productivity](../personal-productivity.md) · [Model Pool](../model-pool.md) ·
[Routing evidence](model-inference-efficiency-20261229.md)

## Provider qualification

The prior provider inventory and account-qualification matrix are the reference
for supported endpoints, published limits and account checks. A catalog
observation establishes discovery. Authentication, exact-grant eligibility,
latency, rate limits and remaining quota require evidence for the current
account and model. The candidate did not access the installed credential store
or make authenticated provider calls.

| Provider | Retained result and next decision |
| --- | --- |
| Groq | Historical six-case GPT-OSS 120B pass. Reconcile the exact key, project, Free plan, four rate windows and binding before any live qualification. Historical account limits were 10 RPM, 100 RPD, 8,000 TPM and 200,000 TPD. |
| OpenRouter | Historical Gemma 4 31B free screening reached a rate limit. The early anonymous catalog snapshot in this session still listed the exact ID with 262,144 context tokens and advertised reasoning, response format and tools. Confirm current account quota and disabled BYOK and paid substitution before any new screening. |
| Google Gemini | Supported exact model candidate. Verify billing, project quota, model availability and consent for the project's data terms in AI Studio. |
| Cloudflare Workers AI | Exact account and permitted model path. Current Workers Free neuron and subscription receipts are needed for the scoped check. |
| Cohere, Typhoon, AIHubMix | Retain the bounded manual or evaluation gates. Confirm Cohere trial key, Typhoon research account, or AIHubMix no-top-up balance and disabled fallback as applicable. |
| Kilo | Retained anonymous exact-model measurements. Saved-profile readiness requires the exact free variant and external billing checks. |
| SambaNova and AionLabs | Scoped allowance paths. Establish the exact zero-cost account conditions before using them. |
| Mistral, SiliconFlow, Hyperbolic | Metadata paths exist. The retained evaluation did not qualify their inference for the strict zero-spend scope. |
| OpenCode, Chutes, Novita, NVIDIA NIM, Pollinations, SentioGate | Retained discovery results and applicable metadata routes. JARVIS has no qualified free production deployment for these integrations. |

[Provider verification](../provider-verification-20261219.md) ·
[Native qualification matrix](provider-activation-pr-256.md) ·
[Exact model and account evidence](zero-cost-cloud-models-20261227.md) ·
[OpenRouter model card](https://openrouter.ai/google/gemma-4-31b-it:free)

## Model evidence

- Retained Qwen 3.5 0.8B evidence records one accepted native planning run,
  524 input tokens, 443 output tokens, roughly 32.2 seconds on CPU, and
  the same persisted result after restart. It describes that task and historical
  revision. [Local planning evidence](../goal-mode/local-model-evidence.md)
- Retained Groq and OpenRouter results were collected under their own account
  and screening protocols. They support the observations above and do not
  grant activation. [Zero-cost model handoff](zero-cost-cloud-models-20261227.md)
- The early Llama 3.2 3B run used conversation/1 on isolated CPU Ollama 0.40.23,
  with one attempt for each of 29 cases. It recorded 13 automatic passes, 11
  failed answers and five rubric cases. The average latency was 16.5 seconds
  and p95 was 58.2 seconds during a run with concurrent test load. It passed
  short and long context recall and two document cases. All three automatically
  scored task cases failed. A manual read found an invented courier booking.
  This evidence supports simple local conversation with verification for
  consequential answers. It does not establish speed, coding competence,
  research synthesis or broad document reliability. The remaining benchmark
  runs were stopped after the scope correction.

## Validation

- Ruff passed across the backend and scripts. The feature regression selection
  passed 97 tests on the final implementation. The earlier broader feature
  selection passed 722 tests across Home, provider configuration, model pool,
  personal memory, documents, research and result review. The initial full
  backend attempt was stopped before completion after early setup errors.
- TypeScript typecheck, ESLint and the production web build passed. The focused
  frontend selection passed 76 tests. The first two broader frontend runs under
  concurrent load had errors, including test timeouts. The four remaining
  failing files from the second run passed 68 tests in a clean main snapshot.
  The final Vitest run passed all 517 tests across 70 files with two workers
  and a 15-second test timeout on this host.
- Playwright with installed Edge exercised Model Pool at 1440 and 412 pixels.
  Its fixture verifies the exact-profile quota display, stale evidence
  suppression, settled failure rate, filtering and keyboard access to the
  scrollable table. Fixture values are visible in the screenshots.
- The existing Home browser acceptance passed eight turns against installed
  Llama 3.2 3B during the candidate run. Follow-up recall, thread reopening and
  an unchanged task count were verified. The final greeting follow-up returned
  a greeting with no unsupported activity claim. The isolated research request
  reported that no external sources were checked.
- The Library browser check uploaded and extracted two synthetic files, found
  local passages, obtained a real local Ollama answer and opened its citation to
  the matching source text. The Inbox check created an overdue reminder, snoozed
  it, reloaded the browser, completed it and verified the history entry.

## Review and operator handoff

PR #315 owns supervised local execution and has merged into main. This
candidate has no source-path overlap with it. PR #313 conflicts in the Home service's history preparation.
Use #313's filtered history and pass the eligible turns directly to the
candidate's context packer. That resolution was applied in a disposable
combined snapshot with #313, #314 and #315. The Home documents browser
assertions passed in that snapshot with intercepted Ollama. The upstream
fixture then hit a Windows SQLite file-lock error during teardown. A retry
limited to teardown in the disposable copy let the same browser fixture exit
successfully. Windows emitted a connection reset warning during shutdown.
PR #314 retains ownership of the research draft and review workflow. A hosted qualification
requires the operator to enroll the key through protected storage, supply
current independent nonbillable account evidence, then authorize the exact
bounded request in the native flow. General live research requires its own
approved native dispatch and transport. Run permanent-host acceptance after
normal review and publication approval. The local candidate has no new PR or
remote CI run pending publication authorization.
