"""One bounded public GitHub GET; callers must supply current native authority.

No activation, credentials, redirects, cookies, retries or external-code execution.
DNS has one retained daemon lookup; cancellation never permits a later HTTP send.
"""

import errno
import inspect
import ipaddress
import math
import os
import re
import select
import socket
import ssl
from dataclasses import dataclass
from threading import Event, Lock, Thread
from time import monotonic
from urllib.parse import parse_qsl, urlsplit

import h11

from app.core.errors import DomainError
from app.research.url_policy import normalize_url, public_address, validate_dns_answers

HOST = "api.github.com"
MAX_BODY = 262144
MAX_HEADERS = 16384
MAX_SECONDS = 30
SELECTED_HEADERS = frozenset(
    {
        "content-type",
        "content-length",
        "date",
        "etag",
        "last-modified",
        "retry-after",
        "x-ratelimit-limit",
        "x-ratelimit-remaining",
        "x-ratelimit-used",
        "x-ratelimit-reset",
        "x-ratelimit-resource",
        "x-github-request-id",
        "x-github-api-version-selected",
    }
)


def unavailable():
    raise DomainError(
        "RESEARCH_GITHUB_TRANSPORT_UNAVAILABLE", "Native research transport unavailable.", 409
    ) from None


def _remaining(deadline, guard):
    try:
        permit = guard()
    except DomainError:
        raise
    except Exception:
        unavailable()
    if permit is not None:
        if inspect.iscoroutine(permit):
            permit.close()
        unavailable()
    remaining = deadline - monotonic()
    if remaining <= 0:
        unavailable()
    return remaining


def _path(value):
    if type(value) is not str or len(value) > 4096 or not value.startswith("/"):
        unavailable()
    destination = normalize_url("https://" + HOST + value)
    parts = urlsplit(value)
    if parts.scheme or parts.netloc or parts.fragment or destination.hostname != HOST:
        unavailable()
    if value == "/rate_limit":
        return value
    if parts.path == "/search/repositories":
        try:
            pairs = parse_qsl(parts.query, strict_parsing=True, max_num_fields=3)
            query = dict(pairs)
            if (
                len(pairs) != 3
                or set(query) != {"q", "per_page", "page"}
                or not 1 <= len(query["q"]) <= 1024
                or not re.fullmatch(r"[1-9]|1[0-9]|20", query["per_page"])
                or query["page"] != "1"
            ):
                unavailable()
        except ValueError:
            unavailable()
        return value
    if parts.query:
        unavailable()
    name = r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_.-]{1,100}"
    match = re.fullmatch(
        r"/repos/(" + name + r")(?:/git/(?:commits|trees|blobs)/[a-f0-9]{40})?", value
    )
    if match is None or match[1].split("/")[1] in {".", ".."}:
        unavailable()
    return value


class _BoundedDNS:
    def __init__(self):
        self.lock = Lock()
        self.pending = None

    def resolve(self, *, deadline, guard):
        _remaining(deadline, guard)
        ready = Event()
        result = {"answers": None}
        with self.lock:
            if self.pending is not None:
                unavailable()
            self.pending = ready

        def lookup():
            try:
                rows = socket.getaddrinfo(
                    HOST, 443, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP
                )
                if not 1 <= len(rows) <= 32 or any(
                    row[0] not in {socket.AF_INET, socket.AF_INET6} for row in rows
                ):
                    return
                result["answers"] = tuple(row[4][0] for row in rows)
            except (OSError, ValueError, TypeError, IndexError):
                pass
            finally:
                with self.lock:
                    if self.pending is ready:
                        self.pending = None
                ready.set()

        try:
            Thread(target=lookup, name="jarvis-research-dns", daemon=True).start()
        except RuntimeError:
            with self.lock:
                self.pending = None
            unavailable()
        while not ready.wait(min(0.05, _remaining(deadline, guard))):
            pass
        _remaining(deadline, guard)
        if result["answers"] is None:
            unavailable()
        return result["answers"]


