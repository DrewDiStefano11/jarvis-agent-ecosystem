"""Local, one-message Windows channel. No network listener, pickle or shared worker key."""

import ctypes
import os
import re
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


def _security(handle):
    # Inspect the connected object, never the pipe name before opening it.
    ptr = ctypes.c_void_p
    get = _api(
        "advapi32",
        "GetKernelObjectSecurity",
        wintypes.BOOL,
        wintypes.HANDLE,
        wintypes.DWORD,
        ptr,
        wintypes.DWORD,
        ptr,
    )
    convert = _api(
        "advapi32",
        "ConvertSecurityDescriptorToStringSecurityDescriptorW",
        wintypes.BOOL,
        ptr,
        wintypes.DWORD,
        wintypes.DWORD,
        ptr,
        ptr,
    )
    data = ctypes.create_string_buffer(4096)
    length = wintypes.DWORD()
    result = ptr()
    _require(get(handle, 5, data, len(data), ctypes.byref(length)))  # owner and DACL
    _require(convert(data, 1, 5, ctypes.byref(result), None))
    try:
        return ctypes.wstring_at(result.value)
    finally:
        _free(result)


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
    _require(_security(handle) == _descriptor(limited_worker_sid()))


class _Attributes(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD),
        ("descriptor", ctypes.c_void_p),
        ("inherit", wintypes.BOOL),
    ]


@contextmanager
def listen(sid):
    import _winapi as win

    convert = _api(
        "advapi32",
        "ConvertStringSecurityDescriptorToSecurityDescriptorW",
        wintypes.BOOL,
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.c_void_p,
        ctypes.c_void_p,
    )
    sd = ctypes.c_void_p()
    _require(convert(_descriptor(sid), 1, ctypes.byref(sd), None))
    try:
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
    finally:
        _free(sd)
    try:
        _require(_security(handle) == _descriptor(sid))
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
