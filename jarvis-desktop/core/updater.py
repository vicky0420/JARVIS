"""In-app GitHub Releases updater for J.A.R.V.I.S Desktop.

Queries https://api.github.com/repos/vicky0420/JARVIS/releases/latest,
compares semantic versions cleanly, handles HTTP 404 / offline states without
error popups, stream-downloads the Setup `.exe` to %TEMP%, and launches it
with `/SILENT /CLOSEAPPLICATIONS /RESTARTAPPLICATIONS`.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable

from version import APP_VERSION, GITHUB_REPO

LATEST_RELEASE_URL = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"


def parse_version(tag: str) -> tuple[int, ...]:
    """Parse version strings like 'v1.0.2', '1.0.0', or '1.2' into integer tuples."""
    cleaned = str(tag or "").strip().lstrip("vV")
    if not cleaned:
        return (0,)
    # Take numeric leading segments before any pre-release suffix (-beta, +build)
    core = re.split(r"[^0-9.]", cleaned, maxsplit=1)[0]
    parts = [int(p) for p in core.split(".") if p.isdigit()]
    return tuple(parts) if parts else (0,)


def is_newer_version(latest_tag: str, current_version: str = APP_VERSION) -> bool:
    """Return True if ``latest_tag`` is strictly newer than ``current_version``."""
    lat = parse_version(latest_tag)
    cur = parse_version(current_version)
    max_len = max(len(lat), len(cur))
    lat_pad = lat + (0,) * (max_len - len(lat))
    cur_pad = cur + (0,) * (max_len - len(cur))
    return lat_pad > cur_pad


def _pick_exe_asset(assets: list[dict[str, Any]]) -> tuple[str, str]:
    """Prefer `-Setup.exe`, falling back to any `.exe` release asset."""
    exe_assets = [
        a for a in (assets or [])
        if isinstance(a, dict) and str(a.get("name") or "").lower().endswith(".exe")
    ]
    for a in exe_assets:
        if "-setup.exe" in str(a.get("name") or "").lower():
            return str(a.get("browser_download_url") or ""), str(a.get("name") or "")
    if exe_assets:
        return str(exe_assets[0].get("browser_download_url") or ""), str(exe_assets[0].get("name") or "")
    return "", ""


def check_for_updates(
    current_version: str = APP_VERSION,
    timeout: float = 8.0,
    url: str = LATEST_RELEASE_URL,
) -> dict[str, Any]:
    """Check GitHub Releases latest endpoint cleanly.

    Never raises: HTTP 404 (no releases yet) and offline/network failures return
    ``update_available=False`` with a friendly *"You're up to date"* message.
    """
    up_to_date = {
        "ok": True,
        "update_available": False,
        "current_version": current_version,
        "latest_version": current_version,
        "release_notes": "",
        "download_url": "",
        "asset_name": "",
        "message": f"You're up to date (v{current_version})",
    }
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"JARVIS-Desktop/{current_version}",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status == 404:
                return up_to_date
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return up_to_date
        return up_to_date
    except Exception:
        return up_to_date

    if not isinstance(data, dict):
        return up_to_date

    tag = str(data.get("tag_name") or "").strip()
    notes = str(data.get("body") or "").strip()
    dl_url, asset_name = _pick_exe_asset(data.get("assets") or [])
    if tag and is_newer_version(tag, current_version):
        if not dl_url:
            # Release exists for another platform (e.g., Android-only APK release)
            return {
                **up_to_date,
                "latest_version": current_version,
                "release_notes": "",
                "message": f"You're up to date — no Windows update available (v{current_version})",
            }
        return {
            "ok": True,
            "update_available": True,
            "current_version": current_version,
            "latest_version": tag.lstrip("vV"),
            "release_notes": notes,
            "download_url": dl_url,
            "asset_name": asset_name,
            "message": f"Update available: {tag}",
        }
    return {
        **up_to_date,
        "latest_version": (tag.lstrip("vV") if tag else current_version),
        "release_notes": notes,
    }


def download_update(
    download_url: str,
    dest_path: Path | str | None = None,
    on_progress: Callable[[int, int], None] | None = None,
    timeout: float = 120.0,
) -> Path:
    """Stream-download the Windows Setup `.exe` to ``%TEMP%\\JARVIS-Update-Setup.exe``."""
    target = Path(dest_path) if dest_path else (Path(tempfile.gettempdir()) / "JARVIS-Update-Setup.exe")
    req = urllib.request.Request(
        download_url,
        headers={"User-Agent": f"JARVIS-Desktop/{APP_VERSION}"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp, open(target, "wb") as out:
        total = int(resp.headers.get("Content-Length") or 0)
        done = 0
        while True:
            chunk = resp.read(65536)
            if not chunk:
                break
            out.write(chunk)
            done += len(chunk)
            if on_progress is not None:
                try:
                    on_progress(done, total)
                except Exception:
                    pass
    return target


def launch_installer(installer_path: Path | str) -> None:
    """Launch the downloaded Setup installer in-place without wiping `%APPDATA%\\JARVIS`."""
    exe = str(installer_path)
    kw: dict[str, Any] = {}
    if os.name == "nt":
        kw["creationflags"] = getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
    subprocess.Popen(
        [exe, "/SILENT", "/CLOSEAPPLICATIONS", "/RESTARTAPPLICATIONS"],
        **kw,
    )
