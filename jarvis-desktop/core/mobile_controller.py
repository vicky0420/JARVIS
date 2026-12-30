"""MobileController — modular non-root Android control bridge for JARVIS.

Wraps the active Remote Dashboard WebSocket server's ``send_phone_request()``
(which uses ``asyncio.Future`` correlation IDs + timeouts) and provides clean
Gemini tool declarations & an async executor for chaining multi-step phone tasks:

  mobile_open_app -> mobile_get_screen_ui -> mobile_tap / mobile_type / mobile_swipe
  mobile_global_action, mobile_hardware_control, mobile_reply_notification
"""

from __future__ import annotations

import asyncio
import json
from typing import Any, Callable


MOBILE_TOOL_NAMES = frozenset({
    "mobile_open_app",
    "mobile_get_screen_ui",
    "mobile_tap",
    "mobile_type",
    "mobile_swipe",
    "mobile_global_action",
    "mobile_hardware_control",
    "mobile_reply_notification",
})


MOBILE_TOOL_DECLARATIONS: list[dict[str, Any]] = [
    {
        "name": "mobile_open_app",
        "description": (
            "Launch an installed Android app on the connected phone by friendly name "
            "(e.g., 'WhatsApp', 'YouTube', 'Settings') or exact package name."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "app_name": {"type": "STRING", "description": "App display name to open."},
                "package_name": {"type": "STRING", "description": "Optional exact Android package name."},
            },
        },
    },
    {
        "name": "mobile_get_screen_ui",
        "description": (
            "Inspect the active screen of the connected Android phone using AccessibilityService "
            "and return a lightweight JSON list of visible/interactive UI nodes "
            "(index, text, contentDescription, viewId, clickable, editable, bounds [cx, cy]). "
            "Use this instead of screenshots to navigate autonomously."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "max_nodes": {"type": "INTEGER", "description": "Max UI nodes to return (default 120)."},
            },
        },
    },
    {
        "name": "mobile_tap",
        "description": (
            "Tap a visible UI element on the connected Android phone either by text/contentDescription "
            "('query') OR by screen coordinates ('x', 'y')."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "query": {"type": "STRING", "description": "Visible text or contentDescription to click."},
                "x": {"type": "NUMBER", "description": "Screen X coordinate in pixels."},
                "y": {"type": "NUMBER", "description": "Screen Y coordinate in pixels."},
            },
        },
    },
    {
        "name": "mobile_type",
        "description": (
            "Inject text into the focused or specified editable field on the connected Android phone "
            "via AccessibilityService ACTION_SET_TEXT."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "text": {"type": "STRING", "description": "Text to type into the field."},
                "node_index": {"type": "INTEGER", "description": "Optional node index from mobile_get_screen_ui."},
            },
            "required": ["text"],
        },
    },
    {
        "name": "mobile_swipe",
        "description": (
            "Swipe/scroll on the connected Android phone screen by direction "
            "('up', 'down', 'left', 'right') or explicit coordinates."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "direction": {"type": "STRING", "description": "up, down, left, or right."},
                "x1": {"type": "NUMBER", "description": "Start X coordinate."},
                "y1": {"type": "NUMBER", "description": "Start Y coordinate."},
                "x2": {"type": "NUMBER", "description": "End X coordinate."},
                "y2": {"type": "NUMBER", "description": "End Y coordinate."},
                "duration_ms": {"type": "INTEGER", "description": "Gesture duration in ms (default 320)."},
            },
        },
    },
    {
        "name": "mobile_global_action",
        "description": (
            "Trigger an Android system global navigation action on the connected phone: "
            "home, back, recents, notifications, quick_settings, lock_screen, or screenshot."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {
                    "type": "STRING",
                    "description": "One of: home, back, recents, notifications, quick_settings, lock_screen, screenshot.",
                },
            },
            "required": ["action"],
        },
    },
    {
        "name": "mobile_hardware_control",
        "description": (
            "Control phone hardware/utilities remotely: flashlight (enabled=true/false), "
            "media_control (play_pause/next/previous/volume_up/volume_down/set_volume + level), "
            "brightness (level 0-100), or clipboard (mode='get'|'set', text=...)."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "control": {
                    "type": "STRING",
                    "description": "One of: flashlight, media_control, brightness, clipboard.",
                },
                "enabled": {"type": "BOOLEAN", "description": "For flashlight: true=ON, false=OFF."},
                "command": {"type": "STRING", "description": "For media_control: play_pause, next, previous, volume_up, volume_down, set_volume."},
                "level": {"type": "INTEGER", "description": "For brightness or volume (0-100)."},
                "mode": {"type": "STRING", "description": "For clipboard: get or set."},
                "text": {"type": "STRING", "description": "For clipboard set mode."},
            },
            "required": ["control"],
        },
    },
    {
        "name": "mobile_reply_notification",
        "description": "Reply directly to a notification on the connected Android phone via RemoteInput.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "key": {"type": "STRING", "description": "Notification key (from get_notifications)."},
                "app": {"type": "STRING", "description": "Optional app name filter if key is omitted."},
                "reply_text": {"type": "STRING", "description": "Reply message text to send."},
            },
            "required": ["reply_text"],
        },
    },
]


