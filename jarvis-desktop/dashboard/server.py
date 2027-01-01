"""
dashboard/server.py — JARVIS Local HTTP Dashboard

Plain HTTP on port 8000 (no SSL warnings, no firewall issues).
Security at the application layer: AES-256-CBC with session-key-derived key.
CryptoJS is auto-downloaded once and served locally — no CDN needed after that.

Install deps:  pip install fastapi "uvicorn[standard]" cryptography
"""

import asyncio
import base64
import hashlib
import json
import os
import re
import secrets
import socket
import string
import sys
import time
import uuid
from pathlib import Path

_DEPS_OK = False
try:
    from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Request
    from fastapi.responses import HTMLResponse, JSONResponse, FileResponse
    import uvicorn
    _DEPS_OK = True
except ImportError:
    pass

# python-multipart is required for file uploads — optional dependency
_UPLOAD_OK = False
try:
    from fastapi import UploadFile, File as FastAPIFile
    _UPLOAD_OK = True
except Exception:
    pass

from core.paths import app_dir, resource_path

BASE_DIR    = app_dir()
STATIC_DIR  = resource_path("dashboard", "static")
PORT        = 8000
MAX_UPLOAD_MB = 500


def _make_uploads_dir() -> Path:
    """Return (and create) the cross-platform uploads folder."""
    for candidate in [
        Path.home() / "Downloads" / "JARVIS Uploads",
        Path.home() / "Documents" / "JARVIS Uploads",
        BASE_DIR / "uploads",
    ]:
        try:
            candidate.mkdir(parents=True, exist_ok=True)
            return candidate
        except Exception:
            pass
    return BASE_DIR / "uploads"


UPLOADS_DIR = _make_uploads_dir()

def _get_gemini_key() -> str | None:
    try:
        import json as _json
        with open(BASE_DIR / "config" / "api_keys.json", "r", encoding="utf-8") as f:
            return _json.load(f).get("gemini_api_key")
    except Exception:
        return None

_KEY_CHARS = [c for c in (string.ascii_uppercase + string.digits)
              if c not in ('O', 'I', 'L', '0', '1')]

# ── AES-256-CBC ───────────────────────────────────────────────────────────────
_AES_SALT = b'JARVIS-DASHBOARD-v1'


def _derive_key(session_key: str) -> bytes:
    """SHA-256(sessionKey‖salt) → 32-byte AES-256 key (microseconds, no PBKDF2 needed)."""
    return hashlib.sha256(session_key.encode('utf-8') + _AES_SALT).digest()


def _decrypt_cbc(aes_key: bytes, enc_b64: str) -> str:
    """Decrypt base64(IV[16] ‖ ciphertext) with AES-256-CBC + PKCS7."""
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    from cryptography.hazmat.primitives import padding as sym_pad
    raw      = base64.b64decode(enc_b64)
    iv, ct   = raw[:16], raw[16:]
    dec      = Cipher(algorithms.AES(aes_key), modes.CBC(iv)).decryptor()
    padded   = dec.update(ct) + dec.finalize()
    unpadder = sym_pad.PKCS7(128).unpadder()
    return (unpadder.update(padded) + unpadder.finalize()).decode('utf-8')


# ── CryptoJS (auto-download once, served locally) ─────────────────────────────
_CRYPTOJS_CDN  = ("https://cdnjs.cloudflare.com/ajax/libs/"
                  "crypto-js/4.2.0/crypto-js.min.js")
_CRYPTOJS_FILE = STATIC_DIR / "crypto-js.min.js"


