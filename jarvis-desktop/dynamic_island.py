"""Floating glassmorphic PC Dynamic Island overlay for JARVIS (PyQt6).

Features:
- Thread-safe ``IslandBridge`` (Qt signals) decoupled from the voice/LLM/tool loops.
- Frameless, always-on-top, translucent ``Tool`` window anchored top-center (y=12px),
  hidden from the Windows taskbar.
- Smoothly morphs between 4 states:
    * Idle / Compact:           220 x 42
    * Listening / Speaking:     360 x 54
    * Thinking / Tool Use:      420 x 58
    * Expanded / Quick Command: 520 x 68
- Hover / single-click compact pill expands it; Esc or clicking outside collapses it.
- Clicking the left arc-reactor orb or double-clicking the island restores the dashboard.
- Drag-and-drop forwards files into JARVIS's active file context.
- Background ``psutil`` sampler updates live CPU / RAM badges without blocking the UI.
"""

from __future__ import annotations

import math
import threading
import time
from pathlib import Path

import psutil
from PyQt6.QtCore import (
    QEasingCurve,
    QEvent,
    QObject,
    QParallelAnimationGroup,
    QPointF,
    QPropertyAnimation,
    QRect,
    QRectF,
    Qt,
    QTimer,
    pyqtSignal,
)
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QDragEnterEvent,
    QDropEvent,
    QFont,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)
from PyQt6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QWidget,
)

# ── Dimensions per morph state ───────────────────────────────────────────────
ISLAND_Y = 12
_PAD = 6  # Inner paint margin so glowing borders never clip during morph/bounce

SIZE_IDLE = (220, 42)
SIZE_LIVE_ACTIVITY = (300, 46)
SIZE_CLIPBOARD = (380, 52)
SIZE_LISTENING = (370, 56)
SIZE_THINKING = (420, 58)
SIZE_APPROVAL = (520, 66)
SIZE_EXPANDED = (646, 68)

# Auto-collapse timeout (ms) when in LISTENING with no voice activity
LISTENING_SILENCE_TIMEOUT_MS = 1350
CLIPBOARD_SUGGEST_TIMEOUT_MS = 6000
APPROVAL_TIMEOUT_MS = 20000
_VAD_AMPLITUDE_THRESHOLD = 0.035

# Palette (dark translucent glassmorphic HUD)
_BG_RGB = (15, 23, 42)        # #0f172a
_CYAN = QColor("#22d3ee")
_BLUE = QColor("#38bdf8")
_AMBER = QColor("#f59e0b")
_GREEN = QColor("#34d399")
_RED = QColor("#ef4444")
_SLATE = QColor("#64748b")
_TEXT = QColor("#e2e8f0")
_TEXT_DIM = QColor("#94a3b8")


