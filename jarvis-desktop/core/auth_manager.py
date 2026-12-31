"""Supabase Auth Manager for J.A.R.V.I.S Desktop.

Supports:
  - Google OAuth & GitHub OAuth via system browser + temporary loopback HTTP listener
    (127.0.0.1:0 -> /callback), automatically closing the listener once captured.
  - Email / Password sign-in and sign-up.
  - Secure refresh-token persistence via ``keyring`` (service ``J.A.R.V.I.S_AUTH``)
    with encrypted fallback at ``data_path("config/session.dat")``.
  - Best-effort profile upsert (``user_id``, ``email``, ``display_name``, ``auth_provider``)
    into Supabase ``profiles`` table.

No paid-tier or subscription gating is enforced.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import threading
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from core.paths import data_path, resource_path

KEYRING_SERVICE = "J.A.R.V.I.S_AUTH"
KEYRING_ACCOUNT = "supabase_session"
SESSION_FALLBACK_FILE = data_path("config", "session.dat")

try:
    import keyring  # type: ignore
    _HAVE_KEYRING = True
except Exception:
    keyring = None
    _HAVE_KEYRING = False


def _machine_key() -> bytes:
    seed = f"JARVIS-AUTH-SESSION::{os.environ.get('COMPUTERNAME', 'PC')}::{os.environ.get('USERNAME', 'USER')}"
    return hashlib.sha256(seed.encode("utf-8")).digest()


def _encrypt_blob(raw: str) -> bytes:
    key = _machine_key()
    try:
        from cryptography.fernet import Fernet
        fk = base64.urlsafe_b64encode(key)
        return b"F:" + Fernet(fk).encrypt(raw.encode("utf-8"))
    except Exception:
        data = raw.encode("utf-8")
        xored = bytes(b ^ key[i % len(key)] for i, b in enumerate(data))
        return b"X:" + base64.b64encode(xored)


def _decrypt_blob(blob: bytes) -> str | None:
    key = _machine_key()
    try:
        if blob.startswith(b"F:"):
            from cryptography.fernet import Fernet
            fk = base64.urlsafe_b64encode(key)
            return Fernet(fk).decrypt(blob[2:]).decode("utf-8")
        if blob.startswith(b"X:"):
            raw = base64.b64decode(blob[2:])
            out = bytes(b ^ key[i % len(key)] for i, b in enumerate(raw))
            return out.decode("utf-8")
    except Exception:
        return None
    return None


def _callback_html(ok: bool, msg: str) -> bytes:
    accent = "#00e5ff" if ok else "#f87171"
    title = "Login successful" if ok else "Sign-in incomplete"
    html = f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>{title} — J.A.R.V.I.S</title>
<style>
body{{margin:0;height:100vh;display:flex;align-items:center;justify-content:center;
background:#050a14;color:#e2e8f0;font-family:Segoe UI,Consolas,sans-serif;}}
.card{{border:1px solid {accent};border-radius:12px;padding:28px 34px;text-align:center;
background:#0b1220;box-shadow:0 0 28px rgba(0,229,255,0.18);max-width:440px;}}
h2{{color:{accent};margin:0 0 10px 0;letter-spacing:1.5px;font-size:18px;}}
p{{font-size:13px;color:#cbd5e1;margin:0;line-height:1.5;}}
</style></head><body><div class="card"><h2 id="t">{title}</h2><p id="m">{msg}</p></div>
<script>
const hasHash = window.location.hash && window.location.hash.length > 1;
const hasQuery = window.location.search && (window.location.search.includes('code=') || window.location.search.includes('access_token='));
if (hasHash) {{
  fetch('/token?' + window.location.hash.substring(1), {{method:'POST'}})
    .then(() => {{
      document.getElementById('t').innerText = 'Login successful';
      document.getElementById('m').innerText = 'Login successful — you can return to J.A.R.V.I.S.';
      setTimeout(() => {{ try {{ window.close(); }} catch (e) {{}} }}, 1200);
    }})
    .catch(() => {{}});
}} else if (hasQuery) {{
  setTimeout(() => {{ try {{ window.close(); }} catch (e) {{}} }}, 1200);
}}
</script></body></html>"""
    return html.encode("utf-8")


