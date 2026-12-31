"""Local, one-message Windows channel. No network listener, pickle or shared worker key."""

import ctypes
import os
import re
import struct
from contextlib import contextmanager
from ctypes import wintypes
from time import monotonic, sleep

from app.validation_journal.worker_verification import MAX_REQUEST

_PIPE = r"\\.\pipe\Jarvis.Validation.Verification.v1"
_SYSTEM = "SY"
_WORKER_SID = r"S-1-5-21-(?:[0-9]+-){3}[0-9]+"
# Data, attributes, READ_CONTROL and SYNCHRONIZE. In particular, no create-instance bit.
_ACCESS = 0x120183
_TIMEOUT_MS = 2000


def _require(valid):
    if not valid:
        raise OSError("Protected verification channel unavailable")


def _api(library, name, result, *args):
    call = getattr(ctypes.WinDLL(library, use_last_error=True, winmode=0x800), name)
    call.restype = result
    call.argtypes = args
    return call


def _free(pointer):
    _api("kernel32", "LocalFree", ctypes.c_void_p, ctypes.c_void_p)(pointer)


def _descriptor(sid):
    _require(re.fullmatch(_WORKER_SID, sid))
    return f"O:{_SYSTEM}D:P(A;;FA;;;{_SYSTEM})(A;;0x{_ACCESS:x};;;{sid})"


def _security_parts(data):
    """Compare binary SIDs and every DACL byte, independent of SDDL aliases and offsets."""
    # Both Win32 APIs produce self-relative descriptors. The owner and ACL can
    # appear in either order. Only OWNER_SECURITY_INFORMATION and DACL are requested.
    _require(len(data) >= 20)
    revision, reserved, flags, owner, group, sacl, acl = struct.unpack_from("<BBHIIII", data)
    _require(
        (revision, reserved, group, sacl) == (1, 0, 0, 0)
        and flags == 0x9004  # SELF_RELATIVE, DACL_PROTECTED, DACL_PRESENT
        and 20 <= owner <= len(data) - 8
        and 20 <= acl <= len(data) - 8
    )
    sid_size = 8 + 4 * data[owner + 1]
    acl_size = struct.unpack_from("<H", data, acl + 2)[0]
    _require(
        8 < sid_size <= 68
        and 8 < acl_size <= len(data) - acl
        and owner + sid_size <= len(data)
        and (owner + sid_size <= acl or acl + acl_size <= owner)
    )
    return data[owner : owner + sid_size], data[acl : acl + acl_size]


@contextmanager
def _native_descriptor(sddl):
    convert = _api(
        "advapi32",
        "ConvertStringSecurityDescriptorToSecurityDescriptorW",
        wintypes.BOOL,
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.c_void_p,
        ctypes.c_void_p,
    )
    sd, size = ctypes.c_void_p(), wintypes.DWORD()
    _require(convert(sddl, 1, ctypes.byref(sd), ctypes.byref(size)))
    try:
        _require(sd.value and 0 < size.value <= 4096)
        yield sd, _security_parts(ctypes.string_at(sd, size.value))
    finally:
        _free(sd)


def _security(handle):
    # Inspect the connected object, never the pipe name before opening it.
    get = _api(
        "advapi32",
        "GetKernelObjectSecurity",
        wintypes.BOOL,
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.c_void_p,
    )
    data = ctypes.create_string_buffer(4096)
    needed = wintypes.DWORD()
    _require(get(handle, 5, data, len(data), ctypes.byref(needed)))
    # Some successful Windows reads leave the capacity output at zero.
    length = _api("advapi32", "GetSecurityDescriptorLength", wintypes.DWORD, ctypes.c_void_p)
    size = length(data)
    _require(0 < size <= len(data))
    return _security_parts(data.raw[:size])


def limited_worker_sid(pid=None):
    """Query only user SID and elevation, including for the OS-reported client PID."""
    if pid is None:
        # GetCurrentProcessToken() pseudo-handle, TOKEN_QUERY only.
        return _limited_sid(wintypes.HANDLE(-4))
    import _winapi as win

    query = _api(
        "advapi32",
        "OpenProcessToken",
        wintypes.BOOL,
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.HANDLE),
    )
    session_id = _api(
        "kernel32",
        "ProcessIdToSessionId",
        wintypes.BOOL,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    )
    session = wintypes.DWORD()
    _require(session_id(pid, ctypes.byref(session)) and session.value == 0)
    process = win.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    token = wintypes.HANDLE()
    try:
        _require(query(process, 0x0008, ctypes.byref(token)))  # TOKEN_QUERY
        try:
            return _limited_sid(token)
        finally:
            win.CloseHandle(token.value)
    finally:
        win.CloseHandle(process)


