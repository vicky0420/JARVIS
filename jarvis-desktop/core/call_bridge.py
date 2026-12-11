"""
core/call_bridge.py — Voice-on-call bridge via Windows virtual audio cable (VB-Cable).

When Windows Phone Link (for cellular calls) or WhatsApp Desktop is configured to
use ``CABLE Output (VB-Audio Virtual Cable)`` as its Communications microphone,
this module lets JARVIS synthesize a spoken message (using JARVIS's own Gemini
voice with automatic offline Windows SAPI fallback) and play it directly into
``CABLE Input`` so the caller hears JARVIS clearly on the call line.
"""
from __future__ import annotations

import asyncio
import base64
import io
import os
import subprocess
import tempfile
import threading
import time
import wave
from typing import Optional

import numpy as np
import sounddevice as sd

from core import gemini as _gemini

CALL_SAMPLE_RATE = 24000
CALL_CHANNELS = 1
_HARDWARE_MIC_PRIORITY = (
    "microphone (ab13x usb audio)",
    "microphone array (intel",
)
_VIRTUAL_INPUT_MARKERS = ("cable output", "vb-audio")
_PSEUDO_MARKERS = ("sound mapper", "primary sound")


def _list_hostapis() -> list[str]:
    try:
        return [str(a.get("name") or "").lower() for a in sd.query_hostapis()]
    except Exception:
        return []


def _find_device(
    name_substring: str,
    kind: str,
    sample_rate: int = CALL_SAMPLE_RATE,
) -> tuple[Optional[int], str]:
    """Find a usable sounddevice endpoint matching ``name_substring``."""
    target = name_substring.lower().strip()
    chan_key = "max_output_channels" if kind == "output" else "max_input_channels"
    apis = _list_hostapis()
    devices = list(sd.query_devices())

    # Prefer MME -> DirectSound -> WASAPI -> anything else for reliability
    api_order = ("mme", "directsound", "wasapi", None)
    for want_api in api_order:
        for idx, dev in enumerate(devices):
            if dev.get(chan_key, 0) <= 0:
                continue
            dname = str(dev.get("name") or "").strip()
            if target not in dname.lower():
                continue
            host_idx = dev.get("hostapi", -1)
            api_name = apis[host_idx] if 0 <= host_idx < len(apis) else ""
            if want_api is not None and want_api not in api_name:
                continue
            if _probe_stream(idx, kind, sample_rate):
                return idx, dname
    return None, ""


