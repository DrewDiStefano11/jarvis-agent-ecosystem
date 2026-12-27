"""Isolated, limited supervisor child. No controller profiles, keys or effect APIs."""

import asyncio
import os
import sqlite3
import sys
from contextlib import closing
from dataclasses import dataclass, field
from secrets import token_hex

from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError

from app.autonomous_worker import __main__ as worker
from app.core.config import Settings
from app.core.errors import DomainError
from app.db.session import require_installed_database
from app.main import DATABASE_REVISION
from app.models.operational_authorization import MachineInstallationTrust
from app.models.validation_execution import SignedReceipt
from app.operational_authorization import deny
from app.provider_configuration.bootstrap import bootstrap_settings
from app.validation_journal.worker_verification import (
    UNAVAILABLE,
    Request,
    binding,
    confirmation,
    local_database,
    worker_database,
)
from app.validation_runner.worker_pipe import exchange, limited_worker_sid


@dataclass(frozen=True, slots=True)
class _Client:
    expected: str
    git_pins: tuple[str, str]
    settings: Settings = field(compare=False, repr=False)

    def _unchanged(self):
        return self.git_pins == (
            self.settings.self_build_git_executable,
            self.settings.self_build_git_sha256,
        )

    def _check(self, receipt=None):
        try:
            request = Request(binding=self.expected, nonce=token_hex(32), receipt=receipt)
            raw = request.model_dump_json().encode()
            if self._unchanged() and exchange(raw) == confirmation(raw) and self._unchanged():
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


def _client(settings, trust, database):
    token = settings.remote_operator_token
    if (
        type(trust) is not MachineInstallationTrust
        or trust.standing.draft_publication is not None
        or trust.standing.runtime_actor_id != settings.autonomous_worker_actor_id
        or settings.autonomous_worker_max_concurrency != 1
        or settings.remote_control_enabled
        or (token is not None and token.get_secret_value())
    ):
        deny(UNAVAILABLE)
    pins = (settings.self_build_git_executable, settings.self_build_git_sha256)
    return _Client(binding(trust, database, *pins), pins, settings)


def installation(app, *, database=None):
    if getattr(app.state, "remote_control_service", None) is not None:
        deny(UNAVAILABLE)
    if database is None:
        database = worker_database(app)
    elif app.state.engine.url != make_url(f"sqlite:///{database.as_uri()}?mode=rw&uri=true"):
        deny(UNAVAILABLE)
    trust = app.state.operating_authorization.trust()
    client = _client(app.state.settings, trust, database)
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


def _open_verified_worker():
    # No SQLite connection, migrations, WAL switch, seed or recovery before confirmation.
    settings = bootstrap_settings()
    if settings.auto_migrate or not settings.operating_verifier_trust_json:
        deny(UNAVAILABLE)
    trust = MachineInstallationTrust.model_validate_json(settings.operating_verifier_trust_json)
    database = local_database(make_url(settings.database_url))
    expected = _client(settings, trust, database)
    expected.guard()
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as connection:
        connection.execute("PRAGMA query_only=ON")
        require_installed_database(connection, DATABASE_REVISION)
    expected.guard()
    app = worker.create_app(recover_interrupted_workflow=False, installed_worker_database=database)
    try:
        installed = installation(app, database=database)
        if installed.receipt_verifier != expected or app.state.repository.emergency_stop:
            deny(UNAVAILABLE)
        return app, installed
    except BaseException:
        app.state.engine.dispose()
        raise


def main():
    _require_context()
    try:
        app, installed = _open_verified_worker()
    except (OSError, ValueError, sqlite3.Error, SQLAlchemyError):
        deny(UNAVAILABLE)
    asyncio.run(worker._run_app(app, installed))


if __name__ == "__main__":
    main()
