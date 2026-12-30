"""Lightweight Windows fullscreen app/game detector (~500ms polling).

Detects borderless or exclusive fullscreen foreground windows without pulling
in extra dependencies, ignoring the desktop/shell itself.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import platform


_IS_WINDOWS = platform.system() == "Windows"


class _MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
    ]


_IGNORE_CLASSES = {
    "Progman",
    "WorkerW",
    "Shell_TrayWnd",
    "Shell_SecondaryTrayWnd",
    "Windows.UI.Core.CoreWindow",
}


def is_external_fullscreen(ignore_hwnds: set[int] | None = None) -> bool:
    """Return True if an external foreground window fills its monitor."""
    if not _IS_WINDOWS:
        return False
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return False
        if ignore_hwnds and int(hwnd) in ignore_hwnds:
            return False

        # Skip desktop/taskbar classes
        cls_buf = ctypes.create_unicode_buffer(128)
        user32.GetClassNameW(hwnd, cls_buf, 128)
        if cls_buf.value in _IGNORE_CLASSES:
            return False

        rect = wintypes.RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return False

        hmon = user32.MonitorFromWindow(hwnd, 2)  # MONITOR_DEFAULTTONEAREST
        if not hmon:
            return False
        mi = _MONITORINFO()
        mi.cbSize = ctypes.sizeof(_MONITORINFO)
        if not user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            return False

        mr = mi.rcMonitor
        tol = 2
        covers = (
            rect.left <= mr.left + tol
            and rect.top <= mr.top + tol
            and rect.right >= mr.right - tol
            and rect.bottom >= mr.bottom - tol
        )
        return bool(covers)
    except Exception:
        return False
