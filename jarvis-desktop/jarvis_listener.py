"""
JARVIS Background Wake Listener (Whisper tiny.en + OpenWakeWord Edition)
=======================================================================
Listens continuously in the Windows background (no Vosk, 100% local) for:
  - "Wake up Jarvis" / "Wake Jarvis" (Silero-VAD gated faster-whisper tiny.en)
  - "Hey Jarvis" (OpenWakeWord ONNX + Silero VAD + Whisper backup)

Reliability features:
  - Driver-verified mic selection (AB13X USB earphones -> Intel built-in mic,
    preferring DirectSound/MME, skipping VB-Audio virtual cables).
  - 4-second audio heartbeat watchdog: auto-recovers after Windows Sleep/Wake
    or earphone unplug/replug.
  - Strict single-instance Windows Mutex.
  - Pure GUI launch via pythonw.exe (no terminal popup) + never kills a
    minimized/tray-hidden JARVIS process.
  - Post-close cooldown so closing JARVIS never immediately reopens it.
"""

from __future__ import annotations

from collections import deque
import ctypes
from datetime import datetime
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import queue
import re
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from urllib.parse import urlparse

PROJECT_DIR = Path(__file__).resolve().parent
if str(PROJECT_DIR) not in sys.path:
    sys.path.insert(0, str(PROJECT_DIR))

import numpy as np
import psutil
import sounddevice as sd
from openwakeword.model import Model

try:
    import win32con
    import win32gui
    import win32process
    HAS_WIN32 = True
except ImportError:
    HAS_WIN32 = False

# ── Configuration ────────────────────────────────────────────────────────────
WAKE_MODEL_NAME = "hey_jarvis"
WHISPER_MODEL_NAME = "tiny.en"
SAMPLE_RATE = 16000
CHUNK_SIZE = 1280              # 80 ms frames required by OpenWakeWord
THRESHOLD = 0.65               # OpenWakeWord confidence threshold
VAD_THRESHOLD = 0.35           # Silero VAD gate inside OpenWakeWord
SEGMENT_VAD_THRESHOLD = 0.35   # Speech start/keep threshold for Whisper segmenter
MIN_SPEECH_RMS = 70.0          # Real Intel desk mic ambient is ~15 RMS; speech is ~80-1500
REQUIRED_HITS = 2
HIT_WINDOW = 3
WAKE_PHRASES = (
    "wake up jarvis",
    "wakeup jarvis",
    "wake up jarvice",
    "wake up jarves",
    "wake jarvis",
    "hey jarvis",
)
DEBOUNCE_SECONDS = 5.0
LAUNCH_COOLDOWN = 10.0
POST_CLOSE_COOLDOWN = 8.0
AUDIO_STALL_TIMEOUT = 4.0      # Reopen stream if no frames arrive for 4s
WAKE_HTTP_PORT = 8766          # Tailscale/LAN remote wake bridge port
LOG_FILE = PROJECT_DIR / "jarvis_listener.log"

MUTEX_NAME = "Global\\JARVIS_WakeListener_Singleton_Mutex"
_VIRTUAL_MARKERS = ("cable output", "vb-audio")
_PSEUDO_MARKERS = ("sound mapper", "primary sound")

_mutex_handle = None
_launched_jarvis_proc: subprocess.Popen | None = None


def acquire_single_instance_lock() -> bool:
    global _mutex_handle
    kernel32 = ctypes.windll.kernel32
    ERROR_ALREADY_EXISTS = 183
    _mutex_handle = kernel32.CreateMutexW(None, False, MUTEX_NAME)
    return kernel32.GetLastError() != ERROR_ALREADY_EXISTS


def log(msg: str) -> None:
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{now}] [JARVIS-Listener] {msg}"
    try:
        print(line, flush=True)
    except Exception:
        pass
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def handle_unhandled_exception(exc_type, exc_value, exc_traceback):
    err = "".join(traceback.format_exception(exc_type, exc_value, exc_traceback))
    log(f"FATAL UNHANDLED EXCEPTION:\n{err}")


sys.excepthook = handle_unhandled_exception


def _probe_input_device(idx: int) -> bool:
    """Verify the input endpoint actually opens at 16 kHz mono int16."""
    st = None
    try:
        st = sd.InputStream(
            samplerate=SAMPLE_RATE,
            channels=1,
            dtype="int16",
            blocksize=CHUNK_SIZE,
            device=idx,
            callback=lambda *_a: None,
        )
        st.start()
        return True
    except Exception:
        return False
    finally:
        if st is not None:
            try:
                st.stop()
                st.close()
            except Exception:
                pass


