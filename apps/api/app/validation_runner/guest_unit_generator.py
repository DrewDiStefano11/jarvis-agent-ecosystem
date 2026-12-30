#!/usr/bin/python3 -ISB
"""Standalone systemd generator installed only in the supervised Linux template.

The protected host fills fixed, root-only slots in a private copy of the image.
Publish only the prescribed accounting slices and the existing service's wants
link. A blank, malformed or incomplete assignment never enables the service.
"""

import json
import os
import re
import stat
import sys
from pathlib import Path

DIRECTORY = Path("/etc/jarvis-validation")
SYSTEMD = Path("/etc/systemd/system")
DROP_IN = "jarvis-validation.service.d/10-assignment.conf"
SIZES = {"assignment.json": 16384, "profile.json": 16384, "accounting.json": 65536, DROP_IN: 12288}
UNIT = "jarvis-validation.service"
SLICE = re.compile(r"jv[a-f0-9]{32}\.slice")
ACCOUNTING = re.compile(
    r"\[Unit\]\nDescription=Jarvis single invocation accounting\n"
    r"\[Slice\]\nCPUAccounting=yes\nMemoryAccounting=yes\nTasksAccounting=yes\n"
    r"CPUQuota=[1-4]00%\nMemoryMax=[1-9][0-9]{0,11}\nTasksMax=[1-9][0-9]{0,5}\n"
)


def checked_units(units):
    if type(units) is not dict or not 2 <= len(units) <= 129:
        raise ValueError("Invalid accounting unit count")
    slices = {k: v for k, v in units.items() if k != DROP_IN}
    if any(
        type(name) is not str
        or not SLICE.fullmatch(name)
        or type(text) is not str
        or not ACCOUNTING.fullmatch(text)
        for name, text in slices.items()
    ):
        raise ValueError("Invalid accounting unit")
    required = " ".join(sorted(slices))
    expected = (
        f"[Unit]\nRequires={required}\nAfter={required}\n[Service]\nRestart=no\n"
        "LoadCredential=assignment.json:/etc/jarvis-validation/assignment.json\n"
        "LoadCredential=command.key:/etc/jarvis-validation/command.key\n"
        "LoadCredential=observation.key:/etc/jarvis-validation/observation.key\n"
        "LoadCredential=boot.key:/etc/jarvis-validation/boot.key\n"
    )
    if units.get(DROP_IN) != expected:
        raise ValueError("Unexpected guest drop-in")
    return slices, expected


def _read(path, length, mode):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
        s = os.fstat(f.fileno())
        if (
            not stat.S_ISREG(s.st_mode)
            or s.st_uid != 0
            or s.st_nlink != 1
            or stat.S_IMODE(s.st_mode) != mode
            or s.st_size != length
        ):
            raise ValueError("Invalid guest configuration slot")
        raw = f.read(length + 1)
        if len(raw) != length:
            raise ValueError("Truncated configuration")
        return raw


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate guest unit")
    return result


def _publish(output, slices):
    for name, value in slices.items():
        with (output / name).open("xb") as f:
            f.write(value.encode("ascii"))
    wants = output / "multi-user.target.wants"
    wants.mkdir(exist_ok=True)
    if wants.is_symlink():
        raise ValueError("Unexpected wants link")
    (wants / UNIT).symlink_to(SYSTEMD / UNIT)


def generate(output):
    if sys.platform != "linux" or os.geteuid() != 0 or output != Path("/run/systemd/generator"):
        raise ValueError("Invalid system generator context")
    for root in (DIRECTORY, SYSTEMD, SYSTEMD / Path(DROP_IN).parent, output):
        s = root.lstat()
        if not stat.S_ISDIR(s.st_mode) or s.st_uid != 0 or s.st_mode & 0o022:
            raise ValueError("Unsafe guest unit directory")
    raw = _read(DIRECTORY / "accounting.json", 65536, 0o400)
    if raw == b" " * 65536:
        return
    slices, drop_in = checked_units(json.loads(raw.decode("ascii"), object_pairs_hook=_unique))
    if _read(SYSTEMD / DROP_IN, 12288, 0o444) != drop_in.encode("ascii").ljust(12288):
        raise ValueError("Accounting and service assignments differ")
    _publish(output, slices)


if __name__ == "__main__":
    try:
        generate(Path(sys.argv[1]))
    except (OSError, ValueError, IndexError, TypeError, RecursionError):
        raise SystemExit(1) from None