def _limited_sid(process_token):
    ptr = ctypes.c_void_p
    info = _api(
        "advapi32",
        "GetTokenInformation",
        wintypes.BOOL,
        wintypes.HANDLE,
        ctypes.c_int,
        ptr,
        wintypes.DWORD,
        ptr,
    )
    string = _api("advapi32", "ConvertSidToStringSidW", wintypes.BOOL, ptr, ptr)
    length, elevated = wintypes.DWORD(), wintypes.DWORD()
    _require(
        info(
            process_token, 20, ctypes.byref(elevated), ctypes.sizeof(elevated), ctypes.byref(length)
        )
    )
    _require(not elevated.value)
    return _user_sid(process_token, info, string, length)


def _user_sid(process_token, info, string, length):
    ptr = ctypes.c_void_p
    user = ctypes.create_string_buffer(512)
    _require(info(process_token, 1, user, len(user), ctypes.byref(length)))
    output = ptr()
    _require(string(ptr.from_buffer(user), ctypes.byref(output)))
    try:
        sid = ctypes.wstring_at(output.value)
        _require(re.fullmatch(_WORKER_SID, sid))
        return sid
    finally:
        _free(output)


def _authenticate(handle):
    with _native_descriptor(_descriptor(limited_worker_sid())) as (_, expected):
        _require(_security(handle) == expected)


class _Attributes(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD),
        ("descriptor", ctypes.c_void_p),
        ("inherit", wintypes.BOOL),
    ]


@contextmanager
def listen(sid):
    import _winapi as win

    with _native_descriptor(_descriptor(sid)) as (sd, expected):
        attributes = _Attributes(ctypes.sizeof(_Attributes), sd, False)
        handle = win.CreateNamedPipe(
            _PIPE,
            win.PIPE_ACCESS_DUPLEX | win.FILE_FLAG_FIRST_PIPE_INSTANCE | win.FILE_FLAG_OVERLAPPED,
            win.PIPE_TYPE_MESSAGE | win.PIPE_READMODE_MESSAGE | 8,  # PIPE_REJECT_REMOTE_CLIENTS
            1,
            64,
            MAX_REQUEST,
            _TIMEOUT_MS,
            ctypes.addressof(attributes),
        )
    try:
        _require(_security(handle) == expected)
        yield handle
    finally:
        win.CloseHandle(handle)


def _complete(operation, timeout_ms):
    import _winapi as win

    try:
        if win.WaitForSingleObject(operation.event, timeout_ms) != win.WAIT_OBJECT_0:
            raise TimeoutError("Protected verification timed out")
    except BaseException:
        operation.cancel()
        operation.GetOverlappedResult(True)
        raise
    count, error = operation.GetOverlappedResult(True)
    _require(not error)
    return count


def _read(handle, size):
    import _winapi as win

    operation, _ = win.ReadFile(handle, size, overlapped=True)
    _require(0 < _complete(operation, _TIMEOUT_MS) <= size)
    return operation.getbuffer()


def _write(handle, value):
    import _winapi as win

    operation, _ = win.WriteFile(handle, value, overlapped=True)
    _require(_complete(operation, _TIMEOUT_MS) == len(value))


def exchange(raw):
    """One request. Never resend after a write or accept an unauthenticated response."""
    _require(os.name == "nt" and 0 < len(raw) <= MAX_REQUEST)
    import _winapi as win

    deadline = monotonic() + _TIMEOUT_MS / 1000
    while True:
        try:
            handle = win.CreateFile(
                _PIPE,
                _ACCESS,
                0,
                win.NULL,
                win.OPEN_EXISTING,
                win.FILE_FLAG_OVERLAPPED | 0x100000,  # SECURITY_SQOS_PRESENT | SECURITY_ANONYMOUS
                win.NULL,
            )
            break
        except OSError as exc:
            if exc.winerror != win.ERROR_PIPE_BUSY or monotonic() >= deadline:
                raise
            sleep(0.005)
    try:
        _authenticate(handle)
        win.SetNamedPipeHandleState(handle, win.PIPE_READMODE_MESSAGE, None, None)
        _write(handle, raw)
        result = _read(handle, 32)
        _write(handle, b"\x00")  # allow disconnect only after consuming the response
        return result
    finally:
        win.CloseHandle(handle)


def _peer(handle):
    pid, session = wintypes.DWORD(), wintypes.DWORD()
    for field, value in (("ProcessId", pid), ("SessionId", session)):
        read = _api(
            "kernel32",
            "GetNamedPipeClient" + field,
            wintypes.BOOL,
            wintypes.HANDLE,
            ctypes.POINTER(wintypes.DWORD),
        )
        _require(read(handle, ctypes.byref(value)))
    _require(session.value == 0 and pid.value)
    return pid.value


def serve_once(handle, respond):
    """Bound all operations, including an idle or disconnected client."""
    import _winapi as win

    disconnect = _api("kernel32", "DisconnectNamedPipe", wintypes.BOOL, wintypes.HANDLE)
    try:
        _complete(win.ConnectNamedPipe(handle, overlapped=True), _TIMEOUT_MS)
        pid = _peer(handle)
        raw = _read(handle, MAX_REQUEST)
        result = respond(pid, raw)
        _require(type(result) is bytes and len(result) == 32)
        _write(handle, result)
        _require(_read(handle, 1) == b"\x00")
    finally:
        disconnect(handle)