def _probe_stream(idx: int, kind: str, sample_rate: int) -> bool:
    st = None
    try:
        if kind == "output":
            st = sd.RawOutputStream(
                samplerate=sample_rate,
                channels=CALL_CHANNELS,
                dtype="int16",
                blocksize=1024,
                device=idx,
            )
        else:
            st = sd.RawInputStream(
                samplerate=16000,
                channels=CALL_CHANNELS,
                dtype="int16",
                blocksize=512,
                device=idx,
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


def find_virtual_cable_input() -> tuple[Optional[int], str]:
    """Return ``(device_index, device_name)`` for VB-Cable playback (`CABLE Input`)."""
    return _find_device("cable input", "output", CALL_SAMPLE_RATE)


def find_virtual_cable_output() -> tuple[Optional[int], str]:
    """Return ``(device_index, device_name)`` for VB-Cable mic (`CABLE Output`)."""
    return _find_device("cable output", "input", 16000)


def is_virtual_mic_default() -> bool:
    """True when Windows' current default input points to a VB-Cable virtual endpoint."""
    try:
        default_in = sd.default.device[0]
        if default_in is None or int(default_in) < 0:
            return False
        dev = sd.query_devices(int(default_in))
        name = str(dev.get("name") or "").lower()
        return any(m in name for m in _VIRTUAL_INPUT_MARKERS)
    except Exception:
        return False


def resolve_safe_hardware_mic(sample_rate: int = 16000) -> tuple[Optional[int], str]:
    """Find a real physical microphone index (never returning VB-Cable Output)."""
    apis = _list_hostapis()
    devices = list(sd.query_devices())
    candidates: list[tuple[int, str, str]] = []
    for idx, dev in enumerate(devices):
        if dev.get("max_input_channels", 0) <= 0:
            continue
        name = str(dev.get("name") or "").strip()
        low = name.lower()
        if any(m in low for m in _VIRTUAL_INPUT_MARKERS) or any(p in low for p in _PSEUDO_MARKERS):
            continue
        host_idx = dev.get("hostapi", -1)
        api_name = apis[host_idx] if 0 <= host_idx < len(apis) else ""
        candidates.append((idx, name, api_name))

    for preferred in _HARDWARE_MIC_PRIORITY:
        for want_api in ("directsound", "mme", "wasapi", None):
            for idx, name, api_name in candidates:
                if preferred in name.lower() and (want_api is None or want_api in api_name):
                    if _probe_stream(idx, "input", sample_rate):
                        return idx, name

    for idx, name, _ in candidates:
        if _probe_stream(idx, "input", sample_rate):
            return idx, name
    return None, ""


class _MicPassthroughBridge:
    """Optionally forwards the user's real microphone into CABLE Input between JARVIS lines."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._running = False
        self._paused = False
        self._thread: Optional[threading.Thread] = None
        self._stop_evt = threading.Event()

    @property
    def is_running(self) -> bool:
        return self._running

    def start(self) -> tuple[bool, str]:
        with self._lock:
            if self._running:
                return True, "Call microphone passthrough is already active."
            cable_idx, cable_name = find_virtual_cable_input()
            if cable_idx is None:
                return False, "VB-Audio Virtual Cable (CABLE Input) is not installed yet."
            mic_idx, mic_name = resolve_safe_hardware_mic(sample_rate=CALL_SAMPLE_RATE)
            if mic_idx is None:
                # Try 16 kHz probe if 24 kHz wasn't opened cleanly
                mic_idx, mic_name = resolve_safe_hardware_mic(sample_rate=16000)
            if mic_idx is None:
                return False, "No physical microphone found to forward into the call."

            self._stop_evt.clear()
            self._running = True
            self._thread = threading.Thread(
                target=self._run_loop,
                args=(mic_idx, cable_idx),
                daemon=True,
                name="jarvis-call-mic-pass",
            )
            self._thread.start()
            return True, f"Call mic passthrough active ({mic_name} -> {cable_name})."

    def stop(self) -> None:
        with self._lock:
            self._stop_evt.set()
            self._running = False
            t = self._thread
            self._thread = None
        if t and t.is_alive():
            t.join(timeout=1.0)

    def set_paused(self, paused: bool) -> None:
        self._paused = paused

    def _run_loop(self, mic_idx: int, cable_idx: int) -> None:
        rate = 16000
        try:
            with (
                sd.InputStream(
                    samplerate=rate,
                    channels=1,
                    dtype="int16",
                    blocksize=512,
                    device=mic_idx,
                ) as in_st,
                sd.RawOutputStream(
                    samplerate=rate,
                    channels=1,
                    dtype="int16",
                    blocksize=512,
                    device=cable_idx,
                ) as out_st,
            ):
                in_st.start()
                out_st.start()
                silence = b"\x00" * (512 * 2)
                while not self._stop_evt.is_set():
                    data, _ = in_st.read(512)
                    if self._paused:
                        out_st.write(silence)
                    else:
                        out_st.write(data.tobytes())
        except Exception as exc:
            print(f"[CallBridge] Mic passthrough stopped: {exc}")
        finally:
            self._running = False


_passthrough = _MicPassthroughBridge()


def set_mic_passthrough(enabled: bool) -> tuple[bool, str]:
    if enabled:
        return _passthrough.start()
    _passthrough.stop()
    return True, "Call microphone passthrough stopped."


def get_bridge_status() -> dict:
    """Return installation and readiness status of the PC-to-Phone call voice bridge."""
    cable_in_idx, cable_in_name = find_virtual_cable_input()
    cable_out_idx, cable_out_name = find_virtual_cable_output()
    hw_mic_idx, hw_mic_name = resolve_safe_hardware_mic()
    ready = cable_in_idx is not None
    return {
        "ready": ready,
        "cable_input_found": cable_in_idx is not None,
        "cable_input_name": cable_in_name,
        "cable_output_found": cable_out_idx is not None,
        "cable_output_name": cable_out_name,
        "hardware_mic_name": hw_mic_name,
        "hardware_mic_index": hw_mic_idx,
        "virtual_mic_is_default": is_virtual_mic_default(),
        "mic_passthrough_active": _passthrough.is_running,
    }


async def _synthesize_gemini_live_pcm(message: str, voice_name: str, timeout_s: float = 12.0) -> bytes:
    """Synthesize spoken PCM (24 kHz mono int16) using JARVIS's own Gemini Live voice."""
    key = _gemini.api_key()
    if not key:
        return b""

    from google import genai
    from google.genai import types as gtypes

    cl = genai.Client(api_key=key, http_options={"api_version": "v1beta"})
    speech_cfg = gtypes.SpeechConfig(
        voice_config=gtypes.VoiceConfig(
            prebuilt_voice_config=gtypes.PrebuiltVoiceConfig(voice_name=voice_name or "Charon")
        )
    )
    cfg = gtypes.LiveConnectConfig(
        response_modalities=["AUDIO"],
        speech_config=speech_cfg,
        system_instruction=(
            "You are JARVIS speaking directly on a live phone call on the user's behalf. "
            "Speak ONLY the exact message requested by the user naturally, politely, and clearly "
            "in the same language. Do not add intros, commentary, or acknowledgements."
        ),
    )

    model = _gemini._live_model()
    cm = cl.aio.live.connect(model=model, config=cfg)
    session = await asyncio.wait_for(cm.__aenter__(), timeout=12.0)
    pcm = bytearray()
    try:
        await session.send_client_content(
            turns={
                "role": "user",
                "parts": [{"text": f"Speak this message aloud to the caller cleanly: {message}"}],
            },
            turn_complete=True,
        )

        async def _collect():
            async for resp in session.receive():
                sc = getattr(resp, "server_content", None)
                if not sc:
                    continue
                mt = getattr(sc, "model_turn", None)
                if mt and getattr(mt, "parts", None):
                    for part in mt.parts:
                        blob = getattr(part, "inline_data", None)
                        data = getattr(blob, "data", None) if blob else None
                        if isinstance(data, (bytes, bytearray)) and data:
                            pcm.extend(data)
                if getattr(sc, "turn_complete", False):
                    break

        await asyncio.wait_for(_collect(), timeout=timeout_s)
        return bytes(pcm)
    finally:
        try:
            await cm.__aexit__(None, None, None)
        except Exception:
            pass


def _synthesize_sapi_pcm_sync(message: str, target_rate: int = CALL_SAMPLE_RATE) -> bytes:
    """Offline Windows SAPI COM fallback -> 24 kHz mono int16 PCM."""
    msg_b64 = base64.b64encode(message.encode("utf-8")).decode("ascii")
    fd, wav_path = tempfile.mkstemp(suffix=".wav")
    os.close(fd)
    try:
        path_b64 = base64.b64encode(wav_path.encode("utf-8")).decode("ascii")
        ps_script = (
            f"$p=[System.Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{path_b64}')); "
            f"$t=[System.Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{msg_b64}')); "
            "$v=New-Object -ComObject SAPI.SpVoice; "
            "$fs=New-Object -ComObject SAPI.SpFileStream; "
            "$fs.Open($p,3,$false); "
            "$v.AudioOutputStream=$fs; "
            "$v.Speak($t) | Out-Null; "
            "$fs.Close()"
        )
        encoded_cmd = base64.b64encode(ps_script.encode("utf-16le")).decode("ascii")
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-EncodedCommand", encoded_cmd],
            capture_output=True,
            text=True,
            timeout=15,
        )
        if proc.returncode != 0 or not os.path.exists(wav_path):
            raise RuntimeError(proc.stderr.strip() or "Windows SAPI speech synthesis failed.")

        with open(wav_path, "rb") as f:
            wav_bytes = f.read()
    finally:
        try:
            if os.path.exists(wav_path):
                os.remove(wav_path)
        except Exception:
            pass

    if not wav_bytes:
        raise RuntimeError("Windows SAPI speech synthesis produced an empty WAV.")

    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        src_rate = wf.getframerate()
        nch = wf.getnchannels()
        sw = wf.getsampwidth()
        raw = wf.readframes(wf.getnframes())

    if sw != 2:
        raise RuntimeError(f"Unsupported SAPI sample width: {sw}")
    arr = np.frombuffer(raw, dtype=np.int16)
    if nch > 1:
        arr = arr.reshape(-1, nch).mean(axis=1).astype(np.int16)

    if src_rate != target_rate and len(arr) > 1:
        duration = len(arr) / float(src_rate)
        n_out = max(1, int(round(duration * target_rate)))
        x_old = np.linspace(0.0, 1.0, len(arr), endpoint=False)
        x_new = np.linspace(0.0, 1.0, n_out, endpoint=False)
        arr = np.interp(x_new, x_old, arr.astype(np.float32)).astype(np.int16)
    return arr.tobytes()


