"""Isolated, limited supervisor child. No controller profiles, keys or effect APIs."""

import asyncio
import os
import sys
from dataclasses import dataclass
from secrets import token_hex

from app.autonomous_worker import __main__ as worker
from app.core.errors import DomainError
from app.models.operational_authorization import MachineInstallationTrust
from app.models.validation_execution import SignedReceipt
from app.operational_authorization import deny
from app.validation_journal.worker_verification import (
    UNAVAILABLE,
    Request,
    binding,
    confirmation,
    worker_database,
)
from app.validation_runner.worker_pipe import exchange, limited_worker_sid


@dataclass(frozen=True, slots=True)
class _Client:
    expected: str

    def _check(self, receipt=None):
        try:
            request = Request(binding=self.expected, nonce=token_hex(32), receipt=receipt)
            raw = request.model_dump_json().encode()
            if exchange(raw) == confirmation(raw):
                return
        except (OSError, ValueError, DomainError):
            pass
        deny(UNAVAILABLE)

    def guard(self):
        self._check()

    def verify(self, receipt):
        if type(receipt) is not SignedReceipt:
            raise ValueError("invalid validation receipt")
        exact = SignedReceipt.model_validate(receipt.model_dump(mode="json"))
        self._check(exact)
        # Never accept a replacement measurement from the transport.
        return exact.measurement


def installation(app):
    trust = app.state.operating_authorization.trust()
    settings = app.state.settings
    token = settings.remote_operator_token
    if (
        type(trust) is not MachineInstallationTrust
        or trust.standing.draft_publication is not None
        or trust.standing.runtime_actor_id != settings.autonomous_worker_actor_id
        or getattr(app.state, "remote_control_service", None) is not None
        or settings.remote_control_enabled
        or (token is not None and token.get_secret_value())
    ):
        deny(UNAVAILABLE)
    client = _Client(binding(trust, worker_database(app)))
    return worker.InstalledWorker(client, client.guard)


def _require_context():
    if (
        os.name != "nt"
        or not sys.flags.isolated
        or not sys.flags.dont_write_bytecode
        or os.environ.get("JARVIS_SUPERVISOR_IMMUTABLE_STARTUP") != "1"
        or os.environ.get("JARVIS_AUTO_MIGRATE") != "false"
        or os.environ.get("JARVIS_REMOTE_CONTROL_ENABLED") != "false"
        or os.environ.get("JARVIS_REMOTE_OPERATOR_TOKEN") != ""
        or len(sys.argv) != 1
    ):
        deny(UNAVAILABLE)
    limited_worker_sid()


def main():
    _require_context()
    app = worker._create_worker_app()
    try:
        installed = installation(app)
    except BaseException:
        app.state.engine.dispose()
        raise
    asyncio.run(worker._run_app(app, installed))


if __name__ == "__main__":
    main()
