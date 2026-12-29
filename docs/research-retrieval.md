# Research retrieval foundation

Research execution remains unavailable. This first slice of milestone 1 adds pure
URL and resolved-address policy in `app.research.url_policy`; it does not register
a tool, expose an endpoint, resolve DNS, fetch a page, or grant runtime authority.

Only HTTP/HTTPS on their default ports are accepted. Hosts normalize to lowercase
with a single trailing DNS dot removed. Paths and queries retain their original
encoding; URLs are bounded to 4096 ASCII bytes. Unicode paths must be explicitly
percent-encoded. Unicode hostnames must be supplied as ASCII IDNA labels.
Credentials, fragments, whitespace, controls, malformed escapes, backslashes,
ambiguous numeric hosts, scoped IPv6 and special local suffixes are rejected.
An accepted hostname is only a candidate; it is not an approved network target.

Every DNS answer must be a public unicast address. Empty, oversized (over 32),
malformed, private, reserved, multicast, metadata, shared-space and mixed-safe/unsafe
answers fail closed. IPv4-mapped IPv6, NAT64, 6to4, Teredo and other conservative
special-purpose exclusions are rejected consistently across Python versions.
The documentation prefix `3fff::/20` is excluded explicitly because older
supported standard-library releases can incorrectly classify it as public.
No private-address exception is supported in this initial campaign.

Redirects are bounded to three by default (hard maximum five); every Location is
validated before joining with its base and the resulting URL is revalidated.
HTTPS-to-HTTP downgrades are rejected. The caller must validate DNS for each target
and must enforce the cumulative hop count. Cross-origin redirects grant no authority.

Errors contain fixed policy codes and a fixed message, never the URL, credentials,
resolver errors or response content. URL queries can themselves contain secrets;
acceptance by this pure policy does not make a URL suitable for durable logging.
Future admission must reject sensitive resources rather than recording their secrets.

## Required transport boundary

Do not connect with an ordinary client after validating DNS: the client could
resolve again and connect to a different address. A transport must pin the actual
connection to the validated address, preserve the original Host/TLS name and
certificate verification, and revalidate each new connection and redirect.
Disable proxies from the environment, ambient credentials, cookies, automatic
redirects and decompression. Bound DNS time, total time, response and header bytes,
connections and decoded content. Cancellation must close resources.

Before any model-facing execution is added, native operator opt-in, exact reviewed
scope, RBAC, leases/fencing, emergency stop, durable request/result identity,
transactional audit/outbox and recovery must be enforced. Existing workspace-only
tool authority does not authorize network access. External page text remains
untrusted content and cannot change destination policy or execution authority.

## Validation

Deterministic tests cover malicious URL forms, direct and mixed-DNS private/metadata
targets, answer budgets, public literal consistency, redirect limits, downgrade
rejection and page-derived policy bypass attempts. These are policy tests, not
end-to-end research or network retrieval acceptance evidence.

