# Guarded GitHub HTTPS primitive

`github_publication/git_https.py` is a private host boundary for one smart-HTTP
advertisement or receive-pack operation. It is not a publication service, public
route, validation receipt or task-level operator grant. Production activation
remains unavailable.

The host supplies the configured repository numeric identity, fixed GitHub
owner/name, complete positive publisher identities, external credential broker
and a synchronous live publication fence. Each RPC resolves fresh credentials,
checks the repository and authenticated user with that credential, and confines
Git traffic to its configured `github.com` repository. Redirects, environment
proxies, cookies and credential-bearing URLs are unavailable. Credentials remain
inside the host transport and sanitized errors omit provider/request diagnostics.

Restricted user tokens require an enrolled `/user` identity. A raw installation
token in the Windows credential store remains unsupported. For an independently
approved App publisher use a dedicated protected launcher with the following
configuration. Leave the supervisor, API and integrator without the publisher key.

1. Enroll an independent selected-repository App. Pin its App, installation,
   owner, slug, bot and numeric repository identifiers in `PublisherApp`.
   Require Contents and Pull requests write with implicit Metadata read.
   Checks and commit statuses belong to a separate read-only observer. GitHub's [installation token procedure](https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/generating-an-installation-access-token-for-a-github-app)
   describes the repository and permission restrictions.
2. Verify distinct publisher, reviewer, governance and integrator identities
   and server denial of publisher updates to protected destinations. Recheck
   this enrollment, live stop and revocation alongside the supplied operation
   guard. Refuse minting if any check is unavailable.
3. Construct `PublisherBroker(target, pins, open_session)` in the protected
   publisher process. The factory accepts the live operation guard. Return
   `publisher_session(target, pins, provider, guard=combined_guard)`. Use
   the publisher's `AppAssertionProvider` and exclusive durable issuer hold
   described in [routine operation](routine-operation.md#scoped-check-issuance).
   Require the `publication` purpose. The combined synchronous guard must
   enforce the operation and enrollment checks before issuance, after each
   wait and before a write.
4. Enroll only the pinned bot ID in `publisher_ids`. Independent policy
   readers supply `publisher_app=pins` without credentials. Recompute and
   approve the publication digest before admitting work. Keep the publisher
   broker, integration authority and signing functions out of the ordinary
   worker, API, prompts and supervisor. The local validation-only launcher
   refuses draft publication. The `InstalledWorker.publisher_session` hook
   alone does not constitute a separate installed publisher or authorize
   resuming a paused task.
5. Each authorized pass obtains a new installation credential restricted to
   the pinned repository. The issuer verifies the installation, exact scopes,
   remaining lifetime and bot. Successful revocation requires HTTP 204.
   Leave the persistent hold in place if issuance or deletion is uncertain.
   A draft becomes eligible for handoff only after the credential is closed,
   the issuer confirms revocation and the authority and checkpoint pass a
   final check. Reconcile interrupted effects against durable intent and
   GitHub readback. After a push or PR write intent has been recorded, an
   absent ref, missing draft or stale metadata keeps the operation blocked.
   A retry can only confirm the intended effect. A listing failure before
   write intent still permits a fresh attempt under current authority.
   Verify consecutive passes, attribution, denial, restart and revocation on
   the protected canary before enabling the role. Intercepted tests establish
   none of these live properties.

An RPC checks the live fence before credential access, before network operations,
during response consumption, every 200 milliseconds while waiting, and before
returning. Responses are bounded to one MiB and the RPC deadline is 30 seconds.
Cancellation or an uncertain POST result is not success evidence. Rate-limit
delays are bounded to one day and returned for durable orchestration; no retry
loop runs here.

The push contains one non-deleting generated feature ref and a bounded PACK v2
payload. The fence receives the complete request SHA-256. The composed service
must bind that digest to protected native commit/checkpoint evidence, fresh exact
committed-state Campaign B validation, source pins, the operator's persisted
publication scope, and current runtime/lease/emergency-stop authority. Merely
supplying a callback does not implement those checks. This primitive must remain
private until that composition exists.

The protected caller must reconcile the actual remote ref after an
ambiguous write. `branch_publication.py` performs one comparison/reconciliation
step and requires a durable request-bound intent before either POST or adoption.
It refuses foreign/concurrently changed refs and reuses an exact previously
intended remote commit without sending a second POST.

`publisher_api.py` reconciles drafts by configured repository, base, branch,
exact commit, publisher identity and stable operation marker. Lost creation
acknowledgement is recovered by listing existing PRs; duplicate, foreign, closed,
merged or non-draft PRs refuse without replacement. A fresh independent PR read
verifies each creation/update acknowledgement. Its internal API permits only
bounded branch/base reads and draft PR metadata operations. Arbitrary writes and
merge endpoints are refused before credential access.

These primitives do not implement a task-level publication journal, genuine B
validation consumer, correction routing or final readiness. Those belong to the
subsequent integration increment. No automatic merge or force push is provided.

Mock-transport tests verify host confinement, credential rotation, revoked-fence
cancellation, exact request digest, publisher/repository identity, bounded
responses, media types, rate limits and sanitized authentication/transport errors.
They do not prove authenticated end-to-end Jarvis publication acceptance.
