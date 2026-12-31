"""2-Step Post-Login Setup Wizard for J.A.R.V.I.S Desktop.

Step 1: Enter & live-verify the Google Gemini API key via
        GET https://generativelanguage.googleapis.com/v1beta/models?key=<API_KEY>
        Saves immediately to %APPDATA%\\JARVIS\\config\\api_keys.json on HTTP 200.
Step 2: Display live QR Pairing Code + Tailscale IP / Pairing Code for
        J.A.R.V.I.S Mobile, with "Continue to Dashboard" and "Do It Later".
"""

from __future__ import annotations

import json
import os
import platform
import socket
import threading
import urllib.error
import urllib.parse
import urllib.request
from io import BytesIO
from typing import Any, Callable

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QIcon, QPixmap
from PyQt6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from pathlib import Path

from core.paths import atomic_write_json, resource_path, user_config_path, user_state_path


def _active_api_file() -> Path:
    return user_config_path()


def _load_cfg() -> dict[str, Any]:
    try:
        p = _active_api_file()
        if p.exists():
            data = json.loads(p.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
    except Exception:
        pass
    return {}


def _save_cfg(updates: dict[str, Any]) -> None:
    p = _active_api_file()
    data = _load_cfg()
    data.update(updates)
    atomic_write_json(p, data, indent=4)


def _current_uid_key() -> str:
    try:
        from core.auth_manager import auth_manager
        u = auth_manager.get_current_user() or {}
        uid = str(u.get("user_id") or u.get("id") or "").strip()
        if uid:
            return uid
    except Exception:
        pass
    return "__default__"


def read_user_state(user_id: str | None = None) -> dict[str, Any]:
    """Read onboarding/state flags from canonical ``%APPDATA%\\JARVIS\\config\\user_state.json``."""
    p = user_state_path()
    uid = (user_id or "").strip() or _current_uid_key()
    all_state: dict[str, Any] = {}
    try:
        if p.exists():
            raw = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                all_state = raw
    except Exception:
        all_state = {}
    users = all_state.get("users")
    if isinstance(users, dict) and isinstance(users.get(uid), dict):
        return dict(users[uid])
    # Legacy fallback: read onboarding_complete from per-user api_keys.json if not yet migrated
    legacy = _load_cfg()
    if "onboarding_complete" in legacy:
        return {"onboarding_complete": bool(legacy.get("onboarding_complete", False))}
    return {}


def write_user_state(updates: dict[str, Any], user_id: str | None = None) -> None:
    """Atomically write onboarding/state flags to ``user_state.json``."""
    p = user_state_path()
    uid = (user_id or "").strip() or _current_uid_key()
    all_state: dict[str, Any] = {}
    try:
        if p.exists():
            raw = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                all_state = raw
    except Exception:
        all_state = {}
    users = all_state.get("users")
    if not isinstance(users, dict):
        users = {}
    cur = users.get(uid)
    cur = dict(cur) if isinstance(cur, dict) else {}
    cur.update(updates)
    users[uid] = cur
    all_state["users"] = users
    atomic_write_json(p, all_state, indent=2)


def _detect_tailscale_ip() -> str:
    """Auto-detect this PC's live Tailscale IPv4 address without requiring admin rights."""
    # 1. Read interface addresses directly via psutil (instant, no admin pipe needed)
    try:
        import ipaddress
        import psutil  # type: ignore
        cgnat = ipaddress.ip_network("100.64.0.0/10")
        for addrs in psutil.net_if_addrs().values():
            for addr in addrs:
                if addr.family == socket.AF_INET:
                    ip_str = addr.address
                    try:
                        if ipaddress.ip_address(ip_str) in cgnat:
                            return ip_str
                    except ValueError:
                        pass
    except Exception:
        pass

    # 2. Fallback to tailscale CLI if available and accessible
    import shutil, subprocess
    candidates = [shutil.which("tailscale"), r"C:\Program Files\Tailscale\tailscale.exe"]
    kw = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)} if os.name == "nt" else {}
    for exe in candidates:
        if not exe or not os.path.exists(exe):
            continue
        try:
            r = subprocess.run([exe, "ip", "-4"], capture_output=True, text=True, timeout=4, **kw)
            if r.returncode == 0:
                lines = (r.stdout or "").strip().splitlines()
                if lines and lines[0].strip():
                    return lines[0].strip()
        except Exception:
            pass
    return ""