def target_island_rect(width: int, height: int, y: int = ISLAND_Y) -> QRect:
    """Return a horizontally centered QRect on the primary screen at ``y``."""
    screen = QApplication.primaryScreen()
    if screen is not None:
        geo = screen.availableGeometry()
        cx = geo.x() + geo.width() // 2
        top = geo.y() + y
    else:
        cx = 960
        top = y
    return QRect(cx - width // 2, top, width, height)


# ── Thread-safe bridge ───────────────────────────────────────────────────────
class IslandBridge(QObject):
    """Decoupled signal bridge safe to call from any worker/asyncio thread."""

    state_changed = pyqtSignal(str)
    audio_level_changed = pyqtSignal(float)
    tool_status_changed = pyqtSignal(str)
    stats_changed = pyqtSignal(float, float)  # (cpu_pct, ram_pct)
    live_screen_changed = pyqtSignal(bool)
    muted_changed = pyqtSignal(bool)
    approval_requested = pyqtSignal(str)
    clipboard_suggestion_requested = pyqtSignal(str, str, str)  # (label, kind, payload)
    timer_started = pyqtSignal(str, int)  # (label, duration_sec)
    timer_cancelled = pyqtSignal()
    media_track_changed = pyqtSignal(str)
    progress_updated = pyqtSignal(str, int)  # (label, percent 0-100; -1 clears)
    show_requested = pyqtSignal()
    hide_requested = pyqtSignal()
    bounce_requested = pyqtSignal()

    def set_state(self, state: str) -> None:
        self.state_changed.emit(str(state or "IDLE").upper())

    def set_audio_level(self, level: float) -> None:
        clamped = max(0.0, min(1.0, float(level or 0.0)))
        self.audio_level_changed.emit(clamped)

    def set_tool_status(self, text: str) -> None:
        self.tool_status_changed.emit(str(text or "").strip())

    def set_live_screen_active(self, active: bool) -> None:
        self.live_screen_changed.emit(bool(active))

    def set_muted(self, muted: bool) -> None:
        self.muted_changed.emit(bool(muted))

    def show_clipboard_suggestion(self, label: str, kind: str, payload: str) -> None:
        self.clipboard_suggestion_requested.emit(str(label), str(kind), str(payload))

    def start_timer(self, label: str, seconds: int) -> None:
        self.timer_started.emit(str(label or "Timer"), max(1, int(seconds)))

    def cancel_timer(self) -> None:
        self.timer_cancelled.emit()

    def update_media_track(self, title: str) -> None:
        self.media_track_changed.emit(str(title or "").strip())

    def update_progress(self, label: str, percent: int) -> None:
        self.progress_updated.emit(str(label or "").strip(), int(percent))

    def update_stats(self, cpu_pct: float, ram_pct: float) -> None:
        self.stats_changed.emit(float(cpu_pct), float(ram_pct))

    def request_show(self) -> None:
        self.show_requested.emit()

    def request_hide(self) -> None:
        self.hide_requested.emit()

    def request_bounce(self) -> None:
        self.bounce_requested.emit()


# ── Mini arc-reactor orb ─────────────────────────────────────────────────────
class _OrbWidget(QWidget):
    clicked = pyqtSignal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._state = "IDLE"
        self._phase = 0.0
        self._audio = 0.0
        self.setFixedSize(28, 28)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Click to restore JARVIS Dashboard")

    def set_visual(self, state: str, phase: float, audio: float) -> None:
        self._state = state
        self._phase = phase
        self._audio = audio
        self.update()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
            event.accept()
            return
        super().mousePressEvent(event)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        cx, cy = self.width() / 2.0, self.height() / 2.0

        if self._state == "THINKING":
            accent = _AMBER
        elif self._state == "SPEAKING":
            accent = _GREEN
        elif self._state == "SLEEPING":
            accent = _SLATE
        else:
            accent = _CYAN

        pulse = 0.5 + 0.5 * math.sin(self._phase * (3.6 if self._state in ("LISTENING", "THINKING", "SPEAKING") else 1.8))
        boost = self._audio * 2.5

        # Outer radial glow
        glow_r = 12.0 + pulse * 1.5 + min(2.0, boost)
        grad = QRadialGradient(QPointF(cx, cy), glow_r)
        g_col = QColor(accent)
        g_col.setAlpha(int(120 + 60 * pulse))
        grad.setColorAt(0.0, g_col)
        g_zero = QColor(accent)
        g_zero.setAlpha(0)
        grad.setColorAt(1.0, g_zero)
        p.setBrush(QBrush(grad))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QPointF(cx, cy), glow_r, glow_r)

        # Rotating arc ring
        ring_pen = QPen(accent, 1.8)
        ring_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(ring_pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        rr = QRectF(cx - 8.5, cy - 8.5, 17.0, 17.0)
        start_deg = int((self._phase * 95.0) % 360)
        p.drawArc(rr, start_deg * 16, 130 * 16)
        p.drawArc(rr, (start_deg + 180) * 16, 110 * 16)

        # Inner core
        core_r = 4.2 + pulse * 0.9 + min(1.5, boost * 0.5)
        core = QColor(accent).lighter(145)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(core)
        p.drawEllipse(QPointF(cx, cy), core_r, core_r)


# ── Live reactive audio dots (• • • • • • •) ─────────────────────────────────
class _WaveformWidget(QWidget):
    """Horizontal row of 7 glowing cyan audio-reactive dots for the Listening pill."""

    def __init__(self, dots: int = 7, parent: QWidget | None = None):
        super().__init__(parent)
        self._dots = dots
        self._levels = [0.22] * dots
        self._phase = 0.0
        self._state = "IDLE"
        self.setFixedSize(90, 26)

    def set_level(self, level: float, phase: float, state: str) -> None:
        self._phase = phase
        self._state = state
        base = max(0.0, min(1.0, level))
        new_vals = []
        for i in range(self._dots):
            center_weight = 1.0 - abs(i - (self._dots - 1) / 2.0) / ((self._dots + 1) / 2.0)
            wave = 0.5 + 0.5 * math.sin(phase * 5.8 + i * 0.85)
            if state == "THINKING":
                target = 0.25 + 0.55 * (0.5 + 0.5 * math.sin(phase * 4.8 + i * 0.6)) * center_weight
            elif state in ("IDLE", "SLEEPING"):
                target = 0.14
            else:
                # React smoothly to live microphone amplitude, with subtle breathing when idle-listening
                amp = 0.18 + base * 0.82
                target = 0.18 + amp * (0.45 + 0.55 * center_weight) * (0.5 + 0.5 * wave)
            prev = self._levels[i]
            new_vals.append(prev * 0.50 + target * 0.50)
        self._levels = new_vals
        self.update()

    def reset(self) -> None:
        self._levels = [0.18] * self._dots
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w = self.width()
        h = self.height()
        step = w / float(self._dots)
        cy = h / 2.0

        if self._state == "THINKING":
            col = _AMBER
        elif self._state == "SPEAKING":
            col = _GREEN
        else:
            col = _CYAN

        for i, val in enumerate(self._levels):
            cx = step * i + step / 2.0
            # Subtle vertical bounce + radius pulse driven by live mic amplitude
            bounce = math.sin(self._phase * 6.0 + i * 0.9) * (val * 4.5)
            r = 2.6 + val * 2.4
            glow = QColor(col)
            glow.setAlpha(int(65 + val * 85))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(glow)
            p.drawEllipse(QPointF(cx, cy + bounce), r + 1.8, r + 1.8)
            core = QColor(col).lighter(120)
            core.setAlpha(int(175 + val * 80))
            p.setBrush(core)
            p.drawEllipse(QPointF(cx, cy + bounce), r, r)


# ── Floating Dynamic Island pill ─────────────────────────────────────────────
class DynamicIsland(QWidget):
    """Frameless, always-on-top, morphing HUD pill for JARVIS."""

    command_submitted = pyqtSignal(str)
    interrupt_requested = pyqtSignal()
    restore_dashboard_requested = pyqtSignal()
    file_dropped = pyqtSignal(str)
    live_screen_toggled = pyqtSignal()
    mute_toggled = pyqtSignal()
    clipboard_suggestion_clicked = pyqtSignal(str, str)  # (kind, payload)
    media_control_clicked = pyqtSignal(str)  # ('prev', 'play_pause', 'next')
    quit_requested = pyqtSignal()

    def __init__(self, bridge: IslandBridge, parent: QWidget | None = None):
        super().__init__(parent)
        self.bridge = bridge

        # Window flags: frameless, always on top, hidden from Windows taskbar
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAcceptDrops(True)
        self.setMouseTracking(True)

        # State
        self._assistant_state = "IDLE"   # IDLE, LISTENING, THINKING, SPEAKING, SLEEPING
        self._prev_mode = "IDLE"
        self._expanded = False
        self._ptt_held = False
        self._muted = False
        self._live_screen_active = False
        self._drag_hover = False
        self._tool_status = ""
        # Approval pill state (highest priority)
        self._approval_active = False
        self._approval_summary = ""
        self._approval_event = threading.Event()
        self._approval_result = False
        # Clipboard suggestion state
        self._clip_suggest_label = ""
        self._clip_suggest_kind = ""
        self._clip_suggest_payload = ""
        # Live Activities state
        self._timer_label = ""
        self._timer_end_ts = 0.0
        self._timer_total_s = 0
        self._media_title = ""
        self._progress_label = ""
        self._progress_pct = -1
        # Fullscreen auto-hide state
        self._hidden_for_fullscreen = False
        self._user_wants_visible = False
        self._cpu_pct = 0.0
        self._ram_pct = 0.0
        self._audio_level = 0.0
        self._phase = 0.0
        self._stats_stop = threading.Event()
        self._anim_group: QParallelAnimationGroup | None = None
        self._geo_anim: QPropertyAnimation | None = None
        self._op_anim: QPropertyAnimation | None = None
        self._is_closing_anim = False

        # Build child widgets inside a single horizontal row
        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(14, 6, 14, 6)
        self._layout.setSpacing(8)

        self._orb = _OrbWidget(self)
        self._orb.clicked.connect(self.restore_dashboard_requested.emit)
        self._layout.addWidget(self._orb, 0, Qt.AlignmentFlag.AlignVCenter)

        self._status_lbl = QLabel("JARVIS · Ready")
        self._status_lbl.setFont(QFont("Segoe UI", 9, QFont.Weight.DemiBold))
        self._status_lbl.setStyleSheet("color: #f8fafc; background: transparent;")
        self._layout.addWidget(self._status_lbl, 0, Qt.AlignmentFlag.AlignVCenter)

        self._tool_pill = QLabel("")
        self._tool_pill.setFont(QFont("Segoe UI", 8, QFont.Weight.Medium))
        self._tool_pill.setStyleSheet(
            "color: #fcd34d; background: rgba(245, 158, 11, 0.18);"
            "border: 1px solid rgba(245, 158, 11, 0.45);"
            "border-radius: 9px; padding: 2px 8px;"
        )
        self._tool_pill.hide()
        self._layout.addWidget(self._tool_pill, 0, Qt.AlignmentFlag.AlignVCenter)

        self._wave = _WaveformWidget(dots=7, parent=self)
        self._wave.hide()
        self._layout.addWidget(self._wave, 0, Qt.AlignmentFlag.AlignVCenter)

        self._cmd_input = QLineEdit(self)
        self._cmd_input.setPlaceholderText("Ask Jarvis...")
        self._cmd_input.setFont(QFont("Segoe UI", 9))
        self._cmd_input.setMinimumWidth(145)
        self._cmd_input.setStyleSheet(
            "QLineEdit {"
            "  color: #f8fafc;"
            "  background: rgba(30, 41, 59, 0.78);"
            "  border: 1px solid rgba(56, 189, 248, 0.35);"
            "  border-radius: 12px;"
            "  padding: 4px 10px;"
            "}"
            "QLineEdit:focus {"
            "  border: 1px solid rgba(34, 211, 238, 0.85);"
            "  background: rgba(15, 23, 42, 0.92);"
            "}"
        )
        self._cmd_input.returnPressed.connect(self._submit_command)
        self._cmd_input.installEventFilter(self)
        self._cmd_input.hide()
        self._layout.addWidget(self._cmd_input, 1, Qt.AlignmentFlag.AlignVCenter)

        self._layout.addStretch(1)

        # Subtle CPU/RAM badges
        self._cpu_lbl = QLabel("C --%")
        self._cpu_lbl.setFont(QFont("Consolas", 8))
        self._cpu_lbl.setStyleSheet(
            "color: #94a3b8; background: rgba(30, 41, 59, 0.55);"
            "border: 1px solid rgba(148, 163, 184, 0.22);"
            "border-radius: 8px; padding: 1px 6px;"
        )
        self._layout.addWidget(self._cpu_lbl, 0, Qt.AlignmentFlag.AlignVCenter)

        self._ram_lbl = QLabel("R --%")
        self._ram_lbl.setFont(QFont("Consolas", 8))
        self._ram_lbl.setStyleSheet(
            "color: #94a3b8; background: rgba(30, 41, 59, 0.55);"
            "border: 1px solid rgba(148, 163, 184, 0.22);"
            "border-radius: 8px; padding: 1px 6px;"
        )
        self._layout.addWidget(self._ram_lbl, 0, Qt.AlignmentFlag.AlignVCenter)

        # Live Screen Capture quick toggle (shown in Expanded mode)
        self._screen_btn = QPushButton("👁")
        self._screen_btn.setFixedSize(26, 26)
        self._screen_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._screen_btn.setToolTip("Toggle Live Screen Capture [F8]")
        self._screen_btn.clicked.connect(self.live_screen_toggled.emit)
        self._screen_btn.hide()
        self._layout.addWidget(self._screen_btn, 0, Qt.AlignmentFlag.AlignVCenter)

        # Global Jarvis Mute quick toggle (shown in Expanded mode)
        self._mute_btn = QPushButton("🎙")
        self._mute_btn.setFixedSize(26, 26)
        self._mute_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._mute_btn.setToolTip("Mute / Unmute JARVIS [F4]")
        self._mute_btn.clicked.connect(self.mute_toggled.emit)
        self._mute_btn.hide()
        self._layout.addWidget(self._mute_btn, 0, Qt.AlignmentFlag.AlignVCenter)

        self._style_screen_btn()
        self._style_mute_btn()

        # Human-in-the-loop Approval action buttons (highest priority)
        self._approve_btn = QPushButton("Approve")
        self._approve_btn.setFixedHeight(28)
        self._approve_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._approve_btn.setStyleSheet(
            "QPushButton { color: #052e16; background: #34d399; border: 1px solid #6ee7b7; "
            "border-radius: 14px; padding: 0 12px; font-weight: bold; font-size: 9px; }"
            "QPushButton:hover { background: #6ee7b7; }"
        )
        self._approve_btn.clicked.connect(lambda: self._resolve_approval(True))
        self._approve_btn.hide()
        self._layout.addWidget(self._approve_btn, 0, Qt.AlignmentFlag.AlignVCenter)

        self._deny_btn = QPushButton("Deny")
        self._deny_btn.setFixedHeight(28)
        self._deny_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._deny_btn.setStyleSheet(
            "QPushButton { color: #ffffff; background: rgba(239, 68, 68, 0.88); border: 1px solid #fca5a5; "
            "border-radius: 14px; padding: 0 12px; font-weight: bold; font-size: 9px; }"
            "QPushButton:hover { background: #ef4444; }"
        )
        self._deny_btn.clicked.connect(lambda: self._resolve_approval(False))
        self._deny_btn.hide()
        self._layout.addWidget(self._deny_btn, 0, Qt.AlignmentFlag.AlignVCenter)

        # Smart Clipboard one-click suggestion pill button
        self._clip_btn = QPushButton("")
        self._clip_btn.setFixedHeight(26)
        self._clip_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._clip_btn.setStyleSheet(
            "QPushButton { color: #082f49; background: #38bdf8; border: 1px solid #7dd3fc; "
            "border-radius: 13px; padding: 0 10px; font-weight: bold; font-size: 9px; }"
            "QPushButton:hover { background: #7dd3fc; }"
        )
        self._clip_btn.clicked.connect(self._on_clip_btn_clicked)
        self._clip_btn.hide()
        self._layout.addWidget(self._clip_btn, 0, Qt.AlignmentFlag.AlignVCenter)

        # Inline Media controls (shown in Expanded mode when a track is playing)
        self._media_prev_btn = QPushButton("⏮")
        self._media_play_btn = QPushButton("⏯")
        self._media_next_btn = QPushButton("⏭")
        for _mb, _act in (
            (self._media_prev_btn, "prev"),
            (self._media_play_btn, "play_pause"),
            (self._media_next_btn, "next"),
        ):
            _mb.setFixedSize(24, 24)
            _mb.setCursor(Qt.CursorShape.PointingHandCursor)
            _mb.setStyleSheet(
                "QPushButton { color: #e2e8f0; background: rgba(30, 41, 59, 0.72); "
                "border: 1px solid rgba(148, 163, 184, 0.30); border-radius: 12px; font-size: 10px; }"
                "QPushButton:hover { border-color: #22d3ee; color: #22d3ee; }"
            )
            _mb.clicked.connect(lambda _=False, a=_act: self.media_control_clicked.emit(a))
            _mb.hide()
            self._layout.addWidget(_mb, 0, Qt.AlignmentFlag.AlignVCenter)

        # Red Stop button
        self._stop_btn = QPushButton("■")
        self._stop_btn.setFixedSize(26, 26)
        self._stop_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._stop_btn.setToolTip("Stop / Interrupt JARVIS")
        self._stop_btn.setStyleSheet(
            "QPushButton {"
            "  color: #ffffff; background: rgba(239, 68, 68, 0.85);"
            "  border: 1px solid rgba(252, 165, 165, 0.65);"
            "  border-radius: 13px; font-size: 9px; font-weight: bold;"
            "}"
            "QPushButton:hover { background: #ef4444; }"
            "QPushButton:pressed { background: #dc2626; }"
        )
        self._stop_btn.clicked.connect(self._on_stop_clicked)
        self._stop_btn.hide()
        self._layout.addWidget(self._stop_btn, 0, Qt.AlignmentFlag.AlignVCenter)

        # Close / Exit JARVIS button (shown in Expanded mode)
        self._close_btn = QPushButton("✕")
        self._close_btn.setFixedSize(26, 26)
        self._close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._close_btn.setToolTip("Close JARVIS completely")
        self._close_btn.setStyleSheet(
            "QPushButton {"
            "  color: #fca5a5; background: rgba(30, 41, 59, 0.78);"
            "  border: 1px solid rgba(239, 68, 68, 0.60);"
            "  border-radius: 13px; font-size: 11px; font-weight: bold;"
            "}"
            "QPushButton:hover { color: #ffffff; background: #dc2626; border-color: #f87171; }"
        )
        self._close_btn.clicked.connect(self.quit_requested.emit)
        self._close_btn.hide()
        self._layout.addWidget(self._close_btn, 0, Qt.AlignmentFlag.AlignVCenter)

        # Initial geometry
        self.setGeometry(target_island_rect(*SIZE_IDLE))
        self._apply_visual_mode(animate=False)

        # Connect thread-safe bridge signals
        self.bridge.state_changed.connect(self._on_state_changed)
        self.bridge.audio_level_changed.connect(self._on_audio_level)
        self.bridge.tool_status_changed.connect(self._on_tool_status)
        self.bridge.stats_changed.connect(self._on_stats)
        self.bridge.live_screen_changed.connect(self._on_live_screen_changed)
        self.bridge.muted_changed.connect(self._on_muted_changed)
        self.bridge.approval_requested.connect(self._on_approval_requested)
        self.bridge.clipboard_suggestion_requested.connect(self._on_clipboard_suggestion)
        self.bridge.timer_started.connect(self._on_timer_started)
        self.bridge.timer_cancelled.connect(self._on_timer_cancelled)
        self.bridge.media_track_changed.connect(self._on_media_track_changed)
        self.bridge.progress_updated.connect(self._on_progress_updated)
        self.bridge.show_requested.connect(self.show_animated)
        self.bridge.hide_requested.connect(self.hide_animated)
        self.bridge.bounce_requested.connect(self.play_catch_bounce)

        # Visual animation tick (~30 fps, pauses when hidden)
        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(33)
        self._anim_timer.timeout.connect(self._tick_visuals)

        # Collapse debounce when mouse leaves compact hover expansion
        self._collapse_timer = QTimer(self)
        self._collapse_timer.setSingleShot(True)
        self._collapse_timer.setInterval(650)
        self._collapse_timer.timeout.connect(self._maybe_collapse_on_leave)

        # VAD / silence auto-collapse timer so LISTENING can never stay stuck
        self._silence_timer = QTimer(self)
        self._silence_timer.setSingleShot(True)
        self._silence_timer.setInterval(LISTENING_SILENCE_TIMEOUT_MS)
        self._silence_timer.timeout.connect(self._on_silence_timeout)

        # Auto-dismiss timers for clipboard suggestion (6s) & approval pill (20s)
        self._clip_timer = QTimer(self)
        self._clip_timer.setSingleShot(True)
        self._clip_timer.setInterval(CLIPBOARD_SUGGEST_TIMEOUT_MS)
        self._clip_timer.timeout.connect(self._clear_clipboard_suggestion)

        self._approval_timer = QTimer(self)
        self._approval_timer.setSingleShot(True)
        self._approval_timer.setInterval(APPROVAL_TIMEOUT_MS)
        self._approval_timer.timeout.connect(lambda: self._resolve_approval(False))

        # Start non-blocking psutil sampler
        self._start_stats_thread()

        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)

    # ── Public helpers ───────────────────────────────────────────────────────
    def current_target_rect(self) -> QRect:
        w, h = self._target_size()
        return target_island_rect(w, h)

    def show_animated(self) -> None:
        self._is_closing_anim = False
        tgt = self.current_target_rect()
        start = QRect(tgt.center().x() - 60, tgt.y(), 120, 24)
        self.setGeometry(start)
        self.setWindowOpacity(0.0)
        self.show()
        self.raise_()
        if not self._anim_timer.isActive():
            self._anim_timer.start()

        grp = QParallelAnimationGroup(self)
        ga = QPropertyAnimation(self, b"geometry")
        ga.setDuration(260)
        ga.setStartValue(start)
        ga.setEndValue(tgt)
        ga.setEasingCurve(QEasingCurve.Type.OutBack)
        oa = QPropertyAnimation(self, b"windowOpacity")
        oa.setDuration(200)
        oa.setStartValue(0.0)
        oa.setEndValue(1.0)
        oa.setEasingCurve(QEasingCurve.Type.OutCubic)
        grp.addAnimation(ga)
        grp.addAnimation(oa)
        self._anim_group = grp
        grp.start()

    def hide_animated(self) -> None:
        if not self.isVisible():
            return
        self._is_closing_anim = True
        self._expanded = False
        cur = self.geometry()
        end = QRect(cur.center().x() - 55, cur.y(), 110, 22)

        grp = QParallelAnimationGroup(self)
        ga = QPropertyAnimation(self, b"geometry")
        ga.setDuration(210)
        ga.setStartValue(cur)
        ga.setEndValue(end)
        ga.setEasingCurve(QEasingCurve.Type.InCubic)
        oa = QPropertyAnimation(self, b"windowOpacity")
        oa.setDuration(190)
        oa.setStartValue(self.windowOpacity())
        oa.setEndValue(0.0)
        oa.setEasingCurve(QEasingCurve.Type.InCubic)
        grp.addAnimation(ga)
        grp.addAnimation(oa)

        def _done():
            if self._is_closing_anim:
                self._anim_timer.stop()
                self.hide()
                self._is_closing_anim = False

        grp.finished.connect(_done)
        self._anim_group = grp
        grp.start()

    def show_immediately(self, bounce: bool = True) -> None:
        """Immediately reveal the Dynamic Island at full opacity (no show/hide race)."""
        self._is_closing_anim = False
        if self._anim_group is not None:
            try:
                self._anim_group.stop()
            except Exception:
                pass
            self._anim_group = None
        tgt = self.current_target_rect()
        self.setGeometry(tgt)
        self.setWindowOpacity(1.0)
        self.show()
        self.raise_()
        if not self._anim_timer.isActive():
            self._anim_timer.start()
        if bounce:
            self.play_catch_bounce()

    def play_catch_bounce(self) -> None:
        """Bounce/pop slightly with OutBack easing when catching the minimized dashboard."""
        if not self.isVisible():
            self.show_immediately(bounce=False)
        tgt = self.current_target_rect()
        squashed = QRect(tgt.x() - 14, tgt.y() - 2, tgt.width() + 28, tgt.height() + 8)
        anim = QPropertyAnimation(self, b"geometry")
        anim.setDuration(260)
        anim.setStartValue(squashed)
        anim.setEndValue(tgt)
        anim.setEasingCurve(QEasingCurve.Type.OutBack)
        self._geo_anim = anim
        anim.start()
        self.raise_()

    def expand(self, focus_input: bool = False) -> None:
        if not self._expanded:
            self._expanded = True
            self._apply_visual_mode(animate=True)
        if focus_input:
            self.activateWindow()
            self.raise_()
            self._cmd_input.setFocus()

    def collapse(self) -> None:
        if self._expanded:
            self._expanded = False
            self._cmd_input.clearFocus()
            self._apply_visual_mode(animate=True)

    def shutdown(self) -> None:
        self._stats_stop.set()
        self._anim_timer.stop()
        self._silence_timer.stop()
        self._clip_timer.stop()
        self._approval_timer.stop()
        if self._approval_active:
            self._resolve_approval(False)
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)

    def request_user_approval(self, action_summary: str, timeout_sec: float = 20.0) -> bool:
        """Thread-safe blocking call for worker threads: expands the Dynamic Island
        with Approve/Deny buttons and returns True if approved, False if denied/timeout."""
        self._approval_event = threading.Event()
        self._approval_result = False
        self.bridge.approval_requested.emit(str(action_summary or "Approve action?"))
        ok = self._approval_event.wait(timeout=max(1.0, float(timeout_sec)))
        if not ok:
            self._approval_result = False
        return bool(self._approval_result)

    def _on_approval_requested(self, summary: str) -> None:
        self._approval_active = True
        self._approval_summary = summary[:64] + ("…" if len(summary) > 64 else "")
        self._approval_timer.start()
        if not self.isVisible():
            self.show_animated()
        self._apply_visual_mode(animate=True)

    def _resolve_approval(self, approved: bool) -> None:
        self._approval_timer.stop()
        self._approval_result = bool(approved)
        self._approval_active = False
        self._approval_summary = ""
        self._approval_event.set()
        self._apply_visual_mode(animate=True)

    def _on_clipboard_suggestion(self, label: str, kind: str, payload: str) -> None:
        self._clip_suggest_label = label
        self._clip_suggest_kind = kind
        self._clip_suggest_payload = payload
        self._clip_btn.setText(label)
        self._clip_timer.start()
        self._apply_visual_mode(animate=True)

    def _on_clip_btn_clicked(self) -> None:
        kind, payload = self._clip_suggest_kind, self._clip_suggest_payload
        self._clear_clipboard_suggestion()
        if kind:
            self.clipboard_suggestion_clicked.emit(kind, payload)

    def _clear_clipboard_suggestion(self) -> None:
        self._clip_timer.stop()
        self._clip_suggest_label = ""
        self._clip_suggest_kind = ""
        self._clip_suggest_payload = ""
        self._apply_visual_mode(animate=True)

    def _on_timer_started(self, label: str, seconds: int) -> None:
        self._timer_label = label[:16]
        self._timer_total_s = max(1, int(seconds))
        self._timer_end_ts = time.monotonic() + self._timer_total_s
        self._apply_visual_mode(animate=True)

    def _on_timer_cancelled(self) -> None:
        self._timer_label = ""
        self._timer_end_ts = 0.0
        self._timer_total_s = 0
        self._apply_visual_mode(animate=True)

    def _on_media_track_changed(self, title: str) -> None:
        self._media_title = title[:24] + ("…" if len(title) > 24 else "") if title else ""
        self._apply_visual_mode(animate=False)

    def _on_progress_updated(self, label: str, percent: int) -> None:
        if percent < 0 or percent >= 100:
            self._progress_label = ""
            self._progress_pct = -1
        else:
            self._progress_label = label[:16]
            self._progress_pct = max(0, min(99, int(percent)))
        self._apply_visual_mode(animate=False)

    def _check_fullscreen(self) -> None:
        try:
            from core.fullscreen_watcher import is_external_fullscreen
            ignore = {int(self.winId())} if self.isVisible() else set()
            fs = is_external_fullscreen(ignore_hwnds=ignore)
        except Exception:
            return
        active_voice = self._approval_active or self._assistant_state in ("LISTENING", "SPEAKING")
        if fs and self.isVisible() and not active_voice:
            self._hidden_for_fullscreen = True
            self.hide_animated()
        elif not fs and self._hidden_for_fullscreen:
            self._hidden_for_fullscreen = False
            self.show_animated()

    def _on_stop_clicked(self) -> None:
        """Immediately abort listening/speaking and collapse back to compact IDLE."""
        self._silence_timer.stop()
        self._ptt_held = False
        self._audio_level = 0.0
        self._tool_status = ""
        self._assistant_state = "IDLE"
        self._expanded = False
        self._wave.reset()
        self._apply_visual_mode(animate=True)
        self.interrupt_requested.emit()

    def _on_silence_timeout(self) -> None:
        """Auto-collapse LISTENING -> IDLE after silence timeout."""
        if self._assistant_state == "LISTENING" and not self._ptt_held:
            self._assistant_state = "IDLE"
            self._audio_level = 0.0
            self._wave.reset()
            self._apply_visual_mode(animate=True)

    def set_ptt_held(self, held: bool) -> None:
        """Track Push-to-Talk hold state so silence timer won't cut off a held key."""
        self._ptt_held = bool(held)
        if self._ptt_held:
            self._silence_timer.stop()
        elif self._assistant_state == "LISTENING":
            self._silence_timer.start()

    # ── Stats worker ─────────────────────────────────────────────────────────
    def _start_stats_thread(self) -> None:
        def _loop():
            try:
                psutil.cpu_percent(interval=None)
            except Exception:
                pass
            while not self._stats_stop.is_set():
                try:
                    cpu = psutil.cpu_percent(interval=None)
                    ram = psutil.virtual_memory().percent
                    self.bridge.update_stats(cpu, ram)
                except Exception:
                    pass
                self._stats_stop.wait(2.0)

        t = threading.Thread(target=_loop, daemon=True, name="island-stats")
        t.start()

    def _style_screen_btn(self) -> None:
        if self._live_screen_active:
            self._screen_btn.setToolTip("Live Screen Capture: ON [F8]")
            self._screen_btn.setStyleSheet(
                "QPushButton {"
                "  color: #22d3ee; background: rgba(34, 211, 238, 0.20);"
                "  border: 1px solid rgba(34, 211, 238, 0.85);"
                "  border-radius: 13px; font-size: 12px;"
                "}"
                "QPushButton:hover { background: rgba(34, 211, 238, 0.30); }"
            )
        else:
            self._screen_btn.setToolTip("Live Screen Capture: OFF [F8]")
            self._screen_btn.setStyleSheet(
                "QPushButton {"
                "  color: #94a3b8; background: rgba(30, 41, 59, 0.60);"
                "  border: 1px solid rgba(148, 163, 184, 0.30);"
                "  border-radius: 13px; font-size: 12px;"
                "}"
                "QPushButton:hover { color: #e2e8f0; border-color: rgba(34, 211, 238, 0.55); }"
            )

    def _style_mute_btn(self) -> None:
        if self._muted:
            self._mute_btn.setText("🔇")
            self._mute_btn.setToolTip("JARVIS Muted — click to Unmute [F4]")
            self._mute_btn.setStyleSheet(
                "QPushButton {"
                "  color: #fca5a5; background: rgba(239, 68, 68, 0.26);"
                "  border: 1px solid rgba(239, 68, 68, 0.85);"
                "  border-radius: 13px; font-size: 12px;"
                "}"
                "QPushButton:hover { background: rgba(239, 68, 68, 0.38); }"
            )
        else:
            self._mute_btn.setText("🎙")
            self._mute_btn.setToolTip("JARVIS Listening — click to Mute [F4]")
            self._mute_btn.setStyleSheet(
                "QPushButton {"
                "  color: #34d399; background: rgba(16, 185, 129, 0.18);"
                "  border: 1px solid rgba(52, 211, 153, 0.65);"
                "  border-radius: 13px; font-size: 12px;"
                "}"
                "QPushButton:hover { background: rgba(16, 185, 129, 0.28); }"
            )

    def _on_live_screen_changed(self, active: bool) -> None:
        self._live_screen_active = bool(active)
        self._style_screen_btn()
        self.update()

    def _on_muted_changed(self, muted: bool) -> None:
        self._muted = bool(muted)
        self._style_mute_btn()
        if self._muted:
            # Strict mute: immediately stop listening/dots & force compact idle
            self._silence_timer.stop()
            self._ptt_held = False
            self._audio_level = 0.0
            self._assistant_state = "IDLE"
            self._wave.reset()
        self._apply_visual_mode(animate=True)

    # ── Bridge slots ─────────────────────────────────────────────────────────
    def _on_state_changed(self, state: str) -> None:
        norm = state.upper()
        if norm in ("READY", "ONLINE"):
            norm = "IDLE"
        if norm == "MUTED":
            self._on_muted_changed(True)
            return
        if norm not in ("IDLE", "LISTENING", "THINKING", "SPEAKING", "SLEEPING"):
            norm = "IDLE"
        # Strict Mute: ignore voice triggers (LISTENING/SPEAKING) & keep pill compact
        if self._muted and norm in ("LISTENING", "SPEAKING"):
            return
        self._assistant_state = norm
        if norm in ("IDLE", "SLEEPING"):
            self._tool_status = ""
            self._silence_timer.stop()
            self._audio_level = 0.0
            self._wave.reset()
        elif norm == "LISTENING":
            if not self._ptt_held:
                self._silence_timer.start()
            else:
                self._silence_timer.stop()
        else:
            # THINKING / SPEAKING are driven by tool/playback completion
            self._silence_timer.stop()
        self._apply_visual_mode(animate=True)

    def _on_audio_level(self, level: float) -> None:
        if self._muted:
            self._audio_level = 0.0
            return
        self._audio_level = level
        # Live VAD: keep silence timer reset while the user is actually speaking
        if self._assistant_state == "LISTENING" and level >= _VAD_AMPLITUDE_THRESHOLD:
            if not self._ptt_held:
                self._silence_timer.start()

    def _on_tool_status(self, text: str) -> None:
        self._tool_status = text
        if text:
            self._tool_pill.setText(text[:28] + ("…" if len(text) > 28 else ""))
        self._apply_visual_mode(animate=True)

    def _on_stats(self, cpu_pct: float, ram_pct: float) -> None:
        self._cpu_pct = cpu_pct
        self._ram_pct = ram_pct
        self._cpu_lbl.setText(f"C {int(round(cpu_pct))}%")
        self._ram_lbl.setText(f"R {int(round(ram_pct))}%")

    # ── Visual state / morphing (priority ordered) ───────────────────────────
    def _has_live_activity(self) -> bool:
        timer_on = self._timer_end_ts > time.monotonic()
        return bool(timer_on or self._progress_pct >= 0 or self._media_title)

    def _live_activity_text(self) -> str:
        if self._progress_pct >= 0:
            lbl = self._progress_label or "Task"
            return f"{lbl} · {self._progress_pct}%"
        if self._timer_end_ts > time.monotonic():
            rem = max(0, int(round(self._timer_end_ts - time.monotonic())))
            mm, ss = divmod(rem, 60)
            return f"{self._timer_label or 'Timer'} · {mm:02d}:{ss:02d}"
        if self._media_title:
            return f"♪ {self._media_title}"
        return ""

    def _effective_mode(self) -> str:
        if self._approval_active:
            return "APPROVAL"
        if self._expanded:
            return "EXPANDED"
        if self._tool_status or self._assistant_state == "THINKING":
            return "THINKING"
        if self._assistant_state in ("LISTENING", "SPEAKING"):
            return "LISTENING"
        if self._clip_suggest_label:
            return "CLIPBOARD"
        if not self._muted and self._has_live_activity():
            return "LIVE_ACTIVITY"
        return "IDLE"

    def _target_size(self) -> tuple[int, int]:
        mode = self._effective_mode()
        if mode == "APPROVAL":
            return SIZE_APPROVAL
        if mode == "EXPANDED":
            return SIZE_EXPANDED
        if mode == "THINKING":
            return SIZE_THINKING
        if mode == "LISTENING":
            return SIZE_LISTENING
        if mode == "CLIPBOARD":
            return SIZE_CLIPBOARD
        if mode == "LIVE_ACTIVITY":
            return SIZE_LIVE_ACTIVITY
        return SIZE_IDLE

    def _apply_visual_mode(self, animate: bool = True) -> None:
        mode = self._effective_mode()
        # Hide optional contextual widgets first for clean state transitions
        self._approve_btn.hide()
        self._deny_btn.hide()
        self._clip_btn.hide()
        self._media_prev_btn.hide()
        self._media_play_btn.hide()
        self._media_next_btn.hide()
        self._close_btn.hide()

        if mode == "APPROVAL":
            self._status_lbl.setText(self._approval_summary or "Approve action?")
            self._status_lbl.show()
            self._tool_pill.hide()
            self._wave.hide()
            self._cmd_input.hide()
            self._screen_btn.hide()
            self._mute_btn.hide()
            self._cpu_lbl.hide()
            self._ram_lbl.hide()
            self._stop_btn.hide()
            self._approve_btn.show()
            self._deny_btn.show()
            self._layout.setContentsMargins(14, 8, 14, 8)
        elif mode == "CLIPBOARD":
            kind_lbl = "OTP" if self._clip_suggest_kind == "otp" else (
                "LINK" if self._clip_suggest_kind == "url" else "ERROR"
            )
            self._status_lbl.setText(f"Copied {kind_lbl}")
            self._status_lbl.show()
            self._tool_pill.hide()
            self._wave.hide()
            self._cmd_input.hide()
            self._screen_btn.hide()
            self._mute_btn.hide()
            self._cpu_lbl.hide()
            self._ram_lbl.hide()
            self._stop_btn.hide()
            self._clip_btn.show()
            self._layout.setContentsMargins(14, 6, 14, 6)
        elif mode == "LIVE_ACTIVITY":
            self._status_lbl.setText(self._live_activity_text())
            self._status_lbl.show()
            self._tool_pill.hide()
            self._wave.setVisible(bool(self._media_title) and self._progress_pct < 0)
            self._cmd_input.hide()
            self._screen_btn.hide()
            self._mute_btn.hide()
            self._cpu_lbl.hide()
            self._ram_lbl.hide()
            self._stop_btn.hide()
            self._layout.setContentsMargins(12, 6, 12, 6)
        elif mode == "IDLE":
            if self._muted:
                label = "JARVIS · Muted"
            elif self._assistant_state == "SLEEPING":
                label = "JARVIS · Sleep"
            else:
                label = "JARVIS · Ready"
            self._status_lbl.setText(label)
            self._status_lbl.show()
            self._tool_pill.hide()
            self._wave.hide()
            self._cmd_input.hide()
            self._screen_btn.hide()
            self._mute_btn.hide()
            self._cpu_lbl.show()
            self._ram_lbl.hide()
            self._stop_btn.hide()
            self._layout.setContentsMargins(12, 6, 12, 6)
        elif mode == "LISTENING":
            label = "SPEAKING..." if self._assistant_state == "SPEAKING" else "LISTENING..."
            self._status_lbl.setText(label)
            self._status_lbl.show()
            self._tool_pill.hide()
            self._wave.show()
            self._cmd_input.hide()
            self._screen_btn.hide()
            self._mute_btn.hide()
            self._cpu_lbl.hide()
            self._ram_lbl.hide()
            self._stop_btn.show()
            self._layout.setContentsMargins(14, 6, 14, 6)
        elif mode == "THINKING":
            self._status_lbl.setText("THINKING")
            self._status_lbl.show()
            if self._tool_status:
                self._tool_pill.show()
            else:
                self._tool_pill.hide()
            self._wave.show()
            self._cmd_input.hide()
            self._screen_btn.hide()
            self._mute_btn.hide()
            self._cpu_lbl.hide()
            self._ram_lbl.hide()
            self._stop_btn.show()
            self._layout.setContentsMargins(14, 6, 14, 6)
        else:  # EXPANDED
            if self._muted:
                self._status_lbl.setText("MUTED")
            elif self._assistant_state == "LISTENING":
                self._status_lbl.setText("LISTENING")
            elif self._assistant_state == "THINKING":
                self._status_lbl.setText("WORKING")
            elif self._assistant_state == "SPEAKING":
                self._status_lbl.setText("SPEAKING")
            else:
                self._status_lbl.setText("JARVIS")
            self._status_lbl.show()
            self._tool_pill.setVisible(bool(self._tool_status))
            self._wave.show()
            self._cmd_input.show()
            self._screen_btn.show()
            self._mute_btn.show()
            if self._media_title:
                self._media_prev_btn.show()
                self._media_play_btn.show()
                self._media_next_btn.show()
            self._cpu_lbl.show()
            self._ram_lbl.show()
            self._stop_btn.show()
            self._close_btn.show()
            self._layout.setContentsMargins(14, 8, 14, 8)

        w, h = self._target_size()
        tgt = target_island_rect(w, h)
        entering_listening = (mode == "LISTENING" and self._prev_mode != "LISTENING")
        self._prev_mode = mode
        if animate and self.isVisible():
            anim = QPropertyAnimation(self, b"geometry")
            if entering_listening:
                # Snappy OutBack spring pop-out (~220ms) when entering Listening pill
                anim.setDuration(220)
                anim.setEasingCurve(QEasingCurve.Type.OutBack)
            else:
                anim.setDuration(240)
                anim.setEasingCurve(QEasingCurve.Type.OutCubic)
            anim.setStartValue(self.geometry())
            anim.setEndValue(tgt)
            self._geo_anim = anim
            anim.start()
        else:
            self.setGeometry(tgt)
        self.update()

    def _tick_visuals(self) -> None:
        self._phase += 0.08
        if self._timer_end_ts > 0.0:
            if time.monotonic() >= self._timer_end_ts:
                self._timer_label = ""
                self._timer_end_ts = 0.0
                self._timer_total_s = 0
                self._apply_visual_mode(animate=True)
            elif self._effective_mode() == "LIVE_ACTIVITY":
                self._status_lbl.setText(self._live_activity_text())
        self._orb.set_visual(self._assistant_state, self._phase, self._audio_level)
        if self._wave.isVisible():
            self._wave.set_level(self._audio_level, self._phase, self._assistant_state)
        self._audio_level *= 0.88
        self.update()

    # ── Command submission ───────────────────────────────────────────────────
    def _submit_command(self) -> None:
        txt = self._cmd_input.text().strip()
        if not txt:
            return
        self._cmd_input.clear()
        self.command_submitted.emit(txt)
        self.collapse()

    # ── Interactions (hover, click, double-click, Esc, outside click) ────────
    def enterEvent(self, event) -> None:
        self._collapse_timer.stop()
        if not self._expanded and self._effective_mode() == "IDLE":
            self.expand(focus_input=False)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        if self._expanded and not self._cmd_input.hasFocus():
            self._collapse_timer.start()
        super().leaveEvent(event)

    def _maybe_collapse_on_leave(self) -> None:
        if self._expanded and not self.underMouse() and not self._cmd_input.hasFocus():
            self.collapse()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            if not self._expanded:
                self.expand(focus_input=True)
            else:
                self.activateWindow()
                self._cmd_input.setFocus()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.restore_dashboard_requested.emit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.collapse()
            event.accept()
            return
        super().keyPressEvent(event)

    def eventFilter(self, obj, event) -> bool:
        etype = event.type()
        if obj is self._cmd_input and etype == QEvent.Type.KeyPress:
            if event.key() == Qt.Key.Key_Escape:
                self.collapse()
                return True
        elif etype == QEvent.Type.MouseButtonPress and self._expanded and self.isVisible():
            try:
                gpos = event.globalPosition().toPoint()
                if not self.geometry().contains(gpos):
                    self.collapse()
            except Exception:
                pass
        return super().eventFilter(obj, event)

    # ── Drag & drop file forwarding ──────────────────────────────────────────
    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            self._drag_hover = True
            self.update()
            event.acceptProposedAction()
            return
        event.ignore()

    def dragLeaveEvent(self, _event) -> None:
        self._drag_hover = False
        self.update()

    def dropEvent(self, event: QDropEvent) -> None:
        self._drag_hover = False
        self.update()
        urls = event.mimeData().urls()
        if urls:
            local = urls[0].toLocalFile()
            if local and Path(local).exists():
                self.file_dropped.emit(local)
                event.acceptProposedAction()
                return
        event.ignore()

    # ── Glassmorphic pill painting ───────────────────────────────────────────
    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        rect = QRectF(_PAD, _PAD, self.width() - _PAD * 2, self.height() - _PAD * 2)
        radius = rect.height() / 2.0

        path = QPainterPath()
        path.addRoundedRect(rect, radius, radius)

        # State-reactive border & glow color
        if self._drag_hover:
            accent = _GREEN
        elif self._muted:
            accent = _RED
        elif self._assistant_state == "THINKING" or self._tool_status:
            accent = _AMBER
        elif self._assistant_state == "SPEAKING":
            accent = _GREEN
        elif self._assistant_state == "SLEEPING":
            accent = _SLATE
        else:
            accent = _CYAN

        # Outer subtle halo (keeps glow inside _PAD margin so zero clipping)
        for i, alpha in ((3, 28), (2, 46), (1, 70)):
            glow_pen = QPen(QColor(accent.red(), accent.green(), accent.blue(), alpha), i * 1.6)
            p.setPen(glow_pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(path)

        # Translucent frosted #0f172a gradient body
        grad = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        grad.setColorAt(0.0, QColor(_BG_RGB[0] + 10, _BG_RGB[1] + 12, _BG_RGB[2] + 18, 232))
        grad.setColorAt(1.0, QColor(_BG_RGB[0], _BG_RGB[1], _BG_RGB[2], 218))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(grad))
        p.drawPath(path)

        # Crisp top sheen highlight
        sheen = QLinearGradient(rect.topLeft(), rect.center())
        sheen.setColorAt(0.0, QColor(255, 255, 255, 26))
        sheen.setColorAt(1.0, QColor(255, 255, 255, 0))
        p.setBrush(QBrush(sheen))
        p.drawPath(path)

        # Glowing border ring
        b_col = QColor(accent)
        b_col.setAlpha(185 if self._expanded else 135)
        p.setPen(QPen(b_col, 1.35))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)