def _ensure_network_access(port: int) -> None:
    """Cross-platform, best-effort: open port in the OS firewall for LAN access.

    Runs in a background thread — never blocks uvicorn startup.

    Windows : writes a .bat file, runs it elevated via Windows ShellExecuteW
              (native UAC dialog, guaranteed to appear). One-time setup.
    macOS   : osascript admin dialog if the Application Firewall is on.
    Linux   : pkexec GUI → sudo -n → prints manual command as fallback.
    """
    import sys, subprocess, os, tempfile, threading

    # ── Windows ──────────────────────────────────────────────────────────────
    if sys.platform == "win32":
        import ctypes, time

        port_rule = f"JARVIS Dashboard Port {port}"
        prog_rule  = "JARVIS Dashboard Python"
        py_exe     = sys.executable

        _cnw = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}

        def _netsh_rule_exists(name: str) -> bool:
            try:
                r = subprocess.run(
                    ["netsh", "advfirewall", "firewall", "show", "rule", f"name={name}"],
                    capture_output=True, text=True, timeout=5, **_cnw,
                )
                return r.returncode == 0 and "No rules match" not in r.stdout
            except Exception:
                return False

        def _network_is_public() -> bool:
            try:
                r = subprocess.run(
                    ["powershell", "-NoProfile", "-NonInteractive", "-Command",
                     "(Get-NetConnectionProfile | "
                     "Where-Object {$_.NetworkCategory -eq 'Public'} | "
                     "Measure-Object).Count"],
                    capture_output=True, text=True, timeout=6, **_cnw,
                )
                return r.stdout.strip() not in ("", "0")
            except Exception:
                return False

        need_port    = not _netsh_rule_exists(port_rule)
        need_prog    = not _netsh_rule_exists(prog_rule)
        need_private = _network_is_public()

        if not need_port and not need_prog and not need_private:
            return  # already fully configured

        # Build a .bat file — netsh + powershell, runs fast when elevated
        bat_lines = ["@echo off"]
        if need_private:
            bat_lines.append(
                'powershell -NoProfile -NonInteractive -Command "'
                'Get-NetConnectionProfile | '
                "Where-Object {$_.NetworkCategory -eq 'Public'} | "
                'Set-NetConnectionProfile -NetworkCategory Private"'
            )
        if need_port:
            bat_lines.append(
                f'netsh advfirewall firewall add rule '
                f'name="{port_rule}" protocol=TCP dir=in '
                f'localport={port} action=allow'
            )
        if need_prog:
            bat_lines.append(
                f'netsh advfirewall firewall add rule '
                f'name="{prog_rule}" dir=in action=allow '
                f'program="{py_exe}" enable=yes'
            )

        bat_body = "\r\n".join(bat_lines) + "\r\n"
        fd, bat_path = tempfile.mkstemp(suffix=".bat", prefix="jarvis_fw_")
        try:
            os.write(fd, bat_body.encode("mbcs"))   # Windows cmd.exe expects ANSI
            os.close(fd)
        except Exception:
            try:
                os.close(fd)
            except Exception:
                pass
            return

        # ── Try running directly (succeeds when already admin) ────────────────
        try:
            r = subprocess.run(
                [bat_path], capture_output=True, timeout=8, shell=True, **_cnw,
            )
            if r.returncode == 0:
                print(f"[Dashboard] Firewall configured for port {port}.")
                try:
                    os.unlink(bat_path)
                except Exception:
                    pass
                return
        except Exception:
            pass

        # ── ShellExecuteW: native UAC elevation (most reliable on Windows) ────
        # ShellExecuteW with verb "runas" always shows the UAC dialog regardless
        # of UAC level settings. Non-blocking — uvicorn is already running.
        print("[Dashboard] One-time network setup required.")
        print("[Dashboard] >>> A Windows security dialog will appear — click 'Yes' <<<")
        try:
            ret = ctypes.windll.shell32.ShellExecuteW(
                None,       # hwnd  (no parent window)
                "runas",    # verb  (request elevation)
                bat_path,   # file  (our .bat)
                None,       # params
                None,       # working dir
                0,          # SW_HIDE (run without a visible cmd window)
            )
            if int(ret) > 32:
                # ShellExecuteW returns immediately; bat finishes in ~1 second.
                # Sleep briefly so the rules are in place before the first retry.
                time.sleep(2)
                print(f"[Dashboard] Network setup complete — port {port} is open.")
                print("[Dashboard] Refresh your phone browser to connect.")
            else:
                print("[Dashboard] Setup was not allowed.")
                print("[Dashboard] Phone connections may fail until JARVIS is run as Administrator.")
        except Exception as e:
            print(f"[Dashboard] Firewall setup error: {e}")
        finally:
            # Cleanup after the bat has had time to run
            def _cleanup(path: str) -> None:
                time.sleep(5)
                try:
                    os.unlink(path)
                except Exception:
                    pass
            threading.Thread(target=_cleanup, args=(bat_path,), daemon=True).start()
        return

    # ── macOS ─────────────────────────────────────────────────────────────────
    if sys.platform == "darwin":
        fw_ctl = "/usr/libexec/ApplicationFirewall/socketfilterfw"
        try:
            r = subprocess.run(
                [fw_ctl, "--getglobalstate"], capture_output=True, text=True, timeout=5,
            )
            if "disabled" in r.stdout.lower():
                return  # firewall off — nothing to do

            py = sys.executable
            listed = subprocess.run(
                [fw_ctl, "--listapps"], capture_output=True, text=True, timeout=5,
            )
            if py in listed.stdout:
                return  # already allowed

            print("[Dashboard] One-time network setup — enter your password in the macOS dialog.")
            subprocess.run(
                ["osascript", "-e",
                 f'do shell script "{fw_ctl} --add {py} && {fw_ctl} --unblockapp {py}"'
                 f' with administrator privileges'],
                timeout=60,
            )
        except Exception:
            pass  # macOS firewall is off by default — silent failure is fine
        return

    # ── Linux ─────────────────────────────────────────────────────────────────
    def _privileged(cmd: list[str]) -> bool:
        for prefix in (["pkexec"], ["sudo", "-n"]):
            try:
                r = subprocess.run(prefix + cmd, capture_output=True, timeout=30)
                if r.returncode == 0:
                    return True
            except Exception:
                pass
        return False

    try:  # ufw
        r = subprocess.run(["ufw", "status"], capture_output=True, text=True, timeout=5)
        if "active" in r.stdout.lower():
            if _privileged(["ufw", "allow", f"{port}/tcp"]):
                print(f"[Dashboard] ufw: port {port} allowed.")
            else:
                print(f"[Dashboard] Run manually:  sudo ufw allow {port}/tcp")
            return
    except FileNotFoundError:
        pass

    try:  # firewalld
        r = subprocess.run(
            ["firewall-cmd", "--state"], capture_output=True, text=True, timeout=5,
        )
        if "running" in r.stdout.lower():
            ok = (_privileged(["firewall-cmd", "--add-port", f"{port}/tcp", "--permanent"])
                  and _privileged(["firewall-cmd", "--reload"]))
            if ok:
                print(f"[Dashboard] firewalld: port {port} allowed.")
            else:
                print(f"[Dashboard] Run manually:  sudo firewall-cmd --add-port={port}/tcp --permanent && sudo firewall-cmd --reload")
            return
    except FileNotFoundError:
        pass

    try:  # iptables (not persistent but works until reboot)
        r = subprocess.run(["iptables", "-L", "INPUT", "-n"], capture_output=True, timeout=5)
        if r.returncode == 0:
            if _privileged(["iptables", "-A", "INPUT", "-p", "tcp", "--dport", str(port), "-j", "ACCEPT"]):
                print(f"[Dashboard] iptables: port {port} opened.")
            else:
                print(f"[Dashboard] Run manually:  sudo iptables -A INPUT -p tcp --dport {port} -j ACCEPT")
    except FileNotFoundError:
        pass  # no iptables means firewall is probably off — nothing to do


def _ensure_crypto_js() -> None:
    if _CRYPTOJS_FILE.exists():
        return
    try:
        import urllib.request
        print("[Dashboard] Downloading CryptoJS (one-time setup)…")
        urllib.request.urlretrieve(_CRYPTOJS_CDN, str(_CRYPTOJS_FILE))
        print("[Dashboard] CryptoJS cached — will serve locally from now on.")
    except Exception as e:
        print(f"[Dashboard] CryptoJS download failed: {e}")
        print(f"[Dashboard] Encryption will fall back to CDN load on client.")


_ensure_crypto_js()


# ── helpers ───────────────────────────────────────────────────────────────────

def _local_ip() -> str:
    """Return the best LAN-facing IPv4 address, no internet required."""
    # Method 1: route trick (fast, works when internet is available)
    for probe in ("8.8.8.8", "1.1.1.1", "192.168.1.1"):
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.settimeout(0.5)
            s.connect((probe, 80))
            ip = s.getsockname()[0]
            s.close()
            if not ip.startswith("127."):
                return ip
        except Exception:
            pass

    # Method 2: hostname resolution (works offline on most systems)
    try:
        ip = socket.gethostbyname(socket.gethostname())
        if not ip.startswith("127."):
            return ip
    except Exception:
        pass

    # Method 3: enumerate all interfaces (fully offline, no external deps)
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith("127.") and not ip.startswith("169.254."):
                return ip
    except Exception:
        pass

    return "127.0.0.1"


def _ensure_certs() -> bool:
    """
    Make sure config/certs holds a TLS key pair, generating a self-signed one the
    first time the dashboard runs.

    The pair is deliberately NOT shipped in the repository. A private key that
    every user downloads is the same as having no private key at all: anyone can
    present a certificate that matches it. Generating locally gives each install
    its own key, costs about a second, and happens exactly once.

    Returns True when a usable pair exists afterwards; False leaves the caller on
    plain HTTP, which still works — the QR code simply encodes http:// instead.
    """
    certs = BASE_DIR / "config" / "certs"
    key_p = certs / "jarvis.key"
    crt_p = certs / "jarvis.crt"
    if key_p.exists() and crt_p.exists():
        return True

    try:
        import datetime
        import ipaddress
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.x509.oid import NameOID
    except ImportError:
        print("[Dashboard] cryptography not installed — serving over plain HTTP.")
        print("[Dashboard] For HTTPS run:  pip install cryptography")
        return False

    try:
        certs.mkdir(parents=True, exist_ok=True)
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

        who = x509.Name([
            x509.NameAttribute(NameOID.COMMON_NAME, "JARVIS Dashboard"),
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "JARVIS"),
        ])

        # The SAN has to cover every address the phone might use: the LAN IP the
        # QR code encodes, plus localhost when testing on the machine itself.
        alt = [x509.DNSName("localhost"),
               x509.IPAddress(ipaddress.IPv4Address("127.0.0.1"))]
        try:
            lan = _local_ip()
            if not lan.startswith("127."):
                alt.append(x509.IPAddress(ipaddress.IPv4Address(lan)))
        except Exception:
            pass          # no LAN address resolvable — localhost entries still work

        # Timezone-aware UTC: datetime.utcnow() is deprecated from Python 3.12 on,
        # and the builder normalises aware values to UTC itself.
        now = datetime.datetime.now(datetime.timezone.utc)
        cert = (
            x509.CertificateBuilder()
            .subject_name(who)
            .issuer_name(who)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=3650))
            .add_extension(x509.SubjectAlternativeName(alt), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .sign(key, hashes.SHA256())
        )

        key_p.write_bytes(key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.TraditionalOpenSSL,
            encryption_algorithm=serialization.NoEncryption(),
        ))
        crt_p.write_bytes(cert.public_bytes(serialization.Encoding.PEM))

        try:
            import os as _os
            _os.chmod(key_p, 0o600)   # best effort — largely a no-op on Windows
        except Exception:
            pass

        print(f"[Dashboard] Generated a self-signed certificate for this machine: {certs}")
        return True
    except Exception as e:
        print(f"[Dashboard] Certificate generation failed ({e}) — serving over plain HTTP.")
        return False