async def synthesize_call_pcm(message: str, voice_name: str = "Charon") -> tuple[bytes, str]:
    """Generate 24 kHz mono int16 PCM speech in JARVIS's voice, with offline SAPI fallback."""
    clean = str(message or "").strip()
    if not clean:
        return b"", "empty"

    try:
        pcm = await _synthesize_gemini_live_pcm(clean, voice_name=voice_name)
        if pcm:
            return pcm, "gemini_live"
    except Exception as exc:
        print(f"[CallBridge] Gemini Live voice synth fallback to SAPI: {exc}")

    pcm = await asyncio.to_thread(_synthesize_sapi_pcm_sync, clean, CALL_SAMPLE_RATE)
    return pcm, "windows_sapi"


def play_pcm_to_virtual_cable_sync(pcm_bytes: bytes) -> tuple[bool, float, str]:
    """Play 24 kHz mono int16 PCM directly into VB-Cable Input (returns ok, duration_s, detail)."""
    if not pcm_bytes:
        return False, 0.0, "No speech audio was generated."

    cable_idx, cable_name = find_virtual_cable_input()
    if cable_idx is None:
        return (
            False,
            0.0,
            "VB-Audio Virtual Cable (CABLE Input) is not installed yet on Windows.",
        )

    # Leading/trailing 150ms silence guards against Bluetooth SCO initial wake clip.
    pad_bytes = b"\x00" * int(CALL_SAMPLE_RATE * 0.15 * 2)
    full_audio = pad_bytes + pcm_bytes + pad_bytes
    duration_s = len(full_audio) / float(CALL_SAMPLE_RATE * 2)

    _passthrough.set_paused(True)
    try:
        chunk_bytes = 2048  # 1024 samples (~42 ms)
        with sd.RawOutputStream(
            samplerate=CALL_SAMPLE_RATE,
            channels=CALL_CHANNELS,
            dtype="int16",
            blocksize=1024,
            device=cable_idx,
        ) as stream:
            stream.start()
            for offset in range(0, len(full_audio), chunk_bytes):
                stream.write(full_audio[offset : offset + chunk_bytes])
            time.sleep(0.15)
        return True, duration_s, cable_name
    except Exception as exc:
        return False, 0.0, f"Failed playing speech into {cable_name}: {exc}"
    finally:
        _passthrough.set_paused(False)
