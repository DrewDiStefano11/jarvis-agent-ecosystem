"""Close one gate before native maintenance can certify the VM is off."""

import os
from time import monotonic, sleep

from app.validation_journal.service import fail

# Three bounded native calls (stop, inspect, independent inspect), plus
# storage overhead. Stop admission must also allow a late VM transition.
STOP_RESERVE_SECONDS = 95
SETTLEMENT_SECONDS = 60


def uncertain():
    fail("GUEST_START_UNCERTAIN", "An unresolved start requires protected reconciliation.")


def close_start(adapter, binding, identity, *, monitor_until, reconciling=False):
    """Compete with FileMode.CreateNew in the pinned start script.

    Never remove the marker. A killed launcher can leave a pending Hyper-V
    operation even after Windows releases its handle. Off alone cannot settle
    that case. The original stop may still contain a late Running transition.
    """
    marker = adapter.transport.script.parent / f"start-{identity}.claim"
    settled = b"running:" + identity.encode("ascii")
    closed = b"closed:" + identity.encode("ascii")
    while monotonic() < monitor_until:
        adapter.guard(binding, "inspect")
        try:
            with marker.open("xb") as file:
                file.write(closed)
                file.flush()
                os.fsync(file.fileno())
            return
        except FileExistsError:
            pass
        except OSError:
            uncertain()
        try:
            with marker.open("rb") as file:
                state = file.read(80)
        except PermissionError:
            # The native start holds an exclusive handle through Running.
            sleep(0.1)
            continue
        except OSError:
            uncertain()
        if state in (closed, settled):
            return
        if not reconciling and adapter.inspect(binding).state == "running":
            # The one permitted start is now visible. A stop may proceed,
            # but an interrupted stop here must not reconcile from Off alone.
            return
        if reconciling:
            uncertain()
        sleep(0.2)
    uncertain()
