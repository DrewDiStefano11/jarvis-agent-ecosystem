# Policy-backed GitHub draft publication

An operator can set `draft_publication` in a finite policy that already specifies protected source validation. The new scope pins one numeric repository ID, base branch, dedicated branch prefix, exact configured publisher-policy digest, and decision lifetime. The existing publisher profile and its credential broker must be separately enabled by the operator.

The worker requests one exact committed-head publication plan using its active runtime grant. The service reopens the real Git commit and verifies the scope of its original source. It checks the same configured publisher and retains the measured plan and fixed command ID in the transactional audit and outbox. The same request returns the original decision. The decision cannot update a previously published branch by authorizing a different plan.

External effects use the existing native publication journal, committed-head validation, hosted CI cost guard, broker guards and single-use push and draft intents. Every live operation checks the original runtime grant plan, active lease, publisher profile, emergency stop, and policy expiry or revocation. Draft review, merge, credential configuration and production deployment retain their existing human authorization.
