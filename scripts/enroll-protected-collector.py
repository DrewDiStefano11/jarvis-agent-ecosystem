"""One-time enrollment of the collector credential in the protected SYSTEM runtime."""

import base64
import ctypes
import json
import os
import secrets
import sys
from ctypes import wintypes
from hashlib import sha256
from hmac import compare_digest
from pathlib import Path

from app.tool_execution.filesystem import windows_directory
from app.validation_runner.cleanup import private_windows_acl
from app.validation_runner.source_storage import _private_creation, _write_new
from app.validation_runner.windows_credential_store import TARGET, WindowsCollectorKey

GENERIC = 1
LOCAL_MACHINE = 2
NOT_FOUND = 1168
SYSTEM_SID = "S-1-5-18"
ADMINISTRATORS_SID = "S-1-5-32-544"


class Credential(ctypes.Structure):
    _fields_ = (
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
    )


def require_system(api, kernel):
    kernel.GetCurrentProcess.argtypes = []
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    api.OpenProcessToken.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.HANDLE),
    ]
    api.OpenProcessToken.restype = wintypes.BOOL
    api.GetTokenInformation.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    api.GetTokenInformation.restype = wintypes.BOOL
    api.ConvertSidToStringSidW.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(wintypes.LPWSTR),
    ]
    api.ConvertSidToStringSidW.restype = wintypes.BOOL
    token = wintypes.HANDLE()
    if not api.OpenProcessToken(kernel.GetCurrentProcess(), 8, ctypes.byref(token)):
        raise OSError("Unable to inspect collector enrollment identity.")
    try:
        required = wintypes.DWORD()
        api.GetTokenInformation(token, 1, None, 0, ctypes.byref(required))
        if not 1 <= required.value <= 65536:
            raise OSError("No usable collector enrollment token.")
        buffer = ctypes.create_string_buffer(required.value)
        if not api.GetTokenInformation(
            token, 1, buffer, required.value, ctypes.byref(required)
        ):
            raise OSError("Unable to read collector enrollment token.")
        pointer = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_void_p)).contents
        sid = wintypes.LPWSTR()
        if not api.ConvertSidToStringSidW(pointer, ctypes.byref(sid)):
            raise OSError("Unable to identify collector enrollment user.")
        try:
            if sid.value != SYSTEM_SID:
                raise PermissionError("Collector enrollment requires LocalSystem.")
        finally:
            kernel.LocalFree(ctypes.cast(sid, ctypes.c_void_p))
    finally:
        kernel.CloseHandle(token)


def credential_exists(api):
    api.CredReadW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.POINTER(Credential)),
    ]
    api.CredReadW.restype = wintypes.BOOL
    api.CredFree.argtypes = [ctypes.c_void_p]
    api.CredFree.restype = None
    value = ctypes.POINTER(Credential)()
    if api.CredReadW(TARGET, GENERIC, 0, ctypes.byref(value)):
        api.CredFree(value)
        return True
    if ctypes.get_last_error() != NOT_FOUND:
        raise OSError("Collector credential presence is uncertain.")
    return False


def create_credential(api):
    secret = secrets.token_bytes(32)
    blob = ctypes.create_string_buffer(base64.b64encode(secret))
    credential = Credential(
        Type=GENERIC,
        TargetName=TARGET,
        CredentialBlobSize=len(blob) - 1,
        CredentialBlob=ctypes.cast(blob, ctypes.POINTER(ctypes.c_ubyte)),
        Persist=LOCAL_MACHINE,
        UserName="Jarvis.ValidationCollector",
    )
    api.CredWriteW.argtypes = [ctypes.POINTER(Credential), wintypes.DWORD]
    api.CredWriteW.restype = wintypes.BOOL
    try:
        if not api.CredWriteW(ctypes.byref(credential), 0):
            raise OSError("Collector credential could not be stored.")
        if not compare_digest(WindowsCollectorKey()(), secret):
            raise OSError("Collector credential readback did not match.")
    finally:
        ctypes.memset(blob, 0, len(blob))


def write_record(path, record):
    payload = (json.dumps(record, sort_keys=True) + "\n").encode("ascii")
    with _private_creation(ADMINISTRATORS_SID) as (_, create_file, security, kernel):
        _write_new(
            path,
            payload,
            sha256(payload).hexdigest(),
            ADMINISTRATORS_SID,
            create_file,
            security,
            kernel,
        )


def main():
    if os.name != "nt" or not sys.flags.isolated or len(sys.argv) != 1:
        raise PermissionError("Protected collector enrollment is unavailable.")
    api = ctypes.WinDLL("advapi32.dll", use_last_error=True, winmode=0x800)
    kernel = ctypes.WinDLL("kernel32.dll", use_last_error=True, winmode=0x800)
    require_system(api, kernel)
    package = Path(sys.executable).parent
    root = Path(r"C:\Program Files\JarvisValidation-20261212")
    if package.parent != root or not package.name.startswith("controller-runtime-"):
        raise PermissionError("The protected runtime package is required.")
    with (
        windows_directory(root, internal=True) as root_handle,
        windows_directory(package, internal=True) as package_handle,
    ):
        for handle in (root_handle, package_handle):
            private_windows_acl(handle, ADMINISTRATORS_SID)
        status = root / "collector-enrollment-v1.json"
        if status.exists():
            raise FileExistsError("Existing collector receipt requires verification.")
        if credential_exists(api):
            if not any(WindowsCollectorKey()()):
                raise ValueError("The existing collector credential is invalid.")
            result = "ExistingVerified"
        else:
            write_record(root / "collector-enrollment-v1.claim", {"target": TARGET})
            if credential_exists(api):
                raise FileExistsError(
                    "Collector credential appeared after enrollment was claimed."
                )
            create_credential(api)
            result = "CreatedAndVerified"
        write_record(
            status, {"target": TARGET, "identity": SYSTEM_SID, "result": result}
        )


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError):
        raise SystemExit(
            "Protected collector enrollment requires reconciliation."
        ) from None