class AuthManager:
    """Thread-safe Supabase authentication & local session manager."""

    def __init__(self, config_path: Path | None = None):
        self._config_path = config_path or resource_path("config", "auth_public.json")
        self.supabase_url = ""
        self.supabase_anon_key = ""
        self._session: dict[str, Any] | None = None
        self._load_config()

    def _load_config(self) -> None:
        url = os.environ.get("SUPABASE_URL", "").strip()
        key = os.environ.get("SUPABASE_ANON_KEY", "").strip()
        if self._config_path.exists():
            try:
                data = json.loads(self._config_path.read_text(encoding="utf-8"))
                url = url or str(data.get("supabase_url") or data.get("SUPABASE_URL") or "").strip()
                key = key or str(data.get("supabase_anon_key") or data.get("SUPABASE_ANON_KEY") or "").strip()
            except Exception:
                pass
        url = url.rstrip("/")
        if url.endswith("/rest/v1"):
            url = url[:-len("/rest/v1")].rstrip("/")
        self.supabase_url = url
        self.supabase_anon_key = key

    def is_configured(self) -> bool:
        return bool(self.supabase_url and self.supabase_anon_key)

    # ── HTTP helper ──────────────────────────────────────────────────────────

    def _request_json(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        bearer: str | None = None,
        extra_headers: dict[str, str] | None = None,
        timeout: float = 15.0,
    ) -> tuple[int, Any]:
        if not self.is_configured():
            return 0, {"error": "Supabase config missing in config/auth_public.json"}
        url = f"{self.supabase_url}{path}"
        headers = {
            "apikey": self.supabase_anon_key,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        if bearer:
            headers["Authorization"] = f"Bearer {bearer}"
        if extra_headers:
            headers.update(extra_headers)
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", errors="ignore")
                return resp.status, (json.loads(raw) if raw else {})
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", errors="ignore")
            try:
                return e.code, json.loads(raw)
            except Exception:
                return e.code, {"error": raw or str(e)}
        except Exception as e:
            return 0, {"error": str(e)}

    # ── Session persistence ──────────────────────────────────────────────────

    def _save_session(self, session: dict[str, Any]) -> None:
        self._session = dict(session)
        payload = json.dumps(self._session)
        saved_kr = False
        if _HAVE_KEYRING and keyring is not None:
            try:
                keyring.set_password(KEYRING_SERVICE, KEYRING_ACCOUNT, payload)
                saved_kr = True
            except Exception:
                saved_kr = False
        if not saved_kr:
            try:
                SESSION_FALLBACK_FILE.parent.mkdir(parents=True, exist_ok=True)
                SESSION_FALLBACK_FILE.write_bytes(_encrypt_blob(payload))
            except Exception:
                pass

    def _load_saved_session(self) -> dict[str, Any] | None:
        raw: str | None = None
        if _HAVE_KEYRING and keyring is not None:
            try:
                raw = keyring.get_password(KEYRING_SERVICE, KEYRING_ACCOUNT)
            except Exception:
                raw = None
        if not raw and SESSION_FALLBACK_FILE.exists():
            try:
                raw = _decrypt_blob(SESSION_FALLBACK_FILE.read_bytes())
            except Exception:
                raw = None
        if not raw:
            return None
        try:
            data = json.loads(raw)
            return data if isinstance(data, dict) else None
        except Exception:
            return None

    def get_current_user(self) -> dict[str, Any] | None:
        if self._session is None:
            self._session = self._load_saved_session()
        if not self._session:
            return None
        return dict(self._session.get("user") or {}) or None

    def get_profile_for_qr(self) -> dict[str, str]:
        """Return safe user profile fields for the mobile QR pairing payload."""
        u = self.get_current_user() or {}
        return {
            "user_id": str(u.get("user_id") or ""),
            "display_name": str(u.get("display_name") or ""),
        }

    def has_valid_session(self) -> bool:
        """Return True only when a non-empty access_token AND user_id are present."""
        s = self._session
        if not isinstance(s, dict):
            s = self._load_saved_session()
            if isinstance(s, dict):
                self._session = s
        if not isinstance(s, dict):
            return False
        tok = str(s.get("access_token") or "").strip()
        u = s.get("user") if isinstance(s.get("user"), dict) else {}
        uid = str(u.get("user_id") or u.get("id") or "").strip()
        return bool(tok and uid)

    def clear_partial_session(self) -> None:
        """Clear any incomplete/invalid local auth state without crashing."""
        self._session = None
        if _HAVE_KEYRING and keyring is not None:
            try:
                keyring.delete_password(KEYRING_SERVICE, KEYRING_ACCOUNT)
            except Exception:
                pass
        try:
            if SESSION_FALLBACK_FILE.exists():
                SESSION_FALLBACK_FILE.unlink()
        except Exception:
            pass

    def restore_session(self) -> dict[str, Any] | None:
        """Restore saved session; refresh access token via Supabase if configured."""
        saved = self._load_saved_session()
        if not saved:
            return None
        self._session = saved
        refresh_token = str(saved.get("refresh_token") or "")
        if self.is_configured() and refresh_token:
            code, res = self._request_json(
                "POST",
                "/auth/v1/token?grant_type=refresh_token",
                body={"refresh_token": refresh_token},
            )
            if 200 <= code < 300 and isinstance(res, dict) and res.get("access_token"):
                return self._finalize_auth_payload(res, fallback_provider=saved.get("user", {}).get("auth_provider", "email"))
            # Explicit auth rejection (400/401/403) means session is revoked/expired
            if code in (400, 401, 403):
                self.clear_partial_session()
                return None
        # Keep cached local session only if complete (access_token + user_id)
        if not self.has_valid_session():
            self.clear_partial_session()
            return None
        return self.get_current_user()

    def sign_out(self) -> None:
        if self._session and self.is_configured():
            tok = self._session.get("access_token")
            if tok:
                try:
                    self._request_json("POST", "/auth/v1/logout", bearer=str(tok), timeout=5.0)
                except Exception:
                    pass
        self._session = None
        if _HAVE_KEYRING and keyring is not None:
            try:
                keyring.delete_password(KEYRING_SERVICE, KEYRING_ACCOUNT)
            except Exception:
                pass
        try:
            if SESSION_FALLBACK_FILE.exists():
                SESSION_FALLBACK_FILE.unlink()
        except Exception:
            pass

    # ── Profile sync ─────────────────────────────────────────────────────────

    def _extract_user(self, raw_user: dict[str, Any], fallback_provider: str = "email") -> dict[str, str]:
        meta = raw_user.get("user_metadata") or {}
        app_meta = raw_user.get("app_metadata") or {}
        email = str(raw_user.get("email") or "")
        name = (
            str(meta.get("full_name") or "").strip()
            or str(meta.get("name") or "").strip()
            or str(meta.get("preferred_username") or "").strip()
            or (email.split("@")[0] if email else "JARVIS User")
        )
        provider = str(app_meta.get("provider") or fallback_provider or "email")
        return {
            "user_id": str(raw_user.get("id") or ""),
            "email": email,
            "display_name": name,
            "auth_provider": provider,
        }

    def _upsert_profile(self, access_token: str, user: dict[str, str]) -> None:
        if not self.is_configured() or not user.get("user_id") or not access_token:
            return
        try:
            self._request_json(
                "POST",
                "/rest/v1/profiles",
                body={
                    "user_id": user["user_id"],
                    "email": user["email"],
                    "display_name": user["display_name"],
                    "auth_provider": user["auth_provider"],
                },
                bearer=access_token,
                extra_headers={"Prefer": "resolution=merge-duplicates"},
                timeout=8.0,
            )
        except Exception:
            pass

    def _finalize_auth_payload(self, payload: dict[str, Any], fallback_provider: str) -> dict[str, Any]:
        access_token = str(payload.get("access_token") or "")
        refresh_token = str(payload.get("refresh_token") or "")
        raw_user = payload.get("user")
        if not isinstance(raw_user, dict) and access_token:
            code, ures = self._request_json("GET", "/auth/v1/user", bearer=access_token)
            if 200 <= code < 300 and isinstance(ures, dict):
                raw_user = ures
        if not isinstance(raw_user, dict):
            raise RuntimeError("Could not retrieve user profile from Supabase.")
        user = self._extract_user(raw_user, fallback_provider=fallback_provider)
        session = {
            "access_token": access_token,
            "refresh_token": refresh_token,
            "user": user,
        }
        self._save_session(session)
        self._upsert_profile(access_token, user)
        return user

    # ── Email / Password ─────────────────────────────────────────────────────

    def sign_in_with_email(self, email: str, password: str) -> dict[str, Any]:
        if not self.is_configured():
            raise RuntimeError("Supabase URL and anon key are not set in config/auth_public.json.")
        code, res = self._request_json(
            "POST",
            "/auth/v1/token?grant_type=password",
            body={"email": email.strip(), "password": password},
        )
        if not (200 <= code < 300) or not res.get("access_token"):
            msg = res.get("error_description") or res.get("msg") or res.get("error") or "Invalid email or password."
            raise RuntimeError(str(msg))
        return self._finalize_auth_payload(res, fallback_provider="email")

    def sign_up_with_email(self, email: str, password: str, display_name: str = "") -> dict[str, Any]:
        if not self.is_configured():
            raise RuntimeError("Supabase URL and anon key are not set in config/auth_public.json.")
        body: dict[str, Any] = {"email": email.strip(), "password": password}
        if display_name.strip():
            body["data"] = {"full_name": display_name.strip()}
        code, res = self._request_json("POST", "/auth/v1/signup", body=body)
        if not (200 <= code < 300):
            msg = res.get("error_description") or res.get("msg") or res.get("error") or "Sign-up failed."
            raise RuntimeError(str(msg))
        if not res.get("access_token"):
            # Supabase returns user object without access_token when email confirmation is required
            return {
                "confirmation_required": True,
                "email": email.strip(),
                "message": "Account created! Check your email to confirm, then sign in.",
            }
        return self._finalize_auth_payload(res, fallback_provider="email")

    def reset_password_for_email(self, email: str) -> str:
        if not self.is_configured():
            raise RuntimeError("Supabase URL and anon key are not set in config/auth_public.json.")
        clean = email.strip()
        if not clean:
            raise RuntimeError("Please enter your email address first.")
        code, res = self._request_json("POST", "/auth/v1/recover", body={"email": clean})
        if not (200 <= code < 300):
            msg = res.get("error_description") or res.get("msg") or res.get("error") or "Could not send reset email."
            raise RuntimeError(str(msg))
        return "Password reset link sent to your email."

    # ── OAuth Loopback (Google / GitHub) — PKCE + Hash Fragment ──────────────

    def sign_in_with_oauth(self, provider: str, timeout: float = 180.0) -> dict[str, Any]:
        if not self.is_configured():
            raise RuntimeError("Supabase URL and anon key are not set in config/auth_public.json.")
        prov = provider.strip().lower()
        if prov not in ("google", "github"):
            raise ValueError(f"Unsupported OAuth provider: {provider}")

        # Generate PKCE verifier & S256 challenge so Supabase `?code=...` exchanges cleanly
        code_verifier = secrets.token_urlsafe(48)
        code_challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(code_verifier.encode("ascii")).digest())
            .rstrip(b"=")
            .decode("ascii")
        )

        done_evt = threading.Event()
        captured: dict[str, str] = {}

        class _CallbackHandler(BaseHTTPRequestHandler):
            def log_message(self, _fmt: str, *_args: Any) -> None:
                return

            def do_GET(self) -> None:
                parsed = urllib.parse.urlparse(self.path)
                if parsed.path != "/callback":
                    self.send_response(404)
                    self.end_headers()
                    return
                qs = urllib.parse.parse_qs(parsed.query)
                if qs.get("code"):
                    captured["code"] = qs["code"][0]
                    done_evt.set()
                elif qs.get("access_token"):
                    captured["access_token"] = qs["access_token"][0]
                    if qs.get("refresh_token"):
                        captured["refresh_token"] = qs["refresh_token"][0]
                    done_evt.set()
                elif qs.get("error_description") or qs.get("error"):
                    captured["error"] = (qs.get("error_description") or qs.get("error"))[0]
                    done_evt.set()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                ok = "error" not in captured
                if ok and (captured.get("code") or captured.get("access_token")):
                    msg = "Login successful — you can return to J.A.R.V.I.S."
                elif ok:
                    msg = "Completing authentication... you can return to J.A.R.V.I.S shortly."
                else:
                    msg = captured["error"]
                self.wfile.write(_callback_html(ok, msg))

            def do_POST(self) -> None:
                parsed = urllib.parse.urlparse(self.path)
                if parsed.path == "/token":
                    qs = urllib.parse.parse_qs(parsed.query)
                    if qs.get("code"):
                        captured["code"] = qs["code"][0]
                    elif qs.get("access_token"):
                        captured["access_token"] = qs["access_token"][0]
                        if qs.get("refresh_token"):
                            captured["refresh_token"] = qs["refresh_token"][0]
                    elif qs.get("error_description") or qs.get("error"):
                        captured["error"] = (qs.get("error_description") or qs.get("error"))[0]
                    done_evt.set()
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b"OK")
                    return
                self.send_response(404)
                self.end_headers()

        server = ThreadingHTTPServer(("127.0.0.1", 0), _CallbackHandler)
        port = server.server_address[1]
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()

        redirect_to = f"http://127.0.0.1:{port}/callback"
        auth_url = (
            f"{self.supabase_url}/auth/v1/authorize"
            f"?provider={urllib.parse.quote(prov)}"
            f"&redirect_to={urllib.parse.quote(redirect_to, safe='')}"
            f"&code_challenge={urllib.parse.quote(code_challenge, safe='')}"
            f"&code_challenge_method=s256"
        )
        try:
            webbrowser.open(auth_url)
            got = done_evt.wait(timeout=timeout)
        finally:
            try:
                server.shutdown()
                server.server_close()
            except Exception:
                pass

        if not got:
            raise RuntimeError("Sign-in timed out waiting for browser callback.")
        if captured.get("error"):
            err = captured["error"]
            if "provider is not enabled" in err.lower():
                raise RuntimeError(
                    f"{prov.title()} sign-in is not enabled yet in Supabase. "
                    f"Enable it under Authentication → Providers → {prov.title()}, or use Email/Password."
                )
            raise RuntimeError(err)

        # PKCE authorization code flow exchange
        if captured.get("code") and not captured.get("access_token"):
            code, res = self._request_json(
                "POST",
                "/auth/v1/token?grant_type=pkce",
                body={"auth_code": captured["code"], "code_verifier": code_verifier},
            )
            if not (200 <= code < 300) or not isinstance(res, dict) or not res.get("access_token"):
                msg = (
                    res.get("error_description") or res.get("msg") or res.get("error")
                    if isinstance(res, dict) else "PKCE token exchange failed."
                )
                raise RuntimeError(str(msg or "PKCE token exchange failed."))
            return self._finalize_auth_payload(res, fallback_provider=prov)

        if not captured.get("access_token"):
            raise RuntimeError("No access token or authorization code received from OAuth callback.")
        return self._finalize_auth_payload(captured, fallback_provider=prov)


# Singleton instance for easy shared access across UI & dashboard server
auth_manager = AuthManager()
