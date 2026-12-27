from __future__ import annotations

import sqlite3

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker


def sqlite_writer_busy(exc: OperationalError) -> bool:
    return isinstance(exc.orig, sqlite3.OperationalError) and (
        getattr(exc.orig, "sqlite_errorcode", 0) & 0xFF
    ) in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}


def create_database_engine(url: str, echo: bool = False) -> Engine:
    connect_args = {"check_same_thread": False, "timeout": 5} if url.startswith("sqlite") else {}
    engine = create_engine(url, echo=echo, connect_args=connect_args, future=True)
    if url.startswith("sqlite"):

        @event.listens_for(engine, "connect")
        def configure_sqlite(dbapi_connection: object, _: object) -> None:
            cursor = dbapi_connection.cursor()  # type: ignore[attr-defined]
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA busy_timeout=5000")
            cursor.close()

    return engine


def require_installed_database(connection: sqlite3.Connection, revision: str) -> None:
    """Never change the existing journal, seed or emergency-stop state."""
    connection.execute("BEGIN")
    try:
        if (
            connection.execute("SELECT version_num FROM alembic_version").fetchall()
            != [(revision,)]
            or connection.execute("SELECT 1 FROM departments LIMIT 1").fetchone() != (1,)
            or connection.execute("SELECT emergency_stop FROM system_state WHERE id=1").fetchone()
            != (0,)
            or connection.execute("PRAGMA journal_mode").fetchone() != ("wal",)
        ):
            raise ValueError("The installed runtime database is unavailable.")
    finally:
        connection.rollback()


def create_installed_database_engine(url: str, revision: str, *, verification_only: bool) -> Engine:
    """Installed worker and receipt-service connections never initialize SQLite."""
    from sqlalchemy.engine import make_url

    target = make_url(url)
    mode = "ro" if verification_only else "rw"
    if (
        target.drivername != "sqlite"
        or not (target.database or "").startswith("file:///")
        or target.query != {"mode": mode, "uri": "true"}
    ):
        raise ValueError("Expected an existing local database.")
    engine = create_engine(target, connect_args={"check_same_thread": False, "timeout": 5})

    @event.listens_for(engine, "connect")
    def check(connection: sqlite3.Connection, _: object) -> None:
        if verification_only:
            connection.execute("PRAGMA query_only=ON")
            if connection.execute("PRAGMA query_only").fetchone() != (1,):
                raise ValueError("Expected a read-only verification connection.")
        connection.execute("PRAGMA foreign_keys=ON")
        require_installed_database(connection, revision)

    return engine


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
