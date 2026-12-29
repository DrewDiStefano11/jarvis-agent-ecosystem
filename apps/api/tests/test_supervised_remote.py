from __future__ import annotations

import asyncio
import json
import shutil
import socket
import ssl
import struct
import subprocess
import sys
import threading
from contextlib import asynccontextmanager
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from app.runtime_supervisor.api_child import _serve_shared
from app.runtime_supervisor.remote_listener import ListenerSurface, RemoteListener, probe_remote
from tests.test_runtime_supervisor import FakeProcess, attach_logger, make_config


def test_remote_listener_is_disabled_by_default():
    assert RemoteListener.load({}, local_ports={8000, 5173}) is None


@pytest.mark.parametrize("host", ["0.0.0.0", "::", "8.8.8.8", "169.254.1.2", "remote.test"])
def test_remote_listener_requires_explicit_private_bind(host):
    with pytest.raises(ValueError, match="private or loopback"):
        RemoteListener.load(
            {
                "JARVIS_SUPERVISOR_REMOTE_ENABLED": "true",
                "JARVIS_REMOTE_CONTROL_ENABLED": "true",
                "JARVIS_SUPERVISOR_REMOTE_HOST": host,
            },
            local_ports={8000, 5173},
        )


def test_listener_surface_overrides_untrusted_scope_marker():
    received = []

    async def app(scope, receive, send):
        received.append(scope)

    scope = {"type": "http", "jarvis.owned_loopback": True}
    asyncio.run(ListenerSurface(app, loopback=False)(scope, None, None))
    assert received[0]["jarvis.owned_loopback"] is False
    assert scope["jarvis.owned_loopback"] is True
    asyncio.run(ListenerSurface(app, loopback=True)(scope, None, None))
    assert received[1]["jarvis.owned_loopback"] is True


@pytest.fixture(scope="module")
def tls_files(tmp_path_factory):
    directory = tmp_path_factory.mktemp("tls")
    cert, key = directory / "cert.pem", directory / "key.pem"
    subprocess.run(
        [
            shutil.which("openssl") or "C:/Program Files/Git/usr/bin/openssl.exe",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-keyout",
            str(key),
            "-out",
            str(cert),
            "-days",
            "1",
            "-subj",
            "/CN=remote.test",
            "-addext",
            "subjectAltName=DNS:remote.test,IP:127.0.0.1",
        ],
        check=True,
        capture_output=True,
        timeout=20,
    )
    return cert, key


def tls_values(tls_files, port=8443):
    cert, key = tls_files
    return {
        "JARVIS_SUPERVISOR_REMOTE_ENABLED": "true",
        "JARVIS_REMOTE_CONTROL_ENABLED": "true",
        "JARVIS_REMOTE_OPERATOR_ID": "operator",
        "JARVIS_REMOTE_OPERATOR_TOKEN": "a" * 43,
        "JARVIS_REMOTE_ORIGIN": f"https://remote.test:{port}",
        "JARVIS_SUPERVISOR_REMOTE_CERTIFICATE": str(cert),
        "JARVIS_SUPERVISOR_REMOTE_PRIVATE_KEY": str(key),
        "JARVIS_SUPERVISOR_REMOTE_CA_FILE": str(cert),
    }


def test_remote_configuration_validates_certificates_ports_and_defaults(tmp_path, tls_files):
    values = tls_values(tls_files)
    config = make_config(tmp_path, **values)
    assert config.remote_listener.host == "127.0.0.1"
    assert config.remote_listener.port == 8443
    for override in [
        {"JARVIS_SUPERVISOR_REMOTE_PORT": "8444"},
        {"JARVIS_REMOTE_ORIGIN": "https://remote.test:8000"},
        {"JARVIS_REMOTE_CONTROL_ENABLED": "false"},
        {"JARVIS_SUPERVISOR_REMOTE_PRIVATE_KEY": str(tls_files[0])},
    ]:
        with pytest.raises(ValueError):
            make_config(tmp_path, **(values | override))