_DNS = _BoundedDNS()


def _tls_context():
    # create_default_context honors SSLKEYLOGFILE. Build the verified client
    # context explicitly, loading only native/compiled trust, never env CA paths.
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.set_alpn_protocols(["http/1.1"])
    if os.name == "nt":
        roots = ssl.enum_certificates("ROOT")
        if len(roots) > 2048:
            unavailable()
        certificates = [
            ssl.DER_cert_to_PEM_cert(content)
            for content, encoding, trust in roots
            if encoding == "x509_asn" and (trust is True or ssl.Purpose.SERVER_AUTH.oid in trust)
        ]
        if not certificates or sum(map(len, certificates)) > 16777216:
            unavailable()
        context.load_verify_locations(cadata="".join(certificates))
    else:
        paths = ssl.get_default_verify_paths()
        cafile = (
            paths.openssl_cafile
            if paths.openssl_cafile and os.path.isfile(paths.openssl_cafile)
            else None
        )
        capath = (
            paths.openssl_capath
            if paths.openssl_capath and os.path.isdir(paths.openssl_capath)
            else None
        )
        if cafile is None and capath is None:
            unavailable()
        context.load_verify_locations(cafile=cafile, capath=capath)
    if (
        not context.check_hostname
        or context.verify_mode != ssl.CERT_REQUIRED
        or context.keylog_filename is not None
    ):
        unavailable()
    return context


def _wait(native, *, deadline, guard, write=False):
    while True:
        remaining = _remaining(deadline, guard)
        readable, writable, failed = select.select(
            [] if write else [native], [native] if write else [], [native], min(0.05, remaining)
        )
        _remaining(deadline, guard)
        if failed:
            unavailable()
        if readable or writable:
            return


def _peer(native, address):
    peer = native.getpeername()
    if public_address(peer[0]) != address or peer[1] != 443:
        unavailable()


def _open_tls(address, *, deadline, guard):
    version = ipaddress.ip_address(address).version
    native = socket.socket(socket.AF_INET if version == 4 else socket.AF_INET6, socket.SOCK_STREAM)
    wrapped = None
    try:
        native.setblocking(False)
        _remaining(deadline, guard)
        state = native.connect_ex((address, 443) if version == 4 else (address, 443, 0, 0))
        pending = {errno.EINPROGRESS, errno.EWOULDBLOCK, errno.EALREADY, 10035, 10036, 10037}
        if state != 0:
            if state not in pending:
                unavailable()
            _wait(native, deadline=deadline, guard=guard, write=True)
            if native.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR) != 0:
                unavailable()
        _peer(native, address)
        _remaining(deadline, guard)
        wrapped = _tls_context().wrap_socket(
            native, server_hostname=HOST, do_handshake_on_connect=False
        )
        wrapped.setblocking(False)
        while True:
            _remaining(deadline, guard)
            try:
                wrapped.do_handshake()
                break
            except ssl.SSLWantReadError:
                _wait(wrapped, deadline=deadline, guard=guard)
            except ssl.SSLWantWriteError:
                _wait(wrapped, deadline=deadline, guard=guard, write=True)
        _peer(wrapped, address)
        _remaining(deadline, guard)
        return wrapped
    except BaseException:
        if wrapped is not None:
            wrapped.close()
        native.close()
        raise


def _send(native, content, *, deadline, guard):
    position = 0
    while position < len(content):
        _remaining(deadline, guard)
        try:
            written = native.send(content[position:])
            if written <= 0:
                unavailable()
            position += written
        except ssl.SSLWantReadError:
            _wait(native, deadline=deadline, guard=guard)
        except (ssl.SSLWantWriteError, BlockingIOError):
            _wait(native, deadline=deadline, guard=guard, write=True)
    _remaining(deadline, guard)


