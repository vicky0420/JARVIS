"""Dark-Cyan PyQt6 Login Window for J.A.R.V.I.S Desktop.

Displayed on startup before the First-Run Setup Wizard / Main HUD when no valid
user session exists (and Supabase Auth is configured in ``config/auth_public.json``).
"""

from __future__ import annotations

import threading
from typing import Any

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QIcon, QPixmap
from PyQt6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core.auth_manager import AuthManager, auth_manager
from core.paths import resource_path


class LoginWindow(QDialog):
    _done_sig = pyqtSignal(object)
    _err_sig = pyqtSignal(str)
    authenticated = pyqtSignal(dict)

    def __init__(self, manager: AuthManager | None = None, parent: QWidget | None = None):
        super().__init__(parent)
        self._auth = manager or auth_manager
        self._signup_mode = False
        self._user: dict[str, Any] | None = None

        self.setWindowTitle("J.A.R.V.I.S — Sign In")
        ico = resource_path("assets", "jarvis.ico")
        if ico.exists():
            self.setWindowIcon(QIcon(str(ico)))
        self.setFixedWidth(430)
        self.setMinimumHeight(540)
        self.resize(430, 565)
        self.setStyleSheet("""
            QDialog {
                background-color: #050a14;
                color: #e2e8f0;
                font-family: 'Segoe UI', Consolas, sans-serif;
            }
            QLabel#title {
                color: #00e5ff;
                font-size: 22px;
                font-weight: 700;
                letter-spacing: 5px;
            }
            QLabel#subtitle {
                color: #64748b;
                font-size: 11px;
                letter-spacing: 1.5px;
            }
            QLabel#status {
                color: #38bdf8;
                font-size: 11px;
            }
            QLineEdit {
                background-color: #0b1424;
                border: 1px solid #1e3a5f;
                border-radius: 6px;
                padding: 9px 12px;
                color: #f1f5f9;
                font-size: 12px;
            }
            QLineEdit:focus {
                border: 1px solid #00e5ff;
            }
            QPushButton#oauthBtn {
                background-color: #0b1424;
                border: 1px solid #00b8d4;
                border-radius: 6px;
                padding: 10px;
                color: #e0f2fe;
                font-size: 12px;
                font-weight: 600;
            }
            QPushButton#oauthBtn:hover {
                background-color: #0f2540;
                border-color: #00e5ff;
            }
            QPushButton#primaryBtn {
                background-color: #00b8d4;
                border: none;
                border-radius: 6px;
                padding: 10px;
                color: #020617;
                font-size: 12px;
                font-weight: 700;
                letter-spacing: 1px;
            }
            QPushButton#primaryBtn:hover {
                background-color: #00e5ff;
            }
            QPushButton#linkBtn {
                background: transparent;
                border: none;
                color: #38bdf8;
                font-size: 11px;
            }
            QPushButton#linkBtn:hover {
                color: #00e5ff;
            }
            QFrame#divider {
                background-color: #1e293b;
                max-height: 1px;
            }
        """)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(34, 28, 34, 24)
        lay.setSpacing(12)

        # Logo
        logo_lbl = QLabel()
        logo_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        png = resource_path("assets", "jarvis.png")
        if png.exists():
            px = QPixmap(str(png)).scaled(
                92, 92,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            logo_lbl.setPixmap(px)
        lay.addWidget(logo_lbl)

        title = QLabel("J.A.R.V.I.S")
        title.setObjectName("title")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(title)

        sub = QLabel("SIGN IN TO SYNC DESKTOP & MOBILE")
        sub.setObjectName("subtitle")
        sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(sub)
        lay.addSpacing(8)

        # Email / password inputs
        self._name_in = QLineEdit()
        self._name_in.setPlaceholderText("Display Name")
        self._name_in.setVisible(False)
        lay.addWidget(self._name_in)

        self._email_in = QLineEdit()
        self._email_in.setPlaceholderText("Email address")
        lay.addWidget(self._email_in)

        self._pass_in = QLineEdit()
        self._pass_in.setPlaceholderText("Password")
        self._pass_in.setEchoMode(QLineEdit.EchoMode.Password)
        self._pass_in.returnPressed.connect(self._submit_email)
        lay.addWidget(self._pass_in)

        self._submit_btn = QPushButton("SIGN IN")
        self._submit_btn.setObjectName("primaryBtn")
        self._submit_btn.clicked.connect(self._submit_email)
        lay.addWidget(self._submit_btn)

        # Create Account & Forgot Password row
        links_row = QHBoxLayout()
        self._toggle_btn = QPushButton("Create Account")
        self._toggle_btn.setObjectName("linkBtn")
        self._toggle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._toggle_btn.clicked.connect(self._toggle_mode)
        self._forgot_btn = QPushButton("Forgot Password?")
        self._forgot_btn.setObjectName("linkBtn")
        self._forgot_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._forgot_btn.clicked.connect(self._submit_forgot)
        links_row.addWidget(self._toggle_btn)
        links_row.addStretch()
        links_row.addWidget(self._forgot_btn)
        lay.addLayout(links_row)

        # Clean OR divider below Email/Password sign-in
        div_row = QHBoxLayout()
        d1 = QFrame()
        d1.setObjectName("divider")
        d1.setFrameShape(QFrame.Shape.HLine)
        or_lbl = QLabel("— OR —")
        or_lbl.setStyleSheet("color: #64748b; font-size: 10px; letter-spacing: 1.5px; padding: 0 6px;")
        d2 = QFrame()
        d2.setObjectName("divider")
        d2.setFrameShape(QFrame.Shape.HLine)
        div_row.addWidget(d1, 1)
        div_row.addWidget(or_lbl)
        div_row.addWidget(d2, 1)
        lay.addLayout(div_row)

        # Google OAuth button directly underneath divider
        self._google_btn = QPushButton("Continue with Google")
        self._google_btn.setObjectName("oauthBtn")
        self._google_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._google_btn.clicked.connect(lambda: self._start_oauth("google"))
        lay.addWidget(self._google_btn)

        self._status_lbl = QLabel("")
        self._status_lbl.setObjectName("status")
        self._status_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._status_lbl.setWordWrap(True)
        self._status_lbl.setMinimumHeight(34)
        lay.addWidget(self._status_lbl)

        if not self._auth.is_configured():
            self._status_lbl.setStyleSheet("color: #f59e0b; font-size: 11px;")
            self._status_lbl.setText(
                "Add SUPABASE_URL & SUPABASE_ANON_KEY to config/auth_public.json to enable cloud sign-in."
            )
            skip_btn = QPushButton("Continue Without Account")
            skip_btn.setObjectName("linkBtn")
            skip_btn.clicked.connect(self.accept)
            lay.addWidget(skip_btn)

        self._done_sig.connect(self._on_auth_ok)
        self._err_sig.connect(self._on_auth_err)

    def _set_busy(self, busy: bool, msg: str = "") -> None:
        self._submit_btn.setEnabled(not busy)
        self._toggle_btn.setEnabled(not busy)
        self._forgot_btn.setEnabled(not busy)
        self._google_btn.setEnabled(not busy)
        self._status_lbl.setStyleSheet("color: #38bdf8; font-size: 11px;")
        self._status_lbl.setText(msg)

    def _toggle_mode(self) -> None:
        self._signup_mode = not self._signup_mode
        self._name_in.setVisible(self._signup_mode)
        self._forgot_btn.setVisible(not self._signup_mode)
        self._submit_btn.setText("CREATE ACCOUNT" if self._signup_mode else "SIGN IN")
        self._toggle_btn.setText(
            "Already have an account? Sign in" if self._signup_mode else "Create Account"
        )
        self._status_lbl.setText("")
        self.adjustSize()

    def _submit_forgot(self) -> None:
        email = self._email_in.text().strip()
        if not email:
            self._on_auth_err("Enter your email address first, then click Forgot Password?")
            return
        self._set_busy(True, "Sending password reset email...")

        def _worker():
            try:
                msg = self._auth.reset_password_for_email(email)
                self._done_sig.emit({"confirmation_required": True, "message": msg})
            except Exception as e:
                self._err_sig.emit(str(e))

        threading.Thread(target=_worker, daemon=True).start()

    def _start_oauth(self, provider: str) -> None:
        self._set_busy(True, f"Opening {provider.title()} sign-in in your browser...")

        def _worker():
            try:
                user = self._auth.sign_in_with_oauth(provider)
                self._done_sig.emit(user)
            except Exception as e:
                self._err_sig.emit(str(e))

        threading.Thread(target=_worker, daemon=True).start()

    def _submit_email(self) -> None:
        email = self._email_in.text().strip()
        password = self._pass_in.text()
        if not email or not password:
            self._on_auth_err("Please enter both email and password.")
            return
        self._set_busy(True, "Authenticating...")

        def _worker():
            try:
                if self._signup_mode:
                    user = self._auth.sign_up_with_email(email, password, self._name_in.text().strip())
                else:
                    user = self._auth.sign_in_with_email(email, password)
                self._done_sig.emit(user)
            except Exception as e:
                self._err_sig.emit(str(e))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_auth_ok(self, user: dict[str, Any]) -> None:
        if user.get("confirmation_required"):
            self._set_busy(False, str(user.get("message") or "Check your email to confirm, then sign in."))
            self._status_lbl.setStyleSheet("color: #34d399; font-size: 11px; font-weight: 600;")
            if self._signup_mode:
                self._toggle_mode()
                self._status_lbl.setStyleSheet("color: #34d399; font-size: 11px; font-weight: 600;")
                self._status_lbl.setText(str(user.get("message") or "Check your email to confirm, then sign in."))
            return
        self._user = user
        self._set_busy(False, f"Welcome, {user.get('display_name', 'User')}!")
        self.authenticated.emit(user)
        self.accept()

    def _on_auth_err(self, message: str) -> None:
        self._set_busy(False, "")
        self._status_lbl.setStyleSheet("color: #f87171; font-size: 11px;")
        self._status_lbl.setText(message)
        self.adjustSize()

    @property
    def user(self) -> dict[str, Any] | None:
        return self._user
