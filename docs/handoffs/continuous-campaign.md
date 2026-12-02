# Continuous campaign — current resource telemetry checkpoint

Current worktree: `C:/Users/DDistefano/.codex/worktrees/jarvis-resource-telemetry/jarvis-agent-ecosystem`.
Branch `codex/host-resource-telemetry-20261202`, base integrated main
`549a1af54eb43cdbd72004f4fd7698c3491203b8`; changes uncommitted. This is independent
of the protected-evidence stack. Original root on feature/improvement-candidates
at577458f remains dirty and untouched; preserve its staging and all other worktrees.

Current objective: actual native CPU/memory/storage telemetry through existing
shared System API/WebSocket/AppStore/UI, and reuse the same native measurement
policy for fresh improvement resource admission. No concurrency/authority changes.

Source changes: new `apps/api/app/models/host_resources.py` and
`apps/api/app/services/host_resources.py`; optional/default status component in
models/domain.py; read-through off-loop sampling in main.py; existing scheduler
resource wrapper and policy source digests; frontend contracts/System display and
System tests; existing backend test_api.py. No migration/dependency/new scheduler.
Docs/plan accompany the feature. Default worker1/maximum4 stay unchanged.

Completed validation: five native sample/API/OpenAPI/WS fixture cases passed;
required frontend typecheck/ESLint/**273 Vitest**/build pass after consolidating
an initial duplicate TypeScript interface. **70 API/scheduler tests pass** from
apps/api CI working directory, including actual process crash/restart recovery.
First run from repository root failed two existing child-process import fixtures;
no production change was made for that invocation issue. Event-loop test needed
a real loopback client (testserver hostname correctly refused). Additional actual
race regression observed `task.created` before initial `system.snapshot` when CPU
sampling followed client registration. Sampling now precedes registration; both
ordering and event-loop responsiveness regressions pass. Fresh complete post-repair
API file: **36 passed** (session34444). Final Ruff613/diff checks pass. A read-only
actual development-machine sample returned measured CPU/memory/storage with no
blockers; this is not permanent-host capacity evidence. Independent review reports
no actionable defects. Ready for local feature commit and exact push approval.

Prioritized work queue:
- Implementing: finish this measured-resource slice, preserve/commit and publish
  only after branch-specific approval if enforced.
- Awaiting CI: #168 head681b847 main/run46905374371; #169 head7d1c006 main/
  run46907747460; #170 headc2baacb stacked169/run46909406386; #171 head6b60986
  stacked170/run46916556640; #172 head8e4a4fa stacked171/run46920224501;
  #173 head7385752009cd375b81c53cae58b31752858e1e65 stacked172, workflow discovery
  returned no PR-triggered run yet. At last checkpoint168/170/171/172 completed
  gates all green, system shards running. #169 models has two unchanged media
  timeout failures; exact local tests pass. Retry failed jobs after workflow
  completes; GitHub previously refused retry while its system shard still ran.
- Ready independently: native lifecycle/channel composition; immutable native
  source→capsule/media handoff; separate capacity/throughput/quota coordination.
- Dependency blocked: stack reconciliation/retarget to main after parent merges;
  bounded candidate→independent review→protected tests→draft PR composition and
  parallel end-to-end acceptance. Never merge stacked PRs into feature bases.
- External resources: permanent-host identity/capacity, protected image/service/
  key enrollment, actual channel/containment/cancellation/cleanup acceptance and
  live model quality. No fixture can establish these properties.
- Integrated: #166 at main549a1af; #160 closed superseded. Branches retained.

New publications explicitly approved by user: #171 queued native proposals,
#172 authenticated guest observations→receipts→journal recovery, #173 fixed
host-native integrity producer under original source/metadata pins. Each slice
locally validated and independently reviewed, but overall self-development and
protected validation remain incomplete. Their detailed ledgers are preserved in
their committed worktrees/PRs; native integrity worktree is clean after publishing.

Next executable action: final telemetry checks, checkpoint/commit, then required
exact branch push approval; inspect CI at that checkpoint and merge only eligible
fully validated exact heads. Continue native handoff or coordination while CI runs.
Any ledger add/add conflict when this independent main-based PR reconciles with
#168/#169 must preserve the latest combined state and all authority restrictions.

Future priorities remain deferred until 24/7 prerequisites finish or are genuinely
host-blocked: Free-LLM/cloud capacity expansion and native open-source discovery/
evaluation/reuse (Aider/OpenHands/SWE-agent/Tree-sitter/Free-LLM/LiteLLM/OpenCode).
Research first, reuse beneficial components, pin provenance, require compatible
licenses/dependency/security review and protected validation. No external software
was installed/imported or granted authority. Maintain$0 additional AI spending,
no paid fallback, no private-data transmission, no automatic catalog activation.
