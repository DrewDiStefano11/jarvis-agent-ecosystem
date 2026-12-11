"""Deterministic wire/socket boundaries; no outbound research requests."""

import importlib
import ssl
from threading import Event
from time import monotonic

import pytest

from app.core.errors import DomainError


class WireSocket:
    def __init__(self, wire):
        self.wire = bytearray(wire)
        self.sent = bytearray()
        self.closed = False
        self.after_read = lambda: None

    def send(self, content):
        self.sent.extend(content)
        return len(content)

    def recv(self, count):
        result = bytes(self.wire[:count])
        del self.wire[:count]
        self.after_read()
        return result

    def close(self):
        self.closed = True


def exchange(monkeypatch, wire):
    module = importlib.import_module("app.research.github_transport")
    native = WireSocket(wire)
    addresses = []
    monkeypatch.setattr(module._DNS, "resolve", lambda **kwargs: ("140.82.112.5",))

    def opened(address, **kwargs):
        addresses.append(address)
        kwargs["guard"]()
        return native

    monkeypatch.setattr(module, "_open_tls", opened)
    return module, native, addresses


def response(body=b'{"ok":true}', *, status=200, headers=b""):
    return (
        f"HTTP/1.1 {status} fixture\r\nContent-Length: {len(body)}\r\n".encode()
        + headers
        + b"\r\n"
        + body
    )


def test_fixed_get_has_no_ambient_credentials_and_retains_only_selected_headers(monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "http://private:secret@127.0.0.1")
    monkeypatch.setenv("GITHUB_TOKEN", "must-not-send")
    module, native, addresses = exchange(
        monkeypatch,
        response(headers=b"X-RateLimit-Remaining: 9\r\nSet-Cookie: secret=value\r\n"),
    )
    result = module.PinnedGitHubTransport().get(
        "/rate_limit", deadline=monotonic() + 5, guard=lambda: None
    )
    assert result.status == 200 and result.body == b'{"ok":true}'
    assert result.headers["x-ratelimit-remaining"] == "9"
    assert "set-cookie" not in result.headers
    assert addresses == ["140.82.112.5"] and native.closed
    request = bytes(native.sent).lower()
    assert request.startswith(b"get /rate_limit http/1.1\r\n")
    assert b"host: api.github.com\r\n" in request
    assert b"accept-encoding: identity\r\n" in request
    assert not any(value in request for value in (b"authorization", b"cookie", b"must-not-send"))


@pytest.mark.parametrize(
    "path",
    [
        "https://evil.test/rate_limit",
        "//evil.test/rate_limit",
        "/rate_limit#secret",
        "/rate_limit?token=secret",
        "/repos/a/b/actions/secrets",
        "/repos/a/b/git/blobs/main",
        "/repos/a/b/git/blobs/" + "a" * 40 + "?download=1",
        "/search/repositories?q=test&per_page=100&page=1",
        "/search/repositories?q=test&per_page=3&page=2",
        "/rate_limit\r\nAuthorization: token",
        "/repos/a/../rate_limit",
    ],
)
def test_unapproved_path_shapes_fail_before_dns(monkeypatch, path):
    module, native, addresses = exchange(monkeypatch, response())
    monkeypatch.setattr(module._DNS, "resolve", lambda **kwargs: pytest.fail("DNS before scope"))
    with pytest.raises(DomainError):
        module.PinnedGitHubTransport().get(path, deadline=monotonic() + 5, guard=lambda: None)
    assert not native.sent and not addresses


@pytest.mark.parametrize(
    "wire",
    [
        response(status=302, headers=b"Location: http://127.0.0.1/secret\r\n"),
        response(headers=b"Content-Encoding: gzip\r\n"),
        response(headers=b"X-RateLimit-Remaining: 1\r\nX-RateLimit-Remaining: 9\r\n"),
        response(headers=b"X-Large: " + b"a" * 17000 + b"\r\n"),
        response(b"a" * 262145),
        b"HTTP/1.1 200 OK\r\nContent-Length: 20\r\n\r\nshort",
        b"HTTP/1.1 200 OK\r\nContent-Length: 1\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n\r\n",
        b"HTTP/1.1 100 Continue\r\n\r\n" + response(),
        b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n1\r\nx\r\n0\r\nX-RateLimit-Remaining: 9\r\n\r\n",
    ],
    ids=[
        "redirect",
        "compressed",
        "duplicate-quota",
        "headers-large",
        "body-large",
        "truncated",
        "ambiguous-framing",
        "interim",
        "trailers",
    ],
)
def test_ambiguous_redirect_compressed_and_oversized_responses_refuse(monkeypatch, wire):
    module, native, addresses = exchange(monkeypatch, wire)
    with pytest.raises(DomainError) as error:
        module.PinnedGitHubTransport().get(
            "/rate_limit", deadline=monotonic() + 5, guard=lambda: None
        )
    assert native.closed and len(addresses) == 1
    assert "127.0.0.1" not in str(error.value) and "secret" not in str(error.value)


def test_chunked_json_and_rate_refusal_are_bounded_native_responses(monkeypatch):
    wire = b"HTTP/1.1 429 Limit\r\nTransfer-Encoding: chunked\r\nRetry-After: 60\r\n\r\n2\r\n{}\r\n0\r\n\r\n"
    module, native, _ = exchange(monkeypatch, wire)
    result = module.PinnedGitHubTransport().get(
        "/rate_limit", deadline=monotonic() + 5, guard=lambda: None
    )
    assert result.status == 429 and result.body == b"{}" and result.headers["retry-after"] == "60"
    assert native.closed