def test_child_environments_never_leak_remote_credentials(tmp_path, tls_files):
    from app.runtime_supervisor.supervisor import RuntimeSupervisor

    config = make_config(tmp_path, **tls_values(tls_files))
    for enabled in (False, True):
        captured = []

        def factory(argv, captured=captured, **kwargs):
            captured.append(kwargs["env"])
            return FakeProcess(argv)

        supervisor = RuntimeSupervisor(
            config if enabled else replace(config, remote_listener=None), process_factory=factory
        )
        attach_logger(supervisor)
        for managed in supervisor.processes.values():
            if managed.definition.enabled:
                supervisor._start_process(managed)
                env = captured[-1]
                if enabled and managed.definition.name == "api":
                    assert env["JARVIS_REMOTE_OPERATOR_TOKEN"] == "a" * 43
                else:
                    assert env["JARVIS_REMOTE_OPERATOR_TOKEN"] == ""
                    assert env["JARVIS_REMOTE_CONTROL_ENABLED"] == "false"
                    assert env["JARVIS_SUPERVISOR_REMOTE_ENABLED"] == "false"


def test_tls_probe_pins_target_verifies_hostname_and_requires_typed_rejection(tls_files):
    seen = []
    reply = [401, {"error": {"code": "REMOTE_AUTHENTICATION_REQUIRED"}}]

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(dict(self.headers))
            self.send_response(reply[0])
            self.end_headers()
            self.wfile.write(json.dumps(reply[1]).encode())

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(*tls_files)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        listener = RemoteListener.load(tls_values(tls_files, server.server_port), local_ports=set())
        assert probe_remote(listener).available
        assert seen[0]["Host"] == f"remote.test:{server.server_port}"
        assert "Authorization" not in seen[0] and "Cookie" not in seen[0]
        assert not probe_remote(replace(listener, ca_file=None)).available
        assert not probe_remote(
            replace(listener, origin=f"https://wrong.test:{listener.port}")
        ).available
        reply[:] = [429, {"error": {"code": "REMOTE_RATE_LIMITED"}}]
        limited = probe_remote(listener)
        assert limited.available and limited.status == "degraded"
        for status, body in [(200, {}), (302, {}), (401, {}), (401, ["invalid"]), (429, {})]:
            reply[:] = [status, body]
            assert not probe_remote(listener).available
    finally:
        server.shutdown()
        server.server_close()
        thread.join(3)


def test_two_listeners_share_one_lifespan_and_failure_stops_both():
    events = []

    @asynccontextmanager
    async def lifespan(app):
        events.append("start")
        try:
            yield
        finally:
            events.append("stop")

    class Server:
        should_exit = False

        def __init__(self, fail=False):
            self.fail = fail

        async def serve(self):
            if self.fail:
                await asyncio.sleep(0)
                return
            while not self.should_exit:
                await asyncio.sleep(0.001)
            events.append("listener stopped")

    servers = [Server(True), Server()]
    app = SimpleNamespace(router=SimpleNamespace(lifespan_context=lifespan))
    with pytest.raises(RuntimeError, match="exited unexpectedly"):
        asyncio.run(_serve_shared(app, servers))
    assert events == ["start", "listener stopped", "stop"]
    assert all(server.should_exit for server in servers)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows IOCP listener")
