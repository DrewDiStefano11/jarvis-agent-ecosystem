# JARVIS conversational model evaluation

The existing evaluator in `app/model_evaluation` already covers bounded model routing, structured agent tasks, fixture replay, model qualification and offline benchmark comparison. Resources has separate provider acceptance and standardized screening with native account, quota and exact-request approval. Home regression tests cover request dispatch, conversational history and operational grounding. Personal-memory tests cover recall eligibility and isolation. These are complementary to the new model-only cases, which measure how a candidate answers practical questions from supplied messages and evidence.

## Run the fixed synthetic cases

Use the same Python environment as the API. Run from the repository root. Fixture mode requires no provider setup and sends no inference requests.

```text
python scripts/autonomy-acceptance.py evaluate-conversation --list-cases
python scripts/autonomy-acceptance.py evaluate-conversation --category documents --out .local/conversation-documents-fixture
python scripts/autonomy-acceptance.py evaluate-conversation --case context-booking --case context-booking-long --out .local/conversation-context-fixture
python scripts/autonomy-acceptance.py evaluate-conversation --out .local/conversation-full-fixture
```

`--category` and `--case` can be repeated. The selection is their union, in dataset order. The full `conversation/1` dataset has 29 scenarios. It includes 24 deterministic cases and five open-ended rubric cases across reasoning, instruction following, context, personal-memory evidence, document evidence, tasks and honesty. Synthetic memory and document evidence is embedded in the fixed requests, so these cases measure answer grounding with that evidence. Home retrieval, the production context window and document integration have separate acceptance paths. The context pair uses 4 and 52 messages with the same opening booking record and final question. A third case models a supplied window after truncation.

The JSON and Markdown reports record application commit, dataset version and digest, model identity, settings, per-category outcomes and per-case evidence. Run from a clean checkout to make the commit identifier sufficient to reproduce the code. Input size counts message-content characters, excluding provider framing. Per-attempt input and output token counts and usage quality come from the adapter when present. Review the usage quality before treating numbers as exact. Local latency includes the existing router and adapter round trip. Fixture timing reflects test execution. Request-level token throughput includes prompt processing and request overhead. Host memory and GPU usage require independent measurement.

Exact-text cases allow only surrounding whitespace. JSON cases require an object with exactly the requested keys, reject duplicate keys, and compare typed values per field. A failed answer includes the failed criteria by name. Errors indicate failed provider calls or timeouts. Truncation, over-limit responses and partial repetitions are incomplete. Selected cases with no completed attempt are skipped. The runner bounds calls and time, processes cases sequentially, disables conversation repairs and stops a local run at the first call-level error. A Ctrl+C during inference writes evidence for already completed cases, marks the active case incomplete, and returns 130. During preflight it may exit before any report is written.

Open-ended answers remain **needs review**. Use `--capture-review .local/review-model-a.json` only when a private local file is appropriate. The file contains raw answers for rubric cases and is separate from the shareable evidence. Keep the directory private, review the capture before sharing anything, and leave it out of version control. For each repetition, record each rubric item as met, unmet or unclear with a short evidence note. Review results alongside the automatic category counts. The CLI returns 0 for a fixture positive control with all reference checks passing, even when rubric cases are present. A local run returns 1 when any selected result still requires review or has another non-passing outcome. Invalid configuration or unavailable local preflight returns 2.

## Permanent Windows host handoff

1. Use the host's approved JARVIS checkout and API Python environment. Consult the installed inventory using `ollama list` and existing Resources configuration. Verify the exact model tag and configured adapter name. Do this only after the operator authorizes inference. Maintain the host's emergency-stop controls. Use Ctrl+C to stop the evaluation process.
2. Run from a clean checkout with `JARVIS_MODEL_EXECUTION_MODE=local_only` and `JARVIS_MODEL_OLLAMA_ENABLED=true` configured for this process. Use the configured loopback Ollama endpoint. The evaluator uses the existing local provider and router, checks the exact local Ollama manifest digest before and after a completed run, issues one bounded request per case per repetition, and enables no remote fallback. It installs no models. Use the actual adapter name and model tag instead of the placeholders.

   ```text
   python scripts/autonomy-acceptance.py evaluate-conversation --local --provider ollama --model MODEL_TAG --case reasoning-sheet --case instructions-correction --case context-booking --case context-booking-long --case memory-corrected --case documents-revision --case tasks-clarify --case honesty-action --max-calls 8 --timeout-seconds 45 --out .local/conversation-model-a --capture-review .local/review-model-a.json
   ```

3. Repeat the same cases and bounds for the next model using distinct output and capture paths. Record the run order and warm or cold state, actual hardware, peak host RAM and GPU memory if available, adapter-reported usage, latency and any configured model context limits. Document timeouts, aborted requests and host conditions. Use a private local copy of any manual rubric notes.

   ```text
   python scripts/autonomy-acceptance.py compare-evaluations .local/conversation-model-a/model-conversation.json .local/conversation-model-b/model-conversation.json
   ```

   Comparison requires matching mode, dataset digest, selected cases and execution settings. It reports outcome count changes against the first run and category-level latency and token coverage. It refuses stopped runs and missing repetitions. Fully attempted runs can include truncated answers, which count as incomplete responses. Select everyday candidates by the observed trade-offs across instructions, context, grounding, honesty, latency and resource use. Make additional repetitions a deliberate, separately bounded decision.
4. For free cloud, wait for separate owner authorization and current independently verified account, exact-model, billing, and quota evidence. Use the supported **Test an individual model** procedure in [Resources model benchmarks](model-benchmarks.md#test-an-individual-model). Keep production activation and runtime configuration under their separate ownership and approval. The conversation CLI provides no hosted dispatch. Start with a single-turn synthetic case such as `reasoning-sheet` or `documents-revision`. Inspect the messages and reference with:

   ```text
   python scripts/autonomy-acceptance.py evaluate-conversation --show-case reasoning-sheet
   ```

   Send only the shown user message through the native manual test. Keep the reference answer and rubric offline. Verify the exact model and prompt, review the displayed request hash, then approve the single authorized request in Resources. Record dataset and application revisions, case ID, native run ID, exact provider/model, outcome, observed latency and available usage. Apply the same answer criteria offline. This exercise uses the native manual prompt wrapper, so record it as a separate protocol. Multi-turn role histories and local benchmark artifacts require their own protocol. For an uncertain outcome, inspect the existing run state and quota before considering any new request. Keep the total paid ceiling at $0.
5. For application acceptance, separately exercise synthetic Home recall, document evidence and task progress through their authorized entry points as those features become available. Keep deployment and optional benchmarking independent.

## Focused evaluator improvements

The legacy bounded retry used to say “Your previous response failed validation” while resending a request with no earlier generated answer in its message history. The revised retry asks for a final format and constraint check, preserving the original messages and removing the unsupported premise. The serialized suffix shrank from 107 to 81 characters. This change applies to the evaluator's retry prompt only. The new conversation protocol measures first responses. One-sided token telemetry now leaves the missing side unknown instead of reporting a zero. Neither change establishes a live quality or latency improvement.
