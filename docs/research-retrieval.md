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
Research remains disabled pending its distinct native approved-plan executor and
host acceptance; workspace and publication permissions cannot substitute for it.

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