def find_preferred_microphone() -> tuple[int | None, str, str]:
    """Pick AB13X USB earphone mic first, then Intel built-in mic, then physical fallback."""
    try:
        devices = list(sd.query_devices())
        apis = [str(a.get("name") or "").lower() for a in sd.query_hostapis()]
    except Exception as e:
        log(f"Error querying audio devices: {e}")
        return None, "System Default", "default"

    candidates: list[tuple[int, str, str]] = []
    for idx, d in enumerate(devices):
        if d.get("max_input_channels", 0) <= 0:
            continue
        name = str(d.get("name") or "").strip()
        low = name.lower()
        if any(m in low for m in _VIRTUAL_MARKERS) or any(p in low for p in _PSEUDO_MARKERS):
            continue
        host_idx = d.get("hostapi", -1)
        api_name = apis[host_idx] if 0 <= host_idx < len(apis) else ""
        candidates.append((idx, name, api_name))

    api_order = ("directsound", "mme", "wasapi", None)
    for marker, kind in (("ab13x", "ab13x"), ("intel", "intel"), ("", "other")):
        for want_api in api_order:
            for idx, name, api_name in candidates:
                if marker and marker not in name.lower():
                    continue
                if want_api is not None and want_api not in api_name:
                    continue
                if _probe_input_device(idx):
                    return idx, name, kind

    return None, "System Default", "default"


def _normalize_transcript(text: str) -> str:
    cleaned = re.sub(r"[^a-z\s]", " ", text.lower())
    return " ".join(cleaned.split())


def _match_wake_phrase(text: str) -> str | None:
    norm = _normalize_transcript(text)
    if not norm:
        return None
    for phrase in WAKE_PHRASES:
        if phrase in norm:
            return phrase
    return None


class WhisperWakeRecognizer:
    """Offline faster-whisper tiny.en wake-phrase classifier (CPU int8, ~0.2s/clip)."""

    def __init__(self) -> None:
        self._model = None

    def start(self) -> bool:
        try:
            from faster_whisper import WhisperModel
            try:
                self._model = WhisperModel(
                    WHISPER_MODEL_NAME,
                    device="cpu",
                    compute_type="int8",
                    local_files_only=True,
                )
            except Exception:
                self._model = WhisperModel(
                    WHISPER_MODEL_NAME,
                    device="cpu",
                    compute_type="int8",
                )
            return True
        except Exception as e:
            log(f"Whisper wake recognizer failed to load: {e}")
            self._model = None
            return False

    def check_pcm_segment(self, pcm_int16: np.ndarray) -> tuple[str | None, str]:
        """Transcribe a 16 kHz mono int16 speech clip. Returns (matched_phrase, transcript)."""
        if self._model is None or pcm_int16.size < int(SAMPLE_RATE * 0.40):
            return None, ""

        audio = pcm_int16.astype(np.float32) / 32768.0
        peak = float(np.max(np.abs(audio))) if audio.size else 0.0
        if peak < 0.004:
            return None, ""
        # Gentle boost capped at 4x for desk distance without amplifying faint noise
        if peak < 0.45:
            audio = np.clip(audio * min(0.55 / peak, 4.0), -1.0, 1.0)

        try:
            segments, _ = self._model.transcribe(
                audio,
                language="en",
                beam_size=1,
                best_of=1,
                condition_on_previous_text=False,
                initial_prompt="Wake up Jarvis.",
                vad_filter=False,
            )
            texts: list[str] = []
            for seg in segments:
                if getattr(seg, "no_speech_prob", 0.0) > 0.72:
                    continue
                t = (seg.text or "").strip()
                if t:
                    texts.append(t)
            full_text = " ".join(texts).strip()
            return _match_wake_phrase(full_text), full_text
        except Exception as e:
            log(f"Whisper transcribe error: {e}")
            return None, ""


def get_jarvis_pid() -> int | None:
    """Return PID of running main.py if alive, else None."""
    global _launched_jarvis_proc
    if _launched_jarvis_proc is not None:
        if _launched_jarvis_proc.poll() is None:
            return _launched_jarvis_proc.pid
        _launched_jarvis_proc = None

    current_pid = os.getpid()
    for p in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            if p.pid == current_pid:
                continue
            name = (p.info.get("name") or "").lower()
            if "python" in name:
                cmd = " ".join(str(c) for c in (p.info.get("cmdline") or [])).lower()
                if "main.py" in cmd and "jarvis_listener" not in cmd:
                    return p.info["pid"]
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            pass
    return None


