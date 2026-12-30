"""MCPPluginManager — Dynamic local Python & external MCP server manager for JARVIS.

Features:
- Auto-discovers MCP `.py` plugins in `plugins/` (excluding `_`-prefixed helpers
  and legacy non-MCP plugins) and enabled entries in `mcp_servers.json`.
- Launches local plugins safely as isolated `stdio` subprocesses via `AsyncExitStack`
  and `mcp.ClientSession` so plugin bugs never crash JARVIS or the Dynamic Island.
- Supports external `stdio` and `streamable-http` MCP servers declaratively.
- Converts MCP `inputSchema` JSON Schema definitions into Gemini-compatible
  `FunctionDeclaration` dicts, namespacing colliding tool names cleanly.
- Supports runtime `reload_plugins()` and exposes `get_status_snapshot()` for the
  Dashboard's **Plugins & Skills** panel.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from contextlib import AsyncExitStack
from pathlib import Path
from typing import Any, Callable

try:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    HAVE_MCP = True
except Exception:
    ClientSession = None
    StdioServerParameters = None
    stdio_client = None
    HAVE_MCP = False

try:
    from mcp.client.streamable_http import streamablehttp_client
except Exception:
    streamablehttp_client = None


_JSON_TYPE_TO_GEMINI = {
    "string": "STRING",
    "number": "NUMBER",
    "integer": "INTEGER",
    "boolean": "BOOLEAN",
    "array": "ARRAY",
    "object": "OBJECT",
}


def mcp_schema_to_gemini(schema: dict[str, Any] | None) -> dict[str, Any]:
    """Convert an MCP JSON Schema object into a Gemini-compatible parameters dict."""
    if not isinstance(schema, dict):
        return {"type": "OBJECT", "properties": {}}

    props_out: dict[str, Any] = {}
    raw_props = schema.get("properties")
    if isinstance(raw_props, dict):
        for k, spec in raw_props.items():
            if not isinstance(spec, dict):
                continue
            jtype = str(spec.get("type") or "string").lower()
            entry: dict[str, Any] = {"type": _JSON_TYPE_TO_GEMINI.get(jtype, "STRING")}
            if spec.get("description"):
                entry["description"] = str(spec["description"])
            if jtype == "array":
                items = spec.get("items")
                if isinstance(items, dict):
                    it_type = str(items.get("type") or "string").lower()
                    entry["items"] = {"type": _JSON_TYPE_TO_GEMINI.get(it_type, "STRING")}
            props_out[k] = entry

    out: dict[str, Any] = {"type": "OBJECT", "properties": props_out}
    req = schema.get("required")
    if isinstance(req, list) and req:
        out["required"] = [str(r) for r in req if r in props_out]
    return out


def _is_mcp_plugin_file(path: Path) -> bool:
    """Only auto-launch Python files that actually declare an MCP server."""
    try:
        src = path.read_text(encoding="utf-8", errors="ignore")
    except Exception:
        return False
    return ("FastMCP" in src or "MCPServer" in src) and ("@mcp.tool" in src or ".tool(" in src)


class MCPPluginManager:
    def __init__(
        self,
        plugins_dir: Path | str | None = None,
        config_path: Path | str | None = None,
        status_fn: Callable[[str], None] | None = None,
        reserved_names: set[str] | None = None,
    ):
        base = Path(__file__).resolve().parent
        self.plugins_dir = Path(plugins_dir) if plugins_dir else (base / "plugins")
        self.config_path = Path(config_path) if config_path else (base / "mcp_servers.json")
        self._status_fn = status_fn
        self._reserved_names: set[str] = set(reserved_names or ())

        self._stack: AsyncExitStack | None = None
        self._routes: dict[str, tuple[str, str, Any]] = {}  # exposed_name -> (server_name, raw_tool_name, session)
        self._declarations: list[dict[str, Any]] = []
        self._server_status: dict[str, dict[str, Any]] = {}
        self._lock = asyncio.Lock()

    def _emit_status(self, text: str) -> None:
        if self._status_fn is not None:
            try:
                self._status_fn(text)
            except Exception:
                pass

    @property
    def tool_names(self) -> set[str]:
        return set(self._routes.keys())

    def get_tool_declarations(self) -> list[dict[str, Any]]:
        return list(self._declarations)

    def get_status_snapshot(self) -> list[dict[str, Any]]:
        return [dict(v) for v in self._server_status.values()]

    def has_tool(self, name: str) -> bool:
        return name in self._routes

    def _discover_specs(self) -> list[dict[str, Any]]:
        specs: list[dict[str, Any]] = []
        # 1. Local MCP `.py` plugins in plugins/
        if self.plugins_dir.exists():
            for p in sorted(self.plugins_dir.glob("*.py")):
                if p.name.startswith("_"):
                    continue
                if not _is_mcp_plugin_file(p):
                    continue
                specs.append({
                    "name": p.stem,
                    "transport": "stdio",
                    "command": sys.executable,
                    "args": [str(p)],
                    "env": dict(os.environ),
                })

        # 2. Declarative external servers from mcp_servers.json
        if self.config_path.exists():
            try:
                raw = json.loads(self.config_path.read_text(encoding="utf-8"))
                servers = raw.get("servers") if isinstance(raw, dict) else {}
                if isinstance(servers, dict):
                    for sname, cfg in servers.items():
                        if not isinstance(cfg, dict) or not cfg.get("enabled"):
                            continue
                        transport = str(cfg.get("transport") or "stdio").strip().lower()
                        specs.append({"name": str(sname), "transport": transport, **cfg})
            except Exception as e:
                self._server_status["mcp_servers.json"] = {
                    "name": "mcp_servers.json",
                    "status": "Error",
                    "tools": 0,
                    "error": str(e),
                }
        return specs

    async def start(self) -> None:
        await self.reload_plugins()

    async def close(self) -> None:
        async with self._lock:
            self._routes.clear()
            self._declarations.clear()
            if self._stack is not None:
                try:
                    await self._stack.aclose()
                except Exception:
                    pass
                self._stack = None

    async def reload_plugins(self) -> list[dict[str, Any]]:
        """Close existing MCP sessions and re-discover all local & external servers."""
        async with self._lock:
            self._routes.clear()
            self._declarations.clear()
            self._server_status.clear()

            if self._stack is not None:
                try:
                    await self._stack.aclose()
                except Exception:
                    pass
                self._stack = None

            specs = self._discover_specs()
            if not HAVE_MCP:
                for sp in specs:
                    self._server_status[sp["name"]] = {
                        "name": sp["name"],
                        "status": "Error",
                        "tools": 0,
                        "error": "Install 'mcp[cli]' to enable MCP plugins.",
                    }
                return self.get_status_snapshot()

            stack = AsyncExitStack()
            self._stack = stack
            for sp in specs:
                sname = sp["name"]
                transport = sp.get("transport", "stdio")
                try:
                    if transport == "streamable-http":
                        if streamablehttp_client is None:
                            raise RuntimeError("streamablehttp_client unavailable in installed mcp SDK.")
                        url = str(sp.get("url") or "")
                        headers = sp.get("headers") or None
                        read, write, _ = await stack.enter_async_context(
                            streamablehttp_client(url, headers=headers)
                        )
                    else:
                        cmd = str(sp.get("command") or sys.executable)
                        args = [str(a) for a in (sp.get("args") or [])]
                        env = dict(os.environ)
                        if isinstance(sp.get("env"), dict):
                            env.update({str(k): str(v) for k, v in sp["env"].items()})
                        params = StdioServerParameters(command=cmd, args=args, env=env)
                        read, write = await stack.enter_async_context(stdio_client(params))

                    session = await stack.enter_async_context(ClientSession(read, write))
                    await asyncio.wait_for(session.initialize(), timeout=45.0)
                    listed = await asyncio.wait_for(session.list_tools(), timeout=20.0)
                    tools = list(getattr(listed, "tools", []) or [])

                    count = 0
                    for tool in tools:
                        raw_name = str(getattr(tool, "name", "")).strip()
                        if not raw_name:
                            continue
                        exposed = (
                            raw_name
                            if (raw_name not in self._routes and raw_name not in self._reserved_names)
                            else f"{sname}__{raw_name}"
                        )
                        self._routes[exposed] = (sname, raw_name, session)
                        desc = str(getattr(tool, "description", "") or f"MCP tool {raw_name} from {sname}")
                        schema = getattr(tool, "inputSchema", None)
                        self._declarations.append({
                            "name": exposed,
                            "description": desc,
                            "parameters": mcp_schema_to_gemini(schema),
                        })
                        count += 1

                    self._server_status[sname] = {
                        "name": sname,
                        "status": "Connected",
                        "tools": count,
                        "error": "",
                    }
                except Exception as e:
                    self._server_status[sname] = {
                        "name": sname,
                        "status": "Error",
                        "tools": 0,
                        "error": str(e)[:180],
                    }

            return self.get_status_snapshot()

    async def execute_tool(self, name: str, args: dict[str, Any] | None = None, timeout: float = 25.0) -> str:
        route = self._routes.get(name)
        if route is None:
            return f"Unknown MCP tool: {name}"
        sname, raw_name, session = route
        self._emit_status(f"Skill: {sname} · Running…")
        try:
            res = await asyncio.wait_for(
                session.call_tool(raw_name, dict(args or {})),
                timeout=timeout,
            )
            is_err = bool(getattr(res, "isError", False) or getattr(res, "is_error", False))
            parts: list[str] = []
            for item in (getattr(res, "content", None) or []):
                txt = getattr(item, "text", None)
                if txt is not None:
                    parts.append(str(txt))
                else:
                    parts.append(str(item))
            body = "\n".join(parts).strip() or "Done."
            if is_err:
                return f"Skill '{sname}/{raw_name}' error: {body}"
            return body
        except asyncio.TimeoutError:
            return f"Skill '{sname}/{raw_name}' timed out after {int(timeout)}s."
        except Exception as e:
            return f"Skill '{sname}/{raw_name}' failed: {e}"
