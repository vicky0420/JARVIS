"""Clean 60 FPS Additive Glowing Blue Particle Morph Engine (PyQt6).

Zero-delay architecture:
  - ~600 fine glowing blue sparks (#00E5FF, #38BDF8, #2563EB) via CompositionMode_Plus.
  - 650ms open wave (top-left -> bottom-right) with NO hold timers.
  - Reveals the target window immediately at progress >= 1.0, then cross-fades out over 100ms.
  - 600ms close wave (bottom-right -> top-left) dynamically reading frameGeometry().
  - Single FIXED_RIGHT_RECT formula cleanly below the Dynamic Island.
  - Strict spawn clamped to island_global_rect.center() — zero (0, 0) ghost sparks.
"""

from __future__ import annotations

import math
import random
import time
from dataclasses import dataclass
from typing import Callable

from PyQt6.QtCore import QObject, QPoint, QRect, QRectF, QThread, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QImage, QPainter, QPixmap, QRadialGradient
from PyQt6.QtWidgets import QApplication, QWidget

_FRAME_MS = 16
_OPEN_MS = 650.0
_CLOSE_MS = 600.0
_FADE_MS = 100.0


def _ease_out_cubic(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return 1.0 - (1.0 - t) ** 3


def _ease_in_out_cubic(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return 4.0 * t * t * t if t < 0.5 else 1.0 - ((-2.0 * t + 2.0) ** 3) / 2.0


def _bezier(p0: float, p1: float, p2: float, t: float) -> float:
    inv = 1.0 - t
    return inv * inv * p0 + 2.0 * inv * t * p1 + t * t * p2


def _lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def get_fixed_right_rect(
    island_widget: QWidget | None = None,
    island_global_rect: QRect | None = None,
) -> QRect:
    """Single source of truth for right-side mobile launch rect below the Dynamic Island."""
    scr = (
        (island_widget.screen() if island_widget is not None else None)
        or QApplication.primaryScreen()
    )
    avail = scr.availableGeometry() if scr is not None else QRect(0, 0, 1920, 1040)
    if island_global_rect is None and island_widget is not None:
        island_global_rect = QRect(island_widget.mapToGlobal(QPoint(0, 0)), island_widget.size())
    ib = island_global_rect.bottom() if (island_global_rect is not None and not island_global_rect.isNull()) else 60
    win_w = 380
    top_y = max(78, ib + 18)
    win_h = min(760, max(420, avail.bottom() - top_y - 20))
    x = avail.right() - win_w - 28 + 1
    return QRect(x, top_y, win_w, win_h)


def _build_sprites() -> list[QPixmap]:
    palettes = (
        (QColor(224, 247, 250, 255), QColor(0, 229, 255, 220), QColor(0, 229, 255, 0)),    # #00E5FF
        (QColor(240, 249, 255, 255), QColor(56, 189, 248, 212), QColor(14, 165, 233, 0)),  # #38BDF8
        (QColor(186, 230, 253, 240), QColor(37, 99, 235, 200), QColor(37, 99, 235, 0)),    # #2563EB
    )
    out: list[QPixmap] = []
    size = 44
    half = size / 2.0
    for core, mid, outer in palettes:
        img = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
        img.fill(Qt.GlobalColor.transparent)
        p = QPainter(img)
        g = QRadialGradient(half, half, half)
        g.setColorAt(0.0, core)
        g.setColorAt(0.28, mid)
        g.setColorAt(1.0, outer)
        p.fillRect(0, 0, size, size, g)
        p.end()
        out.append(QPixmap.fromImage(img))
    return out


def _sample_perimeter(x: float, y: float, w: float, h: float, r: float, t: float) -> tuple[float, float]:
    r = min(r, w / 2.0, h / 2.0)
    sw = max(0.0, w - 2.0 * r)
    sh = max(0.0, h - 2.0 * r)
    al = 0.5 * math.pi * r
    total = 2.0 * sw + 2.0 * sh + 4.0 * al
    if total <= 0.0:
        return x, y
    d = (t % 1.0) * total
    if d < sw:
        return x + r + d, y
    d -= sw
    if d < al:
        a = -math.pi / 2.0 + (d / al) * (math.pi / 2.0)
        return x + w - r + math.cos(a) * r, y + r + math.sin(a) * r
    d -= al
    if d < sh:
        return x + w, y + r + d
    d -= sh
    if d < al:
        a = (d / al) * (math.pi / 2.0)
        return x + w - r + math.cos(a) * r, y + h - r + math.sin(a) * r
    d -= al
    if d < sw:
        return x + w - r - d, y + h
    d -= sw
    if d < al:
        a = math.pi / 2.0 + (d / al) * (math.pi / 2.0)
        return x + r + math.cos(a) * r, y + h - r + math.sin(a) * r
    d -= al
    if d < sh:
        return x, y + h - r - d
    d -= sh
    a = math.pi + (d / al) * (math.pi / 2.0)
    return x + r + math.cos(a) * r, y + r + math.sin(a) * r


@dataclass
class _Spark:
    sprite_idx: int
    base_r: float
    sx: float
    sy: float
    cx: float
    cy: float
    tx: float
    ty: float
    px: float
    py: float
    stagger: float
    phase: float
    peak_a: float


def _generate_sparks(bounds: QRect, island: QRect, mode: str) -> list[_Spark]:
    bx, by = float(bounds.x()), float(bounds.y())
    bw, bh = float(max(1, bounds.width())), float(max(1, bounds.height()))
    icx, icy = float(island.center().x()), float(island.center().y())
    iw, ih = float(max(24, island.width())), float(max(18, island.height()))

    rng = random.Random()
    sparks: list[_Spark] = []

    def _add(tx: float, ty: float, accent: bool) -> None:
        if tx <= 0.5 and ty <= 0.5:
            return
        nx, ny = (tx - bx) / bw, (ty - by) / bh
        # Strictly spawn inside Dynamic Island center — zero (0, 0) ghost sparks
        sx = icx + (rng.random() - 0.5) * (iw * 0.68)
        sy = icy + (rng.random() - 0.5) * (ih * 0.50)
        mx, my = (sx + tx) * 0.5, (sy + ty) * 0.5
        perp = math.atan2(ty - sy, tx - sx) + (1.15 if rng.random() > 0.45 else -1.15)
        dist = 50.0 + rng.random() * 140.0
        diag = (nx + ny) * 0.5
        stagger = (diag if mode == "OPEN" else (1.0 - diag)) * 0.28 + rng.random() * 0.05
        pa = math.atan2(ty - (by + bh * 0.5), tx - (bx + bw * 0.5)) + (rng.random() - 0.5) * 1.0
        pd = 26.0 + rng.random() * 54.0
        sparks.append(
            _Spark(
                sprite_idx=(0 if rng.random() < 0.72 else 1) if accent else (1 if rng.random() < 0.45 else 2),
                base_r=(2.6 + rng.random() * 2.0) if accent else (2.0 + rng.random() * 2.2),
                sx=sx, sy=sy,
                cx=mx + math.cos(perp) * dist,
                cy=my + math.sin(perp) * dist,
                tx=tx, ty=ty,
                px=tx + math.cos(pa) * pd,
                py=ty + math.sin(pa) * pd,
                stagger=stagger,
                phase=rng.random() * math.tau,
                peak_a=(0.80 + rng.random() * 0.18) if accent else (0.55 + rng.random() * 0.32),
            )
        )

    # 300 border sparks + 12x25 (300) interior weave = 600 additive blue particles
    for i in range(300):
        px, py = _sample_perimeter(bx, by, bw, bh, 20.0, i / 300.0)
        _add(px + (rng.random() - 0.5) * 2.0, py + (rng.random() - 0.5) * 2.0, True)

    cols, rows = 12, 25
    step_x = max(1.0, (bw - 24.0) / (cols - 1))
    step_y = max(1.0, (bh - 24.0) / (rows - 1))
    for r in range(rows):
        for c in range(cols):
            _add(
                bx + 12.0 + c * step_x + (rng.random() - 0.5) * 2.8,
                by + 12.0 + r * step_y + (rng.random() - 0.5) * 2.8,
                r == 1,
            )
    return sparks


class _Dispatcher(QObject):
    run_sig = pyqtSignal(object)

    def __init__(self):
        super().__init__()
        self.run_sig.connect(lambda fn: fn())


class ParticleMorphOverlay(QWidget):
    """Full-screen transparent click-through 60 FPS glowing blue particle overlay."""

    def __init__(self):
        super().__init__()
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

        self._sprites = _build_sprites()
        self._sparks: list[_Spark] = []
        self._mode = "OPEN"
        self._elapsed = 0.0
        self._duration = _OPEN_MS
        self._t0 = 0.0
        self._fading = False
        self._fade_elapsed = 0.0
        self._fade_t0 = 0.0
        self._on_done: Callable[[], None] | None = None

        self._timer = QTimer(self)
        self._timer.setInterval(_FRAME_MS)
        self._timer.timeout.connect(self._tick)

    def _safe_island(self, r: QRect | None, scr_geo: QRect) -> QRect:
        if r is not None and not r.isNull() and r.width() > 0 and r.height() > 0:
            return r
        return QRect(scr_geo.x() + scr_geo.width() // 2 - 110, scr_geo.y() + 12, 220, 42)

    def _fit_screen(self, scr=None) -> QRect:
        s = scr or QApplication.primaryScreen()
        geo = s.geometry() if s is not None else QRect(0, 0, 1920, 1080)
        self.setGeometry(geo)
        return geo

    def animate_open(
        self,
        island_rect: QRect | None,
        target_rect: QRect,
        on_complete: Callable[[], None] | None = None,
        screen=None,
    ) -> None:
        self._timer.stop()
        done_once = [False]

        def _finish():
            if done_once[0]:
                return
            done_once[0] = True
            if callable(on_complete):
                on_complete()
            self._fading = True
            self._fade_elapsed = 0.0
            self._fade_t0 = time.monotonic()

        try:
            sg = self._fit_screen(screen)
            origin = sg.topLeft()
            local_target = target_rect.translated(-origin)
            local_island = self._safe_island(island_rect, sg).translated(-origin)
            self._mode = "OPEN"
            self._fading = False
            self._fade_elapsed = 0.0
            self._elapsed = 0.0
            self._t0 = time.monotonic()
            self._duration = _OPEN_MS
            self._on_done = _finish
            self._sparks = _generate_sparks(local_target, local_island, "OPEN")
            self.show()
            self.raise_()
            self._timer.start()
        except Exception:
            _finish()

    def animate_close(
        self,
        source_rect: QRect,
        island_rect: QRect | None,
        on_complete: Callable[[], None] | None = None,
        screen=None,
    ) -> None:
        self._timer.stop()
        done_once = [False]

        def _finish():
            if done_once[0]:
                return
            done_once[0] = True
            self._timer.stop()
            self._clear_and_hide()
            if callable(on_complete):
                on_complete()

        try:
            sg = self._fit_screen(screen)
            origin = sg.topLeft()
            local_source = source_rect.translated(-origin)
            local_island = self._safe_island(island_rect, sg).translated(-origin)
            self._mode = "CLOSE"
            self._fading = False
            self._elapsed = 0.0
            self._t0 = time.monotonic()
            self._duration = _CLOSE_MS
            self._on_done = _finish
            self._sparks = _generate_sparks(local_source, local_island, "CLOSE")
            self.show()
            self.raise_()
            self._timer.start()
        except Exception:
            _finish()

    def _clear_and_hide(self) -> None:
        self._fading = False
        self._fade_elapsed = 0.0
        self._sparks.clear()
        self.hide()

    def _tick(self) -> None:
        now = time.monotonic()
        if self._fading:
            self._fade_elapsed = (now - self._fade_t0) * 1000.0
            if self._fade_elapsed >= _FADE_MS:
                self._timer.stop()
                self._clear_and_hide()
                return
            self.update()
            return

        self._elapsed = (now - self._t0) * 1000.0
        if self._elapsed >= self._duration:
            cb = self._on_done
            self._on_done = None
            if callable(cb):
                cb()
                if not self._fading:
                    self._timer.stop()
                    self._clear_and_hide()
            else:
                self._timer.stop()
                self._clear_and_hide()
            return
        self.update()

    def paintEvent(self, _event) -> None:
        if not self._sparks:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)

        fade = max(0.0, 1.0 - self._fade_elapsed / _FADE_MS) if self._fading else 1.0
        norm_t = 1.0 if self._fading else min(1.0, self._elapsed / max(1.0, self._duration))
        now_s = self._elapsed * 0.001

        for sp in self._sparks:
            span = max(0.15, 1.0 - sp.stagger)
            lt = max(0.0, min(1.0, (norm_t - sp.stagger) / span))
            if self._mode == "OPEN" or self._fading:
                e = _ease_out_cubic(lt)
                curl = math.sin(lt * math.pi) * 14.0 * math.sin(sp.phase + now_s * 10.0)
                x = _bezier(sp.sx, sp.cx + curl, sp.tx, e)
                y = _bezier(sp.sy, sp.cy + curl * 0.6, sp.ty, e)
                r = sp.base_r * (1.0 + math.sin(lt * math.pi) * 0.35)
                a = min(1.0, lt * 3.2) * sp.peak_a * fade
            else:
                if lt < 0.24:
                    pt = _ease_out_cubic(lt / 0.24)
                    x, y = _lerp(sp.tx, sp.px, pt), _lerp(sp.ty, sp.py, pt)
                    r = sp.base_r * (1.0 + pt * 0.25)
                    a = sp.peak_a
                else:
                    ft = _ease_in_out_cubic((lt - 0.24) / 0.76)
                    curl = math.sin(ft * math.pi) * 15.0 * math.cos(sp.phase + now_s * 11.0)
                    x = _bezier(sp.px, sp.cx + curl, sp.sx, ft)
                    y = _bezier(sp.py, sp.cy + curl * 0.6, sp.sy, ft)
                    r = _lerp(sp.base_r * 1.25, 0.8, ft)
                    a = (_lerp(1.0, 0.0, (ft - 0.8) / 0.2) if ft > 0.8 else 1.0) * sp.peak_a

            if a <= 0.01:
                continue
            spr = self._sprites[sp.sprite_idx]
            d = r * 5.0
            p.setOpacity(min(1.0, a))
            p.drawPixmap(QRectF(x - d * 0.5, y - d * 0.5, d, d), spr, QRectF(spr.rect()))


_overlay: ParticleMorphOverlay | None = None
_dispatcher: _Dispatcher | None = None


def get_particle_overlay() -> ParticleMorphOverlay:
    global _overlay
    if _overlay is None:
        _overlay = ParticleMorphOverlay()
    return _overlay


def _run_on_gui(fn: Callable[[], None]) -> None:
    global _dispatcher
    app = QApplication.instance()
    if app is not None and app.thread() == QThread.currentThread():
        fn()
        return
    if _dispatcher is None:
        _dispatcher = _Dispatcher()
    _dispatcher.run_sig.emit(fn)


def morph_window_open(
    window: QWidget,
    island_rect: QRect | None,
    target_rect: QRect,
    on_complete: Callable[[], None] | None = None,
) -> None:
    """Thread-safe zero-delay open morph: reveals window strictly at progress >= 1.0."""
    def _go():
        done_once = [False]

        def _done():
            if done_once[0]:
                return
            done_once[0] = True
            window.setGeometry(target_rect)
            window.setWindowOpacity(1.0)
            window.show()
            window.raise_()
            window.activateWindow()
            QTimer.singleShot(0, lambda: window.setGeometry(target_rect))
            if callable(on_complete):
                on_complete()

        get_particle_overlay().animate_open(island_rect, target_rect, _done)

    _run_on_gui(_go)


def morph_window_close(
    window: QWidget,
    island_rect: QRect | None,
    on_complete: Callable[[], None] | None = None,
) -> None:
    """Thread-safe zero-delay close morph reading live frameGeometry() dynamically."""
    def _go():
        src = QRect(window.frameGeometry())
        window.hide()
        get_particle_overlay().animate_close(src, island_rect, on_complete)

    _run_on_gui(_go)
