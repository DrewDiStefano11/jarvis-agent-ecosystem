# Publication-source correction bridge (in progress)

## Record a protected CI investigation

On an explicitly configured native publication watch, a complete and current observation of an open PR can establish that a required check failed, timed out or could not start. The check must be bound to the required GitHub App and to the exact delivered head. The base must still match the approved base. The watch receipt carries aggregate counts and a digest of the failed checks' identities.

Use the existing authenticated native publication route `/{workspace_id}/{publication_id}/correction` to record an investigation for the exact `delivery_digest` and `expected_observation_digest`. A GET with `delivery_digest` reads the recorded proposal and its approval. A separate POST to `/correction/approve` requires those same fields and `expected_proposal_digest`. An updated observation can support approval when it confirms the same exact failed checks. The observation must be current and at most five minutes old when a command first records a proposal or approval.

The task-scoped watch grant, independent review access, repository profile and emergency stop are checked at each call. Each delivery has one proposal and one approval in the audit log and outbox. Exact retries replay the saved outcome. Approval records an operator's decision to investigate the failure. Source edits, test runs and publication still require the separately approved protected development flow.

## Stage a native correction from an approved investigation

Create a correction task with `correctionOfTaskId` pointing to the original delivery task. Use the existing workspace approvals to prepare a clean checkout in the same repository with its base and HEAD both at the delivered commit. Get an exact plan hash from the normal admission preview.

On `/api/remote/development/workspaces/{workspace_id}/admission/ci-correction/stage`, submit the normal admission approval fields and add `source` (original workspace, publication and delivery digest) and `expected_investigation_approval_digest`. This records one stage per approved investigation and returns its `stage_digest`. An exact retry returns the same stage.

Send the same fields with `expected_stage_digest` to `/admission/ci-correction/approve` for a separate, authenticated native admission approval. Jarvis rechecks the staged digest, protected source evidence, current operator and execution-owner scopes, checkout identity and the ordinary native approval guards in one transaction. The audit log binds the stage to the exact native approval ID and admission digest in that transaction. Stage the correction before native admission. An ordinary admission cannot gain this binding through replay. The correction task has its own lease and admissions. The original delivery and its runtime are untouched. Existing source-edit, validation and publication approvals apply to any later actions.

The publication adapter and contract participate in the admission implementation
digest. Durable proposal replay additionally binds the validated protected
publication anchor when present; changing its reference or native evidence cannot
reuse the original command. Non-publication replay hashes remain unchanged.
The adapter contract tests are assigned to the models CI shard, with complete
full-suite collection checked before publication.

Campaign A accepts an optional publication operation/head/observation reference during correction workspace preview and approval. It resolves that reference only through `app.state.development_publication_source_reader`. The reader is absent by default. Requests requiring it fail with `DEVELOPMENT_PUBLICATION_LINK_UNAVAILABLE`. No HTTP payload can supply the resolved anchor or install a reader.

Trusted publication deployment installs a historical reader. It resolves the protected source link under the authenticated execution owner's durable owner/RBAC scope and returns a `PublicationSourceAnchor`. The preview, approval and historical replay paths all supply that execution owner. The separately authenticated operator approves the exact destination plan; historical reads cannot borrow or fabricate operator authority. A reader authorization refusal propagates without fallback. A compares task, original workspace, source-edit identity, mutation checkpoint, parent code-state hash, and exact published head. Anchors are historical references with mutation and validation authority fixed false. They require a complete correction lineage and enter the exact approved admission hash. Existing admissions omit absent anchors to preserve their serialized hash shape.

An advanced-head destination must have the anchored commit as both base and HEAD, no working-tree changes, and the captured bytes and modes of every selected baseline source. Unread selected files cannot satisfy this comparison. Native workspace ownership, independent exact-plan approvals, task budgets, source measurement, and recovery guards remain required.

The reader checks the active publication and native services, journal owner, repository policy and checkpoint evidence. It checks the journal digest and deployment again before returning. The anchor preserves the original pre-commit code-state hash and the observation timestamp. Its checkpoint integrity field carries the lowercase hex portion of the validated SHA-256 value. Only the historical reference crosses into development. Observation-only startup leaves the reader absent.

The reader changes publication and development policy digests. Existing mismatched approvals remain invalid. No profile is activated automatically. A live publication-to-correction chain, independent validation and restart recovery across both services still need physical evidence.

The committed-head case in `tests/test_development_lineage.py` exercises two actual native source effects in separate owned workspaces and a real isolated Git commit between them. It verifies that the second physical plan changes only `source.py` against its committed `value = 2` identity; `new.py` is already present and preserved. The first checkout remains unchanged by the correction. Independent exact-hash approval, shared dispatch budget, acknowledgement-gap recovery, missing/changed anchor refusal, emergency stop, and application restart are checked. Successful restart replay does not recall the provider.

The commit is produced by the test harness in its temporary registered repository. Its publication anchor and model responses are deterministic fixtures. Thus the passing native case establishes A's committed-head compilation, mutation, and recovery behavior, but does not establish Campaign C's authenticated publication/source-link integration or Campaign B's genuine isolated validation.
