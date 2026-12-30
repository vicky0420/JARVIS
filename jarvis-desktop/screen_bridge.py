"""Bidirectional Live Screen-Streaming & Remote-Control Bridge for JARVIS.

Channels over the existing Tailscale WebSocket (`dashboard/server.py`):
  1. `mobile_to_pc`: Renders live JPEG frames from `jarvis-mobile` inside a
     floating PyQt6 window (`JARVIS // MOBILE LINK`). Translates left-click
     (tap), drag (swipe), right-click (back), and typing (text) into
     normalized [0.0-1.0] coordinates sent back to the phone.
  2. `pc_to_mobile`: Captures the primary Windows monitor via `mss` + `Pillow`
     (1280x720, JPEG quality 60, ~18 FPS) and broadcasts frames to `jarvis-mobile`.
     Executes incoming `pc_click`, `pc_double_click`, `pc_right_click`,
     `pc_drag`, `pc_scroll`, `pc_text`, and `pc_key` via `pyautogui`.
"""

from __future__ import annotations

import base64
import io
import threading
import time
from typing import Any, Callable

import mss
from PIL import Image

try:
    import pyautogui
    pyautogui.FAILSAFE = False
    HAVE_PYAUTOGUI = True
except Exception:
    pyautogui = None
    HAVE_PYAUTOGUI = False

try:
    from PyQt6.QtCore import QPointF, Qt, pyqtSignal, QObject
    from PyQt6.QtGui import QColor, QImage, QKeyEvent, QMouseEvent, QPixmap
    from PyQt6.QtWidgets import QLabel, QVBoxLayout, QWidget
    HAVE_QT = True
except Exception:
    HAVE_QT = False


def execute_pc_input(msg: dict[str, Any]) -> bool:
    """Execute normalized [0.0-1.0] remote input on Windows via pyautogui."""
    if not HAVE_PYAUTOGUI or pyautogui is None:
        return False
    try:
        sw, sh = pyautogui.size()
        act = str(msg.get("action") or "").strip().lower()
        nx = max(0.0, min(1.0, float(msg.get("x", 0.0))))
        ny = max(0.0, min(1.0, float(msg.get("y", 0.0))))
        px, py = int(nx * sw), int(ny * sh)

        if act == "pc_click":
            pyautogui.click(px, py)
        elif act == "pc_double_click":
            pyautogui.doubleClick(px, py)
        elif act == "pc_right_click":
            pyautogui.rightClick(px, py)
        elif act == "pc_drag":
            nx2 = max(0.0, min(1.0, float(msg.get("x2", nx))))
            ny2 = max(0.0, min(1.0, float(msg.get("y2", ny))))
            px2, py2 = int(nx2 * sw), int(ny2 * sh)
            pyautogui.moveTo(px, py)
            pyautogui.dragTo(px2, py2, duration=0.2, button="left")
        elif act == "pc_scroll":
            dy = float(msg.get("dy", msg.get("delta", 0.0)))
            clicks = int(round(dy * 8)) or (3 if dy > 0 else -3 if dy < 0 else 0)
            if clicks:
                pyautogui.scroll(clicks, x=px, y=py)
        elif act == "pc_text":
            txt = str(msg.get("text") or "")
            if txt:
                pyautogui.write(txt, interval=0.01)
        elif act == "pc_key":
            key = str(msg.get("key") or "").strip().lower()
            if key == "ctrl+alt+del":
                pyautogui.hotkey("ctrl", "shift", "esc")  # Safe non-secure-desktop Task Manager
            elif "+" in key:
                pyautogui.hotkey(*[k.strip() for k in key.split("+") if k.strip()])
            elif key:
                pyautogui.press(key)
        else:
            return False
        return True
    except Exception:
        return False


class PcScreenBroadcaster:
    """Background `mss` + `Pillow` capture loop streaming 1280x720 JPEG ~18 FPS."""

    def __init__(
        self,
        send_frame_cb: Callable[[str], None],
        width: int = 1280,
        height: int = 720,
        quality: int = 60,
        fps: float = 18.0,
    ):
        self._send_frame_cb = send_frame_cb
        self._width = width
        self._height = height
        self._quality = quality
        self._interval = 1.0 / max(1.0, fps)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.running:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="pc-screen-cast")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        t = self._thread
        self._thread = None
        if t is not None and t.is_alive():
            t.join(timeout=1.5)

    def _loop(self) -> None:
        with mss.mss() as sct:
            mon = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
            while not self._stop.is_set():
                t0 = time.monotonic()
                try:
                    raw = sct.grab(mon)
                    img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
                    img = img.resize((self._width, self._height), Image.Resampling.BILINEAR)
                    buf = io.BytesIO()
                    img.save(buf, format="JPEG", quality=self._quality, optimize=False)
                    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
                    self._send_frame_cb(b64)
                except Exception:
                    pass
                elapsed = time.monotonic() - t0
                wait_s = max(0.01, self._interval - elapsed)
                self._stop.wait(wait_s)


