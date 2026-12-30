"""
Windows 11 PC live power/lock status detection, locking, Credential Manager
password storage, and SYSTEM scheduled-task unlock trigger.

Security guarantees:
- Passwords are NEVER hardcoded, written to files, or logged.
- Credentials live strictly inside Windows Credential Manager via `keyring`
  (service: JARVIS_PC_UNLOCK, account: windows_login).
- Unlock handoff to the SYSTEM helper uses an ephemeral owner+SYSTEM-only
  Windows named pipe in memory rather than CLI arguments or temp files.
"""

from __future__ import annotations

import argparse
import ctypes
import ctypes.wintypes as wt
import getpass
import json
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

try:
    import keyring
    from keyring.errors import PasswordDeleteError
except ImportError:
    keyring = None  # type: ignore[assignment]
    PasswordDeleteError = Exception  # type: ignore[misc,assignment]

try:
    import psutil
except ImportError:
    psutil = None  # type: ignore[assignment]

KEYRING_SERVICE = "JARVIS_PC_UNLOCK"
KEYRING_ACCOUNT = "windows_login"
UNLOCK_TASK_NAME = "JARVIS_PC_Unlock"
UNLOCK_PIPE_NAME = r"\\.\pipe\JARVIS_PC_UNLOCK_CHAN"

_DESKTOP_READOBJECTS = 0x0001
_UOI_NAME = 2


def _desktop_name_indicates_locked() -> bool | None:
    """
    Inspect the active input desktop name via Win32 OpenInputDesktop.
    Returns True if locked ('Winlogon' or access denied), False if 'Default',
    or None if inconclusive.
    """
    if sys.platform != "win32":
        return None
    user32 = ctypes.windll.user32
    h_desk = user32.OpenInputDesktop(0, False, _DESKTOP_READOBJECTS)
    if not h_desk:
        # On Windows 10/11, OpenInputDesktop fails with ERROR_ACCESS_DENIED (5)
        # whenever the Secure Desktop (Winlogon / Lock screen / UAC) is active.
        err = ctypes.GetLastError()
        return err in (5, 170, 0)
    try:
        buf = ctypes.create_unicode_buffer(128)
        needed = wt.DWORD()
        ok = user32.GetUserObjectInformationW(
            h_desk, _UOI_NAME, buf, ctypes.sizeof(buf), ctypes.byref(needed)
        )
        if not ok:
            return None
        name = (buf.value or "").strip().lower()
        if not name:
            return None
        return name == "winlogon"
    finally:
        try:
            user32.CloseDesktop(h_desk)
        except Exception:
            pass


def _logonui_active_in_console() -> bool:
    """Return True if LogonUI.exe is currently running."""
    if psutil is not None:
        try:
            active_sid = None
            try:
                active_sid = int(ctypes.windll.kernel32.WTSGetActiveConsoleSessionId())
            except Exception:
                active_sid = None

            for proc in psutil.process_iter(["pid", "name"]):
                if (proc.info.get("name") or "").lower() != "logonui.exe":
                    continue
                if active_sid is None or active_sid == 0xFFFFFFFF:
                    return True
                try:
                    proc_sid = wt.DWORD()
                    if ctypes.windll.kernel32.ProcessIdToSessionId(
                        int(proc.info["pid"]), ctypes.byref(proc_sid)
                    ):
                        if int(proc_sid.value) == active_sid:
                            return True
                    else:
                        return True
                except Exception:
                    return True
            return False
        except Exception:
            pass

    try:
        out = subprocess.check_output(
            ["tasklist", "/FI", "IMAGENAME eq LogonUI.exe", "/FO", "CSV", "/NH"],
            text=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            timeout=2.0,
        )
        return "logonui.exe" in out.lower()
    except Exception:
        return False


def is_pc_locked() -> bool:
    """Detect whether the current Windows user session is locked."""
    if _logonui_active_in_console():
        return True
    desk_locked = _desktop_name_indicates_locked()
    return bool(desk_locked)


def get_lock_state() -> str:
    return "locked" if is_pc_locked() else "unlocked"


def get_pc_status() -> dict[str, Any]:
    """Return live pc_status WebSocket heartbeat payload."""
    return {
        "type": "pc_status",
        "power": "online",
        "lock_state": get_lock_state(),
        "timestamp": int(time.time()),
    }


