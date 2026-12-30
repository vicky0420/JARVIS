"""Non-blocking Windows Now Playing reader & media key controller.

Uses PowerShell + Windows.Media.Control (GSMTC) when available, gracefully
returning empty string if no media session is active. Never raises or installs
extra packages.
"""

from __future__ import annotations

import ctypes
import platform
import subprocess

_IS_WINDOWS = platform.system() == "Windows"
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

_VK_MEDIA_NEXT_TRACK = 0xB0
_VK_MEDIA_PREV_TRACK = 0xB1
_VK_MEDIA_PLAY_PAUSE = 0xB3


def get_now_playing_title() -> str:
    """Return currently playing track title (or '' if nothing is playing)."""
    if not _IS_WINDOWS:
        return ""
    ps = (
        "[Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager,"
        "Windows.Media.Control,ContentType=WindowsRuntime]>$null;"
        "$m=[Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager]::RequestAsync().GetAwaiter().GetResult();"
        "$s=$m.GetCurrentSession();if(-not $s){''}else{"
        "$p=$s.TryGetMediaPropertiesAsync().GetAwaiter().GetResult();"
        "$i=$s.GetPlaybackInfo();"
        "if($i.PlaybackStatus -eq 'Playing'){if($p.Title){$p.Title}else{''}}else{''}}"
    )
    try:
        out = subprocess.check_output(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
            creationflags=_NO_WINDOW,
            timeout=2.5,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        return (out or "").strip()
    except Exception:
        return ""


def send_media_key(action: str) -> None:
    """Send Windows hardware media key: 'prev', 'play_pause', or 'next'."""
    if not _IS_WINDOWS:
        return
    vk_map = {
        "prev": _VK_MEDIA_PREV_TRACK,
        "previous": _VK_MEDIA_PREV_TRACK,
        "play_pause": _VK_MEDIA_PLAY_PAUSE,
        "next": _VK_MEDIA_NEXT_TRACK,
    }
    vk = vk_map.get(str(action or "").lower())
    if not vk:
        return
    try:
        user32 = ctypes.windll.user32
        user32.keybd_event(vk, 0, 0, 0)
        user32.keybd_event(vk, 0, 2, 0)
    except Exception:
        pass