@pytest.mark.parametrize("tls", [False, True])
def test_api_loop_survives_queued_disconnect_and_keeps_subprocess_support(tls_files, tls):
    from app.runtime_supervisor import api_child

    server_context = client_context = None
    if tls:
        server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        server_context.load_cert_chain(*tls_files)
        client_context = ssl.create_default_context(cafile=str(tls_files[0]))

    class Echo(asyncio.Protocol):
        def connection_made(self, transport):
            self.transport = transport

        def data_received(self, data):
            self.transport.write(data)
            self.transport.close()

    async def exercise():
        loop = asyncio.get_running_loop()
        assert isinstance(loop, asyncio.ProactorEventLoop)
        errors = []
        loop.set_exception_handler(lambda _, context: errors.append(context["message"]))
        server = await loop.create_server(Echo, "127.0.0.1", 0, ssl=server_context)
        address = server.sockets[0].getsockname()

        async def probe():
            async with asyncio.timeout(3):
                reader, writer = await asyncio.open_connection(*address, ssl=client_context)
                try:
                    writer.write(b"ok")
                    await writer.drain()
                    assert await reader.readexactly(2) == b"ok"
                finally:
                    writer.close()
                    await writer.wait_closed()

        async with server:
            await probe()
            for _ in range(3):
                # Occupy the outstanding accept and reset a second client before
                # yielding. Its failed AcceptEx must not close the listening socket.
                with (
                    socket.create_connection(address, timeout=2),
                    socket.create_connection(address, timeout=2) as peer,
                ):
                    peer.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("HH", 1, 0))
                await probe()
            child = await asyncio.create_subprocess_exec(
                sys.executable, "-I", "-c", "print(42)", stdout=asyncio.subprocess.PIPE
            )
            stdout, _ = await asyncio.wait_for(child.communicate(), timeout=10)
            assert child.returncode == 0 and stdout.strip() == b"42"
        await server.wait_closed()
        assert "Accept failed on a socket" not in errors
        assert "Task exception was never retrieved" not in errors

    api_child._run_api(exercise())


@pytest.mark.skipif(sys.platform != "win32", reason="Windows IOCP listener")
@pytest.mark.parametrize("condition", ["other_error", "closed", "cancelled"])
def test_api_accept_propagates_other_failures_and_closes_pending_client(monkeypatch, condition):
    from app.runtime_supervisor import api_child

    class Accept:
        def AcceptEx(self, listener, client):
            assert (listener, client) == (10, 11)

    calls = []
    error = OSError("fixture")
    error.winerror = 64 if condition == "closed" else 10022
    started = asyncio.Event()

    async def complete(*args):
        calls.append("accept")
        started.set()
        if condition == "cancelled":
            await asyncio.Future()
        raise error

    listener = SimpleNamespace(
        family=socket.AF_INET,
        fileno=lambda: -1 if condition == "closed" and calls else 10,
    )
    client = SimpleNamespace(fileno=lambda: 11, close=lambda: calls.append("close"))
    proactor = SimpleNamespace(
        _register_with_iocp=lambda _: None,
        _get_accept_socket=lambda _: client,
        _register=complete,
    )
    monkeypatch.setattr(
        api_child,
        "_overlapped",
        SimpleNamespace(Overlapped=lambda _: Accept(), ERROR_NETNAME_DELETED=64),
    )

    async def exercise():
        work = asyncio.create_task(api_child._ApiProactor._accept_client(proactor, listener))
        await asyncio.wait_for(started.wait(), timeout=2)
        if condition == "cancelled":
            work.cancel()
            with pytest.raises(asyncio.CancelledError):
                await work
        else:
            with pytest.raises(OSError) as failed:
                await asyncio.wait_for(work, timeout=2)
            assert failed.value is error

    asyncio.run(exercise())
    assert calls == ["accept", "close"]


def test_gateway_cannot_gain_local_authority_from_http_headers():
    from starlette.responses import JSONResponse
    from starlette.testclient import TestClient

    from app.core.config import Settings
    from app.remote_control.gateway import RemoteGateway

    async def native(scope, receive, send):
        await JSONResponse({"local": True})(scope, receive, send)

    gateway = RemoteGateway(
        native,
        settings=Settings(
            _env_file=None,
            JARVIS_REMOTE_CONTROL_ENABLED=True,
            JARVIS_REMOTE_OPERATOR_ID="operator",
            JARVIS_REMOTE_OPERATOR_TOKEN="a" * 43,
            JARVIS_REMOTE_ORIGIN="https://remote.test:8443",
        ),
    )
    local = TestClient(ListenerSurface(gateway, loopback=True), base_url="http://127.0.0.1")
    remote = TestClient(
        ListenerSurface(gateway, loopback=False), base_url="https://remote.test:8443"
    )
    assert local.get("/api/health").status_code == 200
    assert local.get("/api/remote/goals").status_code == 403
    assert local.get("/remote").status_code == 403
    for headers in [{}, {"jarvis.owned_loopback": "true"}, {"X-Forwarded-Proto": "http"}]:
        assert remote.get("/api/health", headers=headers).status_code == 403
