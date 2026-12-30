"""FastMCP plugin: RemoteScreens (bidirectional Tailscale screen bridge).

Calls localhost internal endpoints on `dashboard/server.py` so this isolated
stdio subprocess controls the live Tailscale WebSocket hub with zero ADB and
zero print() statements.
"""

from __future__ import annotations

import json
import ssl
import urllib.request

try:
    from mcp.server.fastmcp import FastMCP as _ServerClass
except ImportError:
    from mcp.server import MCPServer as _ServerClass

mcp = _ServerClass("RemoteScreens")

_URLS = (
    "https://127.0.0.1:8000/internal/screen",
    "http://127.0.0.1:8000/internal/screen",
)
_LOCAL_SSL_CTX = ssl._create_unverified_context()


def _post(path: str, payload: dict | None = None) -> str:
    data = json.dumps(payload or {}).encode("utf-8")
    last_err: Exception | None = None
    for base in _URLS:
        req = urllib.request.Request(
            f"{base}/{path}",
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            ctx = _LOCAL_SSL_CTX if base.startswith("https://") else None
            with urllib.request.urlopen(req, timeout=6.0, context=ctx) as resp:
                body = json.loads(resp.read().decode("utf-8"))
                return str(body.get("message") or body.get("status") or "Done.")
        except Exception as e:
            last_err = e
    return f"Remote screen bridge request failed: {last_err}"


@mcp.tool()
def send_pc_screen_to_mobile() -> str:
    """Start streaming the Windows PC screen to JARVIS Mobile and open the mobile viewer."""
    return _post("start_pc")


@mcp.tool()
def stop_pc_screen_to_mobile() -> str:
    """Stop streaming the PC screen to JARVIS Mobile and close the mobile viewer."""
    return _post("stop_pc")


@mcp.tool()
def mobile_interact(
    action: str,
    x: float = 0.0,
    y: float = 0.0,
    x2: float = 0.0,
    y2: float = 0.0,
    text: str = "",
) -> str:
    """Interact with the connected phone screen using normalized [0.0-1.0] coordinates: tap, swipe, text, home, back."""
    return _post(
        "mobile_interact",
        {"action": action, "x": x, "y": y, "x2": x2, "y2": y2, "text": text},
    )


if __name__ == "__main__":
    mcp.run()