if HAVE_QT:
    class _ViewerSignals(QObject):
        frame_sig = pyqtSignal(bytes)
        show_sig = pyqtSignal()
        hide_sig = pyqtSignal()
        ext_morph_sig = pyqtSignal(str, dict)

    class MobileScreenViewer(QWidget):
        """Floating PyQt6 window (`JARVIS // MOBILE LINK`) with normalized input forwarding."""

        def __init__(self, on_input: Callable[[dict[str, Any]], None]):
            super().__init__()
            self._on_input = on_input
            self.setWindowTitle("JARVIS // MOBILE LINK")
            self.setStyleSheet("background: #020617;")
            from particle_transition import get_fixed_right_rect
            _r = get_fixed_right_rect()
            self.setGeometry(_r)
            lay = QVBoxLayout(self)
            lay.setContentsMargins(0, 0, 0, 0)
            self._lbl = QLabel("AWAITING MOBILE SIGNAL...")
            self._lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self._lbl.setStyleSheet("color: #38bdf8; font-family: Consolas; font-size: 12px;")
            lay.addWidget(self._lbl)
            self._down_pos: QPointF | None = None
            self._morphing = False
            self._is_morph_opening = False
            self._island_rect_fn = None
            self.signals = _ViewerSignals()
            self.signals.frame_sig.connect(self._render_bytes)
            self.signals.show_sig.connect(self._do_show)
            self.signals.hide_sig.connect(self._do_hide_morph)
            self.signals.ext_morph_sig.connect(self._run_external_morph)

        def play_external_morph(self, mode: str, rect_dict: dict) -> None:
            """Thread-safe: emit Qt signal from any thread (e.g. FastAPI/uvicorn)."""
            self.signals.ext_morph_sig.emit(str(mode), dict(rect_dict or {}))

        def _run_external_morph(self, mode: str, rect_dict: dict) -> None:
            """Run zero-delay blue particle open/close on the Qt GUI thread."""
            from PyQt6.QtCore import QRect
            from PyQt6.QtWidgets import QApplication

            scr = QApplication.primaryScreen()
            dpr = float(scr.devicePixelRatio()) if scr else 1.0
            if dpr <= 0.0:
                dpr = 1.0
            irect = self._get_island_rect()
            try:
                from particle_transition import get_fixed_right_rect, get_particle_overlay
                ov = get_particle_overlay()
                if mode == "open":
                    tgt = get_fixed_right_rect(island_global_rect=irect)
                    ov.animate_open(irect, tgt, None, screen=scr)
                else:
                    sg = scr.availableGeometry() if scr else QRect(0, 0, 1920, 1080)
                    w = int(round(int(rect_dict.get("w") or 380) / dpr))
                    h = int(round(int(rect_dict.get("h") or 760) / dpr))
                    x = (
                        int(round(int(rect_dict.get("x")) / dpr))
                        if rect_dict.get("x") is not None
                        else (sg.x() + 80)
                    )
                    y = (
                        int(round(int(rect_dict.get("y")) / dpr))
                        if rect_dict.get("y") is not None
                        else (sg.y() + 80)
                    )
                    src = QRect(x, y, max(120, w), max(120, h))
                    ov.animate_close(src, irect, None, screen=scr)
            except Exception:
                pass

        def set_island_rect_provider(self, fn) -> None:
            self._island_rect_fn = fn

        def _get_island_rect(self):
            from PyQt6.QtCore import QRect
            if callable(self._island_rect_fn):
                try:
                    return self._island_rect_fn()
                except Exception:
                    pass
            return QRect(850, 12, 220, 42)

        def _do_show(self) -> None:
            if self._morphing or self._is_morph_opening or self.isVisible():
                if not self._is_morph_opening and self.isVisible():
                    self.setWindowOpacity(1.0)
                    self.raise_()
                    self.activateWindow()
                return
            self._morphing = True
            self._is_morph_opening = True
            irect = self._get_island_rect()

            try:
                from particle_transition import get_fixed_right_rect, morph_window_open
                tgt = get_fixed_right_rect(island_global_rect=irect)

                def _done():
                    self._is_morph_opening = False
                    self._morphing = False

                morph_window_open(self, irect, tgt, on_complete=_done)
            except Exception:
                self._is_morph_opening = False
                self._morphing = False
                self.setWindowOpacity(1.0)
                self.show()
                self.raise_()
                self.activateWindow()

        def _do_hide_morph(self) -> None:
            if self._morphing or not self.isVisible():
                self.hide()
                return
            self._morphing = True
            irect = self._get_island_rect()

            def _done():
                self._morphing = False

            try:
                from particle_transition import morph_window_close
                morph_window_close(self, irect, on_complete=_done)
            except Exception:
                self.hide()
                _done()

        def closeEvent(self, event) -> None:
            if not self._morphing and self.isVisible():
                event.ignore()
                self._do_hide_morph()
                return
            super().closeEvent(event)

        def _render_bytes(self, data: bytes) -> None:
            img = QImage.fromData(data, "JPEG")
            if img.isNull():
                return
            px = QPixmap.fromImage(img).scaled(
                self._lbl.size(),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            # Update buffer silently while _is_morph_opening is True (no premature show())
            self._lbl.setPixmap(px)

        def _norm(self, pt: QPointF) -> tuple[float, float]:
            w = max(1.0, float(self.width()))
            h = max(1.0, float(self.height()))
            return (
                max(0.0, min(1.0, pt.x() / w)),
                max(0.0, min(1.0, pt.y() / h)),
            )

        def mousePressEvent(self, event: QMouseEvent) -> None:
            if event.button() == Qt.MouseButton.RightButton:
                self._on_input({"action": "back"})
                return
            if event.button() == Qt.MouseButton.LeftButton:
                self._down_pos = event.position()

        def mouseReleaseEvent(self, event: QMouseEvent) -> None:
            if event.button() != Qt.MouseButton.LeftButton or self._down_pos is None:
                return
            start = self._down_pos
            end = event.position()
            self._down_pos = None
            dx = abs(end.x() - start.x())
            dy = abs(end.y() - start.y())
            x1, y1 = self._norm(start)
            if dx < 10 and dy < 10:
                self._on_input({"action": "tap", "x": x1, "y": y1})
            else:
                x2, y2 = self._norm(end)
                self._on_input({"action": "swipe", "x": x1, "y": y1, "x2": x2, "y2": y2})

        def keyPressEvent(self, event: QKeyEvent) -> None:
            if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self._on_input({"action": "text", "text": "\n"})
            elif event.key() == Qt.Key.Key_Escape:
                self._on_input({"action": "back"})
            elif event.text():
                self._on_input({"action": "text", "text": event.text()})


class ScreenBridge:
    """Coordinates both `mobile_to_pc` and `pc_to_mobile` streams over WebSocket."""

    def __init__(self):
        self._send_to_mobile_cb: Callable[[dict[str, Any]], None] | None = None
        self._viewer: Any = None
        self._broadcaster: PcScreenBroadcaster | None = None

    def bind_sender(self, fn: Callable[[dict[str, Any]], None]) -> None:
        self._send_to_mobile_cb = fn
        if self._broadcaster is None:
            self._broadcaster = PcScreenBroadcaster(
                send_frame_cb=lambda b64: self._emit({"type": "pc_screen_frame", "data": b64})
            )

    def bind_viewer(self, viewer: Any) -> None:
        self._viewer = viewer

    def _emit(self, payload: dict[str, Any]) -> None:
        if self._send_to_mobile_cb is not None:
            try:
                self._send_to_mobile_cb(payload)
            except Exception:
                pass

    def open_mobile_viewer(self) -> str:
        self._emit({"type": "screen_cmd", "command": "start_mobile_stream"})
        if self._viewer is not None:
            self._viewer.signals.show_sig.emit()
        return "Requested live mobile screen stream and opened JARVIS // MOBILE LINK window."

    def close_mobile_viewer(self) -> str:
        self._emit({"type": "screen_cmd", "command": "stop_mobile_stream"})
        if self._viewer is not None:
            self._viewer.signals.hide_sig.emit()
        return "Stopped mobile screen stream and closed viewer window."

    def display_mobile_frame(self, b64_jpeg: str) -> None:
        if self._viewer is None or not b64_jpeg:
            return
        try:
            self._viewer.signals.frame_sig.emit(base64.b64decode(b64_jpeg))
        except Exception:
            pass

    def start_pc_stream(self) -> str:
        if self._broadcaster is None:
            self._broadcaster = PcScreenBroadcaster(
                send_frame_cb=lambda b64: self._emit({"type": "pc_screen_frame", "data": b64})
            )
        self._emit({"type": "screen_cmd", "command": "open_pc_viewer"})
        self._broadcaster.start()
        return "Started live PC screen stream (1280x720 @ ~18 FPS) to JARVIS Mobile."

    def stop_pc_stream(self) -> str:
        if self._broadcaster is not None:
            self._broadcaster.stop()
        self._emit({"type": "screen_cmd", "command": "close_pc_viewer"})
        return "Stopped PC screen stream and closed mobile viewer."

    def send_mobile_input(self, payload: dict[str, Any]) -> str:
        self._emit({"type": "mobile_input", **payload})
        return f"Sent '{payload.get('action')}' to phone."

    def trigger_external_particle(self, mode: str, rect_dict: dict[str, Any] | None = None) -> str:
        if self._viewer is not None and hasattr(self._viewer, "play_external_morph"):
            self._viewer.play_external_morph(mode, dict(rect_dict or {}))
            return f"Triggered {mode} particle morph."
        return "Viewer not bound."


screen_bridge = ScreenBridge()