class MobileController:
    """Async command dispatcher backed by ``dashboard.send_phone_request``."""

    UI_SETTLE_SEC = 0.60

    def __init__(
        self,
        dashboard: Any,
        status_fn: Callable[[str], None] | None = None,
        approval_fn: Callable[[str], bool] | None = None,
    ):
        self._dashboard = dashboard
        self._status_fn = status_fn
        self._approval_fn = approval_fn

    def _emit_status(self, text: str) -> None:
        if self._status_fn is not None:
            try:
                self._status_fn(text)
            except Exception:
                pass

    def _is_connected(self) -> bool:
        if self._dashboard is None:
            return False
        try:
            return bool(self._dashboard.device_status().get("android_app_connected"))
        except Exception:
            return False

    async def send(self, action: str, params: dict[str, Any] | None = None, timeout: float = 10.0) -> dict[str, Any]:
        if self._dashboard is None:
            return {"ok": False, "error": "Remote dashboard server is not running."}
        if not self._is_connected():
            return {"ok": False, "error": "No Android JARVIS app is currently connected."}
        return await self._dashboard.send_phone_request(action, dict(params or {}), timeout=timeout)

    @staticmethod
    def format_response(resp: dict[str, Any]) -> str:
        if not resp.get("ok"):
            return str(resp.get("error") or resp.get("message") or "Phone command failed.")
        msg = str(resp.get("message") or "").strip()
        res = resp.get("result")
        if isinstance(res, dict) and "nodes" in res:
            return json.dumps(res, ensure_ascii=False)
        if isinstance(res, dict) and res.get("mode") == "get" and "text" in res:
            return f"Phone clipboard: {res['text']}" if res["text"] else "Phone clipboard is empty."
        return msg or "Done on phone."

    async def execute_tool(self, name: str, args: dict[str, Any]) -> str:
        if name == "mobile_open_app":
            label = str(args.get("app_name") or args.get("package_name") or "app")
            self._emit_status(f"Phone: Opening {label}…")
            resp = await self.send(
                "open_app",
                {k: v for k, v in args.items() if k in ("app_name", "package_name") and v is not None},
            )
            if resp.get("ok"):
                await asyncio.sleep(self.UI_SETTLE_SEC)
            return self.format_response(resp)

        if name == "mobile_get_screen_ui":
            self._emit_status("Phone: Reading screen…")
            params = {"max_depth": 12}
            if args.get("max_nodes") is not None:
                params["max_nodes"] = int(args["max_nodes"])
            resp = await self.send("get_ui_tree", params, timeout=12.0)
            return self.format_response(resp)

        if name == "mobile_tap":
            query = str(args.get("query") or "").strip()
            self._emit_status(f"Phone: Tapping {query[:18]}…" if query else "Phone: Tapping…")
            if query:
                resp = await self.send("click_text", {"query": query})
            else:
                resp = await self.send("tap", {"x": args.get("x"), "y": args.get("y")})
            if resp.get("ok"):
                await asyncio.sleep(self.UI_SETTLE_SEC)
            return self.format_response(resp)

        if name == "mobile_type":
            txt = str(args.get("text") or "")
            self._emit_status(f"Phone: Typing '{txt[:16]}…'")
            params: dict[str, Any] = {"text": txt}
            if args.get("node_index") is not None:
                params["node_index"] = int(args["node_index"])
            resp = await self.send("type_text", params)
            if resp.get("ok"):
                await asyncio.sleep(self.UI_SETTLE_SEC)
            return self.format_response(resp)

        if name == "mobile_swipe":
            direction = str(args.get("direction") or "scroll")
            self._emit_status(f"Phone: Swiping {direction}…")
            params = {
                k: v for k, v in args.items()
                if k in ("direction", "x1", "y1", "x2", "y2", "duration_ms") and v is not None
            }
            resp = await self.send("swipe", params)
            if resp.get("ok"):
                await asyncio.sleep(self.UI_SETTLE_SEC)
            return self.format_response(resp)

        if name == "mobile_global_action":
            act = str(args.get("action") or "").strip().lower()
            self._emit_status(f"Phone: {act.replace('_', ' ').title()}…")
            resp = await self.send("global_action", {"global_action": act})
            if resp.get("ok"):
                await asyncio.sleep(self.UI_SETTLE_SEC)
            return self.format_response(resp)

        if name == "mobile_hardware_control":
            ctrl = str(args.get("control") or "").strip().lower()
            self._emit_status(f"Phone: {ctrl.title()}…")
            if ctrl in ("flashlight", "torch"):
                enabled = bool(args.get("enabled", True))
                resp = await self.send("set_flashlight", {"state": "on" if enabled else "off", "enabled": enabled})
            elif ctrl in ("media", "media_control", "volume"):
                p: dict[str, Any] = {}
                if args.get("command"):
                    p["action"] = str(args["command"])
                if args.get("level") is not None:
                    p["level"] = int(args["level"])
                action_name = "set_volume" if str(args.get("command") or "").lower() == "set_volume" else "media_control"
                resp = await self.send(action_name, p)
            elif ctrl == "brightness":
                resp = await self.send("set_brightness", {"level": int(args.get("level", 50))})
            elif ctrl in ("clipboard", "clipboard_sync"):
                mode = str(args.get("mode") or ("set" if args.get("text") is not None else "get")).lower()
                p = {"mode": mode}
                if args.get("text") is not None:
                    p["text"] = str(args["text"])
                resp = await self.send("clipboard_sync", p)
            else:
                return f"Unknown hardware control: '{ctrl}'."
            return self.format_response(resp)

        if name == "mobile_reply_notification":
            reply_txt = str(args.get("reply_text") or "")
            target = str(args.get("app") or args.get("key") or "notification")
            if self._approval_fn is not None:
                summary = f"Reply to {target}: \"{reply_txt[:80]}\""
                loop = asyncio.get_running_loop()
                approved = await loop.run_in_executor(None, self._approval_fn, summary)
                if not approved:
                    return "Action denied by user on Dynamic Island (or timed out)."
            self._emit_status("Phone: Sending reply…")
            p = {"reply_text": reply_txt}
            if args.get("key"):
                p["key"] = str(args["key"])
            if args.get("app"):
                p["app"] = str(args["app"])
            resp = await self.send("reply_notification", p)
            return self.format_response(resp)

        return f"Unknown mobile tool: {name}"
