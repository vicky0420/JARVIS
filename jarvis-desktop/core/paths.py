"""Central path resolution helper for both source runs and PyInstaller builds.

Usage:
    from core.paths import resource_path, data_path, win_subprocess_kwargs

- ``resource_path(*parts)``: Read-only bundled assets (`assets/`, `core/prompt.txt`,
  `dashboard/static/`). Resolves via ``sys._MEIPASS`` when frozen by PyInstaller.
- ``data_path(*parts)``: Writable persistent runtime files (`config/`, `quota_log.json`,
  `jarvis_memory.db`, `plugins/`). Always lives next to ``sys.executable`` when frozen
  (or project root when running from source).
- ``win_subprocess_kwargs()``: Returns ``{"creationflags": subprocess.CREATE_NO_WINDOW}``
  on Windows so ``--noconsole`` PyInstaller builds never flash CMD windows.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def bundle_dir() -> Path:
    """Root directory containing read-only bundled resources."""
    if is_frozen() and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)  # type: ignore[attr-defined]
    return Path(__file__).resolve().parent.parent


def app_dir() -> Path:
    """Root directory for writable persistent data & config files.

    When frozen by PyInstaller on Windows, stores data under
    ``%APPDATA%\\JARVIS`` so installs under ``Program Files`` never hit
    read-only permission errors and every user starts cleanly.
    """
    if is_frozen():
        if sys.platform == "win32":
            base = Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming"))
            d = base / "JARVIS"
        else:
            d = Path.home() / ".jarvis"
        d.mkdir(parents=True, exist_ok=True)
        return d
    return Path(__file__).resolve().parent.parent


def resource_path(*parts: str) -> Path:
    """Return absolute path to a read-only bundled resource."""
    return bundle_dir().joinpath(*parts)


def data_path(*parts: str) -> Path:
    """Return absolute path to a writable user/runtime file."""
    return app_dir().joinpath(*parts)


def user_config_path(user_id: str | None = None) -> Path:
    """Return per-user ``api_keys.json`` path keyed by Supabase ``user_id``.

    Layout:
      - Signed-in user: ``<app_dir>/users/<safe_user_id>/config/api_keys.json``
      - Offline / no user session: ``<app_dir>/config/api_keys.json``
    """
    uid = (user_id or "").strip()
    if not uid:
        try:
            from core.auth_manager import auth_manager
            cur = auth_manager.get_current_user() or {}
            uid = str(cur.get("user_id") or "").strip()
        except Exception:
            uid = ""
    if uid:
        safe_uid = "".join(ch for ch in uid if ch.isalnum() or ch in ("-", "_"))[:80]
        if safe_uid:
            return app_dir() / "users" / safe_uid / "config" / "api_keys.json"
    return data_path("config", "api_keys.json")


def settings_path() -> Path:
    """Canonical writable user settings file (``%APPDATA%\\JARVIS\\config\\settings.json`` when frozen)."""
    return data_path("config", "settings.json")


def user_state_path() -> Path:
    """Canonical writable onboarding/state file (``%APPDATA%\\JARVIS\\config\\user_state.json`` when frozen)."""
    return data_path("config", "user_state.json")


def atomic_write_json(path: Path, data: dict[str, Any], indent: int = 2) -> None:
    """Atomically write JSON to ``path`` so abrupt exits never leave a corrupt file."""
    import json
    import tempfile

    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(data, indent=indent)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def win_subprocess_kwargs() -> dict[str, Any]:
    """Return kwargs to hide console windows on Windows subprocess calls."""
    if sys.platform == "win32":
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
    return {}