def _read(name: str) -> str:
    return (STATIC_DIR / name).read_text(encoding="utf-8")


# ── DashboardServer ───────────────────────────────────────────────────────────

def _detect_tailscale_ip() -> str:
    """Detect this PC's live Tailscale CGNAT IPv4 (100.64.0.0/10) without admin rights."""
    try:
        import ipaddress
        import psutil  # type: ignore
        cgnat = ipaddress.ip_network("100.64.0.0/10")
        for addrs in psutil.net_if_addrs().values():
            for addr in addrs:
                if addr.family == socket.AF_INET:
                    try:
                        if ipaddress.ip_address(addr.address) in cgnat:
                            return addr.address
                    except ValueError:
                        pass
    except Exception:
        pass
    return ""


def _find_tailscale_exe() -> str | None:
    import shutil
    for cand in (shutil.which("tailscale"), r"C:\Program Files\Tailscale\tailscale.exe"):
        if cand and Path(cand).exists():
            return cand
    return None


_TS_URL_CACHE: dict = {"ts": 0.0, "url": "", "notice": ""}


def get_mobile_pairing_base_url(port: int = PORT, fallback_ip: str = "", force_refresh: bool = False) -> tuple[str, str]:
    """Resolve the best HTTPS/HTTP base URL for mobile pairing.

    1. If Tailscale is connected, silently runs ``tailscale serve --bg <port>``
       and queries ``tailscale status --json`` for ``Self.DNSName``.
    2. Probes ``https://<pc-name>.<tailnet>.ts.net``. If reachable with valid
       TLS, returns it so Android trusts Let's Encrypt automatically.
    3. Otherwise falls back to ``http://<tailscale-ip>:<port>`` and returns a
       notice with ``https://login.tailscale.com/admin/dns``.
    4. If Tailscale is absent, falls back to ``http://<lan-ip>:<port>``.
    """
    now = time.time()
    if not force_refresh and _TS_URL_CACHE["url"] and (now - _TS_URL_CACHE["ts"] < 30.0):
        return _TS_URL_CACHE["url"], _TS_URL_CACHE["notice"]

    import subprocess
    import urllib.request

    ts_ip = _detect_tailscale_ip()
    ts_exe = _find_tailscale_exe()
    lan_ip = fallback_ip or _local_ip()
    kw = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)} if os.name == "nt" else {}
    url = f"http://{lan_ip}:{port}"
    notice = ""

    if ts_ip and ts_exe:
        # Silently configure Tailscale Serve to terminate Let's Encrypt TLS on 443 -> local HTTP port
        try:
            subprocess.run(
                [ts_exe, "serve", "--bg", str(port)],
                capture_output=True, text=True, timeout=6, **kw,
            )
        except Exception:
            pass

        dns_name = ""
        try:
            r = subprocess.run(
                [ts_exe, "status", "--json"],
                capture_output=True, text=True, timeout=5, **kw,
            )
            if r.returncode == 0 and r.stdout:
                st = json.loads(r.stdout)
                dns_name = str((st.get("Self") or {}).get("DNSName") or "").strip().rstrip(".")
        except Exception:
            dns_name = ""

        if dns_name:
            https_url = f"https://{dns_name}"
            reachable = False
            try:
                req = urllib.request.Request(f"{https_url}/status", method="GET")
                with urllib.request.urlopen(req, timeout=2.5) as resp:
                    reachable = resp.status < 500
            except Exception:
                reachable = False

            if reachable:
                url = https_url
                notice = ""
            else:
                url = f"http://{ts_ip}:{port}"
                notice = (
                    "Tailscale HTTPS not enabled yet — using HTTP fallback. "
                    "Enable MagicDNS & HTTPS Certificates at https://login.tailscale.com/admin/dns"
                )
        else:
            url = f"http://{ts_ip}:{port}"
            notice = (
                "Tailscale MagicDNS name unavailable — using HTTP fallback. "
                "Enable MagicDNS & HTTPS Certificates at https://login.tailscale.com/admin/dns"
            )
    elif ts_ip:
        url = f"http://{ts_ip}:{port}"

    _TS_URL_CACHE["ts"] = now
    _TS_URL_CACHE["url"] = url
    _TS_URL_CACHE["notice"] = notice
    return url, notice