def _recv(native, *, deadline, guard):
    while True:
        _remaining(deadline, guard)
        try:
            content = native.recv(4096)
            _remaining(deadline, guard)
            return content
        except ssl.SSLWantWriteError:
            _wait(native, deadline=deadline, guard=guard, write=True)
        except (ssl.SSLWantReadError, BlockingIOError):
            _wait(native, deadline=deadline, guard=guard)


def _headers(response):
    selected, all_headers = {}, {}
    for raw_name, raw_value in response.headers:
        name = raw_name.decode("ascii").lower()
        if name in SELECTED_HEADERS or name in {"content-encoding", "transfer-encoding"}:
            value = raw_value.decode("ascii")
            if (
                name in all_headers
                or len(value) > 1024
                or any(not 32 <= ord(c) < 127 for c in value)
            ):
                unavailable()
            all_headers[name] = value
            if name in SELECTED_HEADERS:
                selected[name] = value
    if all_headers.get("content-encoding", "identity").lower() != "identity" or (
        "content-length" in all_headers and "transfer-encoding" in all_headers
    ):
        unavailable()
    if "content-length" in all_headers and int(all_headers["content-length"]) > MAX_BODY:
        unavailable()
    return selected


@dataclass(frozen=True)
class GitHubResponse:
    status: int
    headers: dict[str, str]
    body: bytes


class PinnedGitHubTransport:
    def get(self, path, *, deadline, guard):
        if type(deadline) not in {int, float} or not math.isfinite(deadline) or not callable(guard):
            unavailable()
        if not 0 < _remaining(deadline, guard) <= MAX_SECONDS:
            unavailable()
        path = _path(path)
        native = None
        try:
            destination = normalize_url("https://" + HOST + path)
            answers = validate_dns_answers(
                destination, _DNS.resolve(deadline=deadline, guard=guard)
            )
            _remaining(deadline, guard)
            address = sorted(answers, key=lambda value: ipaddress.ip_address(value).version)[0]
            native = _open_tls(address, deadline=deadline, guard=guard)
            connection = h11.Connection(h11.CLIENT, max_incomplete_event_size=MAX_HEADERS)
            wire = connection.send(
                h11.Request(
                    method="GET",
                    target=path.encode("ascii"),
                    headers=[
                        ("Host", HOST),
                        ("Accept", "application/vnd.github+json"),
                        ("Accept-Encoding", "identity"),
                        ("User-Agent", "jarvis-native-research/1.0"),
                        ("X-GitHub-Api-Version", "2022-11-28"),
                        ("Connection", "close"),
                    ],
                )
            ) + connection.send(h11.EndOfMessage())
            _send(native, wire, deadline=deadline, guard=guard)
            response, headers, body, received = None, {}, bytearray(), 0
            while True:
                _remaining(deadline, guard)
                event = connection.next_event()
                if event is h11.NEED_DATA:
                    if received - len(body) > MAX_HEADERS:
                        unavailable()
                    content = _recv(native, deadline=deadline, guard=guard)
                    received += len(content)
                    if received > MAX_HEADERS + MAX_BODY:
                        unavailable()
                    connection.receive_data(content)
                elif isinstance(event, h11.Response):
                    if (
                        response is not None
                        or event.http_version not in {b"1.0", b"1.1"}
                        or not 200 <= event.status_code <= 599
                        or 300 <= event.status_code < 400
                    ):
                        unavailable()
                    response, headers = event, _headers(event)
                elif isinstance(event, h11.Data):
                    if response is None or len(body) + len(event.data) > MAX_BODY:
                        unavailable()
                    body.extend(event.data)
                elif isinstance(event, h11.EndOfMessage):
                    if (
                        response is None
                        or event.headers
                        or connection.trailing_data[0]
                        or received - len(body) > MAX_HEADERS
                    ):
                        unavailable()
                    _remaining(deadline, guard)
                    return GitHubResponse(response.status_code, headers, bytes(body))
                else:
                    unavailable()
        except DomainError:
            raise
        except (OSError, ValueError, TypeError, UnicodeError, h11.ProtocolError):
            unavailable()
        finally:
            if native is not None:
                native.close()
