"""Starter MCP utility plugin for JARVIS (`sample_utils.py`).

Exposes 3 lightweight tools over stdio:
  - get_system_health()
  - search_local_files(query, directory?)
  - run_quick_note(title, content)
"""

from __future__ import annotations

import datetime
import platform
from pathlib import Path

import psutil

try:
    from mcp.server import MCPServer as _ServerClass
except ImportError:
    from mcp.server.fastmcp import FastMCP as _ServerClass

mcp = _ServerClass("SampleUtils")

_NOTES_FILE = Path(__file__).resolve().parent.parent / "quick_notes.md"


@mcp.tool()
def get_system_health() -> str:
    """Return a concise PC health summary (OS, CPU, RAM, disk, uptime)."""
    cpu = psutil.cpu_percent(interval=0.1)
    mem = psutil.virtual_memory()
    disk = psutil.disk_usage(str(Path.home().anchor or "/"))
    boot = datetime.datetime.fromtimestamp(psutil.boot_time()).strftime("%Y-%m-%d %H:%M")
    return (
        f"OS: {platform.system()} {platform.release()} | "
        f"CPU: {cpu:.0f}% | "
        f"RAM: {mem.percent:.0f}% ({mem.used // (1024**3)}/{mem.total // (1024**3)} GB) | "
        f"Disk: {disk.percent:.0f}% used | "
        f"Boot: {boot}"
    )


@mcp.tool()
def search_local_files(query: str, directory: str = "") -> str:
    """Search for files whose names match `query` inside `directory` (defaults to Downloads)."""
    needle = (query or "").strip().lower()
    if not needle:
        return "Please provide a filename query."
    root = Path(directory).expanduser() if directory else (Path.home() / "Downloads")
    if not root.exists():
        return f"Directory not found: {root}"
    hits: list[str] = []
    for p in root.rglob("*"):
        if needle in p.name.lower():
            hits.append(str(p))
            if len(hits) >= 15:
                break
    return "\n".join(hits) if hits else f"No files matching '{query}' in {root}."


@mcp.tool()
def run_quick_note(title: str, content: str) -> str:
    """Append a timestamped markdown note to quick_notes.md."""
    ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    entry = f"\n## {title.strip() or 'Note'} ({ts})\n{content.strip()}\n"
    with _NOTES_FILE.open("a", encoding="utf-8") as fh:
        fh.write(entry)
    return f"Saved note '{title.strip() or 'Note'}' to {_NOTES_FILE.name}."


if __name__ == "__main__":
    mcp.run()
