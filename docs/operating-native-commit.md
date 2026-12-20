# Policy-backed isolated Git commit

An operator can set `native_commit_lifetime_seconds` in a finite policy that already specifies protected source validation. The explicitly scoped policy and separately authenticated artifact report are required. Native commit decisions cover only existing regular files in the approved path scope and the applicable validation policy.

The registered worker requests approval with the measured native plan hash, original preparation and inspection references, its active runtime grant, and one command ID. The native commit service measures the worktree again and checks the current workspace, ownership, lease, operator sponsor and Git permissions. One decision per task and policy persists the exact plan, source and Git metadata in the existing transactional audit and outbox. Retrying the same request returns the original decision and deadline.

With an existing admitted worker dispatch, the worker can queue that exact decision through the operating-policy commit queue endpoint. Queue creation, acknowledgement, selection and lease renewal recheck the decision. Native effects continue through the existing commit journal and protected validation consumer. Every live use checks the active renewal of the original runtime grant, policy expiry and revocation, and emergency stop. The retained journal remains readable after a decision expires. Manual reconciliation is still available through the native recovery route.

Changes to trust, privileges, validation gates, GitHub review, merge, and production deployment retain their existing human authorization.
