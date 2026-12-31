"""Protected Windows validation credentials, scoped to their provisioned roles."""

import base64
import ctypes
import os
import re
from contextlib import ExitStack
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path

from app.core.errors import DomainError
from app.tool_execution.filesystem import Directory, open_file, read_bytes, windows_directory
from app.validation_runner.cleanup import private_acl, private_windows_acl

TARGET = "Jarvis.ValidationCollector.v1"


def decode_key(blob):
    if type(blob) is not bytes or not 1 <= len(blob) <= 128:
        raise ValueError("COLLECTOR_KEY_UNAVAILABLE")
    try:
        key = base64.b64decode(blob, validate=True)
    except ValueError:
        raise ValueError("COLLECTOR_KEY_UNAVAILABLE") from None
    if len(key) != 32:
        raise ValueError("COLLECTOR_KEY_UNAVAILABLE")
    return key


class WindowsCollectorKey:
    """Read only under the separately protected collector service identity.

    No enrollment, key generation, target override or candidate endpoint exists.
    Credential Manager alone does not protect a key from same-user host code;
    candidate code must remain inside the independently verified guest boundary.
    """

    def __call__(self):
        if os.name != "nt":
            raise DomainError("COLLECTOR_KEY_UNAVAILABLE", "Collector credential unavailable.", 503)

        class Credential(ctypes.Structure):
            _fields_ = [
                ("Flags", wintypes.DWORD),
                ("Type", wintypes.DWORD),
                ("TargetName", wintypes.LPWSTR),
                ("Comment", wintypes.LPWSTR),
                ("LastWritten", wintypes.FILETIME),
                ("CredentialBlobSize", wintypes.DWORD),
                ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
                ("Persist", wintypes.DWORD),
                ("AttributeCount", wintypes.DWORD),
                ("Attributes", ctypes.c_void_p),
                ("TargetAlias", wintypes.LPWSTR),
                ("UserName", wintypes.LPWSTR),
            ]

        pointer = ctypes.POINTER(Credential)()
        api = None
        try:
            api = ctypes.WinDLL("advapi32.dll", winmode=0x00000800)
            api.CredReadW.argtypes = [
                wintypes.LPCWSTR,
                wintypes.DWORD,
                wintypes.DWORD,
                ctypes.POINTER(ctypes.POINTER(Credential)),
            ]
            api.CredReadW.restype = wintypes.BOOL
            api.CredFree.argtypes = [ctypes.c_void_p]
            api.CredFree.restype = None
            if not api.CredReadW(TARGET, 1, 0, ctypes.byref(pointer)):
                raise ValueError("missing key")
            credential = pointer.contents
            if (
                credential.Type != 1
                or credential.TargetName != TARGET
                or not 1 <= credential.CredentialBlobSize <= 128
                or not credential.CredentialBlob
            ):
                raise ValueError("invalid credential")
            return decode_key(
                ctypes.string_at(credential.CredentialBlob, credential.CredentialBlobSize)
            )
        except (OSError, ValueError, AttributeError):
            raise DomainError(
                "COLLECTOR_KEY_UNAVAILABLE", "Collector credential unavailable.", 503
            ) from None
        finally:
            if api is not None and pointer:
                api.CredFree(pointer)


@dataclass(frozen=True, repr=False, slots=True)
class StagedGuestChannelKeys:
    boot: bytes
    command: bytes
    observation: bytes


def load_staged_guest_channel_keys(registry_root, release, *, authority_check):
    """Open only the three preprovisioned files from the protected enrollment release."""
    root = Path(registry_root)
    if (
        os.name != "nt"
        or not root.is_absolute()
        or root.drive.startswith("\\\\")
        or ".." in root.parts
        or not isinstance(release, str)
        or not re.fullmatch(r"release-[a-f0-9]{7,40}", release)
    ):
        raise DomainError(
            "GUEST_KEYS_UNAVAILABLE", "Protected guest channel credentials are unavailable.", 409
        )
    authority_check()
    try:
        with ExitStack() as stack:
            stack.enter_context(windows_directory(root, internal=True))
            directory = Directory(root / release, None)
            handle = stack.enter_context(windows_directory(directory.path, internal=True))
            private_windows_acl(handle, "S-1-5-32-544")
            values = []
            for name in ("boot.key", "command.key", "observation.key"):
                with open_file(directory, name, os.O_RDONLY, internal=True) as fd:
                    private_acl(fd, "S-1-5-32-544")
                    values.append(read_bytes(fd, 32))
            if len(set(values)) != 3 or any(len(value) != 32 or not any(value) for value in values):
                raise ValueError("invalid staged channel keys")
    except (OSError, ValueError, DomainError):
        raise DomainError(
            "GUEST_KEYS_UNAVAILABLE", "Protected guest channel credentials are unavailable.", 409
        ) from None
    authority_check()
    return StagedGuestChannelKeys(*values)


@dataclass(frozen=True, slots=True)
class ProtectedCollectorKey:
    """Host-only file pinned at supervised enrollment. Never included in guest media."""

    root: Path
    release: str
    expected_sha256: str

    def __call__(self):
        import sys
        from hashlib import sha256

        try:
            if (
                os.name != "nt"
                or not sys.flags.isolated
                or not self.root.is_absolute()
                or self.root.drive.startswith(chr(92) * 2)
                or ".." in self.root.parts
                or not re.fullmatch(r"release-[a-f0-9]{40}", self.release)
            ):
                raise ValueError
            with ExitStack() as stack:
                for path in (self.root, self.root / self.release):
                    handle = stack.enter_context(windows_directory(path, internal=True))
                    private_windows_acl(handle, "S-1-5-32-544")
                with open_file(
                    Directory(self.root / self.release, None),
                    "collector.key",
                    os.O_RDONLY,
                    internal=True,
                ) as fd:
                    private_acl(fd, "S-1-5-32-544")
                    value = read_bytes(fd, 32)
                    if (
                        len(value) != 32
                        or not any(value)
                        or sha256(value).hexdigest() != self.expected_sha256
                    ):
                        raise ValueError
                    return value
        except (OSError, ValueError, DomainError):
            raise DomainError(
                "COLLECTOR_KEY_UNAVAILABLE", "Supervised collector is unavailable.", 409
            ) from None
