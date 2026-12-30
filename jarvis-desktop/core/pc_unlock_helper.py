r"""
On-demand SYSTEM helper executed solely by the JARVIS_PC_Unlock Windows Scheduled Task.

When started as SYSTEM by Task Scheduler (Session 0), reads the one-time credential
from the restricted Named Pipe (\\.\pipe\JARVIS_PC_UNLOCK_CHAN), duplicates its
SYSTEM token into the active console session (WTSGetActiveConsoleSessionId),
spawns `--child` onto `winsta0\Winlogon` passing the credential via an anonymous
stdin pipe (never on CLI or disk), and wipes all buffers immediately.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import subprocess
import sys
import time
from pathlib import Path

PIPE_NAME = r"\\.\pipe\JARVIS_PC_UNLOCK_CHAN"

_ES_DISPLAY_REQUIRED = 0x00000002
_ES_SYSTEM_REQUIRED = 0x00000001
_INPUT_MOUSE = 0
_INPUT_KEYBOARD = 1
_MOUSEEVENTF_MOVE = 0x0001
_KEYEVENTF_KEYUP = 0x0002
_KEYEVENTF_UNICODE = 0x0004
_VK_RETURN = 0x0D
_VK_SPACE = 0x20


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wt.LONG),
        ("dy", wt.LONG),
        ("mouseData", wt.DWORD),
        ("dwFlags", wt.DWORD),
        ("time", wt.DWORD),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wt.WORD),
        ("wScan", wt.WORD),
        ("dwFlags", wt.DWORD),
        ("time", wt.DWORD),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", wt.DWORD), ("union", _INPUT_UNION)]


def _send_vk(vk: int) -> None:
    user32 = ctypes.windll.user32
    arr = (_INPUT * 2)()
    arr[0].type = _INPUT_KEYBOARD
    arr[0].union.ki = _KEYBDINPUT(vk, 0, 0, 0, None)
    arr[1].type = _INPUT_KEYBOARD
    arr[1].union.ki = _KEYBDINPUT(vk, 0, _KEYEVENTF_KEYUP, 0, None)
    user32.SendInput(2, arr, ctypes.sizeof(_INPUT))


def _send_unicode_text(buf: bytearray) -> None:
    user32 = ctypes.windll.user32
    text = buf.decode("utf-8", errors="ignore")
    for ch in text:
        code = ord(ch)
        arr = (_INPUT * 2)()
        arr[0].type = _INPUT_KEYBOARD
        arr[0].union.ki = _KEYBDINPUT(0, code, _KEYEVENTF_UNICODE, 0, None)
        arr[1].type = _INPUT_KEYBOARD
        arr[1].union.ki = _KEYBDINPUT(0, code, _KEYEVENTF_UNICODE | _KEYEVENTF_KEYUP, 0, None)
        user32.SendInput(2, arr, ctypes.sizeof(_INPUT))
        time.sleep(0.01)


def _read_pipe_secret() -> bytearray | None:
    try:
        import win32file
        import win32pipe
    except ImportError:
        return None

    try:
        win32pipe.WaitNamedPipe(PIPE_NAME, 4500)
        handle = win32file.CreateFile(
            PIPE_NAME,
            win32file.GENERIC_READ,
            0,
            None,
            win32file.OPEN_EXISTING,
            0,
            None,
        )
        try:
            _, data = win32file.ReadFile(handle, 4096)
            return bytearray(data)
        finally:
            win32file.CloseHandle(handle)
    except Exception:
        return None


def _spawn_in_console_winlogon(secret_buf: bytearray) -> int:
    """Launch --child as SYSTEM inside the active console session on winsta0\\Winlogon."""
    import win32api
    import win32con
    import win32pipe
    import win32process
    import win32security

    active_sid = int(ctypes.windll.kernel32.WTSGetActiveConsoleSessionId())
    if active_sid == 0xFFFFFFFF:
        return 1

    # Enable SeTcbPrivilege / SeAssignPrimaryTokenPrivilege on current SYSTEM process token
    h_proc = win32api.GetCurrentProcess()
    h_tok = win32security.OpenProcessToken(
        h_proc,
        win32security.TOKEN_ADJUST_PRIVILEGES
        | win32security.TOKEN_QUERY
        | win32security.TOKEN_DUPLICATE
        | win32security.TOKEN_ASSIGN_PRIMARY,
    )
    try:
        privs = []
        for pname in (win32security.SE_TCB_NAME, win32security.SE_ASSIGNPRIMARYTOKEN_NAME, win32security.SE_INCREASE_QUOTA_NAME):
            try:
                luid = win32security.LookupPrivilegeValue(None, pname)
                privs.append((luid, win32security.SE_PRIVILEGE_ENABLED))
            except Exception:
                pass
        if privs:
            win32security.AdjustTokenPrivileges(h_tok, False, privs)

        dup_tok = win32security.DuplicateTokenEx(
            h_tok,
            win32security.SecurityImpersonation,
            win32security.TOKEN_ALL_ACCESS,
            win32security.TokenPrimary,
            None,
        )
        try:
            win32security.SetTokenInformation(dup_tok, win32security.TokenSessionId, active_sid)

            sa_inherit = win32security.SECURITY_ATTRIBUTES()
            sa_inherit.bInheritHandle = True
            r_pipe, w_pipe = win32pipe.CreatePipe(sa_inherit, 4096)
            win32api.SetHandleInformation(w_pipe, win32con.HANDLE_FLAG_INHERIT, 0)

            si = win32process.STARTUPINFO()
            si.lpDesktop = "winsta0\\Winlogon"
            si.dwFlags = win32con.STARTF_USESTDHANDLES | win32con.STARTF_USESHOWWINDOW
            si.wShowWindow = win32con.SW_HIDE
            si.hStdInput = r_pipe
            si.hStdOutput = win32api.GetStdHandle(win32api.STD_OUTPUT_HANDLE)
            si.hStdError = win32api.GetStdHandle(win32api.STD_ERROR_HANDLE)

            py_exe = Path(sys.executable)
            pythonw = py_exe.with_name("pythonw.exe")
            runner = str(pythonw if pythonw.exists() else py_exe)
            cmd = f'"{runner}" "{Path(__file__).resolve()}" --child'

            proc_info = win32process.CreateProcessAsUser(
                dup_tok,
                None,
                cmd,
                None,
                None,
                True,
                win32con.CREATE_NO_WINDOW,
                None,
                str(Path(__file__).resolve().parent.parent),
                si,
            )
            win32api.CloseHandle(r_pipe)
            r_pipe = None

            import win32file
            win32file.WriteFile(w_pipe, bytes(secret_buf))
            win32api.CloseHandle(w_pipe)
            w_pipe = None

            h_child_proc, h_child_thread, _, _ = proc_info
            win32api.CloseHandle(h_child_thread)
            try:
                import win32event
                win32event.WaitForSingleObject(h_child_proc, 8000)
                exit_code = int(win32process.GetExitCodeProcess(h_child_proc))
            finally:
                win32api.CloseHandle(h_child_proc)
            return exit_code
        finally:
            win32api.CloseHandle(dup_tok)
    finally:
        win32api.CloseHandle(h_tok)


def _type_on_winlogon(secret_buf: bytearray) -> int:
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    kernel32.SetThreadExecutionState(_ES_DISPLAY_REQUIRED | _ES_SYSTEM_REQUIRED)

    # Wake screen / dismiss lock-screen curtain before typing credentials.
    nudge = _INPUT(type=_INPUT_MOUSE)
    nudge.union.mi = _MOUSEINPUT(1, 0, 0, _MOUSEEVENTF_MOVE, 0, None)
    user32.SendInput(1, ctypes.byref(nudge), ctypes.sizeof(_INPUT))
    time.sleep(0.20)
    _send_vk(_VK_SPACE)
    time.sleep(0.55)

    _send_unicode_text(secret_buf)
    time.sleep(0.08)
    _send_vk(_VK_RETURN)
    return 0


def main() -> int:
    if sys.platform != "win32":
        return 1

    if "--child" in sys.argv:
        data = sys.stdin.buffer.read()
        secret_buf = bytearray(data)
        try:
            if not secret_buf:
                return 1
            return _type_on_winlogon(secret_buf)
        finally:
            for i in range(len(secret_buf)):
                secret_buf[i] = 0

    secret_buf = _read_pipe_secret()
    if not secret_buf:
        return 1
    try:
        return _spawn_in_console_winlogon(secret_buf)
    except Exception:
        return 1
    finally:
        for i in range(len(secret_buf)):
            secret_buf[i] = 0


if __name__ == "__main__":
    raise SystemExit(main())
