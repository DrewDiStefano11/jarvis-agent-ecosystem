from types import SimpleNamespace

import pytest


@pytest.mark.parametrize("stage", ["io", "commit", "nested", "expired"])
def test_grant_acquisition_does_not_replay_uncertain_writes(stage):
    import sqlite3
    from contextlib import contextmanager

    from sqlalchemy.exc import OperationalError

    from app.operating_runtime_grants import OperatingRuntimeGrants

    failure = sqlite3.OperationalError("injected")
    failure.sqlite_errorcode = sqlite3.SQLITE_IOERR if stage == "io" else sqlite3.SQLITE_BUSY
    error = OperationalError("COMMIT" if stage == "commit" else "BEGIN IMMEDIATE", (), failure)
    attempts = []
    retries = []

    @contextmanager
    def write():
        attempts.append(True)
        if stage == "nested":
            yield object()
        raise error

    def plan(*args):
        raise error

    service = SimpleNamespace(leases=SimpleNamespace(_write=write), _plan=plan)
    with pytest.raises(OperationalError) as caught:
        OperatingRuntimeGrants.issue(service, None, None, retry_begin=lambda: retries.append(True))
    assert caught.value is error
    assert attempts == [True]
    assert retries == ([True] if stage == "expired" else [])