def _require_keyring():
    if keyring is None:
        raise RuntimeError("The 'keyring' package is not installed. Run: pip install keyring")
    return keyring


def save_unlock_password(password: str) -> None:
    if not password:
        raise ValueError("Password cannot be empty.")
    kr = _require_keyring()
    kr.set_password(KEYRING_SERVICE, KEYRING_ACCOUNT, password)


def get_unlock_password() -> str | None:
    if keyring is None:
        return None
    try:
        return keyring.get_password(KEYRING_SERVICE, KEYRING_ACCOUNT)
    except Exception:
        return None


def has_unlock_password() -> bool:
    return bool(get_unlock_password())


def clear_unlock_password() -> bool:
    kr = _require_keyring()
    try:
        kr.delete_password(KEYRING_SERVICE, KEYRING_ACCOUNT)
        return True
    except PasswordDeleteError:
        return False


def is_unlock_task_installed() -> bool:
    try:
        res = subprocess.run(
            ["schtasks", "/Query", "/TN", UNLOCK_TASK_NAME],
            capture_output=True,
            text=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            timeout=3.0,
        )
        return res.returncode == 0
    except Exception:
        return False


def setup_unlock_task() -> tuple[bool, str]:
    """
    Register a local SYSTEM-privileged Scheduled Task (JARVIS_PC_Unlock) that runs
    core/pc_unlock_helper.py on demand when pc_unlock triggers. Requires Admin rights.
    Grants Read+Execute permission specifically to the current Windows user SID so
    normal JARVIS sessions can query and trigger the task without Access Denied.
    """
    helper_path = (Path(__file__).resolve().parent / "pc_unlock_helper.py").resolve()
    if not helper_path.exists():
        return False, f"Missing helper script: {helper_path}"

    is_admin = False
    try:
        is_admin = bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        is_admin = False
    if not is_admin:
        return (
            False,
            "Administrator privileges are required to register the SYSTEM unlock task. "
            "Open an elevated PowerShell (Run as Administrator) and run: python -m core.pc_state --setup-unlock-task",
        )

    py_exe = Path(sys.executable)
    pythonw = py_exe.with_name("pythonw.exe")
    runner = str(pythonw if pythonw.exists() else py_exe)

    try:
        import getpass as _gp
        import win32com.client
        import win32security

        sid_obj, _, _ = win32security.LookupAccountName(None, _gp.getuser())
        user_sid = win32security.ConvertSidToStringSid(sid_obj)
        # SYSTEM + Admins get Full Access; current user SID gets Read + Execute (FRFX).
        # Omit O:SY owner prefix (not assignable by non-SYSTEM Admin without SeRestorePrivilege).
        sddl = f"D:(A;;FA;;;SY)(A;;FA;;;BA)(A;;FRFX;;;{user_sid})"

        service = win32com.client.Dispatch("Schedule.Service")
        service.Connect()
        root_folder = service.GetFolder("\\")
        try:
            root_folder.DeleteTask(UNLOCK_TASK_NAME, 0)
        except Exception:
            try:
                subprocess.run(
                    ["schtasks", "/Delete", "/TN", UNLOCK_TASK_NAME, "/F"],
                    capture_output=True,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    timeout=5.0,
                )
            except Exception:
                pass

        task_def = service.NewTask(0)
        task_def.RegistrationInfo.Description = "On-demand JARVIS PC unlock helper (SYSTEM)"
        task_def.Principal.UserId = "SYSTEM"
        task_def.Principal.LogonType = 5  # TASK_LOGON_SERVICE_ACCOUNT
        task_def.Principal.RunLevel = 1   # TASK_RUNLEVEL_HIGHEST

        settings = task_def.Settings
        settings.Enabled = True
        settings.AllowDemandStart = True
        settings.DisallowStartIfOnBatteries = False
        settings.StopIfGoingOnBatteries = False
        settings.StartWhenAvailable = False
        settings.MultipleInstances = 2  # TASK_INSTANCES_STOP_EXISTING
        settings.ExecutionTimeLimit = "PT1M"

        action = task_def.Actions.Create(0)  # TASK_ACTION_EXEC
        action.Path = runner
        action.Arguments = f'"{helper_path}"'
        action.WorkingDirectory = str(helper_path.parent.parent)

        reg_task = root_folder.RegisterTaskDefinition(
            UNLOCK_TASK_NAME,
            task_def,
            6,        # TASK_CREATE_OR_UPDATE
            "SYSTEM",
            None,
            5,        # TASK_LOGON_SERVICE_ACCOUNT
            sddl,
        )
        try:
            reg_task.SetSecurityDescriptor(sddl, 0)
        except Exception:
            pass
        return (
            True,
            f"Scheduled task '{UNLOCK_TASK_NAME}' registered cleanly for user {_gp.getuser()} (runs as SYSTEM on demand).",
        )
    except Exception as exc:
        return False, f"Failed creating scheduled task '{UNLOCK_TASK_NAME}': {exc}"