def activate_jarvis_window(target_pid: int) -> bool:
    """Bring the running JARVIS window to the foreground (checks minimized windows too)."""
    if not HAS_WIN32 or target_pid is None:
        return False

    found_hwnds: list[int] = []

    def _enum_cb(hwnd, _):
        try:
            _, win_pid = win32process.GetWindowThreadProcessId(hwnd)
            if win_pid == target_pid:
                title = win32gui.GetWindowText(hwnd).strip()
                if title and "jarvis" in title.lower():
                    found_hwnds.append(hwnd)
        except Exception:
            pass

    try:
        win32gui.EnumWindows(_enum_cb, None)
        if not found_hwnds:
            return False

        target_hwnd = found_hwnds[0]
        try:
            win32gui.ShowWindow(target_hwnd, win32con.SW_RESTORE)
            win32gui.BringWindowToTop(target_hwnd)
        except Exception as e:
            log(f"Notice restoring window: {e}")
        try:
            win32gui.SetForegroundWindow(target_hwnd)
        except Exception:
            pass
        return True
    except Exception as e:
        log(f"Notice during window activation: {e}")
        return False


def launch_main_jarvis() -> int | None:
    global _launched_jarvis_proc
    main_script = PROJECT_DIR / "main.py"
    py_exe = sys.executable

    if not py_exe.lower().endswith("pythonw.exe"):
        candidate = py_exe[:-4] + "w.exe"
        if os.path.exists(candidate):
            py_exe = candidate

    log(f"Launching JARVIS via {Path(py_exe).name}...")
    _launched_jarvis_proc = subprocess.Popen(
        [py_exe, str(main_script)],
        cwd=str(PROJECT_DIR),
        creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
    )
    log(f"JARVIS started successfully (PID {_launched_jarvis_proc.pid}).")
    return _launched_jarvis_proc.pid


_wake_http_lock = threading.Lock()
_last_remote_wake_ts = 0.0