References: Python's [URL parsing security documentation](https://docs.python.org/3/library/urllib.parse.html#url-parsing-security)
and [address classification documentation](https://docs.python.org/3/library/ipaddress.html).

## Fixed public GitHub transport

`research/github_transport.py` implements one synchronous, guarded GET to
`api.github.com` for internally generated rate, search, repository and pinned Git
commit/tree/blob paths. It does not register a tool or grant research authority.
Research remains disabled pending separate host activation and acceptance; the
distinct native approved-plan executor below never accepts workspace or publication
permissions as a substitute.

Every DNS answer passes the existing public-address policy. A process retains at
most one pending daemon lookup; deadline/cancellation returns without permitting a
late HTTP send or accumulating resolver threads. The chosen numeric IPv4/IPv6
address is passed directly to a socket, with no second hostname resolution. TLS
and HTTP retain `api.github.com`; hostname/chain verification and actual peer
checks remain mandatory. The client reads native/compiled trust roots and ignores
ambient proxy, credential, key-logging and CA-file settings.

Native guards run throughout connect, TLS, send, receive and acceptance. Each call
has an absolute monotonic deadline of at most 30 seconds, one connection and no
retry. Response body is bounded to 262,144 bytes; headers and framing overhead are
bounded to 16,384 bytes. Redirects, informational upgrades, compression, ambiguous
framing, duplicate selected metadata and trailers are refused. Cookies and raw
error details never leave the transport. Only selected rate/content provenance
headers and raw bounded bytes are returned to the separate native executor.

HTTP framing reuses the already installed MIT-licensed `h11` library rather than
a new parser. The explicit dependency floor is 0.16, whose upstream release fixes
malformed chunk handling; local package 0.16.0 and its license were reviewed.
No package was downloaded or installed for this change. Preserve the upstream
license notice in distribution. See the [h11 API](https://h11.readthedocs.io/en/stable/api.html),
[release/security notes](https://h11.readthedocs.io/en/stable/changes.html),
[license](https://github.com/python-hyper/h11/blob/master/LICENSE.txt), and
[Python TLS documentation](https://docs.python.org/3.12/library/ssl.html).

Deterministic wire, DNS and socket/TLS fixtures verify these boundaries without
outbound requests. Actual native trust-store, DNS, certificate and cancellation
acceptance remains a separately authorized host check. Transport availability
does not authorize discovery, source import, external-code execution or billing.

## Native public repository metadata research

The native `RepositoryResearchService` composes the existing task, running runtime
attempt, current worker lease, checkpoints, identity RBAC, emergency stop,
transactional audit/outbox, and append-only `ImprovementRecordRow` journal. There
is no second scheduler, database, memory engine, or remote credential configuration.
`JARVIS_RESEARCH_GITHUB_ENABLED` defaults to false. This software change does not
activate it or supply host acceptance evidence.

The loopback `/api/research/github` contract uses distinct task permissions
`research.github.read`, `.execute`, `.approve`, and `.evaluate`. Reads also require
`runtime.read` on the original source task. A native executor previews a persisted
plan tied to its exact task/run/attempt/worker/lease and current source/transport
policy fingerprint, including the installed h11 version. The independently
configured remote operator, authenticated by the existing bearer/cookie authority,
reviews the exact hash and issues an approval lasting at most 300 seconds. The
operator must differ from the execution identity. No permission provisioning or
activation endpoint is added; model output and repository text select no authority.

Each `advance` makes at most one anonymous GET, with a maximum 20-second deadline
further bounded by the native lease, approval and run deadline. Bootstrap observes
`/rate_limit` once under its own approval. Search requires a separate exact query
approval and retrieves at most three public discovery leads, normalized through
existing `research_search` contracts. Evidence needs another independently approved
plan naming a discovered repository's numeric identity and canonical name, exact
40-hex commit, and at most four distinct allowed root files. Repository, commit,
root tree and selected blobs are checked before interpretation; links, redirects,
private repositories, symlinks/submodules, arbitrary paths and download URLs are
unavailable. Files are bounded to 65,536 decoded bytes and verified against their
pinned Git blob identity. Sensitive raw text is withheld while its hash and byte
count remain. Missing files, dependency/security review and test coverage remain
explicit unknowns rather than fabricated assurance.

Before I/O the native transaction appends a stable intent and reserves the
observed resource-specific quota; a native checkpoint acknowledges it. Search and
core buckets are distinct, derived from GitHub's actual rate metadata. Unknown or
expired quota requires another independently approved one-request bootstrap;
there is no guessed refill, retry, paid fallback or automatic reset. Uncertain
outcomes consume their claim and never resend after restart. Completed request
receipts and normalized evidence have stable identities, audit hashes and native
checkpoints; interrupted checkpoint acknowledgement is recovered without sending
again. Rate responses persist a bounded cooldown. Local fixtures use invented
quota values solely for deterministic boundary tests.

An independent operator evaluates completed pinned evidence as `reuse`, `adapt`,
`independent` or `reject`; reuse/adapt requires available license evidence plus
explicit compatible-license, dependency and security decisions. The durable cache
is bound to repository identity, commit and current policy. Both rejection and
reuse are consulted before repeating evidence requests. Cache hits must match the
audited canonical decision and its complete original evidence and research plan.
The service rechecks this proof before using or replaying a hit under the
approved plan, and rejects a readable corrupt hit without treating it as a miss
or sending another request. Existing decisions retain their record IDs and
remain readable through the authorized history endpoints. All decisions retain
`import_authorized=false`. Clone, import, dependency installation, arbitrary
retrieval, source execution and provider activation remain unavailable.

Context assembly can explicitly select at most two `researchEvaluationIds` from
the same durable project. The native resolver checks original-source permissions,
audited evidence and the final checkpoint, then constructs bounded
`external_document` / `external_content` reference sources. Evaluation provenance,
pinned evidence and explicit no-import/no-execution authority enter the source
bytes and hash. Existing injection, redaction, source-count and token budgets
still apply; exact evidence cannot be silently truncated. `researchReferences`
freeze source/evidence identities for restart and read/replay authorization, which
never rereads content on idempotent assembly replay. Native workers recheck current
original-source permissions before planning and each provider dispatch, for both
research references and accepted Library artifact references. Accepted planning
results can enter the existing Library review/artifact path; repository facts do
not impersonate model executions or become verified truth through acceptance.

Deterministic tests exercise the native approved task through discovery, pinned
evidence, operator evaluation, cached rejection/reuse, context freeze, native
planning and accepted Library output. They open no external connections. Host
activation, real GitHub/DNS/TLS acceptance, broader Phase J discovery and source
import remain outstanding separately authorized capabilities.

GitHub specifies [resource-specific rate headers and rate-limit observations](https://docs.github.com/en/rest/rate-limit/rate-limit?apiVersion=2022-11-28)
and the [repository search contract](https://docs.github.com/en/rest/search/search?apiVersion=2022-11-28).

### Search prior native evaluations locally

`POST /api/research/github/evaluations/search` accepts a trimmed literal `query`
(1–128 characters) and one to four distinct explicit `sourceTaskIds`. This searches
prior native decisions within those original research tasks, including rejected
choices; it is not global or semantic search. Every source requires current
`research.github.read` and `runtime.read` before enumeration or overflow checks.
Candidates come from append-only audit task identities, never mutable content
selectors. All candidate records and canonical evaluation identities are verified
before matching, including nonmatching records and records beyond the result cap.

The read-only scan refuses more than 256 scoped candidates with
`RESEARCH_SEARCH_HISTORY_LIMIT`, and returns at most ten existing
`RepositoryEvaluation` records in native receipt order. Matching is case-insensitive
literal substring over repository name/numeric ID/commit, evaluation reason,
decision and license status. No hidden-task counts, regex/SQL content search,
model calls, new index/store, transport calls or quota claims are involved. Reads
work while external research is disabled. Returned evaluations retain their
original evidence IDs, source permissions and no-import authority; existing
context selection/replay checks still apply.


Pinned source-reference reading uses existing research plans with operation=source,
source_path (one regular file, 1..4 path segments, maximum 64KiB) and an exact
evaluation_record_id. The original same-task/revision metadata evaluation must
record compatible license and reviewed dependencies/security with reuse/adapt.
Distinct research.github.fetch_source permission gates ingestion at preview and
each effect fence; existing task research.read/runtime.read govern retained output.
Independent exact-plan approval, fixed GitHub endpoints, observed quotas and durable
intent/checkpoints remain mandatory. Symlinks, submodules, oversized/binary content
and changed pins refuse; sensitive content is withheld after hashing. Evaluated
source patterns enter existing untrusted research context with no import, install
or execution authority.

### Import a selected source bundle

The separately enabled `JARVIS_RESEARCH_GITHUB_IMPORT_ENABLED` setting defaults to
false. An independent native operator with current `research.github.acquire`,
`research.github.read`, `runtime.read` and remote control permission can preview
one to four source evaluation IDs through `POST /api/research/github/imports/preview`.
Each evaluation must describe a checked, compatible regular file from the same
task, repository ID, commit and original license evaluation. The plan displays
the exact source paths, sizes, Git blob IDs and SHA-256 digests, including LICENSE.

`POST /api/research/github/imports/approve` requires the same IDs and the
displayed `expected_plan_hash`. Approval creates an immutable audited receipt
and the SHA-256 of the exact bundle. Repeating the same approval returns the same
receipt. The approving operator can download it at
`GET /api/research/github/imports/{approval_id}/bundle` with current permission.
Jarvis verifies the original evidence and stored ZIP hash again before returning
the attachment. Emergency stop blocks the operation.

The ZIP contains `JARVIS-IMPORT.json` and regular, non-executable file entries
under `source/` with the original LICENSE. Save and inspect it in a disposable
workspace. The endpoint makes no GitHub requests and writes no files into the
development workspace. The protected source-plan workflow still controls any
adaptation, validation or publication. Full repository cloning, automatic ZIP
extraction and starting imported programs remain outside this operation.

See [public research adapters](public-research-adapters.md#implemented-contracts)
for bounded orchestration over an injected pinned transport and extraction from verified receipts.
