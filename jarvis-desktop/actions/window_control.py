"""
Smart Named Window Control for JARVIS (Windows Win32 native + safe fallbacks).

Allows targeting any open window by app name, alias, or window title
(e.g. "Chrome", "VS Code", "Notepad", "YouTube", "WhatsApp") for:
  list | focus | minimize | maximize | restore | close |
  snap_left | snap_right | snap_top | snap_bottom | center |
  split_screen | minimize_others | move_monitor
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import platform
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

_OS = platform.system()

# Friendly spoken names -> matching process names / title fragments
_APP_ALIASES: dict[str, tuple[str, ...]] = {
    "chrome": ("chrome.exe", "google chrome"),
    "google chrome": ("chrome.exe", "google chrome"),
    "edge": ("msedge.exe", "microsoft edge"),
    "microsoft edge": ("msedge.exe", "microsoft edge"),
    "firefox": ("firefox.exe", "mozilla firefox"),
    "brave": ("brave.exe", "brave"),
    "vscode": ("code.exe", "visual studio code"),
    "vs code": ("code.exe", "visual studio code"),
    "visual studio code": ("code.exe", "visual studio code"),
    "code": ("code.exe", "visual studio code"),
    "notepad": ("notepad.exe", "notepad"),
    "notepad++": ("notepad++.exe", "notepad++"),
    "explorer": ("explorer.exe", "file explorer"),
    "file explorer": ("explorer.exe", "file explorer"),
    "files": ("explorer.exe", "file explorer"),
    "terminal": ("windowsterminal.exe", "powershell.exe", "cmd.exe", "windows terminal"),
    "powershell": ("powershell.exe", "pwsh.exe", "windowsterminal.exe", "powershell"),
    "cmd": ("cmd.exe", "command prompt"),
    "command prompt": ("cmd.exe", "command prompt"),
    "whatsapp": ("whatsapp.exe", "whatsapp"),
    "spotify": ("spotify.exe", "spotify"),
    "discord": ("discord.exe", "discord"),
    "telegram": ("telegram.exe", "telegram"),
    "vlc": ("vlc.exe", "vlc media player"),
    "calculator": ("calculatorapp.exe", "calc.exe", "calculator"),
    "calc": ("calculatorapp.exe", "calc.exe", "calculator"),
    "settings": ("systemsettings.exe", "settings"),
    "task manager": ("taskmgr.exe", "task manager"),
    "word": ("winword.exe", "microsoft word"),
    "excel": ("excel.exe", "microsoft excel"),
    "powerpoint": ("powerpnt.exe", "powerpoint"),
    "obs": ("obs64.exe", "obs32.exe", "obs studio"),
    "jarvis": ("jarvis", "j.a.r.v.i.s"),
}

_SKIP_CLASSES = {
    "Progman",
    "WorkerW",
    "Shell_TrayWnd",
    "Shell_SecondaryTrayWnd",
    "Windows.UI.Core.CoreWindow",
}

if _OS == "Windows":
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    try:
        _dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)
    except Exception:
        _dwmapi = None

    _WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    _MONENUMPROC = ctypes.WINFUNCTYPE(
        wt.BOOL, wt.HMONITOR, wt.HDC, ctypes.POINTER(wt.RECT), wt.LPARAM
    )

    class _MONITORINFO(ctypes.Structure):
        _fields_ = [
            ("cbSize", wt.DWORD),
            ("rcMonitor", wt.RECT),
            ("rcWork", wt.RECT),
            ("dwFlags", wt.DWORD),
        ]

    _user32.EnumWindows.argtypes = [_WNDENUMPROC, wt.LPARAM]
    _user32.EnumWindows.restype = wt.BOOL
    _user32.IsWindowVisible.argtypes = [wt.HWND]
    _user32.IsWindowVisible.restype = wt.BOOL
    _user32.IsIconic.argtypes = [wt.HWND]
    _user32.IsIconic.restype = wt.BOOL
    _user32.IsZoomed.argtypes = [wt.HWND]
    _user32.IsZoomed.restype = wt.BOOL
    _user32.GetWindowTextLengthW.argtypes = [wt.HWND]
    _user32.GetWindowTextLengthW.restype = ctypes.c_int
    _user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
    _user32.GetWindowTextW.restype = ctypes.c_int
    _user32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
    _user32.GetClassNameW.restype = ctypes.c_int
    _user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
    _user32.GetWindowThreadProcessId.restype = wt.DWORD
    _user32.GetForegroundWindow.argtypes = []
    _user32.GetForegroundWindow.restype = wt.HWND
    _user32.SetForegroundWindow.argtypes = [wt.HWND]
    _user32.SetForegroundWindow.restype = wt.BOOL
    _user32.BringWindowToTop.argtypes = [wt.HWND]
    _user32.BringWindowToTop.restype = wt.BOOL
    _user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
    _user32.ShowWindow.restype = wt.BOOL
    _user32.SetWindowPos.argtypes = [
        wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.UINT
    ]
    _user32.SetWindowPos.restype = wt.BOOL
    _user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
    _user32.GetWindowRect.restype = wt.BOOL
    _user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    _user32.PostMessageW.restype = wt.BOOL
    _user32.AttachThreadInput.argtypes = [wt.DWORD, wt.DWORD, wt.BOOL]
    _user32.AttachThreadInput.restype = wt.BOOL
    _user32.AllowSetForegroundWindow.argtypes = [wt.DWORD]
    _user32.AllowSetForegroundWindow.restype = wt.BOOL
    _user32.MonitorFromWindow.argtypes = [wt.HWND, wt.DWORD]
    _user32.MonitorFromWindow.restype = wt.HMONITOR
    _user32.GetMonitorInfoW.argtypes = [wt.HMONITOR, ctypes.POINTER(_MONITORINFO)]
    _user32.GetMonitorInfoW.restype = wt.BOOL
    _user32.EnumDisplayMonitors.argtypes = [wt.HDC, ctypes.POINTER(wt.RECT), _MONENUMPROC, wt.LPARAM]
    _user32.EnumDisplayMonitors.restype = wt.BOOL
    _user32.GetWindow.argtypes = [wt.HWND, wt.UINT]
    _user32.GetWindow.restype = wt.HWND

    _GWL_EXSTYLE = -20
    if hasattr(_user32, "GetWindowLongPtrW"):
        _get_exstyle = _user32.GetWindowLongPtrW
        _get_exstyle.argtypes = [wt.HWND, ctypes.c_int]
        _get_exstyle.restype = ctypes.c_ssize_t
    else:
        _get_exstyle = _user32.GetWindowLongW
        _get_exstyle.argtypes = [wt.HWND, ctypes.c_int]
        _get_exstyle.restype = ctypes.c_long

    _kernel32.GetCurrentThreadId.argtypes = []
    _kernel32.GetCurrentThreadId.restype = wt.DWORD
    _kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
    _kernel32.OpenProcess.restype = wt.HANDLE
    _kernel32.CloseHandle.argtypes = [wt.HANDLE]
    _kernel32.CloseHandle.restype = wt.BOOL
    _kernel32.QueryFullProcessImageNameW.argtypes = [
        wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)
    ]
    _kernel32.QueryFullProcessImageNameW.restype = wt.BOOL

    if _dwmapi is not None:
        _dwmapi.DwmGetWindowAttribute.argtypes = [
            wt.HWND, wt.DWORD, ctypes.c_void_p, wt.DWORD
        ]
        _dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long


@dataclass
class WindowInfo:
    hwnd: int
    title: str
    pid: int
    process_name: str
    class_name: str
    state: str  # "minimized" | "maximized" | "normal"
    rect: tuple[int, int, int, int]


def _proc_name_for_pid(pid: int) -> str:
    if _OS != "Windows" or not pid:
        return ""
    h = _kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf_len = wt.DWORD(512)
        buf = ctypes.create_unicode_buffer(buf_len.value)
        if _kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(buf_len)):
            return Path(buf.value).name.lower()
    finally:
        _kernel32.CloseHandle(h)
    return ""


def _is_cloaked(hwnd: int) -> bool:
    if _OS != "Windows" or _dwmapi is None:
        return False
    cloaked = wt.DWORD(0)
    # DWMWA_CLOAKED = 14
    hr = _dwmapi.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
    return hr == 0 and cloaked.value != 0


def _window_state(hwnd: int) -> str:
    if _user32.IsIconic(hwnd):
        return "minimized"
    if _user32.IsZoomed(hwnd):
        return "maximized"
    return "normal"


def _list_windows_win32() -> list[WindowInfo]:
    if _OS != "Windows":
        return []
    found: list[WindowInfo] = []

    def _cb(hwnd: int, _lparam: int) -> bool:
        if not _user32.IsWindowVisible(hwnd):
            return True
        if _is_cloaked(hwnd):
            return True

        cls_buf = ctypes.create_unicode_buffer(256)
        _user32.GetClassNameW(hwnd, cls_buf, 256)
        cls_name = cls_buf.value
        if cls_name in _SKIP_CLASSES:
            return True

        exstyle = int(_get_exstyle(hwnd, _GWL_EXSTYLE))
        ws_ex_tool = 0x00000080
        ws_ex_app = 0x00040000
        if (exstyle & ws_ex_tool) and not (exstyle & ws_ex_app):
            return True

        length = _user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        title_buf = ctypes.create_unicode_buffer(length + 1)
        _user32.GetWindowTextW(hwnd, title_buf, length + 1)
        title = title_buf.value.strip()
        if not title or title == "Program Manager":
            return True

        pid = wt.DWORD(0)
        _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        proc_name = _proc_name_for_pid(int(pid.value))

        r = wt.RECT()
        _user32.GetWindowRect(hwnd, ctypes.byref(r))
        found.append(
            WindowInfo(
                hwnd=int(hwnd),
                title=title,
                pid=int(pid.value),
                process_name=proc_name,
                class_name=cls_name,
                state=_window_state(hwnd),
                rect=(r.left, r.top, r.right, r.bottom),
            )
        )
        return True

    _user32.EnumWindows(_WNDENUMPROC(_cb), 0)
    return found


def _score_window(win: WindowInfo, query: str) -> int:
    """Return match strength (>0) for a target window name/app query, or 0."""
    q = query.strip().lower()
    if not q:
        return 0

    title_l = win.title.lower()
    proc_l = win.process_name.lower()
    proc_stem = proc_l[:-4] if proc_l.endswith(".exe") else proc_l

    # Exact matches rank highest
    if title_l == q or proc_l == q or proc_stem == q:
        return 100

    # Spoken alias match against process name or title
    aliases = _APP_ALIASES.get(q)
    if aliases:
        for alias in aliases:
            if proc_l == alias or proc_stem == alias:
                return 95
            if alias in title_l or alias in proc_l:
                return 85

    # Prefix / word boundary matches
    if proc_stem.startswith(q) or title_l.startswith(q):
        return 80

    # Multi-word / partial match in title or process name
    if q in title_l:
        return 70
    if q in proc_stem:
        return 65

    # Token overlap for multi-word queries like "google chrome youtube"
    tokens = [t for t in q.split() if len(t) >= 2]
    if tokens and all((t in title_l or t in proc_stem) for t in tokens):
        return 60

    return 0


def find_matching_window(target: str, windows: Optional[list[WindowInfo]] = None) -> Optional[WindowInfo]:
    """Find the best open window matching ``target`` (or active foreground window)."""
    wins = windows if windows is not None else _list_windows_win32()
    if not wins:
        return None

    t = (target or "").strip().lower()
    if not t or t in ("active", "current", "this", "foreground", "this window", "current window"):
        fg = int(_user32.GetForegroundWindow() or 0)
        for w in wins:
            if w.hwnd == fg:
                return w
        return wins[0]

    best: Optional[WindowInfo] = None
    best_score = 0
    for w in wins:
        sc = _score_window(w, t)
        # Prefer non-minimized slightly on exact tie so visible window wins over ghost tab
        if sc > best_score or (sc == best_score and best is not None and best.state == "minimized" and w.state != "minimized"):
            best = w
            best_score = sc
    return best if best_score > 0 else None


def _get_work_area(hwnd: int) -> tuple[int, int, int, int]:
    hmon = _user32.MonitorFromWindow(hwnd, 2)  # MONITOR_DEFAULTTONEAREST
    mi = _MONITORINFO()
    mi.cbSize = ctypes.sizeof(_MONITORINFO)
    if hmon and _user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
        r = mi.rcWork
        return (r.left, r.top, r.right, r.bottom)
    return (0, 0, 1920, 1040)


def _list_monitors() -> list[tuple[int, tuple[int, int, int, int]]]:
    monitors: list[tuple[int, tuple[int, int, int, int]]] = []

    def _mcb(hmon: int, _hdc: int, _lprect, _lparam: int) -> bool:
        mi = _MONITORINFO()
        mi.cbSize = ctypes.sizeof(_MONITORINFO)
        if _user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            r = mi.rcWork
            monitors.append((int(hmon), (r.left, r.top, r.right, r.bottom)))
        return True

    _user32.EnumDisplayMonitors(0, None, _MONENUMPROC(_mcb), 0)
    return monitors


def _shadow_margins(hwnd: int) -> tuple[int, int, int, int]:
    """Return invisible Windows 10/11 DWM resize margins (left, top, right, bottom)."""
    if _dwmapi is None:
        return (0, 0, 0, 0)
    wr = wt.RECT()
    er = wt.RECT()
    if not _user32.GetWindowRect(hwnd, ctypes.byref(wr)):
        return (0, 0, 0, 0)
    # DWMWA_EXTENDED_FRAME_BOUNDS = 9
    if _dwmapi.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(er), ctypes.sizeof(er)) != 0:
        return (0, 0, 0, 0)
    left = max(0, min(16, er.left - wr.left))
    top = max(0, min(16, er.top - wr.top))
    right = max(0, min(16, wr.right - er.right))
    bottom = max(0, min(16, wr.bottom - er.bottom))
    return (left, top, right, bottom)


def _focus_hwnd(hwnd: int) -> bool:
    if _user32.IsIconic(hwnd):
        _user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        time.sleep(0.08)

    fg = int(_user32.GetForegroundWindow() or 0)
    cur_tid = _kernel32.GetCurrentThreadId()
    fg_tid = _user32.GetWindowThreadProcessId(fg, None) if fg else 0
    tgt_tid = _user32.GetWindowThreadProcessId(hwnd, None)

    _user32.AllowSetForegroundWindow(0xFFFFFFFF)
    attached_fg = False
    attached_tgt = False
    try:
        if fg_tid and fg_tid != cur_tid:
            attached_fg = bool(_user32.AttachThreadInput(cur_tid, fg_tid, True))
        if tgt_tid and tgt_tid != cur_tid:
            attached_tgt = bool(_user32.AttachThreadInput(cur_tid, tgt_tid, True))

        _user32.BringWindowToTop(hwnd)
        ok = bool(_user32.SetForegroundWindow(hwnd))
        if not ok:
            # Windows allows foreground switch cleanly after a harmless ShowWindow toggle
            _user32.ShowWindow(hwnd, 5)  # SW_SHOW
            _user32.BringWindowToTop(hwnd)
            ok = bool(_user32.SetForegroundWindow(hwnd))
        return ok
    finally:
        if attached_tgt:
            _user32.AttachThreadInput(cur_tid, tgt_tid, False)
        if attached_fg:
            _user32.AttachThreadInput(cur_tid, fg_tid, False)


def _snap_hwnd_to_bounds(hwnd: int, x: int, y: int, w: int, h: int) -> None:
    if _user32.IsIconic(hwnd) or _user32.IsZoomed(hwnd):
        _user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        time.sleep(0.06)

    ml, mt, mr, mb = _shadow_margins(hwnd)
    # Expand outer window rect by invisible DWM borders so visible frame sits flush
    adj_x = x - ml
    adj_y = y - mt
    adj_w = w + ml + mr
    adj_h = h + mt + mb
    _user32.SetWindowPos(hwnd, 0, adj_x, adj_y, adj_w, adj_h, 0x0004 | 0x0040)


def _rect_for_snap(work: tuple[int, int, int, int], mode: str) -> tuple[int, int, int, int]:
    wl, wt_, wr, wb = work
    ww = wr - wl
    wh = wb - wt_
    if mode == "snap_left":
        return (wl, wt_, ww // 2, wh)
    if mode == "snap_right":
        return (wl + ww // 2, wt_, ww - (ww // 2), wh)
    if mode == "snap_top":
        return (wl, wt_, ww, wh // 2)
    if mode == "snap_bottom":
        return (wl, wt_ + wh // 2, ww, wh - (wh // 2))
    # center (76% width x 82% height)
    cw = int(ww * 0.76)
    ch = int(wh * 0.82)
    return (wl + (ww - cw) // 2, wt_ + (wh - ch) // 2, cw, ch)


def _format_window_label(win: WindowInfo) -> str:
    app = win.process_name[:-4] if win.process_name.endswith(".exe") else (win.process_name or "app")
    title = win.title if len(win.title) <= 55 else win.title[:52] + "..."
    return f"{title} ({app})"


def window_control(
    parameters: dict = None,
    response=None,
    player=None,
    session_memory=None,
) -> str:
    """Smart Win32 control for named windows (focus, minimize, maximize, close, snap, split-screen)."""
    if _OS != "Windows":
        return "Smart named window control is currently supported on Windows."

    params = parameters or {}
    action = str(params.get("action") or "").strip().lower().replace("-", "_").replace(" ", "_")
    target = str(params.get("target") or params.get("window") or params.get("app") or "").strip()
    second_target = str(params.get("second_target") or params.get("right_target") or "").strip()
    monitor_idx = params.get("monitor")

    if not action:
        return "Please specify a window action (list, focus, minimize, maximize, restore, close, snap_left, snap_right, split_screen, minimize_others, move_monitor)."

    if player:
        player.write_log(f"[Window] {action}" + (f" -> {target}" if target else ""))

    windows = _list_windows_win32()

    if action in ("list", "list_windows", "open_windows"):
        if not windows:
            return "No open desktop windows detected."
        lines = [
            f"- {_format_window_label(w)} [{w.state}]"
            for w in windows[:15]
        ]
        extra = f"\n(+{len(windows) - 15} more)" if len(windows) > 15 else ""
        return "Open windows:\n" + "\n".join(lines) + extra

    if action == "split_screen":
        if not target or not second_target:
            return "split_screen needs both `target` (left window) and `second_target` (right window)."
        w_left = find_matching_window(target, windows)
        if not w_left:
            return f"Could not find an open window matching '{target}'."
        w_right = find_matching_window(second_target, [w for w in windows if w.hwnd != w_left.hwnd])
        if not w_right:
            return f"Could not find an open window matching '{second_target}'."

        work = _get_work_area(w_left.hwnd)
        lx, ly, lw, lh = _rect_for_snap(work, "snap_left")
        rx, ry, rw, rh = _rect_for_snap(work, "snap_right")
        _snap_hwnd_to_bounds(w_left.hwnd, lx, ly, lw, lh)
        _snap_hwnd_to_bounds(w_right.hwnd, rx, ry, rw, rh)
        _focus_hwnd(w_left.hwnd)
        return (
            f"Split screen ready: {_format_window_label(w_left)} on the left, "
            f"and {_format_window_label(w_right)} on the right."
        )

    if action in ("minimize_others", "focus_only"):
        keep = find_matching_window(target, windows)
        if not keep:
            return f"Could not find an open window matching '{target}'."
        count = 0
        for w in windows:
            if w.hwnd == keep.hwnd:
                continue
            if w.state != "minimized":
                _user32.ShowWindow(w.hwnd, 6)  # SW_MINIMIZE
                count += 1
        _focus_hwnd(keep.hwnd)
        return f"Focused {_format_window_label(keep)} and minimized {count} other window(s)."

    if action == "minimize" and target.lower() == "all":
        count = 0
        for w in windows:
            if w.state != "minimized":
                _user32.ShowWindow(w.hwnd, 6)
                count += 1
        return f"Minimized {count} window(s)."

    win = find_matching_window(target, windows)
    if not win:
        return (
            f"Could not find an open window matching '{target}'. "
            "Do not retry in a loop; ask or list open windows if needed."
        )

    label = _format_window_label(win)

    if action in ("focus", "bring_to_front", "switch_to", "activate"):
        _focus_hwnd(win.hwnd)
        return f"Focused {label}."

    if action == "minimize":
        _user32.ShowWindow(win.hwnd, 6)  # SW_MINIMIZE
        return f"Minimized {label}."

    if action == "maximize":
        if win.state == "minimized":
            _user32.ShowWindow(win.hwnd, 9)  # SW_RESTORE
            time.sleep(0.05)
        _user32.ShowWindow(win.hwnd, 3)  # SW_MAXIMIZE
        _focus_hwnd(win.hwnd)
        return f"Maximized {label}."

    if action == "restore":
        _user32.ShowWindow(win.hwnd, 9)  # SW_RESTORE
        _focus_hwnd(win.hwnd)
        return f"Restored {label}."

    if action == "close":
        _user32.PostMessageW(win.hwnd, 0x0010, 0, 0)  # WM_CLOSE
        return f"Closed {label}."

    if action in ("snap_left", "snap_right", "snap_top", "snap_bottom", "center"):
        work = _get_work_area(win.hwnd)
        x, y, w, h = _rect_for_snap(work, action)
        _snap_hwnd_to_bounds(win.hwnd, x, y, w, h)
        _focus_hwnd(win.hwnd)
        pretty = action.replace("_", " ")
        return f"Moved {label} ({pretty})."

    if action == "move_monitor":
        mons = _list_monitors()
        if len(mons) < 2:
            return "Only one display monitor is connected."
        cur_hmon = int(_user32.MonitorFromWindow(win.hwnd, 2) or 0)
        cur_idx = next((i for i, (hm, _) in enumerate(mons) if hm == cur_hmon), 0)
        if monitor_idx is not None:
            try:
                want_idx = max(0, min(len(mons) - 1, int(monitor_idx) - 1))
            except Exception:
                want_idx = (cur_idx + 1) % len(mons)
        else:
            want_idx = (cur_idx + 1) % len(mons)
        _, work = mons[want_idx]
        was_max = (win.state == "maximized")
        cx, cy, cw, ch = _rect_for_snap(work, "center")
        _snap_hwnd_to_bounds(win.hwnd, cx, cy, cw, ch)
        if was_max:
            _user32.ShowWindow(win.hwnd, 3)  # re-maximize on target monitor
        _focus_hwnd(win.hwnd)
        return f"Moved {label} to display {want_idx + 1}."

    return f"Unknown window action: '{action}'."


TOOL = {
    "name": "window_control",
    "description": (
        "Smart control for any open desktop window by name or app (e.g. 'Chrome', 'VS Code', "
        "'Notepad', 'WhatsApp', 'Spotify', 'YouTube'). Use this to list open windows, focus/"
        "bring to front, minimize, maximize, restore, close gracefully, snap left/right/top/bottom/"
        "center, split-screen two apps side by side, minimize everything except one app, or move "
        "a window to another monitor. Works even when the target window is behind other windows or minimized."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "description": (
                    "list | focus | minimize | maximize | restore | close | "
                    "snap_left | snap_right | snap_top | snap_bottom | center | "
                    "split_screen | minimize_others | move_monitor"
                ),
            },
            "target": {
                "type": "STRING",
                "description": (
                    "App or window name/title (e.g. 'Chrome', 'VS Code', 'Notepad', 'all' for minimize all). "
                    "Omit or use 'active' to act on the currently focused window."
                ),
            },
            "second_target": {
                "type": "STRING",
                "description": "Right-side app/window name when action='split_screen'.",
            },
            "monitor": {
                "type": "INTEGER",
                "description": "1-based display number when action='move_monitor' (optional, cycles to next monitor if omitted).",
            },
        },
        "required": ["action"],
    },
    "handler": window_control,
}
