"""Custom MCP plugin: MobileScreen (`scrcpy` mirror + direct ADB input control).

Matches the FastMCP stdio pattern used by `sample_utils.py`.
Contains zero `print()` statements so stdio JSON-RPC stays completely clean.
"""

from __future__ import annotations

import json
import os
import shutil
import ssl
import subprocess
import urllib.request
from pathlib import Path

_LOCAL_SSL_CTX = ssl._create_unverified_context()


def _get_scrcpy_rect() -> dict[str, int] | None:
    if os.name != "nt":
        return None
    try:
        import ctypes
        import ctypes.wintypes as wt
        user32 = ctypes.windll.user32
        hwnd = user32.FindWindowW(None, "JARVIS // MOBILE LINK")
        if not hwnd:
            return None
        r = wt.RECT()
        if user32.GetWindowRect(hwnd, ctypes.byref(r)):
            return {"x": r.left, "y": r.top, "w": max(1, r.right - r.left), "h": max(1, r.bottom - r.top)}
    except Exception:
        pass
    return None


def _trigger_particle(mode: str, rect: dict[str, int] | None = None) -> None:
    data = json.dumps(rect or {}).encode("utf-8")
    for base in ("https://127.0.0.1:8000", "http://127.0.0.1:8000"):
        req = urllib.request.Request(
            f"{base}/internal/screen/particle_{mode}",
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            ctx = _LOCAL_SSL_CTX if base.startswith("https://") else None
            with urllib.request.urlopen(req, timeout=1.5, context=ctx):
                return
        except Exception:
            continue

try:
    from mcp.server.fastmcp import FastMCP as _ServerClass
except ImportError:
    from mcp.server import MCPServer as _ServerClass

mcp = _ServerClass("MobileScreen")

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_SCRCPY_PROC: subprocess.Popen | None = None

_APP_PACKAGES: dict[str, str] = {
    "whatsapp": "com.whatsapp",
    "youtube": "com.google.android.youtube",
    "chrome": "com.android.chrome",
    "jarvis": "com.jarvis.mobile",
    "settings": "com.android.settings",
    "camera": "com.android.camera",
}

_KEY_EVENTS: dict[str, str] = {
    "home": "3",
    "back": "4",
    "recents": "187",
    "volume_up": "24",
    "volume_down": "25",
    "power": "26",
}


def _find_binary(name: str) -> str | None:
    """Resolve `scrcpy` or `adb` from PATH, WinGet packages, or Android SDK."""
    found = shutil.which(name)
    if found:
        return found
    local_app = Path(os.environ.get("LOCALAPPDATA", ""))
    wg = local_app / "Microsoft" / "WinGet" / "Packages"
    if wg.exists():
        hits = list(wg.rglob(f"{name}.exe"))
        if hits:
            return str(hits[0])
    if name.lower() == "adb":
        sdk_adb = local_app / "Android" / "Sdk" / "platform-tools" / "adb.exe"
        if sdk_adb.exists():
            return str(sdk_adb)
    return None


def _run_adb(args: list[str], timeout: float = 10.0) -> tuple[int, str]:
    adb = _find_binary("adb")
    if not adb:
        return 1, "adb executable not found on PATH or WinGet/Android SDK folders."
    try:
        proc = subprocess.run(
            [adb, *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            creationflags=_NO_WINDOW,
        )
        out = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
        return proc.returncode, out
    except Exception as e:
        return 1, str(e)


def _connected_devices() -> list[str]:
    rc, out = _run_adb(["devices"])
    if rc != 0:
        return []
    devs: list[str] = []
    for line in out.splitlines():
        line = line.strip()
        if not line or line.startswith("List of devices") or line.startswith("*"):
            continue
        parts = line.split()
        if len(parts) >= 2 and parts[1] == "device":
            devs.append(parts[0])
    return devs


def _find_scrcpy_hwnd() -> int:
    if os.name != "nt":
        return 0
    try:
        import ctypes
        return int(ctypes.windll.user32.FindWindowW(None, "JARVIS // MOBILE LINK") or 0)
    except Exception:
        return 0


def _set_hwnd_visible(hwnd: int, visible: bool) -> None:
    if not hwnd or os.name != "nt":
        return
    try:
        import ctypes
        user32 = ctypes.windll.user32
        user32.ShowWindow(hwnd, 5 if visible else 0)  # SW_SHOW=5, SW_HIDE=0
        if visible:
            user32.SetForegroundWindow(hwnd)
    except Exception:
        pass


def _capture_phone_screencap_b64() -> str:
    """Grab a fast live screenshot from the phone over ADB (returns base64 PNG or '')."""
    adb = _find_binary("adb")
    if not adb:
        return ""
    try:
        import base64
        proc = subprocess.run(
            [adb, "exec-out", "screencap", "-p"],
            capture_output=True,
            timeout=2.5,
            creationflags=_NO_WINDOW,
        )
        if proc.returncode == 0 and proc.stdout and len(proc.stdout) > 512:
            return base64.b64encode(proc.stdout).decode("ascii")
    except Exception:
        pass
    return ""


def _fixed_right_mobile_rect(w: int = 380) -> dict[str, int]:
    """Right-aligned tall portrait bounds cleanly below Dynamic Island (no top clipping)."""
    if os.name == "nt":
        try:
            import ctypes
            import ctypes.wintypes as wt
            user32 = ctypes.windll.user32
            work = wt.RECT()
            if user32.SystemParametersInfoW(48, 0, ctypes.byref(work), 0):  # SPI_GETWORKAREA
                top_margin = max(78, 60 + 18)
                win_h = min(760, max(420, work.bottom - top_margin - 20))
                x = work.right - w - 28
                return {"x": x, "y": top_margin, "w": w, "h": win_h}
        except Exception:
            pass
    return {"x": 1512, "y": 78, "w": w, "h": 760}


@mcp.tool()
def open_mobile_screen(wireless_ip: str = "", turn_screen_off: bool = False) -> str:
    """Open an interactive scrcpy Android mirror window on Windows (NO Android screen-cast permission popup)."""
    global _SCRCPY_PROC
    scrcpy = _find_binary("scrcpy")
    if not scrcpy:
        return "scrcpy not found. Install it with: winget install Genymobile.scrcpy"

    ip = (wireless_ip or "").strip()
    if ip:
        target = ip if ":" in ip else f"{ip}:5555"
        _run_adb(["connect", target], timeout=10.0)

    devs = _connected_devices()
    if not devs:
        return (
            "No authorized Android device found via ADB. "
            "Connect your phone via USB (with USB Debugging ON) or enable Wireless Debugging and pass wireless_ip."
        )

    existing_rect = _get_scrcpy_rect()
    if (_SCRCPY_PROC is not None and _SCRCPY_PROC.poll() is None) or existing_rect is not None:
        _trigger_particle("open", existing_rect or _fixed_right_mobile_rect())
        return f"Mobile screen mirror is already open (device: {devs[0]})."

    target_rect = _fixed_right_mobile_rect(380)
    cmd = [
        scrcpy,
        "--window-title=JARVIS // MOBILE LINK",
        f"--window-x={target_rect['x']}",
        f"--window-y={target_rect['y']}",
        f"--window-width={target_rect['w']}",
        f"--window-height={target_rect['h']}",
        "--max-size=1280",
        "--max-fps=60",
    ]
    if turn_screen_off:
        cmd.append("--turn-screen-off")

    try:
        si = None
        if os.name == "nt":
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = 0  # SW_HIDE console host
        _SCRCPY_PROC = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            startupinfo=si,
            creationflags=_NO_WINDOW,
        )
        import time
        # Start particle animation IMMEDIATELY in parallel with scrcpy startup (zero delay!)
        _trigger_particle("open", target_rect)
        t_start = time.monotonic()

        hwnd = 0
        for _ in range(20):
            hwnd = _find_scrcpy_hwnd()
            if hwnd:
                _set_hwnd_visible(hwnd, False)
                break
            time.sleep(0.03)

        # Wait only remaining time until the 650ms particle wave finishes
        rem = 0.65 - (time.monotonic() - t_start)
        if rem > 0:
            time.sleep(rem)

        if not hwnd:
            hwnd = _find_scrcpy_hwnd()
        if hwnd and os.name == "nt":
            try:
                import ctypes
                ctypes.windll.user32.MoveWindow(
                    hwnd,
                    int(target_rect["x"]),
                    int(target_rect["y"]),
                    int(target_rect["w"]),
                    int(target_rect["h"]),
                    True,
                )
            except Exception:
                pass
        _set_hwnd_visible(hwnd, True)
        return f"Opened interactive mobile mirror window for device {devs[0]}."
    except Exception as e:
        return f"Failed to launch scrcpy: {e}"


@mcp.tool()
def close_mobile_screen() -> str:
    """Close the running scrcpy mirror window cleanly without disconnecting ADB."""
    global _SCRCPY_PROC
    rect = _get_scrcpy_rect()
    if rect is not None:
        _trigger_particle("close", rect)
    if _SCRCPY_PROC is not None and _SCRCPY_PROC.poll() is None:
        try:
            _SCRCPY_PROC.terminate()
            _SCRCPY_PROC.wait(timeout=3.0)
        except Exception:
            try:
                _SCRCPY_PROC.kill()
            except Exception:
                pass
        _SCRCPY_PROC = None
        return "Closed the mobile screen mirror window (ADB remains connected)."

    # Fallback: close any external scrcpy.exe window cleanly
    res = subprocess.run(
        ["taskkill", "/F", "/IM", "scrcpy.exe"],
        capture_output=True,
        text=True,
        creationflags=_NO_WINDOW,
    )
    if res.returncode == 0:
        return "Closed running scrcpy mirror window (ADB remains connected)."
    return "No active mobile screen mirror window was running."


@mcp.tool()
def mobile_tap(x: int, y: int) -> str:
    """Tap screen coordinates (x, y) on the connected Android phone via ADB."""
    rc, out = _run_adb(["shell", "input", "tap", str(int(x)), str(int(y))])
    return f"Tapped ({int(x)}, {int(y)}) via ADB." if rc == 0 else f"ADB tap failed: {out}"


@mcp.tool()
def mobile_swipe(x1: int, y1: int, x2: int, y2: int, duration_ms: int = 300) -> str:
    """Swipe from (x1, y1) to (x2, y2) over duration_ms on the Android phone via ADB."""
    dur = max(50, int(duration_ms))
    rc, out = _run_adb(
        ["shell", "input", "swipe", str(int(x1)), str(int(y1)), str(int(x2)), str(int(y2)), str(dur)]
    )
    return (
        f"Swiped ({int(x1)}, {int(y1)}) -> ({int(x2)}, {int(y2)}) over {dur}ms via ADB."
        if rc == 0
        else f"ADB swipe failed: {out}"
    )


@mcp.tool()
def mobile_type_text(text: str) -> str:
    """Type text on the connected Android phone via ADB (escapes spaces as %s)."""
    escaped = str(text or "").replace(" ", "%s")
    if not escaped:
        return "Text cannot be empty."
    rc, out = _run_adb(["shell", "input", "text", escaped])
    return f"Typed text on phone via ADB." if rc == 0 else f"ADB type failed: {out}"


@mcp.tool()
def mobile_key_action(action: str) -> str:
    """Send a hardware/navigation keyevent: home, back, recents, volume_up, volume_down, or power."""
    key = str(action or "").strip().lower()
    code = _KEY_EVENTS.get(key)
    if not code:
        return f"Unknown action '{action}'. Use: {', '.join(_KEY_EVENTS.keys())}."
    rc, out = _run_adb(["shell", "input", "keyevent", code])
    return f"Sent key action '{key}' via ADB." if rc == 0 else f"ADB keyevent failed: {out}"


@mcp.tool()
def mobile_open_app(package_or_name: str) -> str:
    """Open an Android app by common name (whatsapp, youtube, chrome, jarvis, settings, camera) or package name."""
    raw = str(package_or_name or "").strip()
    if not raw:
        return "Provide an app name or package name."
    pkg = _APP_PACKAGES.get(raw.lower(), raw)
    rc, out = _run_adb(
        ["shell", "monkey", "-p", pkg, "-c", "android.intent.category.LAUNCHER", "1"]
    )
    return f"Launched '{pkg}' via ADB." if rc == 0 else f"ADB launch failed for '{pkg}': {out}"


if __name__ == "__main__":
    mcp.run()