def lock_pc() -> dict[str, Any]:
    """Lock the active Windows workstation cleanly."""
    if is_pc_locked():
        return {
            "ok": True,
            "already_locked": True,
            "status": get_pc_status(),
            "message": "Your PC is already locked.",
        }

    ok = bool(ctypes.windll.user32.LockWorkStation())
    if not ok:
        return {
            "ok": False,
            "status": get_pc_status(),
            "error": "Windows declined LockWorkStation().",
        }

    # Allow Winlogon/LogonUI a brief moment to transition so immediate broadcasts show 'locked'.
    deadline = time.monotonic() + 1.5
    while time.monotonic() < deadline:
        if is_pc_locked():
            break
        time.sleep(0.15)

    status = get_pc_status()
    return {
        "ok": True,
        "status": status,
        "message": "Your PC is now locked." if status["lock_state"] == "locked" else "Lock signal sent to Windows.",
    }


def _serve_password_over_pipe_once(secret: str, timeout_secs: float = 6.0) -> dict[str, Any]:
    """
    Open a strictly DACL-protected Named Pipe (SYSTEM + Admin + Owner only),
    wait for the SYSTEM unlock helper to connect, send UTF-8 password bytes once,
    and zero out memory immediately.
    """
    outcome: dict[str, Any] = {"delivered": False, "error": None}
    try:
        import win32file
        import win32pipe
        import win32security
    except ImportError as exc:
        return {"delivered": False, "error": f"pywin32 pipe modules missing: {exc}"}

    sa = win32security.SECURITY_ATTRIBUTES()
    sa.SECURITY_DESCRIPTOR = win32security.ConvertStringSecurityDescriptorToSecurityDescriptor(
        "D:(A;;GA;;;SY)(A;;GA;;;BA)(A;;GA;;;OW)",
        win32security.SDDL_REVISION_1,
    )
    sa.bInheritHandle = False

    pipe = None
    payload = bytearray(secret.encode("utf-8"))
    try:
        pipe = win32pipe.CreateNamedPipe(
            UNLOCK_PIPE_NAME,
            win32pipe.PIPE_ACCESS_OUTBOUND,
            win32pipe.PIPE_TYPE_MESSAGE | win32pipe.PIPE_WAIT,
            1,
            4096,
            4096,
            int(timeout_secs * 1000),
            sa,
        )
        win32pipe.ConnectNamedPipe(pipe, None)
        win32file.WriteFile(pipe, bytes(payload))
        win32file.FlushFileBuffers(pipe)
        outcome["delivered"] = True
    except Exception as exc:
        outcome["error"] = str(exc)
    finally:
        for i in range(len(payload)):
            payload[i] = 0
        if pipe is not None:
            try:
                win32pipe.DisconnectNamedPipe(pipe)
            except Exception:
                pass
            try:
                import win32api
                win32api.CloseHandle(pipe)
            except Exception:
                pass
    return outcome