def _is_valid_device_token(raw_token: str) -> bool:
    """Validate against config/paired_devices.json SHA-256 hashes (shared with dashboard/server.py)."""
    tok = (raw_token or "").strip()
    if not tok:
        return False
    paired_path = PROJECT_DIR / "config" / "paired_devices.json"
    if not paired_path.exists():
        return False
    try:
        data = json.loads(paired_path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return False
        # Support direct {sha256: {session_key: ...}} (dashboard/server.py) or nested {"devices": ...}
        devices = data.get("devices") if isinstance(data.get("devices"), dict) else data
        tok_hash = hashlib.sha256(tok.encode("utf-8")).hexdigest()
        entry = devices.get(tok_hash)
        return isinstance(entry, dict) and bool(entry.get("session_key"))
    except Exception as e:
        log(f"Paired device verification error: {e}")
        return False


def _trigger_running_dashboard_wake() -> None:
    """If main.py dashboard is already alive locally, signal its /api/wake without spawning a duplicate."""
    import urllib.request

    for scheme in ("https", "http"):
        req = urllib.request.Request(
            f"{scheme}://127.0.0.1:8000/api/wake",
            data=b"{}",
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        try:
            ctx = ssl._create_unverified_context() if scheme == "https" else None
            with urllib.request.urlopen(req, timeout=1.5, context=ctx):
                return
        except Exception:
            continue


def handle_remote_wake_request(device_token: str) -> tuple[int, dict]:
    """Authenticate and wake/launch main.py exactly once (strict anti-duplicate lock)."""
    global _last_remote_wake_ts
    if not _is_valid_device_token(device_token):
        return 401, {"ok": False, "error": "Unauthorized device token"}

    with _wake_http_lock:
        pid = get_jarvis_pid()
        if pid is not None:
            activate_jarvis_window(pid)
            return 200, {
                "ok": True,
                "already_running": True,
                "launched": False,
                "pid": pid,
                "message": "JARVIS is already running.",
            }

        now = time.monotonic()
        if (now - _last_remote_wake_ts) < 4.0:
            return 200, {
                "ok": True,
                "already_running": False,
                "launched": False,
                "starting": True,
                "message": "JARVIS launch already in progress.",
            }

        _last_remote_wake_ts = now
        new_pid = launch_main_jarvis()
        return 200, {
            "ok": True,
            "already_running": False,
            "launched": True,
            "pid": new_pid,
            "message": "JARVIS launched.",
        }


def _ensure_wake_firewall_rule(port: int = WAKE_HTTP_PORT) -> None:
    """Best-effort Windows Firewall allow rule for remote Tailscale wake port."""
    if os.name != "nt":
        return
    rule_name = f"JARVIS Wake Listener Port {port}"
    try:
        r = subprocess.run(
            ["netsh", "advfirewall", "firewall", "show", "rule", f"name={rule_name}"],
            capture_output=True, text=True, timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if r.returncode == 0 and "No rules match" not in r.stdout:
            return
    except Exception:
        return

    try:
        cmd = (
            f'netsh advfirewall firewall add rule name="{rule_name}" '
            f'protocol=TCP dir=in localport={port} action=allow'
        )
        # Try non-elevated first; if denied, request one-time UAC elevation
        r2 = subprocess.run(
            cmd, shell=True, capture_output=True, timeout=6,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if r2.returncode == 0:
            log(f"Firewall rule added for port {port}.")
            return
        fd, bat_path = tempfile.mkstemp(suffix=".bat", prefix="jarvis_wake_fw_")
        os.write(fd, f"@echo off\r\n{cmd}\r\n".encode("mbcs"))
        os.close(fd)
        ctypes.windll.shell32.ShellExecuteW(None, "runas", bat_path, None, None, 0)
    except Exception as e:
        log(f"Wake firewall check notice: {e}")


def start_remote_wake_server(port: int = WAKE_HTTP_PORT) -> ThreadingHTTPServer | None:
    """Start daemon HTTPS (or HTTP fallback) wake bridge for JARVIS Mobile over Tailscale."""

    class _WakeHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args) -> None:
            pass

        def _send_json(self, code: int, payload: dict) -> None:
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _extract_token(self, body_dict: dict | None = None) -> str:
            auth = str(self.headers.get("Authorization") or "").strip()
            if auth.lower().startswith("bearer "):
                return auth[7:].strip()
            hdr_tok = str(self.headers.get("X-Device-Token") or "").strip()
            if hdr_tok:
                return hdr_tok
            if isinstance(body_dict, dict):
                return str(body_dict.get("device_token") or "").strip()
            return ""

        def do_GET(self) -> None:
            path = urlparse(self.path).path.rstrip("/") or "/"
            if path in ("/status", "/wake/status"):
                pid = get_jarvis_pid()
                self._send_json(200, {
                    "ok": True,
                    "service": "jarvis_wake_listener",
                    "jarvis_running": pid is not None,
                    "pid": pid,
                })
                return
            self._send_json(404, {"ok": False, "error": "Not found"})

        def do_POST(self) -> None:
            path = urlparse(self.path).path.rstrip("/") or "/"
            if path != "/wake":
                self._send_json(404, {"ok": False, "error": "Not found"})
                return
            try:
                length = int(self.headers.get("Content-Length") or "0")
            except ValueError:
                length = 0
            length = max(0, min(length, 16384))
            raw_body = self.rfile.read(length) if length else b"{}"
            try:
                body = json.loads(raw_body.decode("utf-8")) if raw_body.strip() else {}
            except Exception:
                body = {}
            tok = self._extract_token(body)
            code, resp = handle_remote_wake_request(tok)
            log(f"Remote wake HTTP {code}: {resp.get('message')}")
            self._send_json(code, resp)

    try:
        server = ThreadingHTTPServer(("0.0.0.0", port), _WakeHandler)
    except Exception as e:
        log(f"Remote wake server could not bind port {port}: {e}")
        return None

    cert_file = PROJECT_DIR / "config" / "certs" / "jarvis.crt"
    key_file = PROJECT_DIR / "config" / "certs" / "jarvis.key"
    scheme = "http"
    if cert_file.exists() and key_file.exists():
        try:
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(certfile=str(cert_file), keyfile=str(key_file))
            server.socket = ctx.wrap_socket(server.socket, server_side=True)
            scheme = "https"
        except Exception as e:
            log(f"Wake TLS setup fell back to HTTP: {e}")

    t = threading.Thread(target=server.serve_forever, daemon=True, name="WakeHttpBridge")
    t.start()
    log(f"Remote wake bridge listening on {scheme}://0.0.0.0:{port}/wake")
    return server


def on_wake_detected(phrase: str, score: float) -> None:
    log(f">>> '{phrase}' DETECTED! (Confidence: {score:.3f}) <<<")

    pid = get_jarvis_pid()
    if pid is not None:
        focused = activate_jarvis_window(pid)
        if focused:
            log(f"JARVIS is already running (PID {pid}). Brought window to front.")
        else:
            log(f"JARVIS is already running (PID {pid}). Keeping active session.")
        return

    launch_main_jarvis()


def run_listener() -> None:
    if not acquire_single_instance_lock():
        log("Another instance of JARVIS Wake Listener is already running. Exiting.")
        return

    log("=" * 65)
    log("JARVIS Background Wake Listener Active")
    log(f"Project directory: {PROJECT_DIR}")
    log(f"Wake phrases: 'Wake up Jarvis' (Whisper {WHISPER_MODEL_NAME}), 'Hey Jarvis' (OWW>={THRESHOLD})")
    log("=" * 65)

    try:
        try:
            model = Model(
                wakeword_models=[WAKE_MODEL_NAME],
                vad_threshold=VAD_THRESHOLD,
                inference_framework="onnx",
            )
            log("Wake model + Silero VAD loaded successfully.")
        except Exception:
            model = Model(wakeword_models=[WAKE_MODEL_NAME], inference_framework="onnx")
            log("Wake model loaded successfully (without VAD).")
    except Exception as e:
        log(f"Fatal: Failed to load wake model: {e}")
        return

    whisper_engine = WhisperWakeRecognizer()
    if whisper_engine.start():
        log(f"Offline Whisper '{WHISPER_MODEL_NAME}' ('Wake up Jarvis') recognizer ready.")
    else:
        log("Warning: Whisper recognizer unavailable — falling back to 'Hey Jarvis' only.")

    audio_queue: queue.Queue[np.ndarray | None] = queue.Queue(maxsize=120)
    phrase_queue: queue.Queue[np.ndarray | None] = queue.Queue(maxsize=4)
    stop_event = threading.Event()
    trigger_lock = threading.Lock()
    last_trigger_time = 0.0
    last_launch_time = 0.0
    last_jarvis_alive_time = time.time() if get_jarvis_pid() is not None else 0.0
    was_jarvis_running = get_jarvis_pid() is not None
    last_audio_time = time.monotonic()

    def try_trigger(phrase: str, score: float) -> bool:
        nonlocal last_trigger_time, last_launch_time
        now = time.time()
        with trigger_lock:
            if (now - last_trigger_time) < DEBOUNCE_SECONDS:
                return False
            if (now - last_launch_time) < LAUNCH_COOLDOWN:
                return False
            if get_jarvis_pid() is None and last_jarvis_alive_time > 0.0:
                if (now - last_jarvis_alive_time) < POST_CLOSE_COOLDOWN:
                    return False
            last_trigger_time = now
            if get_jarvis_pid() is None:
                last_launch_time = now
        on_wake_detected(phrase, score)
        return True

    def phrase_worker() -> None:
        while not stop_event.is_set():
            try:
                seg = phrase_queue.get(timeout=0.3)
                if seg is None:
                    break
                matched, transcript = whisper_engine.check_pcm_segment(seg)
                if transcript:
                    log(f"Whisper heard: {transcript!r}")
                if matched:
                    try_trigger(matched, 1.0)
            except queue.Empty:
                continue
            except Exception as e:
                log(f"Phrase worker error: {e}")

    def inference_worker() -> None:
        recent_scores: deque[float] = deque(maxlen=HIT_WINDOW)
        pre_roll: deque[np.ndarray] = deque(maxlen=5)  # 400 ms pre-roll
        speech_frames: list[np.ndarray] = []
        in_speech = False
        silent_run = 0

        while not stop_event.is_set():
            try:
                frame = audio_queue.get(timeout=0.2)
                if frame is None:
                    break

                rms = float(np.sqrt(np.mean(frame.astype(np.float32) ** 2))) if frame.size else 0.0
                scores = model.predict(frame)
                score = float(scores.get(WAKE_MODEL_NAME, 0.0))

                vad_prob = 1.0
                vad_obj = getattr(model, "vad", None)
                if vad_obj is not None and getattr(vad_obj, "prediction_buffer", None):
                    vad_prob = float(vad_obj.prediction_buffer[-1])

                recent_scores.append(score if rms >= MIN_SPEECH_RMS else 0.0)
                if sum(1 for s in recent_scores if s >= THRESHOLD) >= REQUIRED_HITS:
                    peak = max(recent_scores)
                    recent_scores.clear()
                    speech_frames.clear()
                    in_speech = False
                    silent_run = 0
                    try:
                        model.reset()
                    except Exception:
                        pass
                    try_trigger("Hey Jarvis", peak)
                    continue

                is_voice = (vad_prob >= SEGMENT_VAD_THRESHOLD) and (rms >= MIN_SPEECH_RMS)
                if not in_speech:
                    pre_roll.append(frame)
                    if is_voice:
                        in_speech = True
                        silent_run = 0
                        speech_frames = list(pre_roll)
                else:
                    speech_frames.append(frame)
                    if is_voice:
                        silent_run = 0
                    else:
                        silent_run += 1

                    # Flush segment after ~560 ms silence or max ~2.7 s speech
                    if silent_run >= 7 or len(speech_frames) >= 34:
                        seg = np.concatenate(speech_frames) if speech_frames else np.empty(0, dtype=np.int16)
                        speech_frames.clear()
                        in_speech = False
                        silent_run = 0
                        if seg.size >= int(SAMPLE_RATE * 0.45):
                            try:
                                phrase_queue.put_nowait(seg)
                            except queue.Full:
                                pass
            except queue.Empty:
                continue
            except Exception as e:
                log(f"Inference error: {e}")

    phrase_thread = threading.Thread(target=phrase_worker, daemon=True, name="WakePhraseThread")
    inference_thread = threading.Thread(target=inference_worker, daemon=True, name="WakeInferenceThread")
    phrase_thread.start()
    inference_thread.start()
    wake_http_server = start_remote_wake_server(WAKE_HTTP_PORT)
    threading.Thread(target=_ensure_wake_firewall_rule, args=(WAKE_HTTP_PORT,), daemon=True).start()

    def audio_callback(indata, frames, time_info, status):
        nonlocal last_audio_time
        last_audio_time = time.monotonic()
        audio = indata[:, 0].copy() if indata.ndim > 1 else indata.copy()
        try:
            audio_queue.put_nowait(audio)
        except queue.Full:
            pass

    current_device_idx = None
    current_device_type = None

    while not stop_event.is_set():
        target_idx, target_name, dev_type = find_preferred_microphone()

        if target_idx != current_device_idx or dev_type != current_device_type:
            current_device_idx = target_idx
            current_device_type = dev_type
            log(f"Active Microphone: [{target_idx}] {target_name} ({dev_type.upper()})")

        try:
            last_audio_time = time.monotonic()
            with sd.InputStream(
                samplerate=SAMPLE_RATE,
                channels=1,
                dtype="int16",
                blocksize=CHUNK_SIZE,
                device=target_idx,
                callback=audio_callback,
            ):
                while not stop_event.is_set():
                    time.sleep(2.0)

                    running_now = get_jarvis_pid() is not None
                    if running_now:
                        last_jarvis_alive_time = time.time()
                    elif was_jarvis_running:
                        last_jarvis_alive_time = time.time()
                    was_jarvis_running = running_now

                    if (time.monotonic() - last_audio_time) > AUDIO_STALL_TIMEOUT:
                        log("Audio stream stalled (sleep/wake or device reset) — reopening microphone...")
                        break

                    if dev_type != "ab13x":
                        _, _, new_type = find_preferred_microphone()
                        if new_type == "ab13x":
                            log("AB13X Earphones connected! Switching microphone...")
                            break
        except KeyboardInterrupt:
            log("Stopping listener (KeyboardInterrupt)...")
            break
        except Exception as e:
            log(f"Audio stream error ({e}). Re-connecting in 2s...")
            time.sleep(2.0)

    stop_event.set()
    if wake_http_server is not None:
        try:
            wake_http_server.shutdown()
            wake_http_server.server_close()
        except Exception:
            pass
    for q in (audio_queue, phrase_queue):
        try:
            q.put_nowait(None)
        except Exception:
            pass
    inference_thread.join(timeout=1.0)
    phrase_thread.join(timeout=1.0)
    log("Listener terminated cleanly.")


if __name__ == "__main__":
    try:
        run_listener()
    except Exception as e:
        log(f"Fatal crash in run_listener: {e}\n{traceback.format_exc()}")