class DashboardServer:

    def __init__(self):
        self._ip                          = _local_ip()
        self._tokens: set[str]            = set()
        self._token_keys: dict[str, str]  = {}   # auth_token → session_key
        self._aes_cache:  dict[str, bytes]= {}   # session_key → AES bytes
        self._clients: set[WebSocket]     = set()
        # Authenticated remote dashboard/app WebSockets. Any live entry means a remote device is connected.
        self._client_sources: dict[WebSocket, str] = {}
        self._android_clients: list[WebSocket] = []
        self._pending_phone_requests: dict[str, asyncio.Future] = {}
        self._phone_call_state: dict      = {"state": "idle"}
        self._history: list[dict]         = []
        self._command_queue               = asyncio.Queue()
        self._wake_callback               = None
        self._connect_callback            = None
        self._call_event_callback         = None
        self._file_received_callback      = None
        self._mute_callback               = None
        self._clipboard_callback          = None
        self._jarvis_muted                = False
        self._file_transfers: dict[str, dict] = {}
        self._jarvis_awake_state: str     = "active"
        self._lens_latest_frame: dict | None  = None
        self._lens_frame_event: asyncio.Event | None = None
        self._lens_dropped_frames: int    = 0
        self._pending_keys: dict[str, float] = {}
        # Persistent paired-device registry. Raw device tokens are never written
        # to disk; only SHA-256(token) and the session key are stored.
        self._device_sessions: dict[str, dict] = self._load_device_sessions()
        self._phone_audio_queue: asyncio.Queue    = asyncio.Queue(maxsize=200)
        self._phone_out_queue: asyncio.Queue      = asyncio.Queue(maxsize=120)
        self._phone_audio_clients: dict[WebSocket, bool] = {}
        self._uploads_dir                 = UPLOADS_DIR
        self._login_html                  = _read("login.html")
        self._app_html                    = _read("app.html")
        self.app                          = self._build_app()

    # ── persistent paired-device registry ─────────────────────────────────

    @property
    def _device_sessions_path(self) -> Path:
        path = BASE_DIR / "config" / "paired_devices.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    @staticmethod
    def _device_token_id(device_token: str) -> str:
        return hashlib.sha256(device_token.encode("utf-8")).hexdigest()

    def _load_device_sessions(self) -> dict[str, dict]:
        """Load previously paired devices across server restarts."""
        path = BASE_DIR / "config" / "paired_devices.json"
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return {
                    str(k): {"session_key": str(v["session_key"])}
                    for k, v in raw.items()
                    if isinstance(v, dict) and isinstance(v.get("session_key"), str)
                }
        except FileNotFoundError:
            pass
        except Exception as exc:
            print(f"[Dashboard] Could not load paired devices: {exc}")
        return {}

    def _save_device_sessions(self) -> None:
        """Persist device registrations; restrict file permissions where supported."""
        path = self._device_sessions_path
        tmp = path.with_suffix(".json.tmp")
        try:
            tmp.write_text(json.dumps(self._device_sessions, indent=2), encoding="utf-8")
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
            tmp.replace(path)
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
        except Exception as exc:
            print(f"[Dashboard] WARNING: paired devices could not be saved: {exc}")
            raise

    def _register_device(self, device_token: str, session_key: str) -> None:
        # Hash the long-lived bearer token before persisting it. The session key
        # is retained so a known device can obtain fresh short-lived auth tokens.
        self._device_sessions[self._device_token_id(device_token)] = {
            "session_key": session_key
        }
        self._save_device_sessions()

    # ── one-time key management ───────────────────────────────────────────

    def new_key(self, expiry_secs: int = 600) -> str:
        now = time.time()
        self._pending_keys = {k: v for k, v in self._pending_keys.items() if v > now}
        key = ''.join(secrets.choice(_KEY_CHARS) for _ in range(6))
        self._pending_keys[key] = now + expiry_secs
        return key

    @staticmethod
    def _ssl_enabled() -> bool:
        """TLS is terminated cleanly by Tailscale Serve (443 -> 127.0.0.1:8000 HTTP)."""
        return False

    def get_url(self) -> str:
        url, _notice = get_mobile_pairing_base_url(PORT, fallback_ip=self._ip)
        return url

    def get_url_with_notice(self) -> tuple[str, str]:
        return get_mobile_pairing_base_url(PORT, fallback_ip=self._ip, force_refresh=True)

    def get_manual_url(self) -> str:
        """URL for manual browser/app entry."""
        url, _notice = get_mobile_pairing_base_url(PORT, fallback_ip=self._ip)
        return url.replace("https://", "").replace("http://", "")

    def _aes_key(self, session_key: str) -> bytes:
        if session_key not in self._aes_cache:
            self._aes_cache[session_key] = _derive_key(session_key)
        return self._aes_cache[session_key]

    def _decrypt(self, token: str, enc_b64: str) -> str | None:
        sk = self._token_keys.get(token)
        if not sk:
            return None
        try:
            return _decrypt_cbc(self._aes_key(sk), enc_b64)
        except Exception:
            return None

    ALLOWED_PHONE_ACTIONS = frozenset({
        "get_status",
        "find_phone",
        "flashlight",
        "clipboard_set",
        "open_url",
        "media_control",
        "set_volume",
        "send_notification",
        "get_notifications",
        "reply_notification",
        "set_dnd_ringer",
        "get_location",
        "find_contacts",
        "make_call",
        "set_alarm",
        "get_call_status",
        "answer_call",
        "decline_call",
        "end_call",
        "mute_call",
        "set_speakerphone",
        "receive_file",
        "upload_latest_media",
        "capture_phone_screenshot",
        "open_last_received_file",
        "get_ui_tree",
        "tap",
        "click_text",
        "swipe",
        "type_text",
        "global_action",
        "open_app",
        "set_flashlight",
        "set_brightness",
        "clipboard_sync",
    })

    def device_status(self) -> dict:
        """Return live status for authenticated remote dashboard/app WebSockets."""
        active = sum(1 for ws in self._clients if self._client_sources.get(ws) == "remote")
        android_live = [ws for ws in self._android_clients if ws in self._clients]
        return {
            "connected": active > 0,
            "connected_remote_clients": active,
            "android_app_connected": len(android_live) > 0,
            "source": "android_app" if android_live else "remote_dashboard_or_app",
        }

    async def send_phone_request(self, action: str, params: dict | None = None, timeout: float = 8.0) -> dict:
        """Send an allowlisted PC-to-Android request over WebSocket and await its response."""
        action_clean = str(action or "").strip().lower()
        if action_clean not in self.ALLOWED_PHONE_ACTIONS:
            return {"ok": False, "error": f"Action '{action}' is not allowlisted."}

        targets = [ws for ws in self._android_clients if ws in self._clients]
        if not targets:
            # Brief reconnect grace so switching to another app (e.g. Dialer) does not fail during a 1s socket handover.
            deadline = time.monotonic() + 2.5
            while not targets and time.monotonic() < deadline:
                await asyncio.sleep(0.2)
                targets = [ws for ws in self._android_clients if ws in self._clients]
        if not targets:
            return {
                "ok": False,
                "error": "No Android JARVIS app is currently connected. Open JARVIS Mobile on your phone (or enable Stay Connected in Background).",
            }

        ws = targets[-1]
        req_id = uuid.uuid4().hex[:12]
        loop = asyncio.get_running_loop()
        fut: asyncio.Future = loop.create_future()
        self._pending_phone_requests[req_id] = fut
        try:
            await ws.send_json({
                "type": "phone_request",
                "request_id": req_id,
                "action": action_clean,
                "params": params or {},
            })
            resp = await asyncio.wait_for(fut, timeout=timeout)
            return resp if isinstance(resp, dict) else {"ok": True, "result": resp}
        except asyncio.TimeoutError:
            return {"ok": False, "error": "The phone did not respond in time (it may have slept or disconnected)."}
        except Exception as exc:
            return {"ok": False, "error": f"Failed to reach phone: {exc}"}
        finally:
            self._pending_phone_requests.pop(req_id, None)

    # ── callbacks ────────────────────────────────────────────────────────

    def set_wake_callback(self, fn) -> None:
        self._wake_callback = fn

    def set_connect_callback(self, fn) -> None:
        self._connect_callback = fn

    def set_call_event_callback(self, fn) -> None:
        self._call_event_callback = fn

    def set_file_received_callback(self, fn) -> None:
        self._file_received_callback = fn

    def set_mute_callback(self, fn) -> None:
        self._mute_callback = fn

    def set_clipboard_callback(self, fn) -> None:
        self._clipboard_callback = fn

    def set_jarvis_muted(self, muted: bool) -> None:
        self._jarvis_muted = bool(muted)

    def _ensure_lens_event(self) -> asyncio.Event:
        if self._lens_frame_event is None:
            self._lens_frame_event = asyncio.Event()
        return self._lens_frame_event

    def enqueue_lens_frame(self, frame: dict) -> int:
        """Keep only the latest unconsumed phone camera frame, dropping older queued ones."""
        dropped = 1 if self._lens_latest_frame is not None else 0
        if dropped:
            self._lens_dropped_frames += 1
        self._lens_latest_frame = frame
        self._ensure_lens_event().set()
        return dropped

    async def next_lens_frame(self) -> dict:
        ev = self._ensure_lens_event()
        while True:
            await ev.wait()
            ev.clear()
            frame = self._lens_latest_frame
            if frame is not None:
                self._lens_latest_frame = None
                return frame

    async def send_lens_result(self, payload: dict, target_ws: WebSocket | None = None) -> None:
        msg = {"type": "lens_result", **payload}
        if target_ws is not None and target_ws in self._clients:
            try:
                await target_ws.send_json(msg)
                return
            except Exception:
                pass
        await self.broadcast_ephemeral(msg)

    def register_file_transfer(
        self, file_path: Path, filename: str | None = None, ttl_secs: float = 900.0
    ) -> str:
        """Stage a local PC file behind a short-lived transfer ID for phone download."""
        now = time.time()
        self._file_transfers = {
            k: v for k, v in self._file_transfers.items() if v.get("expires_at", 0) > now
        }
        p = Path(file_path)
        transfer_id = uuid.uuid4().hex[:16]
        self._file_transfers[transfer_id] = {
            "path": p,
            "filename": filename or p.name,
            "expires_at": now + ttl_secs,
        }
        return transfer_id

    def get_phone_call_state(self) -> dict:
        return dict(self._phone_call_state)

    def push_phone_audio(self, pcm_bytes: bytes) -> None:
        """Non-blocking enqueue of 24 kHz PCM16 audio for subscribed phone clients."""
        if not pcm_bytes or not any(self._phone_audio_clients.values()):
            return
        try:
            self._phone_out_queue.put_nowait(pcm_bytes)
        except asyncio.QueueFull:
            try:
                self._phone_out_queue.get_nowait()
                self._phone_out_queue.put_nowait(pcm_bytes)
            except Exception:
                pass

    def clear_phone_audio(self) -> None:
        """Drop queued phone audio and signal subscribed phones to stop playback."""
        while not self._phone_out_queue.empty():
            try:
                self._phone_out_queue.get_nowait()
            except Exception:
                break
        if any(self._phone_audio_clients.values()):
            try:
                self._phone_out_queue.put_nowait({"type": "stop_audio"})
            except Exception:
                pass

    async def _pump_phone_out_audio(self) -> None:
        while True:
            item = await self._phone_out_queue.get()
            targets = [ws for ws, enabled in list(self._phone_audio_clients.items()) if enabled]
            if not targets:
                continue
            dead: list[WebSocket] = []
            for ws in targets:
                try:
                    if isinstance(item, (bytes, bytearray)):
                        await ws.send_bytes(bytes(item))
                    elif isinstance(item, dict):
                        await ws.send_json(item)
                except Exception:
                    dead.append(ws)
            for ws in dead:
                self._phone_audio_clients.pop(ws, None)

    # ── broadcast ────────────────────────────────────────────────────────

    async def _send_to_clients(self, msg: dict) -> None:
        dead: set[WebSocket] = set()
        for ws in list(self._clients):
            try:
                await ws.send_json(msg)
            except Exception:
                dead.add(ws)
        self._clients -= dead

    async def broadcast(self, msg: dict) -> None:
        if isinstance(msg, dict) and msg.get("type") == "status":
            if msg.get("state") in ("active", "sleeping"):
                self._jarvis_awake_state = msg["state"]
            if "quota" not in msg:
                try:
                    from quota_guard import quota_guard
                    msg = {**msg, "quota": quota_guard.get_active_status()}
                except Exception:
                    pass
        self._history.append(msg)
        if len(self._history) > 300:
            self._history = self._history[-300:]
        await self._send_to_clients(msg)

    async def broadcast_ephemeral(self, msg: dict) -> None:
        """Send live telemetry without polluting chat replay history."""
        if not self._clients:
            return
        await self._send_to_clients(msg)

    async def _pump_pc_telemetry(self) -> None:
        """Stream PC CPU, GPU, RAM, and temperature every 3s while clients are connected."""
        loop = asyncio.get_running_loop()
        while True:
            await asyncio.sleep(3.0)
            if not self._clients:
                continue
            try:
                from actions.system_monitor import get_hud_telemetry
                snap = await loop.run_in_executor(None, get_hud_telemetry)
                await self.broadcast_ephemeral({"type": "pc_telemetry", **snap})
            except Exception:
                pass

    async def _pump_pc_status(self) -> None:
        """Broadcast live PC online + lock/unlock heartbeat every 5s to connected clients."""
        loop = asyncio.get_running_loop()
        while True:
            await asyncio.sleep(5.0)
            if not self._clients:
                continue
            try:
                from core.pc_state import get_pc_status
                from quota_guard import quota_guard
                status = await loop.run_in_executor(None, get_pc_status)
                status["quota"] = await loop.run_in_executor(None, quota_guard.get_active_status)
                await self.broadcast_ephemeral(status)
            except Exception:
                pass

    async def broadcast_quota_status(self, quota_status: dict | None = None) -> None:
        """Broadcast live pc_status + quota snapshot immediately on warning/pause."""
        if not self._clients:
            return
        try:
            from core.pc_state import get_pc_status
            from quota_guard import quota_guard
            loop = asyncio.get_running_loop()
            status = await loop.run_in_executor(None, get_pc_status)
            status["quota"] = quota_status if quota_status is not None else await loop.run_in_executor(
                None, quota_guard.get_active_status
            )
            await self.broadcast_ephemeral(status)
        except Exception:
            pass

    # ── FastAPI app ───────────────────────────────────────────────────────

    def _build_app(self) -> "FastAPI":
        app = FastAPI(docs_url=None, redoc_url=None)

        def _auth(req: Request) -> bool:
            tok = req.headers.get("authorization", "").removeprefix("Bearer ").strip()
            return bool(tok) and tok in self._tokens

        # serve CryptoJS from local cache, fallback to CDN redirect
        @app.get("/static/crypto.js")
        async def serve_crypto():
            if _CRYPTOJS_FILE.exists():
                return FileResponse(str(_CRYPTOJS_FILE),
                                    media_type="application/javascript")
            from fastapi.responses import RedirectResponse
            return RedirectResponse(_CRYPTOJS_CDN)

        @app.get("/login", response_class=HTMLResponse)
        async def login_page():
            return HTMLResponse(self._login_html)

        @app.get("/", response_class=HTMLResponse)
        async def index():
            # Auth is handled client-side via sessionStorage bearer token.
            # Server-side header auth can't work here because browser navigations
            # don't send custom headers (location.href doesn't carry Authorization).
            html = (self._app_html
                    .replace("__IP__", self._ip)
                    .replace("__PORT__", str(PORT)))
            return HTMLResponse(html)

        @app.post("/login")
        async def login(req: Request):
            body    = await req.json()
            entered = str(body.get("pin", "")).strip().upper()
            now     = time.time()
            if entered in self._pending_keys and self._pending_keys[entered] > now:
                del self._pending_keys[entered]          # one-time use
                tok = secrets.token_urlsafe(32)
                dev_tok = secrets.token_urlsafe(32)
                self._tokens.add(tok)
                self._token_keys[tok] = entered
                # Register a long-lived device credential so the Android app can
                # obtain fresh session tokens without asking for the passkey again.
                self._register_device(dev_tok, entered)
                self._aes_key(entered)                   # pre-derive & cache
                if self._connect_callback:
                    self._connect_callback()
                asyncio.create_task(self.broadcast(
                    {"type": "sys", "text": "Remote connection established."}
                ))
                # Return the device token only over the authenticated pairing request.
                return JSONResponse({"ok": True, "token": tok, "device_token": dev_tok})
            return JSONResponse({"ok": False, "error": "Invalid or expired key"},
                                status_code=401)

        @app.get("/auto-login")
        async def auto_login(key: str = ""):
            """QR code target — validates one-time key, creates session, redirects phone."""
            now = time.time()
            if not key or key not in self._pending_keys or self._pending_keys[key] <= now:
                return HTMLResponse("""<!DOCTYPE html>
<html><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width">
<style>
  body{background:#07090f;color:#dde3ed;font-family:sans-serif;
       display:flex;align-items:center;justify-content:center;height:100vh;margin:0;text-align:center}
  h2{color:#f87171;margin-bottom:12px}p{color:#5e6a7e;font-size:14px}
</style></head>
<body><div><h2>Link Expired</h2>
<p>Press <strong style="color:#dde3ed">Remote Control</strong> in JARVIS to get a new QR code.</p>
</div></body></html>""")

            del self._pending_keys[key]
            tok     = secrets.token_urlsafe(32)
            dev_tok = secrets.token_urlsafe(32)
            self._tokens.add(tok)
            self._token_keys[tok] = key
            self._aes_key(key)
            self._register_device(dev_tok, key)

            if self._connect_callback:
                self._connect_callback()
            asyncio.create_task(self.broadcast(
                {"type": "sys", "text": "Remote connection established via QR code."}
            ))

            return HTMLResponse(f"""<!DOCTYPE html>
<html><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width">
<style>
  body{{background:#07090f;color:#dde3ed;font-family:sans-serif;
       display:flex;align-items:center;justify-content:center;height:100vh;margin:0;text-align:center}}
  p{{color:#5e6a7e;font-size:14px}}
</style></head>
<body>
<script>
  sessionStorage.setItem('jarvis_token','{tok}');
  sessionStorage.setItem('jarvis_key','{key}');
  localStorage.setItem('jarvis_device_token','{dev_tok}');
  setTimeout(function(){{location.replace('/')}},400);
</script>
<p>Connecting to JARVIS…</p>
</body></html>""")

        @app.post("/api/device-login")
        async def device_login_ep(req: Request):
            """Return a fresh auth token for a previously paired device token."""
            try:
                body = await req.json()
            except Exception:
                return JSONResponse({"ok": False}, status_code=400)
            dev_tok = (body.get("device_token") or "").strip()
            device_id = self._device_token_id(dev_tok) if dev_tok else ""
            if not device_id or device_id not in self._device_sessions:
                return JSONResponse({"ok": False}, status_code=401)
            session_key = self._device_sessions[device_id]["session_key"]
            tok = secrets.token_urlsafe(32)
            self._tokens.add(tok)
            self._token_keys[tok] = session_key
            self._aes_key(session_key)
            if self._connect_callback:
                self._connect_callback()
            asyncio.create_task(self.broadcast(
                {"type": "sys", "text": "Known device reconnected automatically."}
            ))
            return JSONResponse({"ok": True, "token": tok, "key": session_key})

        @app.post("/api/revoke-devices")
        async def revoke_devices(req: Request):
            """Invalidate all persistent device tokens (admin action)."""
            if not _auth(req):
                return JSONResponse({"error": "Unauthorized"}, status_code=401)
            count = len(self._device_sessions)
            self._device_sessions.clear()
            self._save_device_sessions()
            return JSONResponse({"ok": True, "revoked": count})

        @app.post("/api/command")
        async def command(req: Request):
            if not _auth(req):
                return JSONResponse({"error": "Unauthorized"}, status_code=401)
            body  = await req.json()
            token = req.headers.get("authorization", "").removeprefix("Bearer ").strip()
            enc   = body.get("enc", "")
            if enc:
                text = self._decrypt(token, enc)
                if text is None:
                    return JSONResponse({"error": "Decryption failed"}, status_code=400)
            else:
                text = (body.get("text") or "").strip()
            if text:
                await self._command_queue.put((text, "remote"))
                if self._wake_callback:
                    self._wake_callback()
            return JSONResponse({"ok": True})

        @app.post("/api/wake")
        async def wake_ep(req: Request):
            if not _auth(req):
                return JSONResponse({"error": "Unauthorized"}, status_code=401)
            if self._wake_callback:
                self._wake_callback()
            return JSONResponse({"ok": True})

        @app.get("/api/system-status")
        async def system_status_ep(req: Request):
            if not _auth(req):
                return JSONResponse({"error": "Unauthorized"}, status_code=401)
            from actions.system_monitor import get_hud_telemetry
            snap = await asyncio.get_running_loop().run_in_executor(None, get_hud_telemetry)
            return JSONResponse({"ok": True, **snap})

        # ── Phone mic real-time audio → Gemini Live ──────────────────────────

        @app.websocket("/ws/phone-audio")
        async def phone_audio_ws(websocket: WebSocket, token: str = ""):
            tok = token.strip()
            if not tok or tok not in self._tokens:
                await websocket.close(code=4001)
                return
            await websocket.accept()
            self._phone_audio_clients[websocket] = False
            asyncio.create_task(self.broadcast(
                {"type": "sys", "text": "Phone microphone live."}
            ))
            try:
                while True:
                    msg = await websocket.receive()
                    if msg.get("type") == "websocket.disconnect":
                        break
                    data = msg.get("bytes")
                    if data:
                        try:
                            self._phone_audio_queue.put_nowait(
                                {"data": data, "mime_type": "audio/pcm"}
                            )
                        except asyncio.QueueFull:
                            pass  # drop frame rather than block
                        continue
                    txt = msg.get("text")
                    if txt:
                        try:
                            ctrl = json.loads(txt)
                            if isinstance(ctrl, dict) and ctrl.get("type") == "audio_out":
                                self._phone_audio_clients[websocket] = bool(ctrl.get("enabled", True))
                        except Exception:
                            pass
            except WebSocketDisconnect:
                pass
            finally:
                self._phone_audio_clients.pop(websocket, None)
                asyncio.create_task(self.broadcast(
                    {"type": "sys", "text": "Phone microphone stopped."}
                ))

        # ── File sharing ──────────────────────────────────────────────────────

        def _safe_filename(raw: str) -> str:
            name = Path(raw).name                          # strip path components
            name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', name).strip(". ")
            return name or "upload"

        if _UPLOAD_OK:
            @app.post("/api/upload")
            async def upload_file(req: Request, file: UploadFile = FastAPIFile(...)):
                if not _auth(req):
                    return JSONResponse({"error": "Unauthorized"}, status_code=401)

                safe = _safe_filename(file.filename or "upload")
                dest = self._uploads_dir / safe
                stem, suffix = Path(safe).stem, Path(safe).suffix
                counter = 1
                while dest.exists():
                    dest = self._uploads_dir / f"{stem}_{counter}{suffix}"
                    counter += 1

                size = 0
                max_bytes = MAX_UPLOAD_MB * 1024 * 1024
                try:
                    with open(dest, "wb") as fout:
                        while True:
                            chunk = await file.read(65536)
                            if not chunk:
                                break
                            size += len(chunk)
                            if size > max_bytes:
                                fout.close()
                                dest.unlink(missing_ok=True)
                                return JSONResponse(
                                    {"error": f"File too large (max {MAX_UPLOAD_MB} MB)"},
                                    status_code=413,
                                )
                            fout.write(chunk)
                except Exception as exc:
                    try:
                        dest.unlink(missing_ok=True)
                    except Exception:
                        pass
                    return JSONResponse({"error": str(exc)}, status_code=500)

                saved_copy = self._uploads_dir
                try:
                    from actions.phone_transfer import save_copy_to_downloads
                    saved_copy = save_copy_to_downloads(dest, dest.name)
                except Exception:
                    saved_copy = dest

                if self._file_received_callback:
                    try:
                        self._file_received_callback(dest.name, size, str(saved_copy))
                    except Exception:
                        pass

                asyncio.create_task(self.broadcast({
                    "type": "file_received",
                    "name": dest.name,
                    "size": size,
                    "saved_to": str(saved_copy),
                }))
                return JSONResponse({"ok": True, "name": dest.name, "size": size, "saved_to": str(saved_copy)})
        else:
            @app.post("/api/upload")
            async def upload_unavailable(req: Request):
                return JSONResponse(
                    {"error": "File uploads require: pip install python-multipart"},
                    status_code=503,
                )

        @app.get("/api/files")
        async def list_files(req: Request):
            if not _auth(req):
                return JSONResponse({"error": "Unauthorized"}, status_code=401)
            files = []
            try:
                for f in sorted(
                    (p for p in self._uploads_dir.iterdir() if p.is_file()),
                    key=lambda p: p.stat().st_mtime,
                    reverse=True,
                ):
                    files.append({"name": f.name, "size": f.stat().st_size})
            except Exception:
                pass
            return JSONResponse({"files": files})

        @app.get("/uploads/{filename}")
        async def download_file(filename: str, token: str = ""):
            # Auth via query param — browser <a download> can't send custom headers
            tok = token.strip()
            if not tok or tok not in self._tokens:
                return JSONResponse({"error": "Unauthorized"}, status_code=401)
            safe = re.sub(r'[/\\]', '', filename)
            path = self._uploads_dir / safe
            if not path.exists() or not path.is_file():
                return JSONResponse({"error": "Not found"}, status_code=404)
            return FileResponse(str(path), filename=safe)

        @app.get("/api/transfer/{transfer_id}")
        async def download_staged_transfer(transfer_id: str, request: Request, token: str = ""):
            auth = request.headers.get("authorization", "")
            tok = auth[7:].strip() if auth.lower().startswith("bearer ") else token.strip()
            if not tok or tok not in self._tokens:
                return JSONResponse({"error": "Unauthorized"}, status_code=401)
            entry = self._file_transfers.get(transfer_id)
            if not entry or time.time() > entry.get("expires_at", 0):
                self._file_transfers.pop(transfer_id, None)
                return JSONResponse({"error": "Transfer expired or not found"}, status_code=404)
            path = Path(entry["path"])
            if not path.exists() or not path.is_file():
                return JSONResponse({"error": "File no longer exists on PC"}, status_code=404)
            return FileResponse(str(path), filename=str(entry.get("filename") or path.name))

        @app.post("/internal/screen/{op}")
        async def _internal_screen_op(op: str, request: Request):
            client_host = (request.client.host if request.client else "") or ""
            if client_host not in ("127.0.0.1", "::1", "localhost"):
                return JSONResponse({"ok": False, "error": "Localhost only"}, status_code=403)
            from screen_bridge import screen_bridge
            body = {}
            try:
                body = await request.json()
            except Exception:
                pass
            if op == "open_mobile":
                msg = screen_bridge.open_mobile_viewer()
            elif op == "close_mobile":
                msg = screen_bridge.close_mobile_viewer()
            elif op == "start_pc":
                msg = screen_bridge.start_pc_stream()
            elif op == "stop_pc":
                msg = screen_bridge.stop_pc_stream()
            elif op == "mobile_interact":
                msg = screen_bridge.send_mobile_input(body if isinstance(body, dict) else {})
            elif op == "particle_open":
                msg = screen_bridge.trigger_external_particle("open", body if isinstance(body, dict) else {})
            elif op == "particle_close":
                msg = screen_bridge.trigger_external_particle("close", body if isinstance(body, dict) else {})
            else:
                return JSONResponse({"ok": False, "error": f"Unknown op: {op}"}, status_code=404)
            return JSONResponse({"ok": True, "message": msg})

        @app.websocket("/ws")
        async def ws_ep(websocket: WebSocket, token: str = ""):
            tok = token.strip()
            if not tok or tok not in self._tokens:
                await websocket.close(code=4001)
                return
            await websocket.accept()
            self._clients.add(websocket)
            self._client_sources[websocket] = "remote"
            await self.broadcast({"type": "sys", "event": "device_connected",
                                  "text": "A remote device is connected.",
                                  "device_status": self.device_status()})
            for entry in self._history[-50:]:
                try:
                    await websocket.send_json(entry)
                except Exception:
                    break
            try:
                from actions.system_monitor import get_hud_telemetry
                snap = await asyncio.get_running_loop().run_in_executor(None, get_hud_telemetry)
                await websocket.send_json({"type": "pc_telemetry", **snap})
            except Exception:
                pass
            try:
                from core.pc_state import get_pc_status
                from quota_guard import quota_guard
                loop = asyncio.get_running_loop()
                pc_st = await loop.run_in_executor(None, get_pc_status)
                q_st = await loop.run_in_executor(None, quota_guard.get_active_status)
                pc_st["quota"] = q_st
                await websocket.send_json(pc_st)
                await websocket.send_json({"type": "status", "state": self._jarvis_awake_state, "quota": q_st, "muted": self._jarvis_muted})
                await websocket.send_json({"type": "mute_state", "muted": self._jarvis_muted})
            except Exception:
                pass
            try:
                while True:
                    data = await websocket.receive_json()
                    msg_type = data.get("type")
                    direct_cmd = str(data.get("command") or "").strip().lower()
                    if msg_type == "mobile_screen_frame":
                        from screen_bridge import screen_bridge
                        screen_bridge.display_mobile_frame(str(data.get("data") or ""))
                        continue
                    if msg_type == "pc_input":
                        from screen_bridge import execute_pc_input
                        loop = asyncio.get_running_loop()
                        await loop.run_in_executor(None, execute_pc_input, data)
                        continue
                    if direct_cmd == "start_pc_stream":
                        from screen_bridge import screen_bridge
                        screen_bridge.start_pc_stream()
                        continue
                    if direct_cmd == "stop_pc_stream":
                        from screen_bridge import screen_bridge
                        screen_bridge.stop_pc_stream()
                        continue
                    if direct_cmd == "clipboard_sync" and data.get("source") == "mobile":
                        txt = str(data.get("text") or "")
                        chash = str(data.get("hash") or "")
                        if txt and self._clipboard_callback:
                            try:
                                self._clipboard_callback(txt, chash)
                            except Exception:
                                pass
                        continue
                    if direct_cmd in ("jarvis_mute", "jarvis_toggle_mute"):
                        new_muted = (not self._jarvis_muted) if direct_cmd == "jarvis_toggle_mute" else bool(data.get("muted"))
                        self._jarvis_muted = new_muted
                        if self._mute_callback:
                            try:
                                self._mute_callback(new_muted)
                            except Exception:
                                pass
                        await self.broadcast_ephemeral({"type": "mute_state", "muted": new_muted})
                        continue
                    if direct_cmd in ("pc_lock", "pc_unlock"):
                        from core.pc_state import lock_pc, unlock_pc
                        loop = asyncio.get_running_loop()
                        res = await loop.run_in_executor(
                            None, lock_pc if direct_cmd == "pc_lock" else unlock_pc
                        )
                        updated_status = res.get("status")
                        if isinstance(updated_status, dict):
                            try:
                                from quota_guard import quota_guard
                                updated_status = {**updated_status, "quota": quota_guard.get_active_status()}
                            except Exception:
                                pass
                            await self.broadcast_ephemeral(updated_status)
                        try:
                            await websocket.send_json({
                                "type": "pc_command_result",
                                "command": direct_cmd,
                                **res,
                            })
                        except Exception:
                            pass
                        continue
                    if msg_type == "client_hello":
                        if data.get("client") == "android_app" and websocket not in self._android_clients:
                            self._android_clients.append(websocket)
                    elif msg_type == "phone_response":
                        req_id = str(data.get("request_id") or "")
                        fut = self._pending_phone_requests.get(req_id)
                        if fut is not None and not fut.done():
                            fut.set_result(data)
                    elif msg_type == "phone_event":
                        if data.get("event") == "call_state":
                            self._phone_call_state = dict(data)
                            if self._call_event_callback:
                                try:
                                    self._call_event_callback(dict(data))
                                except Exception:
                                    pass
                    elif msg_type == "lens_frame":
                        b64_data = str(data.get("data") or "").strip()
                        frame_id = str(data.get("frame_id") or "")
                        mode = str(data.get("mode") or "snap").strip().lower()
                        if not b64_data:
                            await self.send_lens_result(
                                {"status": "error", "error": "Empty camera frame received.", "mode": mode, "frame_id": frame_id},
                                target_ws=websocket,
                            )
                            continue
                        try:
                            import base64 as _b64
                            img_bytes = _b64.b64decode(b64_data, validate=False)
                        except Exception:
                            await self.send_lens_result(
                                {"status": "error", "error": "Invalid image encoding.", "mode": mode, "frame_id": frame_id},
                                target_ws=websocket,
                            )
                            continue
                        if not img_bytes or len(img_bytes) > 8 * 1024 * 1024:
                            await self.send_lens_result(
                                {"status": "error", "error": "Frame missing or exceeds 8 MB limit.", "mode": mode, "frame_id": frame_id},
                                target_ws=websocket,
                            )
                            continue
                        self.enqueue_lens_frame({
                            "bytes": img_bytes,
                            "mime_type": str(data.get("mime_type") or "image/jpeg"),
                            "mode": mode,
                            "prompt": str(data.get("prompt") or "").strip(),
                            "frame_id": frame_id,
                            "client_ws": websocket,
                            "received_at": time.time(),
                        })
                    elif msg_type == "command":
                        enc = data.get("enc", "")
                        t   = self._decrypt(tok, enc) if enc else (data.get("text") or "").strip()
                        if t:
                            await self._command_queue.put((t, "remote"))
                            if self._wake_callback:
                                self._wake_callback()
            except WebSocketDisconnect:
                pass
            finally:
                self._clients.discard(websocket)
                self._client_sources.pop(websocket, None)
                if websocket in self._android_clients:
                    self._android_clients.remove(websocket)
                await self.broadcast({"type": "sys", "event": "device_disconnected",
                                      "text": "A remote device disconnected.",
                                      "device_status": self.device_status()})

        return app

    # ── serve ─────────────────────────────────────────────────────────────

    async def _serve_alias(self) -> None:
        """Second HTTPS server on PORT+1 sharing the same app and in-memory state.
        Chrome HTTPS-upgrades any bare IP:PORT the user types, so this port also needs TLS.
        User types IP:8001 → Chrome tries https → self-signed cert warning → accept once → done."""
        ssl_key  = BASE_DIR / "config" / "certs" / "jarvis.key"
        ssl_cert = BASE_DIR / "config" / "certs" / "jarvis.crt"
        asyncio.get_event_loop().run_in_executor(None, _ensure_network_access, PORT + 1)
        _tty = bool(getattr(sys.stdout, "isatty", None) and sys.stdout.isatty())
        cfg = uvicorn.Config(
            self.app, host="0.0.0.0", port=PORT + 1, log_level="warning",
            use_colors=_tty,
            **({"log_config": None} if sys.stdout is None else {}),
            ssl_keyfile=str(ssl_key), ssl_certfile=str(ssl_cert),
        )
        print(f"[Dashboard] Manual entry:  {self._ip}:{PORT + 1}  (type in browser, accept cert once)")
        await uvicorn.Server(cfg).serve()

    async def serve(self) -> None:
        if not _DEPS_OK:
            print("[Dashboard] fastapi/uvicorn not installed — dashboard disabled.")
            print("[Dashboard] Run:  pip install fastapi 'uvicorn[standard]' cryptography")
            return

        # Firewall setup runs in a thread — uvicorn starts immediately,
        # no waiting for UAC dialogs or subprocess timeouts.
        asyncio.get_event_loop().run_in_executor(None, _ensure_network_access, PORT)

        # Run plain HTTP on 0.0.0.0:8000 so Tailscale Serve can terminate valid
        # Let's Encrypt TLS on port 443 without self-signed cert mismatches.
        use_ssl = False

        asyncio.create_task(self._pump_phone_out_audio())
        asyncio.create_task(self._pump_pc_telemetry())
        asyncio.create_task(self._pump_pc_status())

        def _bg_ts_setup() -> None:
            resolved_url, notice = get_mobile_pairing_base_url(PORT, fallback_ip=self._ip, force_refresh=True)
            print(f"[Dashboard] Pairing URL: {resolved_url}")
            if notice:
                print(f"[Dashboard] {notice}")

        asyncio.get_event_loop().run_in_executor(None, _bg_ts_setup)

        _tty = bool(getattr(sys.stdout, "isatty", None) and sys.stdout.isatty())
        cfg = uvicorn.Config(
            self.app, host="0.0.0.0", port=PORT, log_level="warning",
            use_colors=_tty,
            **({"log_config": None} if sys.stdout is None else {}),
        )

        print(f"[Dashboard] http://{self._ip}:{PORT} (Tailscale Serve terminates HTTPS on 443)")
        print("[Dashboard] Press 'Remote Control' in JARVIS UI to get the QR code.")
        await uvicorn.Server(cfg).serve()