# ── Snapshot Morph Ghost (true shrink/expand without QMainWindow min-size clamp)
class MorphGhost(QWidget):
    """Frameless translucent overlay that smoothly morphs a dashboard pixmap
    directly between its full geometry and the top-center Dynamic Island rect."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self._pixmap = None
        self._corner_radius = 10.0
        self._group: QParallelAnimationGroup | None = None

    def set_snapshot(self, pixmap) -> None:
        self._pixmap = pixmap

    def animate_morph(
        self,
        start_geo: QRect,
        end_geo: QRect,
        start_opacity: float,
        end_opacity: float,
        duration_ms: int,
        easing: QEasingCurve.Type,
        on_finished=None,
    ) -> None:
        self.setGeometry(start_geo)
        self.setWindowOpacity(start_opacity)
        self.show()
        self.raise_()

        grp = QParallelAnimationGroup(self)
        ga = QPropertyAnimation(self, b"geometry")
        ga.setDuration(duration_ms)
        ga.setStartValue(start_geo)
        ga.setEndValue(end_geo)
        ga.setEasingCurve(easing)

        oa = QPropertyAnimation(self, b"windowOpacity")
        oa.setDuration(duration_ms)
        oa.setStartValue(start_opacity)
        oa.setEndValue(end_opacity)
        oa.setEasingCurve(easing)

        grp.addAnimation(ga)
        grp.addAnimation(oa)

        def _done():
            self.hide()
            self._pixmap = None
            if callable(on_finished):
                on_finished()

        grp.finished.connect(_done)
        self._group = grp
        grp.start()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

        rect = QRectF(0, 0, self.width(), self.height())
        # Smoothly round corners as the snapshot shrinks toward pill height
        t = max(0.0, min(1.0, (240.0 - rect.height()) / 190.0))
        radius = 8.0 + t * (rect.height() / 2.0 - 8.0)

        path = QPainterPath()
        path.addRoundedRect(rect, radius, radius)
        p.setClipPath(path)

        if self._pixmap is not None and not self._pixmap.isNull():
            p.drawPixmap(rect.toRect(), self._pixmap)
        else:
            p.fillPath(path, QColor(15, 23, 42, 235))

        p.setClipping(False)
        border = QColor(_CYAN)
        border.setAlpha(int(90 + t * 110))
        p.setPen(QPen(border, 1.4))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)