def test_mixed_dns_and_revoked_or_expired_authority_never_connect(monkeypatch):
    module, native, addresses = exchange(monkeypatch, response())
    monkeypatch.setattr(module._DNS, "resolve", lambda **kwargs: ("140.82.112.5", "127.0.0.1"))
    with pytest.raises(DomainError):
        module.PinnedGitHubTransport().get(
            "/rate_limit", deadline=monotonic() + 5, guard=lambda: None
        )
    with pytest.raises(DomainError):
        module.PinnedGitHubTransport().get(
            "/rate_limit", deadline=monotonic() - 1, guard=lambda: None
        )

    def revoked():
        raise DomainError("NATIVE_REVOKED", "Native permission revoked.", 403)

    with pytest.raises(DomainError, match="Native permission revoked"):
        module.PinnedGitHubTransport().get("/rate_limit", deadline=monotonic() + 5, guard=revoked)
    assert not addresses and not native.sent


def test_revocation_during_response_closes_socket_before_acceptance(monkeypatch):
    module, native, _ = exchange(monkeypatch, response())
    revoked = [False]
    native.after_read = lambda: revoked.__setitem__(0, True)

    def guard():
        if revoked[0]:
            raise DomainError("NATIVE_REVOKED", "Native permission revoked.", 403)

    with pytest.raises(DomainError):
        module.PinnedGitHubTransport().get("/rate_limit", deadline=monotonic() + 5, guard=guard)
    assert native.closed


@pytest.mark.parametrize("asynchronous", [False, True])
def test_guard_must_be_synchronous_none_returning_before_dns(monkeypatch, asynchronous):
    module, native, addresses = exchange(monkeypatch, response())

    async def async_guard():
        raise DomainError("NATIVE_REVOKED", "Native permission revoked.", 403)

    guard = async_guard if asynchronous else lambda: False
    with pytest.raises(DomainError):
        module.PinnedGitHubTransport().get("/rate_limit", deadline=monotonic() + 5, guard=guard)
    assert not addresses and not native.sent


def test_dns_timeout_retains_only_one_pending_lookup(monkeypatch):
    module = importlib.import_module("app.research.github_transport")
    release, finished = Event(), Event()
    calls = []

    def slow(*args, **kwargs):
        calls.append(args)
        release.wait(2)
        finished.set()
        return [(module.socket.AF_INET, module.socket.SOCK_STREAM, 6, "", ("140.82.112.5", 443))]

    monkeypatch.setattr(module.socket, "getaddrinfo", slow)
    resolver = module._BoundedDNS()
    try:
        start = monotonic()
        with pytest.raises(DomainError):
            resolver.resolve(deadline=monotonic() + 0.03, guard=lambda: None)
        assert monotonic() - start < 0.5
        with pytest.raises(DomainError):
            resolver.resolve(deadline=monotonic() + 0.03, guard=lambda: None)
        assert len(calls) == 1
    finally:
        release.set()
        assert finished.wait(1)


def test_tls_context_ignores_ambient_key_logging_and_ca_files(monkeypatch, tmp_path):
    module = importlib.import_module("app.research.github_transport")
    target = tmp_path / "must-not-create.log"
    monkeypatch.setenv("SSLKEYLOGFILE", str(target))
    monkeypatch.setenv("SSL_CERT_FILE", str(tmp_path / "untrusted-ca.pem"))
    monkeypatch.setenv("SSL_CERT_DIR", str(tmp_path / "untrusted-certs"))
    context = module._tls_context()
    assert context.check_hostname and context.verify_mode == ssl.CERT_REQUIRED
    assert context.keylog_filename is None and not target.exists()
    assert context.cert_store_stats()["x509_ca"] > 0


@pytest.mark.parametrize("address", ["140.82.112.5", "2606:50c0:8000::154"])
@pytest.mark.parametrize(
    "foreign_peer,certificate_failure", [(False, False), (True, False), (False, True)]
)
def test_actual_connection_pins_numeric_address_and_tls_hostname(
    monkeypatch, address, foreign_peer, certificate_failure
):
    module = importlib.import_module("app.research.github_transport")
    calls = []

    class Native:
        closed = False

        def setblocking(self, value):
            assert value is False

        def connect_ex(self, address):
            calls.append(("connect", address))
            return 0

        def getpeername(self):
            return ("127.0.0.1" if foreign_peer else address, 443)

        def do_handshake(self):
            calls.append(("handshake",))
            if certificate_failure:
                raise ssl.SSLCertVerificationError("untrusted certificate detail")

        def close(self):
            self.closed = True

    native = Native()

    class Context:
        def wrap_socket(self, value, *, server_hostname, do_handshake_on_connect):
            assert value is native and server_hostname == "api.github.com"
            assert do_handshake_on_connect is False
            calls.append(("tls", server_hostname))
            return native

    def created(family, kind):
        assert family == (module.socket.AF_INET6 if ":" in address else module.socket.AF_INET)
        assert kind == module.socket.SOCK_STREAM
        return native

    monkeypatch.setattr(module.socket, "socket", created)
    monkeypatch.setattr(
        module.socket, "getaddrinfo", lambda *args, **kwargs: pytest.fail("second DNS lookup")
    )
    monkeypatch.setattr(module, "_tls_context", Context)
    if foreign_peer or certificate_failure:
        with pytest.raises((DomainError, ssl.SSLCertVerificationError)):
            module._open_tls(address, deadline=monotonic() + 5, guard=lambda: None)
        assert native.closed
        if foreign_peer:
            assert ("tls", "api.github.com") not in calls
    else:
        opened = module._open_tls(address, deadline=monotonic() + 5, guard=lambda: None)
        assert opened is native
        assert calls == [
            ("connect", (address, 443, 0, 0) if ":" in address else (address, 443)),
            ("tls", "api.github.com"),
            ("handshake",),
        ]
        opened.close()
