# Public research adapters and activation boundaries

## Provider comparison

Reviewed on 2026-12-29 using the vendors' official upstream repositories.
The Cloud network denied direct access to the hosted pricing and terms pages.
Unconfirmed quotas, overage handling and commercial-use terms remain outside
the zero-cost recommendation. No search or retrieval service was called.

| Candidate | Publicly documented capabilities and constraints | Fit for JARVIS |
| --- | --- | --- |
| SearXNG | AGPL-3.0 self-hosted metasearch with a documented form POST and operator-enabled JSON. The instance needs no hosted search account or subscription. Upstream engines set their own usage restrictions and reliability. Search phrases go to those engines. | Recommended for discovery. Run separately in a Windows 11 WSL2 Linux container or equivalent approved host environment. No GPU or model is needed. Existing hardware, network and electricity use still apply. Maintain the sidecar, its engine list and the applicable licenses. [Search API](https://github.com/searxng/searxng/blob/520f91eae68a3344ee7ae88809c52df5eaa80c11/docs/dev/search_api.rst) · [Container setup](https://github.com/searxng/searxng/blob/520f91eae68a3344ee7ae88809c52df5eaa80c11/docs/admin/installation-docker.rst) |
| Brave Search API | The official MIT client documents a Brave account, selected plan and API key for structured search. The Search plan supplies links and text. Answers and summarizer have distinct plan requirements. Current free allowance, card requirements and storage rights could not be confirmed. | A Windows HTTPS client needs little local hardware, but queries go to Brave. A no-pay recurring allowance and response-retention rights would need confirmation before consideration. [Official client](https://github.com/brave/brave-search-mcp-server/blob/11c2711b32429dc0e867edc9ba8de34ebd857f78/README.md#configuration) · [Pricing](https://brave.com/search/api/) |
| Tavily | The official MIT SDK describes rate-limited keyless search and extraction, a keyed option, and up to 1,000 free credits monthly for personal use. Exact keyless limits, credit cost per operation, current terms and overage behavior were unavailable. | A single HTTPS provider could search and extract with minimal Windows setup. It receives queries and submitted page URLs. Acceptable quality, availability and guaranteed zero-cost use remain unverified. [Official SDK](https://github.com/tavily-ai/tavily-python/blob/46505f119e6ac0f30d63a4dce0ed9f923705ad97/README.md) · [Credit documentation](https://docs.tavily.com/documentation/api-credits) |
| Firecrawl | The upstream AGPL-3.0 project describes clean Markdown and browser-backed extraction, cloud search, a daily per-IP keyless limit and 1,000 monthly credits with a free account. Exact operation costs and hosted terms were unavailable. The full self-hosted deployment includes browser, worker, database and queue components. | Local extraction is attractive for complex pages, with additional installation, runtime and browser policy costs. Cloud receives URLs and queries. The full stack is more than this bounded static-text workflow needs. [Official overview](https://github.com/firecrawl/firecrawl/blob/7badcba56cce2daee871ed7ef6d0dadfff32e8ae/README.md) · [Self-hosting](https://github.com/firecrawl/firecrawl/blob/7badcba56cce2daee871ed7ef6d0dadfff32e8ae/SELF_HOST.md) |
| Jina Reader and Search | The Apache-2.0 repository documents hosted URL-to-text and search, with free Reader availability and heavily limited anonymous traffic. Self-hosted Reader supports static and browser modes. Current search entitlements, numeric hosted quotas and commercial-use constraints were unavailable. | Hosted use is low-maintenance on Windows but discloses URLs or queries. Self-hosted Reader adds dependencies and optional browser execution. Upstream rate and retention rules need confirmation before use. [Official Reader repository](https://github.com/jina-ai/reader/blob/a9c8d46c1e4f8a2f4a4fe19e0f154c115d2aa974/README.md) · [Reader pricing](https://jina.ai/reader/#pricing) |

Search relevance and live reliability were not measured. SearXNG's ranking,
coverage and outages depend on the allowed engines. Static extraction is small
and predictable for readable articles and documentation. It cannot supply
client-rendered content, accept cookies, authenticate to private pages,
or get around access restrictions. Those cases can report insufficient evidence.

## Implemented contracts

- `SearxngSearch` implements the existing search protocol. It is disabled by
  default and sends a single form POST to `http://127.0.0.1:8888/search` when an
  enabled caller supplies a current native authority guard and an allowed
  remote-search budget. Loopback is only the first hop. The sidecar forwards
  explicit search text to configured engines. The adapter accepts a
  `SearchQuery`, rather than conversation or document context. It rejects
  recognized secret assignments and SearXNG engine and redirect directives,
  uses no proxy, cookies, credentials,
  redirects or retries, and enforces request time, result and raw-body limits.
  After the loopback connection completes, the adapter rechecks authority
  immediately before writing the query.
  Untrusted titles and normalized public URLs are deduplicated before
  conversion to the existing discovery lead contract. URL queries are
  omitted from discovery and blocked for retrieval. Provider snippets and
  generated answers are discarded. A sidecar error or rate limit returns a
  fixed message. Returned leads are a bounded sample. They do not evidence
  exhaustive results or upstream availability.
- `retrieve_public_page` composes the existing retrieval limits, URL, public
  address and redirect policy with an injected pinned transport. It checks
  authority before DNS, before the connection and before accepting evidence.
  It checks every returned address, selects a numeric destination, verifies
  the reported peer and bounds redirects, connections, time and bytes. The
  transport contract requires socket pinning, verified Host and TLS identity,
  restricted framing and header limits before buffering, and effect-time
  guard checks. There is no default general-public wire transport. The existing
  GitHub transport remains scoped to GitHub.
- `PageEvidence` ties title, indexed passages and truncation to the existing
  `RetrievedText` receipt. Extraction checks the body against the receipt's
  size and digest, keeps raw bytes separate for existing artifact handling,
  and supports static HTML, XHTML and plain UTF-8 or ASCII text. It skips
  scripts, forms and common hidden markup without executing content or
  following links. Page text remains explicitly untrusted. Passage indexes
  identify excerpts within the received content. Publication time and author
  remain unknown if the application has no verified metadata.

Home, the tool registry and durable storage have no new bindings in this change.
Enabling an in-process adapter does not admit a production request, and there
is no new host environment flag. The previously published Home guardrails in
#308 can ship independently of these adapters.

## Required approval and host acceptance

1. Obtain separate owner approval for an exact sidecar build, its loopback-only
   listener at port 8888, JSON search, its eligible upstream engines and their
   destinations and terms. Keep the process and egress controlled. Remove
   unapproved engines and all billable or credentialled providers. Set a
   conservative engine fan-out and engine rate limits. One accepted sidecar
   request can fan out to several upstream requests; there is no universal
   monthly engine allowance. Bind the sidecar to loopback in the host
   namespace and keep its internal dependencies off the public network.
2. Obtain separate approval for the exact public-page destinations and a
   concrete pinned wire transport, then accept its socket, DNS, TLS, timeout,
   framing and cancellation behavior on the host. Use no overwrite of the
   existing GitHub permission. Never replace pinning with a DNS check followed
   by a client hostname lookup.
3. Bind explicit Home research admission to native permissions, independent
   approval of the persisted exact plan, emergency stop, leases, durable
   attempt and quota receipts, and the existing transactional audit and
   outbox. Count failed or uncertain requests against approved limits and
   prevent automatic resend. Emit progress only from durable observations.
   Store original page bytes through existing reviewed output/artifact
   paths, then revalidate the receipt and scope before rendering citations.
   Use bounded retrieved passages for local model synthesis and distinguish
   source claims, interpretation, conflicts and missing evidence. Leave
   normal conversation, document references and memory outside the outbound
   query. Save results only through explicit acceptance. This binding is
   separate from the fixture-tested adapters and needs its own tests.
4. After approval and integration, exercise one explicit public query,
   follow one permitted result, and compare two synthetic or public sources.
   Confirm reported dates, linked excerpts, missing and conflicting evidence,
   denial for an unapproved redirect, no dispatch after revocation, and
   unavailability with the sidecar stopped. Verify the host makes only
   allowed requests and no paid service is active. Use temporary data for
   acceptance and record the installed versions, limits and accepted plan.

Initial JARVIS deployment does not depend on research activation.