def _detect_local_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.168.1.1", 80))
            return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"


def resolve_startup_screen(auth_mgr: Any = None) -> str:
    """Deterministic startup state-machine gate.

    Returns one of:
      - ``"login"``          — Supabase auth configured and no valid session
      - ``"wizard_api_key"`` — Gemini API key missing or unverified
      - ``"wizard_pairing"`` — Onboarding/mobile pairing not yet completed
      - ``"dashboard"``      — Steps 1–3 all satisfied
    """
    if auth_mgr is None:
        try:
            from core.auth_manager import auth_manager as auth_mgr
        except Exception:
            auth_mgr = None

    uid = None
    if auth_mgr is not None and auth_mgr.is_configured():
        if not auth_mgr.has_valid_session():
            return "login"
        u = auth_mgr.get_current_user() or {}
        uid = str(u.get("user_id") or u.get("id") or "").strip() or None

    cfg = _load_cfg()
    key = str(cfg.get("gemini_api_key") or "").strip()
    verified = cfg.get("gemini_api_key_verified")
    # Treat pre-v1.0.1 saved keys (where the flag wasn't stored yet) as verified only if non-empty
    if not key or verified is False:
        return "wizard_api_key"

    state = read_user_state(user_id=uid)
    if not bool(state.get("onboarding_complete", False)):
        return "wizard_pairing"

    return "dashboard"


def needs_setup_wizard() -> bool:
    """Return True if Gemini API key is missing/unverified OR onboarding isn't complete."""
    cfg = _load_cfg()
    key = str(cfg.get("gemini_api_key") or "").strip()
    if not key or cfg.get("gemini_api_key_verified") is False:
        return True
    state = read_user_state()
    return not bool(state.get("onboarding_complete", False))


