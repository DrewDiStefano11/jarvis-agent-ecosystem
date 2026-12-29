# SearXNG on the permanent Windows 11 host

Use this procedure only after the owner approves the exact sidecar image,
runtime, engine and destination scope. The current JARVIS deployment and all
ordinary Home conversations can operate with this service stopped. PR #309
adds the disabled adapter. JARVIS activation still requires a native approval
binding and an approved pinned page transport. Starting a sidecar does not
grant that authority.

## Resource and configuration prerequisites

- Use the host's approved WSL 2-backed Linux container runtime. Verify hardware
  virtualization, Windows and WSL updates, and the runtime license for the
  host's use. An already approved Podman/WSL setup can avoid a Docker Desktop
  subscription where Desktop's free terms do not apply.
- Start by budgeting one CPU and 768 MiB for the sidecar container, plus the
  WSL VM, container image/cache and existing JARVIS/Ollama requirements.
  These are starting limits to measure with the chosen image and host load,
  not upstream minimums. SearXNG needs no GPU or local model. Leave sufficient
  headroom for Ollama and stop acceptance if memory pressure affects JARVIS.
- Reserve Windows loopback TCP port 8888. Do not publish a LAN listener or
  provision a public instance, reverse proxy, inbound firewall exception or
  DNS record. The sidecar's networking policy is separate from JARVIS public
  page retrieval policy.
