from __future__ import annotations

import argparse
import asyncio
import contextlib
import ipaddress
import os
import signal
import sys
from collections.abc import Sequence
from typing import Any

import uvicorn

from app.runtime_supervisor.remote_listener import ListenerSurface, RemoteListener

if sys.platform == "win32":
    import _overlapped
    import socket
    import struct
    from asyncio.windows_events import IocpProactor

    class _ApiProactor(IocpProactor):
        """Keep a failed pending client separate from the supervising listener."""

        def accept(self, listener):
            return asyncio.get_running_loop().create_task(self._accept_client(listener))

        async def _accept_client(self, listener):
            # CPython 3.12 closes the listener on any failed accept (gh-93821).
            # Own just this IOCP operation so cancellation and a queued disconnect
            # both release the unaccepted socket, with no detached helper task.
            self._register_with_iocp(listener)
            while True:
                client = self._get_accept_socket(listener.family)
                try:
                    operation = _overlapped.Overlapped(0)
                    operation.AcceptEx(listener.fileno(), client.fileno())
                    await self._register(operation, listener, _accept_result)
                    client.setsockopt(
                        socket.SOL_SOCKET,
                        _overlapped.SO_UPDATE_ACCEPT_CONTEXT,
                        struct.pack("@P", listener.fileno()),
                    )
                    client.settimeout(listener.gettimeout())
                    return client, client.getpeername()
                except OSError as error:
                    client.close()
                    if (
                        getattr(error, "winerror", None) != _overlapped.ERROR_NETNAME_DELETED
                        or listener.fileno() < 0
                    ):
                        raise
                    # An already completed AcceptEx can fail synchronously. Yield
                    # before rearming so shutdown and other listeners can run.
                    await asyncio.sleep(0)
                except BaseException:
                    client.close()
                    raise

    def _accept_result(_bytes, _key, operation):
        operation.getresult()

    def _api_loop():
        return asyncio.ProactorEventLoop(_ApiProactor())


def _run_api(coro):
    if sys.platform != "win32":
        return asyncio.run(coro)
    with asyncio.Runner(loop_factory=_api_loop) as runner:
        return runner.run(coro)


class _OwnedServer(uvicorn.Server):
    @contextlib.contextmanager
    def capture_signals(self):
        # One process owns both listeners and installs one set of signal handlers.
        yield


async def _serve_shared(app, servers) -> None:
    async with app.router.lifespan_context(app):
        tasks = [asyncio.create_task(server.serve()) for server in servers]
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            unexpected = any(not server.should_exit for server in servers)
            for task in done:
                task.result()
            if unexpected:
                raise RuntimeError("supervised API listener exited unexpectedly")
        finally:
            for server in servers:
                server.should_exit = True
            await asyncio.gather(*tasks, return_exceptions=True)


def _run_shared(host: str, port: int, listener: RemoteListener) -> None:
    # Resolve the existing singleton exactly once. Two factories would recover
    # workflows twice and split cached emergency-stop and outbox state.
    from app.main import app

    if host != "localhost" and not ipaddress.ip_address(host).is_loopback:
        raise ValueError("local supervised API listener must remain loopback")
    servers = [
        _OwnedServer(
            uvicorn.Config(
                ListenerSurface(app, loopback=True),
                host=host,
                port=port,
                lifespan="off",
                proxy_headers=False,
                timeout_graceful_shutdown=15,
            )
        ),
        _OwnedServer(
            uvicorn.Config(
                ListenerSurface(app, loopback=False),
                host=listener.host,
                port=listener.port,
                lifespan="off",
                proxy_headers=False,
                timeout_graceful_shutdown=15,
                ssl_certfile=str(listener.certificate),
                ssl_keyfile=str(listener.private_key),
                ssl_keyfile_password="",
            )
        ),
    ]

    def stop(_signum: int, _frame: object) -> None:
        for server in servers:
            server.should_exit = True

    registrations = {}
    try:
        for name in ("SIGINT", "SIGTERM", "SIGBREAK"):
            value = getattr(signal, name, None)
            if value is not None:
                registrations[value] = signal.signal(value, stop)
        _run_api(_serve_shared(app, servers))
    finally:
        for value, previous in registrations.items():
            signal.signal(value, previous)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run the supervised Jarvis API")
    parser.add_argument("--host", required=True)
    parser.add_argument("--port", required=True, type=int)
    return parser


def _install_break_handler(server: uvicorn.Server) -> tuple[int, Any] | None:
    sigbreak = getattr(signal, "SIGBREAK", None)
    if sigbreak is None:
        return None

    def request_graceful_exit(_signum: int, _frame: object) -> None:
        server.should_exit = True

    previous = signal.signal(sigbreak, request_graceful_exit)
    return sigbreak, previous


def _restore_break_handler(registration: tuple[int, Any] | None) -> None:
    if registration is not None:
        signal.signal(*registration)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    listener = RemoteListener.load(dict(os.environ), local_ports={args.port})
    if listener is not None:
        _run_shared(args.host, args.port, listener)
        return 0
    server = uvicorn.Server(uvicorn.Config("app.main:app", host=args.host, port=args.port))
    registration = _install_break_handler(server)
    try:
        if sys.platform == "win32":
            _run_api(server.serve())
        else:
            server.run()
    finally:
        _restore_break_handler(registration)
    return 0


if __name__ == "__main__":
    sys.exit(main())