class SetupWizard(QDialog):
    _verify_ok_sig = pyqtSignal(str)
    _verify_err_sig = pyqtSignal(str)

    def __init__(
        self,
        parent: QWidget | None = None,
        remote_key_provider: Callable[[], Any] | None = None,
        mobile_status_provider: Callable[[], dict[str, Any]] | None = None,
        start_step: int = 0,
    ):
        super().__init__(parent)
        self._remote_key_provider = remote_key_provider
        self._mobile_status_provider = mobile_status_provider
        self._start_step = 1 if start_step == 1 else 0
        self._verified_key = ""
        self._verifying = False
        self._auto_finished = False

        self.setWindowTitle("J.A.R.V.I.S — Setup Wizard")
        ico = resource_path("assets", "jarvis.ico")
        if ico.exists():
            self.setWindowIcon(QIcon(str(ico)))
        self.setFixedWidth(480)
        self.setMinimumHeight(520)
        self.setStyleSheet("""
            QDialog {
                background-color: #050a14;
                color: #e2e8f0;
                font-family: 'Segoe UI', Consolas, sans-serif;
            }
            QLabel#step {
                color: #38bdf8;
                font-size: 10px;
                font-weight: 700;
                letter-spacing: 2px;
            }
            QLabel#title {
                color: #00e5ff;
                font-size: 19px;
                font-weight: 700;
                letter-spacing: 2.5px;
            }
            QLabel#desc {
                color: #94a3b8;
                font-size: 12px;
            }
            QLineEdit {
                background-color: #0b1424;
                border: 1px solid #1e3a5f;
                border-radius: 6px;
                padding: 10px 12px;
                color: #f1f5f9;
                font-size: 12px;
            }
            QLineEdit:focus {
                border: 1px solid #00e5ff;
            }
            QPushButton#primaryBtn {
                background-color: #00b8d4;
                border: none;
                border-radius: 6px;
                padding: 11px;
                color: #020617;
                font-size: 12px;
                font-weight: 700;
                letter-spacing: 1px;
            }
            QPushButton#primaryBtn:hover { background-color: #00e5ff; }
            QPushButton#primaryBtn:disabled { background-color: #1e3a5f; color: #64748b; }
            QPushButton#secondaryBtn {
                background-color: #0b1424;
                border: 1px solid #334155;
                border-radius: 6px;
                padding: 10px;
                color: #cbd5e1;
                font-size: 12px;
                font-weight: 600;
            }
            QPushButton#secondaryBtn:hover { border-color: #00b8d4; color: #e0f2fe; }
        """)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(32, 26, 32, 26)
        outer.setSpacing(10)

        # Shared header logo
        logo_lbl = QLabel()
        logo_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        png = resource_path("assets", "jarvis.png")
        if png.exists():
            px = QPixmap(str(png)).scaled(
                64, 64,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            logo_lbl.setPixmap(px)
        outer.addWidget(logo_lbl)

        self._stack = QStackedWidget()
        self._stack.addWidget(self._build_step1_api_key())
        self._stack.addWidget(self._build_step2_mobile())
        outer.addWidget(self._stack, 1)

        self._verify_ok_sig.connect(self._on_verify_ok)
        self._verify_err_sig.connect(self._on_verify_err)

        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(1200)
        self._poll_timer.timeout.connect(self._poll_mobile_status)

        if self._start_step == 1:
            self._go_to_step2()
        else:
            self._key_in.clear()
            self._stack.setCurrentIndex(0)

    # ── Step 1: Gemini API Key ───────────────────────────────────────────────

    def _build_step1_api_key(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 6, 0, 0)
        lay.setSpacing(12)

        step = QLabel("STEP 1 OF 2")
        step.setObjectName("step")
        step.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(step)

        title = QLabel("GEMINI API KEY")
        title.setObjectName("title")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(title)

        from pathlib import Path  # ensure Path type annotation resolves
        desc = QLabel(
            "Paste your free Google Gemini API key from aistudio.google.com/apikey. "
            "It is saved privately for your account on this PC."
        )
        desc.setObjectName("desc")
        desc.setAlignment(Qt.AlignmentFlag.AlignCenter)
        desc.setWordWrap(True)
        lay.addWidget(desc)

        lay.addSpacing(4)

        self._key_in = QLineEdit()
        self._key_in.setPlaceholderText("AIzaSy...")
        self._key_in.setEchoMode(QLineEdit.EchoMode.Password)
        self._key_in.returnPressed.connect(self._start_verify)
        lay.addWidget(self._key_in)

        self._err_lbl = QLabel("")
        self._err_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._err_lbl.setWordWrap(True)
        self._err_lbl.setMinimumHeight(22)
        self._err_lbl.setStyleSheet("color: #f87171; font-size: 11px; font-weight: 600;")
        lay.addWidget(self._err_lbl)

        self._verify_btn = QPushButton("VERIFY & CONTINUE")
        self._verify_btn.setObjectName("primaryBtn")
        self._verify_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._verify_btn.clicked.connect(self._start_verify)
        lay.addWidget(self._verify_btn)

        lay.addStretch()
        return w

    def _start_verify(self) -> None:
        if self._verifying:
            return
        key = self._key_in.text().strip()
        if not key:
            self._on_verify_err("Please enter your Gemini API key.")
            return

        self._verifying = True
        self._verify_btn.setEnabled(False)
        self._verify_btn.setText("VERIFYING...")
        self._key_in.setStyleSheet("")
        self._err_lbl.setStyleSheet("color: #38bdf8; font-size: 11px;")
        self._err_lbl.setText("Verifying key with Google Gemini API...")

        def _worker():
            url = f"https://generativelanguage.googleapis.com/v1beta/models?key={urllib.parse.quote(key, safe='')}"
            req = urllib.request.Request(url, method="GET")
            try:
                with urllib.request.urlopen(req, timeout=10.0) as resp:
                    if resp.status == 200:
                        self._verify_ok_sig.emit(key)
                    else:
                        self._verify_err_sig.emit("Invalid Gemini API key — please check and try again.")
            except urllib.error.HTTPError:
                self._verify_err_sig.emit("Invalid Gemini API key — please check and try again.")
            except Exception:
                self._verify_err_sig.emit("Invalid Gemini API key or network error — please check and try again.")

        threading.Thread(target=_worker, daemon=True).start()

    def _on_verify_ok(self, key: str) -> None:
        self._verifying = False
        self._verified_key = key
        os_name = platform.system().lower()
        _save_cfg({"gemini_api_key": key, "gemini_api_key_verified": True, "os_system": os_name})
        os.environ["GEMINI_API_KEY"] = key

        self._key_in.setStyleSheet("border: 1px solid #34d399;")
        self._err_lbl.setStyleSheet("color: #34d399; font-size: 11px; font-weight: 700;")
        self._err_lbl.setText("API Key Verified ✓")
        self._verify_btn.setText("VERIFIED ✓")

        QTimer.singleShot(550, self._go_to_step2)

    def _on_verify_err(self, msg: str) -> None:
        self._verifying = False
        self._verify_btn.setEnabled(True)
        self._verify_btn.setText("VERIFY & CONTINUE")
        self._key_in.setStyleSheet("border: 1px solid #f87171;")
        self._err_lbl.setStyleSheet("color: #f87171; font-size: 11px; font-weight: 600;")
        self._err_lbl.setText(msg)

    def _go_to_step2(self) -> None:
        self._stack.setCurrentIndex(1)
        self._refresh_mobile_info()
        self._poll_timer.start()

    # ── Step 2: Connect Mobile Phone ─────────────────────────────────────────

    def _build_step2_mobile(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 6, 0, 0)
        lay.setSpacing(10)

        step = QLabel("STEP 2 OF 2")
        step.setObjectName("step")
        step.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(step)

        title = QLabel("CONNECT YOUR MOBILE")
        title.setObjectName("title")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(title)

        desc = QLabel("Scan this QR code in J.A.R.V.I.S Mobile → Device Pairing, or skip for now.")
        desc.setObjectName("desc")
        desc.setAlignment(Qt.AlignmentFlag.AlignCenter)
        desc.setWordWrap(True)
        lay.addWidget(desc)

        qr_row = QHBoxLayout()
        qr_row.addStretch()
        self._qr_lbl = QLabel("Loading QR...")
        self._qr_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._qr_lbl.setFixedSize(168, 168)
        self._qr_lbl.setStyleSheet("background: #ffffff; color: #0f172a; border-radius: 10px; padding: 4px; font-size: 10px;")
        qr_row.addWidget(self._qr_lbl)
        qr_row.addStretch()
        lay.addLayout(qr_row)

        self._info_lbl = QLabel("")
        self._info_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._info_lbl.setWordWrap(True)
        self._info_lbl.setStyleSheet("color: #cbd5e1; font-family: Consolas; font-size: 11px;")
        lay.addWidget(self._info_lbl)

        # Copy Tailscale / PC IP button
        copy_row = QHBoxLayout()
        copy_row.addStretch()
        self._copy_ip_btn = QPushButton("Copy IP")
        self._copy_ip_btn.setObjectName("secondaryBtn")
        self._copy_ip_btn.setFixedHeight(28)
        self._copy_ip_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._copy_ip_btn.clicked.connect(self._copy_ip)
        copy_row.addWidget(self._copy_ip_btn)
        copy_row.addStretch()
        lay.addLayout(copy_row)

        self._mob_status_lbl = QLabel("● Waiting for mobile connection (optional)")
        self._mob_status_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._mob_status_lbl.setStyleSheet("color: #f59e0b; font-size: 11px; font-weight: 600;")
        lay.addWidget(self._mob_status_lbl)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        later_btn = QPushButton("Do It Later")
        later_btn.setObjectName("secondaryBtn")
        later_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        later_btn.clicked.connect(self._finish_wizard)

        cont_btn = QPushButton("Continue to Dashboard")
        cont_btn.setObjectName("primaryBtn")
        cont_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        cont_btn.clicked.connect(self._finish_wizard)

        btn_row.addWidget(later_btn, 1)
        btn_row.addWidget(cont_btn, 2)
        lay.addLayout(btn_row)
        return w

    def _copy_ip(self) -> None:
        from PyQt6.QtWidgets import QApplication
        ip = getattr(self, "_active_ip", "")
        if ip:
            QApplication.clipboard().setText(ip)
            self._copy_ip_btn.setText("Copied ✓")
            QTimer.singleShot(1500, lambda: self._copy_ip_btn.setText("Copy IP"))

    def _refresh_mobile_info(self) -> None:
        ts_ip = _detect_tailscale_ip()
        local_ip = _detect_local_ip()
        best_ip = ts_ip or local_ip
        self._active_ip = best_ip
        ip_label = f"Tailscale IP: {ts_ip}" if ts_ip else f"LAN IP: {local_ip}"
        qr_data = ""
        key_txt = f"{ip_label}\nStarting pairing service..."
        if callable(self._remote_key_provider):
            try:
                res = self._remote_key_provider()
                if res:
                    url = res[0]
                    key = res[1]
                    auto = res[2] if len(res) >= 3 else url
                    # Match the exact HUD Remote Control QR payload schema:
                    # append tailscale_ip + user_id + display_name to the /auto-login URL
                    if auto:
                        extra_params: dict[str, str] = {}
                        if ts_ip:
                            extra_params["tailscale_ip"] = ts_ip
                        try:
                            from core.auth_manager import auth_manager
                            prof = auth_manager.get_profile_for_qr()
                            for k, v in prof.items():
                                if v:
                                    extra_params[k] = v
                        except Exception:
                            pass
                        if extra_params:
                            sep = "&" if "?" in auto else "?"
                            auto = f"{auto}{sep}{urllib.parse.urlencode(extra_params)}"
                        qr_data = auto
                    else:
                        qr_data = json.dumps({"ip": best_ip, "port": 8000, "token": key, "tailscale_ip": ts_ip})
                    key_txt = f"{ip_label}\nPairing Key: {key}"
            except Exception:
                pass
        if not qr_data:
            qr_data = json.dumps({"ip": best_ip, "port": 8000, "tailscale_ip": ts_ip})
            if not callable(self._remote_key_provider):
                key_txt = f"{ip_label} (Port 8000)"

        self._info_lbl.setText(key_txt)
        try:
            import qrcode  # type: ignore
            qr = qrcode.QRCode(box_size=5, border=2)
            qr.add_data(qr_data)
            qr.make(fit=True)
            img = qr.make_image(fill_color="black", back_color="white")
            buf = BytesIO()
            img.save(buf, format="PNG")
            px = QPixmap()
            px.loadFromData(buf.getvalue())
            self._qr_lbl.setPixmap(
                px.scaled(160, 160, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            )
        except Exception:
            self._qr_lbl.setText(f"IP:\n{local_ip}:8000")

    def _poll_mobile_status(self) -> None:
        if not callable(self._mobile_status_provider):
            return
        try:
            st = self._mobile_status_provider() or {}
            if st.get("connected") and not self._auto_finished:
                self._auto_finished = True
                self._poll_timer.stop()
                self._mob_status_lbl.setStyleSheet("color: #34d399; font-size: 11px; font-weight: 700;")
                self._mob_status_lbl.setText("● Mobile Connected!")
                write_user_state({"onboarding_complete": True})
                QTimer.singleShot(900, self.accept)
        except Exception:
            pass

    def _finish_wizard(self) -> None:
        self._poll_timer.stop()
        write_user_state({"onboarding_complete": True})
        self.accept()

    def closeEvent(self, event) -> None:
        self._poll_timer.stop()
        super().closeEvent(event)

    @property
    def verified_key(self) -> str:
        return self._verified_key