- Review an upstream release and pin its approved OCI digest before pulling.
  Disable automatic updating and restart-on-boot for initial acceptance.
  Maintain a change record with version, digest, engine configuration and
  measured host resource use. [Official container instructions](https://github.com/searxng/searxng/blob/520f91eae68a3344ee7ae88809c52df5eaa80c11/docs/admin/installation-docker.rst)

## Engine policy

Start with the `wikipedia` engine for a deliberately narrow, keyless acceptance
test. Review Wikimedia access and attribution requirements and configure a valid
operator contact as required by the engine. Add `list` to `display_type` because
the upstream default returns infoboxes and JARVIS consumes the ordinary
`results` list. Use a known title such as `Water` for this initial fixture.
Wikipedia is useful for general reference and does not provide wide web or
news coverage. [Wikipedia engine](https://github.com/searxng/searxng/blob/520f91eae68a3344ee7ae88809c52df5eaa80c11/searx/engines/wikipedia.py) · [User-Agent policy](https://foundation.wikimedia.org/wiki/Policy:Wikimedia_Foundation_User-Agent_Policy)

Only add a broad general engine when the owner has reviewed published use
terms, anonymous access, quotas, data handling and destination policy for the
specific engine. Use one approved engine at a time initially. Remove every
other engine with `keep_only`; simply disabling entries can leave selectable
paths in some configurations. Disable autocomplete, favicon fetching,
image proxying and public-instance features. Exclude account-backed or paid
engines, CAPTCHA handling services and proxies. Stop or reduce use on denial,
rate limits or a change in provider terms. The native dispatcher still needs
its own request budget because one metasearch request can fan out to multiple
engines. [Engine configuration](https://github.com/searxng/searxng/blob/520f91eae68a3344ee7ae88809c52df5eaa80c11/docs/admin/settings/settings.rst)

## Prepare the sidecar on the host

Use a directory outside the checkout under the approved operator account.
Create the configuration directory after checking that port 8888 is free.

```powershell
Get-NetTCPConnection -State Listen -LocalPort 8888 -ErrorAction SilentlyContinue
$ResearchRoot = Join-Path $env:LOCALAPPDATA 'JarvisSearXNG'
$ResearchConfig = Join-Path $ResearchRoot 'config'
New-Item -ItemType Directory -Path $ResearchConfig -Force | Out-Null
```

Save the following as `settings.yml` in that configuration directory. Replace
both example values locally. Use a fresh random secret from the host's approved
credential procedure, keep permissions limited to the operator and runtime,
and do not paste the secret into logs or commit it. Only the Wikimedia contact
is meant to be sent to that upstream as part of its bot identification.

```yaml
use_default_settings:
  engines:
    keep_only:
      - wikipedia
general:
  debug: false
  enable_metrics: false
  contact_url: "mailto:REPLACE-WITH-APPROVED-CONTACT"
search:
  formats: [json]
  default_lang: "en"
  max_page: 1
  autocomplete: ""
  favicon_resolver: ""
server:
  secret_key: "REPLACE-WITH-LOCAL-RANDOM-SECRET"
  public_instance: false
  image_proxy: false
  method: "POST"
engines:
  - name: wikipedia
    categories: [general]
    display_type: ["list"]
```

Apply the approved container egress policy **before** starting the container.
Allow only destinations needed by the reviewed engine version. Verify relevant
engine bootstrap requests as well as normal query requests. Keep blocked
egress blocked if the configured image cannot operate within that policy.
Windows Firewall port mapping is an inbound control and is not a substitute
for container egress policy.

The following Docker example assumes the operator-authorized runtime and
pinned image already passed review. Replace the digest placeholder. The bind
inside the container permits the runtime's port forwarding, while host port
publication is restricted to IPv4 loopback. Verify the actual bound socket.

```powershell
$ResearchImage = 'docker.io/searxng/searxng@sha256:REPLACE-WITH-APPROVED-DIGEST'
docker pull $ResearchImage
docker run --detach --name jarvis-searxng --restart=no --cpus=1 --memory=768m `
  --publish 127.0.0.1:8888:8080 `
  --env SEARXNG_SETTINGS_PATH=/etc/searxng/settings.yml `
  --env SEARXNG_BIND_ADDRESS=0.0.0.0 --env SEARXNG_PORT=8080 `
  --mount "type=bind,source=$ResearchConfig,target=/etc/searxng,readonly" `
  $ResearchImage
docker port jarvis-searxng 8080/tcp
Get-NetTCPConnection -State Listen -LocalPort 8888
```

Use a current runtime that enforces loopback-only publishing and verify from
another machine on the local network where already authorized. Fail acceptance
if it can connect. If the reviewed image requires writing a cache, supply a
dedicated cache volume. Resolve settings mount-permission failures for the
approved runtime before retrying. Never launch with the image's default
engine list as a fallback.

## Live acceptance and rollback

1. Verify the engine allowlist, configured secret, local binding and unchanged
   JARVIS emergency-stop and network policies. Ensure no credentials or billable
   service are configured. Confirm approved egress at the enforcing layer.
2. With JARVIS research still disabled and a separately authorized live
   acceptance window, send exactly one synthetic or public title probe from the
   host. Keep the response and diagnostics local. Expect a bounded JSON
   `results` list with public Wikipedia URLs. A 403, 429, unsupported format,
   unexpected redirect or out-of-scope destination halts acceptance.
   ```powershell
   $Probe = Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:8888/search' `
     -ContentType 'application/x-www-form-urlencoded' `
     -Body @{ q = 'Water'; format = 'json'; categories = 'general' } `
     -MaximumRedirection 0 -TimeoutSec 10
   $Probe.results | Select-Object -First 3 title, url
   docker stats --no-stream jarvis-searxng
   ```
3. Separately approve the exact public-page transport and domains and exercise
   denial, peer pinning, TLS, redirect, byte-limit and cancellation checks
   against isolated fixtures before any authorized public-page fetch. Verify
   one search approval cannot authorize retrieval, and revocation or an active
   emergency stop between phases prevents the next effect.
4. After the native bindings are available and the owner approves activation,
   use a disposable task to discover one title, separately approve up to three
   exact URLs and verify source status, citation URL, receipt hash, timestamp
   and local-only inference. Confirm failed sources are labeled unavailable
   and discovery snippets never appear as evidence. Exercise review and confirm
   Library saving requires explicit acceptance. Verify ordinary chat sends no
   external request and neither memory nor attached documents reach the sidecar.
5. On failure, leave JARVIS research disabled and use `docker stop
   jarvis-searxng` on the host. Revoke any task-scoped approvals and stop the
   optional sidecar before investigating. Record the pinned versions, verified
   listener, engine and egress scope, synthetic query and observed counts.
   Restart only after the operator reviews the cause. Production deployment
   without public research remains a valid configuration.

Related repository notes are in [public research adapters](public-research-adapters.md).
