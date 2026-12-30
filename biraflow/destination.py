"""Read only the category and ephemeral destination of a focused BiraWorkspace field."""
from __future__ import annotations

import ctypes
import json
import re
import time
from ctypes import wintypes
from dataclasses import dataclass

from . import appcontext, win32

_kernel = ctypes.WinDLL("kernel32", use_last_error=True)
_create = _kernel.CreateFileW
_create.restype = wintypes.HANDLE
_create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                    wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
_server = _kernel.GetNamedPipeServerProcessId
_server.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
_peek = _kernel.PeekNamedPipe
_peek.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p,
                  ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
_read = _kernel.ReadFile
_read.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
_close = _kernel.CloseHandle
_close.argtypes = [wintypes.HANDLE]


@dataclass(frozen=True)
class Destination:
    key: str = ""
    category: str = "other"
    translation: str = "off"


def _read_pipe(pid: int) -> bytes:
    # GENERIC_READ, OPEN_EXISTING, SECURITY_SQOS_PRESENT | SECURITY_ANONYMOUS.
    handle = _create(r"\\.\pipe\bira-flow-" + str(pid), 0x80000000, 0, None, 3, 0x100000, None)
    if handle in (None, ctypes.c_void_p(-1).value):
        return b""
    try:
        server, available, count = wintypes.DWORD(), wintypes.DWORD(), wintypes.DWORD()
        if not _server(handle, ctypes.byref(server)) or server.value != pid:
            return b""
        deadline = time.monotonic() + 0.65
        buf = ctypes.create_string_buffer(256)
        while time.monotonic() < deadline:
            if not _peek(handle, None, 0, None, ctypes.byref(available), None):
                break
            if available.value:
                if _read(handle, buf, len(buf), ctypes.byref(count), None):
                    return buf.raw[:count.value]
                break
            time.sleep(0.005)
        return b""
    finally:
        _close(handle)


def capture(ctx: appcontext.AppContext, hwnd: int) -> Destination | None:
    if ctx.exe.lower() != "biraworkspace.exe" and not (
            ctx.exe.lower() == "electron.exe" and ctx.title == "BiraWorkspace"):
        return None
    try:
        pid = wintypes.DWORD()
        appcontext._user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        data = json.loads(_read_pipe(pid.value))
        if (isinstance(data, dict) and data.get("category") in ("personal", "email", "work", "other")
                and data.get("translation") in ("off", "en", "es")
                and re.fullmatch("[0-9a-f]{64}", data.get("key", ""))):
            return Destination(data["key"], data["category"], data["translation"])
    except (ValueError, OSError, TypeError):
        pass
    return Destination()  # Workspace without a verified field: never insert blindly.


def matches(expected: Destination | None, hwnd: int) -> bool:
    if expected is None:
        return True
    return bool(expected.key and hwnd and win32.foreground_root() == hwnd
                and capture(appcontext.foreground(), hwnd) == expected
                and win32.foreground_root() == hwnd)
