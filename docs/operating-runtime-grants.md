# Lease-bound operating runtime grants

The operating-policy pilot can explicitly allow a short runtime grant for each enumerated task. Include `runtime_grants` with `lifetime_seconds` between 1 and 300 and `maximum_renewals` between 0 and 16 in the finite policy before its exact human approval. Omitting this section preserves the original policy digest and disables delegation. The independently signed readback, exact repository/workspace plan and exact normalized native run specification still apply. The policy does not authorize a worker to create, queue, start, cancel or recover a run, modify an identity or create standing task permissions.

## Isolation and operation

Start the exact native run under its existing bootstrap authority and bind it to a registered worker's live native task lease and active attempt. Use the operator-approved workspace plan hash. On the existing local worker channel:

1. POST the workspace intent, policy ID, signed readback receipt ID, expected workspace plan hash and worker/lease credentials to `/api/operating-runtime/preview`. This returns the exact grant plan and digest without granting anything.
2. POST those inputs and the exact grant plan digest as `expected_grant_plan_sha256` to `/api/operating-runtime/grants`. The original native ownership, same-task RBAC denials and most recent policy and verifier trust are checked inside the fenced write.
3. Use the returned grant ID with the same native binding at `/api/operating-runtime/run` or `/api/operating-runtime/heartbeat`. The heartbeat accepts only the native heartbeat command for the same run and current attempt. Its commit revalidates the grant inside the native execution fence. Neither route accepts arbitrary commands.
4. The existing policy workspace reservation endpoint accepts that ID as `runtime_grant_id`. The worker still needs its separate `self_build.workspace` permission and the existing scope, stop and ownership checks. The original per-operation workspace decision is still single-use.
5. Before expiry, request renewal with `previous_grant_id` set to the current grant ID and the same grant plan digest. Renewal keeps the same run, attempt, worker and lease token. Native lease renewal still uses its own original workflow and limits. A renewal must extend the expiry, and neither issuance nor renewal may pass the earliest of the policy, task lease, native run deadline and configured grant lifetime. Retrying the same issuance or renewal while its result remains current returns the same grant. Only the latest grant can be used. Expired or abandoned authority cannot be reclaimed by renewal.

The worker cannot mint generic RBAC permissions through this path. The service writes an append-only, hash-bound grant chain with a transactional outbox event in the same SQLite write. No lease token is stored in the grant ledger. A later consumer checks current policy, trust and readback, worker and attempt, explicit permission denials, lease, expiry and stop again before accepting a grant. Administrative actions and arbitrary workspace tools are outside the grant surface.

If the installed standing worker renews a grant during native commit measurement,
the approval write resolves the latest live grant for the original immutable
grant plan. This preserves the same attempt, lease and policy binding. The
operator-facing approval route still requires the latest exact grant ID.

## Migration and rollback

This slice adds typed endpoints and audit event payloads on the existing schema. Run the existing migration and restart checks on a disposable clone of the target database first. Existing human approvals and native leases continue through their current routes. Keep current production and the previous installed-artifact readback requirement in place until separate activation approval.

Disable by revoking the affected operating policies and retaining their audit history. The old runtime ignores these events, since no general identity permissions are written. Reconcile any admitted workspace through its normal durable owner and checkpoint procedure before changing versions. Preserve the database, protected artifacts and staged receipts.

The isolated regression tests use real native run, lease and audit records. They exercise grant-based read, heartbeat and reservation without ordinary worker runtime grants, including concurrent issuance, bounded renewal, expiry, deny precedence, a superseded lease, corrupt evidence, emergency stop, and revocation between heartbeat validation and commit. The remaining protected execution and publication stages need their own delegated consumers.