def unlock_pc() -> dict[str, Any]:
    """
    Attempt to unlock the locked Windows PC via the SYSTEM-privileged scheduled task,
    retrieving the login password exclusively from Windows Credential Manager.
    """
    if not is_pc_locked():
        return {
            "ok": True,
            "already_unlocked": True,
            "status": get_pc_status(),
            "message": "Your PC is already unlocked.",
        }

    if keyring is None:
        return {
            "ok": False,
            "status": get_pc_status(),
            "error": "The 'keyring' package is not installed on the PC (pip install keyring).",
        }

    secret = get_unlock_password()
    if not secret:
        return {
            "ok": False,
            "status": get_pc_status(),
            "error": (
                "No Windows login password is stored in Windows Credential Manager. "
                "Run 'python -m core.pc_state --set-password' locally on your PC first."
            ),
        }

    if not is_unlock_task_installed():
        del secret
        return {
            "ok": False,
            "status": get_pc_status(),
            "error": (
                f"The SYSTEM unlock helper task '{UNLOCK_TASK_NAME}' is not set up yet. "
                "Run 'python -m core.pc_state --setup-unlock-task' in an Administrator PowerShell once."
            ),
        }

    pipe_result: dict[str, Any] = {"delivered": False, "error": None}

    def _pipe_worker():
        nonlocal pipe_result
        pipe_result = _serve_password_over_pipe_once(secret, timeout_secs=6.0)

    t = threading.Thread(target=_pipe_worker, daemon=True)
    t.start()
    time.sleep(0.15)

    try:
        run_res = subprocess.run(
            ["schtasks", "/Run", "/TN", UNLOCK_TASK_NAME],
            capture_output=True,
            text=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            timeout=5.0,
        )
    except Exception as exc:
        del secret
        return {
            "ok": False,
            "status": get_pc_status(),
            "error": f"Failed launching unlock task '{UNLOCK_TASK_NAME}': {exc}",
        }
    finally:
        del secret

    t.join(timeout=6.5)
    if run_res.returncode != 0:
        err = (run_res.stderr or run_res.stdout or "").strip()
        return {
            "ok": False,
            "status": get_pc_status(),
            "error": f"Windows rejected starting '{UNLOCK_TASK_NAME}': {err}",
        }

    deadline = time.monotonic() + 4.0
    while time.monotonic() < deadline:
        if not is_pc_locked():
            return {
                "ok": True,
                "status": get_pc_status(),
                "message": "Your PC has been unlocked.",
            }
        time.sleep(0.25)

    detail = (
        f" (pipe: {pipe_result.get('error')})"
        if not pipe_result.get("delivered") and pipe_result.get("error")
        else ""
    )
    return {
        "ok": False,
        "status": get_pc_status(),
        "error": (
            "Windows Secure Desktop (Winlogon) blocked automatic sign-in on this PC"
            f"{detail}. On Windows Home / PIN-protected lock screens, sign in manually "
            "or unlock with Windows Hello/PIN on the PC."
        ),
    }


def _main() -> int:
    parser = argparse.ArgumentParser(
        description="JARVIS Windows lock/status & Credential Manager CLI"
    )
    parser.add_argument(
        "--set-password",
        action="store_true",
        help="Prompt for your Windows login password and save it in Windows Credential Manager.",
    )
    parser.add_argument(
        "--clear-password",
        action="store_true",
        help="Remove the stored unlock password from Windows Credential Manager.",
    )
    parser.add_argument(
        "--setup-unlock-task",
        action="store_true",
        help="Register the on-demand SYSTEM scheduled task (requires Administrator terminal).",
    )
    parser.add_argument(
        "--status",
        action="store_true",
        help="Print current PC lock status and setup readiness as JSON.",
    )
    args = parser.parse_args()

    if args.set_password:
        pw1 = getpass.getpass("Enter Windows login password for JARVIS PC Unlock: ")
        if not pw1:
            print("Cancelled: empty password.")
            return 1
        pw2 = getpass.getpass("Confirm password: ")
        if pw1 != pw2:
            print("Error: passwords did not match.")
            return 1
        save_unlock_password(pw1)
        print(f"Saved securely to Windows Credential Manager ({KEYRING_SERVICE} / {KEYRING_ACCOUNT}).")
        return 0

    if args.clear_password:
        removed = clear_unlock_password()
        print("Removed stored unlock password." if removed else "No stored password existed.")
        return 0

    if args.setup_unlock_task:
        ok, msg = setup_unlock_task()
        print(msg)
        return 0 if ok else 1

    status_info = {
        **get_pc_status(),
        "keyring_installed": keyring is not None,
        "password_stored": has_unlock_password(),
        "unlock_task_installed": is_unlock_task_installed(),
    }
    print(json.dumps(status_info, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
