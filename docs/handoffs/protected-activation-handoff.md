# Protected activation handoff

## Status on December 17, 2026

The Windows API, SQLite schema and outbox were reachable after a host restart. The API reported degraded health with an unavailable autonomous worker and no active or expired leases. Hyper-V services were running. This restart was observed and is separate from the planned recovery acceptance test.

The first-boot Windows controller package and collector credential were staged under protected custody. The matching Linux guest image was rebuilt offline and remained inert. Independent readback confirmed 84 guest Python source files and the same example validation-plan digest in the host package and guest image. The tracked base passed both Ruff commands with the retained Linux binary.

The publication candidate has the current pinned frontend dependency archive and the Ubuntu Git binary required by the backend test fixtures. The tracked frontend passed typecheck, lint, 321 Vitest tests and the production build in a disposable Linux environment. Focused controller tests passed. The extended fixture reached native Git activity but has no verified terminal result after the host interruption. Fixture and offline evidence leave physical acceptance pending.

## Resume in order

1. Reconcile the unavailable worker through the existing supervisor and verify a fresh heartbeat before admitting new work. Preserve the live database and existing approval history.
2. Use the existing application draft for the bounded supervisor documentation task. Obtain a fresh native attempt, owned workspace and exact source validation approval. The prior cancelled run and expired approvals remain historical.
3. Prepare the assigned image, verify the exact protected disk and storage digests, and obtain independent stop authority. The host-local action queue has the pinned scripts and the evidence required at each step.
4. Prove actual Hyper-V boot, authenticated guest command, signed measurement, independent watchdog stop and acknowledged detachment. Continue through the exact commit and committed-head validation only under their own approvals.
5. Configure and verify the scoped GitHub publisher and hosted CI guard before an authorized draft. Once physical recovery and production acceptance pass, begin the seven-day reliability run.

The overnight work window ended at 11:21 UTC. The first protected boot, real autonomous commit and draft PR, and seven-day run remain pending. Hosted inference remains disabled pending verified nonbillable eligibility and exact approval.

## Branch review

This is a checkpoint branch. Frontend typecheck, ESLint, all 321 Vitest tests and the production build passed on the branch. Ruff lint passed. The format check flagged candidate formatting in ten files. Formatting the validation policy files changes the authenticated implementation fingerprint, so regenerate the matched controller and guest artifacts together before deploying a formatted revision. Host-local credentials, binaries, VM disks, runtime data and operator notes are kept outside the branch.

The closeout backend pytest rerun was stopped before completion at the owner's push-and-stop request. Earlier focused controller results are the latest completed backend test evidence.


## December 17 remote follow-up

Use the [permanent-host activation checklist](USER_ACTION_QUEUE.md). The branch
was recovered from GitHub at the pinned checkpoint `4aff0f7`, one commit ahead
of the inspected default head `2a4529a5`. PR #202 holds that original
checkpoint. The standalone provider testing PR #201 is separate.

The ten Ruff formatting failures were addressed. Deploy matched controller and
guest artifacts together after regenerating the affected implementation pins.
Ordered gate advancement rechecks the prior measurement signature before it
accepts physical settlement. If the controller exits after the signed
measurement and both native effects were recorded, the protected controller
can call `guest_launcher.advance_configured_settled_gate` with the original
attachment and stop-approval IDs. It reopens the original boot claim, verifies
the measurement and original leases, checks acknowledged detachment, and
requires a fresh observation that the enrolled VM is Off. It writes only the
next journal step. Uncertain effects still require protected reconciliation.
The next physical gate retains its own allocation, activation and stop
approval. The complete physical multi-gate development, committed-head
validation and draft-publication cycle still needs acceptance.

For the reported worker degradation, `autonomous_worker_unavailable` is emitted
when the worker is enabled and the provider is ready but there is no active
autonomous worker with a heartbeat inside its lease window. Confirm the exact
reason code and correlate supervisor/worker telemetry as the first host action.
The protected dependency audit and original operator action queue were absent from
the fetched checkpoint. The replacement checklist omits host-specific IDs and
hashes and depends on the original protected records for those values.

The main Resources form now accepts all 18 provider types using the existing
Windows DPAPI store. The operator reports three keys already stored: Groq, Google
Gemini and OpenRouter. The other 15 await local entry. See
[provider configuration](../provider-configuration.md) for adapter coverage.
No live calls or host credential changes were made in the remote session.
