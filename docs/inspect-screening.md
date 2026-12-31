# Offline review of cloud model qualification

JARVIS uses Inspect AI as an optional local reviewer of standardized screening
exports. An authenticated catalog entry establishes that the provider
connection works. To measure the exact model, JARVIS sends synthetic
completions after checking the account allowance, saved profile revision,
credential binding and exact approval. Saved-profile qualification and
standing role eligibility each have their own evidence and authority.

## Tool comparison

| Tool | Runtime, dependencies and licensing | Evaluation and operations | JARVIS integration |
| --- | --- | --- | --- |
| Inspect AI | MIT. Python 3.11+. Its dependency tree is substantial, so JARVIS makes it optional. This scorer runs on Windows with Python 3.12 without Docker or a service. | Python scorers support deterministic structured-output and correctness checks. Solvers support multi-turn testing. Versioned inputs, logs, timing, usage, request IDs and errors support repeatable analysis. The generation layer has its own retries and concurrency controls. | Selected for offline replay of recorded JARVIS results. [Package metadata](https://pypi.org/project/inspect-ai/) · [Scorers](https://inspect.aisi.org.uk/scorers.html) · [Solvers](https://inspect.aisi.org.uk/solvers.html) · [Logs](https://inspect.aisi.org.uk/eval-logs.html) · [Concurrency](https://inspect.aisi.org.uk/models-concurrency.html) |
| Promptfoo | MIT. Local npm CLI on supported Windows Node versions. The Python bridge adds a Python process. Telemetry and update checks can be disabled. | Declarative JSON assertions and multi-turn conversations. A custom provider maps tokens, request counts, latency and errors. Pin the CLI and config and account for cache behavior when comparing runs. | The bridge would add an execution runtime and duplicate result mapping. [Repository](https://github.com/promptfoo/promptfoo) · [Install](https://www.promptfoo.dev/docs/installation/) · [Python provider](https://www.promptfoo.dev/docs/providers/python/) · [Conversations](https://www.promptfoo.dev/docs/configuration/chat/) · [Telemetry](https://www.promptfoo.dev/docs/configuration/telemetry/) |
| LiteLLM | MIT Python SDK with an optional gateway. The current SDK depends on a separate LiteLLM runtime, so Windows installation depends on wheel or build availability for the chosen release and architecture. | Accepts conversation messages and supports structured responses, usage and normalized errors. Repeatable test cases, scoring and reports need a separate harness. | Another transport layer would duplicate the existing adapter work and require preserving exact request and quota semantics. [Package metadata](https://github.com/BerriAI/litellm/blob/main/pyproject.toml) · [SDK](https://docs.litellm.ai/docs/) · [Structured outputs](https://docs.litellm.ai/docs/completion/json_mode) · [Errors](https://docs.litellm.ai/docs/exception_mapping) |

## Run and review

1. In isolated Resources, use **Standardized benchmark screening** for local
   fixtures or **Live benchmark approval** for an authorized provider run.
   JARVIS prepares the exact plan and handles approval, quota, dispatch and
   result persistence.
2. Export **fixture JSON** or **live JSON** from Resources. In a dedicated
   Python 3.12 virtual environment, install the optional extra from the
   checkout with `python -m pip install -e "apps/api[inspect]"`.
3. Change to a local scratch directory outside any `.env` tree, with no
   provider credentials or Inspect plugins configured. Use the Python
   executable from that environment to replay the export.

   ```powershell
   python -m app.model_evaluation.inspect_screening C:\scratch\jarvis-live-screening.json --log-dir C:\scratch\inspect-logs
   ```

Inspect reports whether each saved verdict and check matches the current local
replay. Its log records case identity, original latency and token counts with
available provenance, and error codes. Attempts without a retained answer stay
unscored. A mismatch exits with code 1. An unreadable export or failed replay
exits with code 2. Inspect uses the canonical structure and correctness checks
with zero model calls. Model quality remains in the original JARVIS record.
Prompts, raw answers and signed request bodies stay out of the Inspect log.
Keep both files local and replay with the matching JARVIS revision when
verifying older records.

Model Pool displays the latest saved live benchmark among the operator's
recent runs for each exact provider, integration and model. Dataset and scorer
versions distinguish a diagnostic from a full screen. Open **Live benchmark
history** for individual cases and usage. Older token counts without
provenance are shown with their source unknown.

## Live account evidence

Retained evidence records a historical six-case Groq `openai/gpt-oss-120b` pass
and an OpenRouter `google/gemma-4-31b-it:free` screen stopped by rate limiting.
The activation session confirmed authentication and account-level free-tier
access. The integration tests use the same model IDs with intercepted HTTP.
[Retained qualification evidence](handoffs/zero-cost-cloud-models-20261227.md)

A fresh run requires an owner-authorized isolated Resources instance with a
key provisioned through its encrypted vault. Reuse existing account evidence
when it is current and matches the isolated key fingerprint, exact model and
account scope. Groq also requires the matching native acceptance and
four-window ledger. OpenRouter needs current headroom for the exact available
`:free` model, verified absence of BYOK and the existing zero-price and
no-fallback controls. The operator reviews and approves the fresh exact plan
for synthetic inputs. Reuse a completed screen when its evidence is sufficient
and use a bounded diagnostic when a specific question remains.
[Isolated account procedure](isolated-remote-qualification-20261219.md) ·
[Exact plan and screening bounds](resource-screening.md)
