import platform as _platform
import subprocess as _subprocess

# ── Nuclear: force CREATE_NO_WINDOW on EVERY subprocess call on Windows ───────
# This patches Popen itself, so no per-file flag is needed anywhere.
if _platform.system() == "Windows":
    _OrigPopen = _subprocess.Popen

    class _Popen(_OrigPopen):
        def __init__(self, args, **kw):
            kw["creationflags"] = kw.get("creationflags", 0) | _subprocess.CREATE_NO_WINDOW
            kw.pop("startupinfo", None)   # drop any stale/shared STARTUPINFO
            super().__init__(args, **                       kw)

    _subprocess.Popen = _Popen


# ── Console must survive non-UTF-8 code pages ────────────────────────────────
# Every status line in this file carries an emoji, and on a legacy Windows
# console the active code page is the system one — cp1254 in Turkey, cp1251 in
# Russia, cp932 in Japan. Printing an emoji there raises UnicodeEncodeError, and
# because most of these prints sit inside the receive loop it takes the session
# down on startup. Reconfiguring to UTF-8 with a replacement fallback costs
# nothing and makes the app launch the same way in every locale.
import os as _os
import sys as _sys
from pathlib import Path as _Path

# When launched via pythonw.exe (Desktop shortcut / wake listener), Windows sets
# stdout/stderr to None, which causes uvicorn's logging formatter to crash on
# sys.stdout.isatty() and silently disables the remote server. Route None
# streams to a UTF-8 log file (or os.devnull) so everything runs cleanly.
if _sys.stdout is None or _sys.stderr is None:
    _log_stream = None
    try:
        _app_base = _Path(_sys.executable).parent if getattr(_sys, "frozen", False) else _Path(__file__).resolve().parent
        _log_path = _app_base / "jarvis_app.log"
        if _log_path.exists() and _log_path.stat().st_size > 2 * 1024 * 1024:
            _log_path.unlink(missing_ok=True)
        _log_stream = open(_log_path, "a", encoding="utf-8", errors="replace", buffering=1)
    except Exception:
        try:
            _log_stream = open(_os.devnull, "w", encoding="utf-8", errors="replace")
        except Exception:
            _log_stream = None
    if _log_stream is not None:
        if _sys.stdout is None:
            _sys.stdout = _log_stream
        if _sys.stderr is None:
            _sys.stderr = _log_stream

for _stream in ("stdout", "stderr"):
    try:
        _s = getattr(_sys, _stream, None)
        if _s is not None and hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass          # pythonw / redirected pipes / anything exotic — never fatal

# ─────────────────────────────────────────────────────────────────────────────

import asyncio
import re
import threading
import time
import json
import sys
import traceback
from datetime import datetime
from pathlib import Path

import sounddevice as sd
import numpy as np
from google import genai
from google.genai import types
from ui import JarvisUI
from memory.memory_manager import (
    load_memory, update_memory, format_memory_for_prompt,
    save_session_summary, pop_last_session,
    search_memory, set_trim_notifier, forget as forget_memory,
    trust_contact, find_trusted_contact, match_trusted_among,
    append_recent_turn, add_lesson, _effective_language_directive,
)

# The file-backed tools (open_app, web_search, browser_control, …) are no longer
# imported or declared here — they self-describe via a TOOL dict in their own
# actions/*.py file and are auto-discovered by core.action_loader at startup.
# Only tools that are tied to live-session state stay inline in this file
# (screen_process, close_camera, save_memory, manage_monitor, shutdown_jarvis,
# system_status).
from actions.screen_processor  import _capture_camera, _capture_screen, ScreenStreamWatcher
from actions.system_monitor    import SystemMonitor, get_system_status
from actions.proactive         import ProactiveEngine
from actions.background_monitor import (
    add_monitor, remove_monitor, list_monitors, check_all as monitor_check_all,
)
from actions.web_search        import _news as _fetch_news_sync
from memory.config_manager     import (
    get_brief_enabled, get_media_resolution, get_proactive_audio_enabled,
    get_push_to_talk_enabled, get_thinking_enabled, get_turn_tuning, get_voice,
    get_wake_word_enabled, save_wake_word_enabled,    get_input_device, get_output_device,
)
from core                     import gemini as _gemini
from quota_guard              import quota_guard
from core.plugin_loader        import discover_plugins
from core                      import undo as undo_stack
from core                      import confirm as confirm_gate
from core                      import audio_devices
from core                      import call_bridge
from core.action_loader        import discover_actions
from core.echo                 import EchoGuard
from core.viseme               import VisemeStream
from core.wake_word            import (
    WakeWordDetector, is_ready as wake_is_ready, install_and_download as wake_install,
)

# How long the assistant stays awake with no user speech before it auto-sleeps
# again (wake-word mode only).
WAKE_SLEEP_TIMEOUT = 120.0   # seconds (2 minutes)

from core.paths import app_dir as _jarvis_app_dir, data_path as _jarvis_data_path, resource_path as _jarvis_resource_path

def get_base_dir():
    return _jarvis_app_dir()

BASE_DIR        = get_base_dir()
API_CONFIG_PATH = _jarvis_data_path("config", "api_keys.json")
PROMPT_PATH     = _jarvis_resource_path("core", "prompt.txt")
# The conversation's model. A NAME, not a decision: the ladder lives in
# core/gemini.py and this is only whichever rung is currently in use, kept here
# as a module attribute because plugins read it (chat_takeover asks main for it
# so that upgrading the assistant upgrades the plugin too).
#
# It is reassigned on every connect, so a model that runs out of quota is
# stepped over and the assistant keeps talking instead of failing to start.
LIVE_MODEL          = "models/gemini-3.1-flash-live-preview"
CHANNELS            = 1
SEND_SAMPLE_RATE    = 16000 
RECEIVE_SAMPLE_RATE = 24000
CHUNK_SIZE          = 1024

# RMS below which 16-bit PCM is treated as room silence; above _LEVEL_FULL it
# reads as a full-height waveform. Tuned so ordinary speech lands mid-range and
# the bars still move for a quiet talker — language- and device-independent.
_LEVEL_FLOOR = 60.0
_LEVEL_FULL  = 2600.0


def _pcm_level(samples) -> float:
    """Map a block of int16 PCM samples to a 0.0–1.0 loudness level for the HUD
    waveform. Returns 0.0 on empty/invalid input so it can never raise."""
    try:
        x = np.asarray(samples, dtype=np.float32)
        if x.size == 0:
            return 0.0
        rms = float(np.sqrt(np.mean(x * x)))
    except Exception:
        return 0.0
    if rms <= _LEVEL_FLOOR:
        return 0.0
    return min(1.0, (rms - _LEVEL_FLOOR) / (_LEVEL_FULL - _LEVEL_FLOOR))


# ── Viseme extraction ─────────────────────────────────────────────────────────
# The avatar's mouth used to be driven by one RMS value per ~200 ms write batch,
# which is five updates a second averaged over a fifth of a second — it could
# only ever flap. These read the *shape* of each 20 ms slice straight from the
# spectrum of the audio being played, so no transcript, no forced alignment and
# no language assumption: it works the same for Turkish and English.
#
# Two numbers come out. Openness tracks the first formant — F1 climbs as the jaw
# drops, so /a/ reads open and /i/ or /u/ read closed. Width tracks the second —
# F2 is high for spread vowels (/i/, /e/) and low for rounded ones (/u/, /o/).
# Extra time beyond the device's reported output latency before the microphone
# is trusted again: covers room decay and the speaker's own settling.
_TAIL_MARGIN = 0.25

_VIS_WIN = 1024        # ~43 ms analysis window at 24 kHz: enough for formants
_VIS_HOP = 480         # 20 ms between frames, i.e. 50 shapes a second

# Delay from handing the first bytes of a reply to an already-running output
# stream to hearing them: one callback period, plus whatever the DAC adds.
_FIRST_SOUND = CHUNK_SIZE / RECEIVE_SAMPLE_RATE      # ~43 ms
# How far past the device's own buffer the mouth's timeline may drift before it
# is re-anchored. The buffer is the hard limit on how much audio can be queued
# ahead, so anything beyond it plus a margin for clock error is impossible.
_CURSOR_SLACK = 0.15

# Erring early is the safe direction. A viewer tolerates a mouth that moves
# slightly before the sound far better than one that moves after it — the
# broadcast limits are about 45 ms of lag against 125 ms of lead — so where
# this is uncertain it is biased to lead.


def _pcm_visemes(samples, sr: int = 24000):
    """Slice a PCM block into (level, openness, width) frames, one per 20 ms.

    Returns [] on anything unexpected — the mouth falls back to loudness-only
    articulation rather than the caller having to handle an error.
    """
    try:
        x = np.asarray(samples, dtype=np.float32)
        if x.size < _VIS_WIN:
            return []
        win = np.hanning(_VIS_WIN).astype(np.float32)
        freqs = np.fft.rfftfreq(_VIS_WIN, 1.0 / sr)
        b_f1_lo = (freqs >= 150) & (freqs < 450)     # F1 of close vowels
        b_f1_hi = (freqs >= 450) & (freqs < 1100)    # F1 of open vowels
        b_f2_bk = (freqs >= 600) & (freqs < 1300)    # F2 of rounded vowels
        b_f2_fr = (freqs >= 1700) & (freqs < 3200)   # F2 of spread vowels
        b_hiss = (freqs >= 3800) & (freqs < 8000)    # fricatives

        # One frame per hop across the *whole* block. Stepping only while a full
        # window fits stopped 1024 - 480 samples short of the end, so a 200 ms
        # batch yielded 160 ms of schedule: the mouth ran out of frames before
        # the audio ran out of sound, and each batch no longer lined up with the
        # end of the one before it. Losing 20 % of every batch is most of why
        # the mouth did not track the words.
        out = []
        for start in range(0, x.size, _VIS_HOP):
            # The level gates closures, so it is measured over exactly this
            # 20 ms and never looks ahead. The spectrum needs a longer window
            # to resolve formants and may be short-filled at the very end.
            level = _pcm_level(x[start:start + _VIS_HOP])
            seg = x[start:start + _VIS_WIN]
            if seg.size < _VIS_WIN:
                seg = np.concatenate([seg, np.zeros(_VIS_WIN - seg.size,
                                                    dtype=np.float32)])
            if level <= 0.0:
                out.append((0.0, 0.0, 0.0))
                continue
            mag = np.abs(np.fft.rfft((seg - seg.mean()) * win))
            f1l, f1h = float(mag[b_f1_lo].sum()), float(mag[b_f1_hi].sum())
            f2b, f2f = float(mag[b_f2_bk].sum()), float(mag[b_f2_fr].sum())
            hiss = float(mag[b_hiss].sum())

            openness = f1h / (f1l + f1h + 1e-6)
            width = (f2f - f2b) / (f2f + f2b + 1e-6)
            # A wide-open jaw physically cannot purse, so openness damps width.
            # /a/ has a low enough F2 to read as "rounded" on the bands alone;
            # letting openness suppress the width term is what keeps an open
            # vowel from pursing.
            width *= (1.0 - openness) ** 0.8
            # Fricatives are formed with a nearly closed mouth.
            h = hiss / (f1l + f1h + f2b + f2f + hiss + 1e-6)
            openness *= 1.0 - 0.65 * min(1.0, h * 2.5)
            out.append((level,
                        float(min(1.0, max(0.0, openness))),
                        float(min(1.0, max(-1.0, width)))))
        return out
    except Exception:
        return []


def _describe_tools(declarations) -> str:
    """One line per capability, straight from the live tool declarations.

    Derived rather than written down: the action and plugin registries are
    discovered at startup, so whatever the user has installed is what the model
    is told it can do. Adding a plugin extends this by itself, and removing one
    stops the model from claiming an ability it no longer has.
    """
    lines = []
    for d in declarations or ():
        try:
            name = d.get("name") if isinstance(d, dict) else getattr(d, "name", None)
            desc = (d.get("description") if isinstance(d, dict)
                    else getattr(d, "description", "")) or ""
        except Exception:
            continue
        if not name:
            continue
        desc = " ".join(str(desc).split())
        lines.append(f"- {name}: {desc[:700]}" if desc else f"- {name}")
    return "\n".join(lines)


def _describe_limits(has_vision: bool, has_mic: bool) -> str:
    """The other half of self-knowledge: what is out of reach, and why.

    Derived from how the program is actually built, not from a list of refusals.
    A model that knows its boundaries stops improvising around them, and stating
    them as architecture rather than as rules keeps the answer honest in any
    language.
    """
    out = [
        "- Anything not listed above is outside your reach. Say so in one clause "
        "and offer the nearest thing you can actually do — never mime an action "
        "you cannot take, and never report a result you did not get.",
        "- You act on this machine only. You cannot reach the user's other "
        "devices, accounts or hardware except through the tools listed above.",
        "- You remember what is in the memory block and what has been said this "
        "session. Anything else you were told before is gone unless it was saved.",
    ]
    if has_vision:
        out.append(
            "- Normally you only see a single frame when `screen_process` is called. "
            "If the user asks you to watch, monitor, or follow their screen continuously, "
            "call `live_screen(action='start')` to stream changing desktop frames live "
            "(and `live_screen(action='stop')` when they tell you to stop).")
    else:
        out.append("- You have no sight at all in this build.")
    if has_mic:
        out.append(
            "- You hear nothing while the microphone is muted, and you cannot "
            "unmute it yourself.")
    return "\n".join(out)


def _render_prompt(template: str, values: dict) -> str:
    """Fill {tokens} in the prompt template.

    A plain replace rather than str.format: the file is meant to be edited by
    hand, and a stray brace in someone's own wording must never take the app
    down at startup.
    """
    out = template or ""
    for key, val in values.items():
        out = out.replace("{" + key + "}", str(val))
    return out


def _get_api_key() -> str:
    from core.paths import user_config_path
    p = user_config_path()
    if p.exists():
        data = json.loads(p.read_text(encoding="utf-8"))
        k = str(data.get("gemini_api_key") or "").strip()
        if k:
            return k
    env_k = os.environ.get("GEMINI_API_KEY", "").strip()
    if env_k:
        return env_k
    with open(API_CONFIG_PATH, "r", encoding="utf-8") as f:
        return json.load(f)["gemini_api_key"]


def _load_system_prompt() -> str:
    try:
        return PROMPT_PATH.read_text(encoding="utf-8")
    except Exception:
        return (
            "You are JARVIS, Tony Stark's AI assistant. "
            "Be concise, direct, and always use the provided tools to complete tasks. "
            "Never simulate or guess results — always call the appropriate tool."
        )

_CTRL_RE = re.compile(r"<ctrl\d+>", re.IGNORECASE)

# Transcript chunks shorter than this may legitimately repeat ("evet, evet"),
# so only longer ones are treated as duplicates.
_REPEAT_MIN = 12


def _is_repeat_chunk(txt: str, buf: list) -> bool:
    """True if this transcript chunk has already been seen this turn.

    Guards against the API re-sending the tail of a response across the several
    turn_completes a tool-using turn produces.
    """
    if len(txt) < _REPEAT_MIN:
        return bool(buf) and txt == buf[-1]
    joined = " ".join(buf)
    return txt in joined

def _clean_transcript(text: str) -> str:    
    text = _CTRL_RE.sub("", text)
    text = re.sub(r"[\x00-\x08\x0b-\x1f]", "", text)
    return text.strip()

from core.mobile_controller     import (
    MOBILE_TOOL_DECLARATIONS, MOBILE_TOOL_NAMES, MobileController,
)
from memory_store import memory_store
from mcp_manager import MCPPluginManager

_EXTRA_TOOL_DECLARATIONS = [
    {
        "name": "start_focus_timer",
        "description": (
            "Start a live countdown or Pomodoro focus timer displayed inside the Dynamic Island "
            "(e.g., 'Start a 25-minute focus timer')."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "label": {"type": "STRING", "description": "Short timer label (e.g., 'Focus', 'Break')."},
                "minutes": {"type": "NUMBER", "description": "Duration in minutes."},
                "seconds": {"type": "INTEGER", "description": "Optional duration in seconds (overrides minutes if set)."},
            },
        },
    },
]
TOOL_DECLARATIONS = [
    {
        "name": "get_device_status",
        "description": (
            "Checks the live connection state of JARVIS remote devices. Use whenever the user asks "
            "whether their phone/mobile is connected, which device is connected, or where a command came from. "
            "This checks the actual current server connection; never guess."
        ),
        "parameters": {"type": "OBJECT", "properties": {}},
    },
    {
        "name": "phone_control",
        "description": (
            "Query status or handle phone calls/alarms/location on the connected Android phone: "
            "status (get_status: battery/network/storage/RAM/ringer), ring/find (find_phone), flashlight, clipboard_set, open_url, "
            "media_control (play_pause/next/previous/stop/volume), set_volume (ring/media), send_notification, "
            "read notifications (get_notifications), reply to messages with confirmation (reply_notification), "
            "set Do Not Disturb or vibrate/silent/normal ringer (set_dnd_ringer), get GPS location (get_location), "
            "search contacts (find_contacts), call contacts (make_call — asks confirmation ONLY for new/unconfirmed contacts and remembers trusted contacts automatically; optional speakerphone=true), "
            "check live call status (get_call_status), pick up/answer an incoming call (answer_call), decline/reject an incoming call (decline_call), "
            "NOTE: For opening phone apps use mobile_open_app, for reading the phone screen UI use mobile_get_screen_ui, "
            "for tapping/typing/swiping use mobile_tap/mobile_type/mobile_swipe, for home/back/recents/lock use mobile_global_action, "
            "and for brightness/flashlight/clipboard/media use mobile_hardware_control."
            "pick up a call and speak a message directly to the caller via the PC Bluetooth call bridge (answer_and_speak — requires VB-Cable + Phone Link/WhatsApp Desktop), "
            "speak a message into an active bridged call (speak_on_call), check PC call audio bridge readiness (call_bridge_status), toggle mic passthrough (call_mic_passthrough), "
            "hang up active/ringing call (end_call), mute/unmute an active call mic or silence an incoming call ringer (mute_call), "
            "toggle speakerphone (set_speakerphone), set alarms/timers (set_alarm), "
            "send a PC screenshot (source='screenshot') or a PC file from the open File Explorer folder to the phone (send_file_to_phone), "
            "capture a live screenshot of the PHONE screen right now and display it on the PC (capture_phone_screenshot), "
            "grab an existing saved photo or screenshot from the phone gallery to PC (pull_phone_file), "
            "and open or show the latest file received from the phone on PC or on the phone (open_received_file)."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {
                    "type": "STRING",
                    "description": (
                        "get_status | find_phone | flashlight | clipboard_set | open_url | "
                        "media_control | set_volume | send_notification | get_notifications | "
                        "reply_notification | set_dnd_ringer | get_location | find_contacts | "
                        "make_call | get_call_status | answer_call | answer_and_speak | speak_on_call | "
                        "call_bridge_status | call_mic_passthrough | decline_call | end_call | "
                        "mute_call | set_speakerphone | set_alarm | send_file_to_phone | "
                        "capture_phone_screenshot | pull_phone_file | open_received_file"
                    )
                },
                "state": {
                    "type": "STRING",
                    "description": "For find_phone: start/stop. For flashlight, set_speakerphone, call_mic_passthrough, or mute_call: on/off/toggle (for mute_call, default is on to mute; use off to unmute)."
                },
                "text": {
                    "type": "STRING",
                    "description": "For clipboard_set: text or link to copy to the phone clipboard."
                },
                "url": {
                    "type": "STRING",
                    "description": "For open_url: http:// or https:// link to open on the phone."
                },
                "command": {
                    "type": "STRING",
                    "description": "For media_control: play_pause | next | previous | stop | volume_up | volume_down | mute"
                },
                "stream": {
                    "type": "STRING",
                    "description": "For set_volume: media (default) or ring."
                },
                "percent": {
                    "type": "INTEGER",
                    "description": "For set_volume: integer from 0 to 100."
                },
                "title": {
                    "type": "STRING",
                    "description": "For send_notification: short notification title."
                },
                "message": {
                    "type": "STRING",
                    "description": "For send_notification: alert or reminder message body."
                },
                "limit": {
                    "type": "INTEGER",
                    "description": "For get_notifications or find_contacts: max items to return."
                },
                "app_filter": {
                    "type": "STRING",
                    "description": "For get_notifications: optional app or sender name filter (e.g. 'WhatsApp')."
                },
                "notification_key": {
                    "type": "STRING",
                    "description": "For reply_notification: key from get_notifications to reply to."
                },
                "reply_text": {
                    "type": "STRING",
                    "description": "For reply_notification: exact message text to send."
                },
                "dnd_mode": {
                    "type": "STRING",
                    "description": "For set_dnd_ringer: on | off | priority | alarms."
                },
                "ringer_mode": {
                    "type": "STRING",
                    "description": "For set_dnd_ringer: normal | vibrate | silent."
                },
                "query": {
                    "type": "STRING",
                    "description": "For find_contacts: name or phone digits to search."
                },
                "contact_name": {
                    "type": "STRING",
                    "description": "For make_call: contact name to look up before asking confirmation."
                },
                "phone_number": {
                    "type": "STRING",
                    "description": "For make_call: exact phone number to call."
                },
                "confirmed": {
                    "type": "BOOLEAN",
                    "description": "For make_call: set true ONLY after the user confirmed by voice or text (e.g. 'yes' / 'confirm')."
                },
                "speakerphone": {
                    "type": "BOOLEAN",
                    "description": "For make_call or answer_call: true to request speakerphone."
                },
                "end_after": {
                    "type": "BOOLEAN",
                    "description": "For answer_and_speak (default true) or speak_on_call (default false): true to hang up after speaking the message, false to keep the call open."
                },
                "hour": {
                    "type": "INTEGER",
                    "description": "For set_alarm: 24-hour value (0-23)."
                },
                "minute": {
                    "type": "INTEGER",
                    "description": "For set_alarm: minute value (0-59)."
                },
                "label": {
                    "type": "STRING",
                    "description": "For set_alarm: optional alarm or timer label."
                },
                "timer_seconds": {
                    "type": "INTEGER",
                    "description": "For set_alarm: countdown timer length in seconds instead of clock alarm."
                },
                "source": {
                    "type": "STRING",
                    "description": "For send_file_to_phone: 'screenshot' to capture and send current PC screen TO the phone, or 'auto' (default) to find a PC file. Never use send_file_to_phone when asked to screenshot the phone screen—use capture_phone_screenshot instead. For pull_phone_file: 'latest_photo' (default) or 'latest_screenshot'."
                },
                "folder": {
                    "type": "STRING",
                    "description": "For send_file_to_phone: optional PC folder path or name (e.g. 'Downloads', 'Desktop', 'Documents'). Leave empty to automatically check the active File Explorer window."
                },
                "filename": {
                    "type": "STRING",
                    "description": "For send_file_to_phone or open_received_file: target filename or hint (e.g. 'resume.pdf', 'the pdf', 'this file')."
                },
                "open_after": {
                    "type": "BOOLEAN",
                    "description": "For send_file_to_phone: true if the user asked to open or view the file on the phone immediately after sending."
                },
                "display_on_pc": {
                    "type": "BOOLEAN",
                    "description": "For capture_phone_screenshot (default true) or pull_phone_file: true to open and display the received image on the PC screen immediately."
                },
                "target": {
                    "type": "STRING",
                    "description": "For open_received_file: 'pc' (default, opens latest file received from phone in Downloads/JARVIS Received) or 'phone' (opens latest file sent to phone)."
                },
                "mode": {
                    "type": "STRING",
                    "description": "For open_received_file on PC: 'open' (default, opens/displays the file itself) or 'show_folder' (opens File Explorer highlighting the file)."
                }
            },
            "required": ["action"]
        }
    },
    # ── Inline tools ─────────────────────────────────────────────────────────
    # These stay here (rather than in an actions/*.py TOOL dict) because their
    # handling is woven into live-session state — vision capture/injection,
    # camera stream, memory writes, the monitor engine, and shutdown. All other
    # tools live in their own action file and are auto-discovered by
    # core.action_loader (see JarvisLive.__init__).
    {
        "name": "system_status",
        "description": (
            "Returns real-time system metrics: CPU usage, RAM, GPU load, CPU temperature, "
            "uptime, and process count. Use when the user asks about computer performance, "
            "temperature, memory, or resource usage."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {},
        }
    },
    {
        "name": "pc_lock",
        "description": (
            "Lock the Windows PC screen immediately. Call when the user says "
            "'lock my PC', 'lock computer', or 'lock the screen'."
        ),
        "parameters": {"type": "OBJECT", "properties": {}},
    },
    {
        "name": "pc_unlock",
        "description": (
            "Attempt to unlock the locked Windows PC using the stored Windows Credential Manager "
            "credential and local unlock helper. Call when the user says 'unlock my PC' or 'unlock computer'."
        ),
        "parameters": {"type": "OBJECT", "properties": {}},
    },
    {
        "name": "screen_process",
        "description": (
            "Captures one immediate screenshot or webcam image and lets you analyze it. "
            "MUST be called when user asks what is on screen right now, look at camera, etc., "
            "unless continuous Live Screen viewing is already streaming what they are asking about. "
            "When using camera: the live view stays open until user says close it or calls close_camera."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "angle": {"type": "STRING", "description": "'screen' to capture display, 'camera' for webcam. Default: 'screen'"},
                "text":  {"type": "STRING", "description": "The question or instruction about the captured image"}
            },
            "required": ["text"]
        }
    },
    {
        "name": "live_screen",
        "description": (
            "Turns continuous Live PC Screen Viewing on or off, or checks its status. "
            "Use action='start' when the user says 'watch my screen', 'turn on live screen', "
            "'keep an eye on my screen', or 'share screen'. Use action='stop' when they say "
            "'stop watching my screen' or 'turn off live screen'. Optional watch_for lets you "
            "watch for a specific event (e.g. 'download finishes or error appears')."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {
                    "type": "STRING",
                    "description": "'start' | 'stop' | 'status'",
                },
                "watch_for": {
                    "type": "STRING",
                    "description": "Optional specific event to alert the user on while watching, e.g. 'build finishes or error pops up'.",
                },
            },
            "required": ["action"]
        }
    },
    {
        "name": "close_camera",
        "description": (
            "Closes the live camera view shown on screen. "
            "Call when the user says (in ANY language): close camera, stop camera, "
            "turn off camera, that's creepy, etc."
        ),
        "parameters": {"type": "OBJECT", "properties": {}, "required": []}
    },
    {
        "name": "manage_monitor",
        "description": (
            "Add, remove, or list background monitoring topics. "
            "JARVIS checks these topics once a day and alerts the user when there is a new development. "
            "Use 'add' when the user says 'monitor X', 'track X', 'follow X'. "
            "Use 'remove' when the user says 'stop monitoring X'. "
            "Use 'list' when the user asks what is being monitored. "
            "Do NOT add crypto, financial, or trading topics."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {
                    "type":        "STRING",
                    "description": "add | remove | list",
                },
                "topic": {
                    "type":        "STRING",
                    "description": "Topic to monitor or stop monitoring (e.g. 'space exploration', 'AI news')",
                },
            },
            "required": ["action"],
        },
    },
    {
        "name": "shutdown_jarvis",
        "description": (
            "Shuts down the assistant completely. "
            "Call this when the user expresses intent to end the conversation, "
            "close the assistant, say goodbye, or stop Jarvis. "
            "The user can say this in ANY language."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {},
        }
    },
    {
        "name": "save_memory",
        "description": (
            "Save a standing user instruction/rule OR an important personal fact to long-term memory. "
            "Call this silently whenever the user gives a permanent instruction (e.g. 'never change language "
            "until I tell you', 'always keep answers short', 'from now on do X') OR reveals something personal "
            "worth remembering across sessions: name, age, city, job, preferences, hobbies, relationships, projects. "
            "Do NOT call for: weather, reminders, searches, or one-time commands. "
            "Do NOT announce that you are saving — just call it silently. "
            "Values must be in English regardless of the conversation language."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "category": {
                    "type": "STRING",
                    "description": (
                        "directives — permanent standing instructions or behavioral rules from the user (e.g. language lock, style rules) | "
                        "lessons — mistakes corrected by the user and rules to avoid repeating them | "
                        "identity — name, age, birthday, city, job, language, nationality | "
                        "preferences — favorite food/color/music/film/game/sport, hobbies | "
                        "projects — active projects, goals, things being built | "
                        "relationships — friends, family, partner, colleagues | "
                        "wishes — future plans, things to buy, travel dreams | "
                        "notes — habits, schedule, anything else worth remembering"
                    )
                },
                "key":   {"type": "STRING", "description": "Short snake_case key (e.g. language_lock, name, favorite_food)"},
                "value": {"type": "STRING", "description": "Concise rule or value in English"},
            },
            "required": ["category", "key", "value"]
        }
    },
    {
        "name": "forget_memory",
        "description": (
            "Remove a stored standing instruction or personal fact from long-term memory "
            "when the user explicitly cancels an instruction or asks you to forget something."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "category": {
                    "type": "STRING",
                    "description": "Category name: directives, lessons, trusted_contacts, identity, preferences, projects, relationships, wishes, or notes"
                },
                "key": {
                    "type": "STRING",
                    "description": "Exact snake_case key to remove"
                },
            },
            "required": ["category", "key"]
        }
    },
    {
        "name": "recall_memory",
        "description": (
            "Look up a fact you have stored about the user but which is NOT in "
            "the memory block of your system prompt. "
            "The prompt lists the keys it did not have room for under "
            "'[ALSO REMEMBERED]' — if the user asks about anything named there, "
            "call this FIRST. "
            "Also call it before saying you do not know something personal, and "
            "when the user asks what you remember about them (leave query empty "
            "for everything). "
            "This is a local file search: it is instant and costs nothing."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "query": {
                    "type": "STRING",
                    "description": (
                        "Keyword to search for — a name, a topic, a category "
                        "(e.g. 'ayse', 'coffee', 'projects'). "
                        "Leave empty to list everything stored."
                    ),
                },
            },
            "required": [],
        },
    },
    {
        "name": "undo",
        "description": (
            "Reverse the last change YOU made to this computer — a file you "
            "moved, renamed, created or wrote, or a setting you changed such as "
            "volume, brightness, dark mode or WiFi. "
            "Call this whenever the user says undo, revert, take it back, put it "
            "back, cancel that, or tells you that you did the wrong thing, in ANY "
            "language. "
            "Use action='list' when they ask what can be undone. "
            "This only covers your own actions — it is not the Ctrl+Z of whatever "
            "application is on screen (that is computer_settings with action 'undo')."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {
                    "type": "STRING",
                    "description": "undo (default) — reverse the last change | list — show what can be undone",
                },
            },
            "required": [],
        },
    },
]

class _ReconnectSignal(Exception):
    """Raised inside the session TaskGroup to force a clean, voluntary reconnect
    (e.g. the user picked a new voice — the voice is fixed at connect time, so
    the session must be rebuilt).

    Carries `keep_context`: True for an ordinary rebuild, where the stored
    resumption handle is replayed and the conversation continues; False when the
    new session must genuinely start clean (see the voice-change note in
    _on_voice_change)."""

    def __init__(self, keep_context: bool = True):
        super().__init__()
        self.keep_context = keep_context


def _is_reconnect_signal(exc: BaseException) -> bool:
    """True if `exc` is a _ReconnectSignal, or a(n) (Base)ExceptionGroup that
    wraps one — TaskGroup bundles child exceptions into a group."""
    if isinstance(exc, _ReconnectSignal):
        return True
    if isinstance(exc, BaseExceptionGroup):
        return any(_is_reconnect_signal(sub) for sub in exc.exceptions)
    return False


def _keep_context_of(exc: BaseException) -> bool:
    """Read `keep_context` off a reconnect signal, unwrapping the group the
    TaskGroup put it in. Defaults to True: an unexpected shape must not silently
    wipe the conversation."""
    if isinstance(exc, _ReconnectSignal):
        return getattr(exc, "keep_context", True)
    if isinstance(exc, BaseExceptionGroup):
        for sub in exc.exceptions:
            if _is_reconnect_signal(sub):
                return _keep_context_of(sub)
    return True


class JarvisLive:
    def __init__(self, ui: JarvisUI):
        self.ui             = ui
        self._asst_name     = "JARVI    S"   # updated each session from config
        self.session              = None
        self.audio_in_queue       = None
        self.out_queue            = None
        self._loop                     = None
        self._is_speaking         = False
        self._speaking_lock       = threading.Lock()
        self._phone_active        = False   # True while phone mic is streaming; pauses PC mic
        self._pending_vision       = None    # (img_bytes, mime_type, question, angle) to inject after tool response
        self._vision_cam_active    = False   # True if camera was opened for vision → auto-close after response
        self._vision_close_pending = False   # True after vision injected; next turn_complete closes camera
        self._vision_last_time     = 0.0     # monotonic time of last screen_process call (cooldown guard)
        self._vision_busy          = False   # True while a vision capture/inject cycle is in flight
        self._phone_lens_active    = False   # Blocks PC screen_process webcam while analyzing phone Lens frame
        self._live_screen_active   = False   # Continuous desktop screen-change streaming to Gemini Live
        self._live_screen_goal     = ""      # Optional event description to alert on while watching
        self._live_screen_watcher  = ScreenStreamWatcher()
        self._live_screen_last_watch_check = 0.0
        self._reply_seq            = 0       # Increments whenever a full non-empty reply completes
        self._lens_reply_event: asyncio.Event | None = None
        self._interrupted          = False   # True while draining audio after user interrupt
        self._model_generating     = False   # True while model is actively streaming a turn
        # Transcript-driven mouth shapes for the avatar. Fed from the receive
        # loop as words arrive, drained by the playback loop against the audio.
        self._visemes              = VisemeStream()
        self._last_out_logged      = ""      # de-dupes a re-sent transcript tail
        # Push-to-talk
        self._ptt_enabled          = False
        self._ptt_held             = False
        self._ptt                  = None    # core.hotkey.PushToTalk
        self._out_level            = 0.0     # level of the audio being played right now
        self._echo                 = EchoGuard()
        # `stream.write()` returns when the buffer accepts the audio, not when the
        # speaker has finished with it, so sound is still in the room after the
        # speaking flag drops. Streaming the microphone during that gap is how an
        # assistant ends up answering itself. Measured from the device rather than
        # guessed; see _play_audio.
        self._out_latency          = 0.20    # seconds, replaced with the real value
        self._tail_until           = 0.0     # monotonic time the echo tail expires
        # Wall-clock time at which the audio written next will begin to sound.
        # The mouth is scheduled against this, never against "now": batches are
        # handed to the device far faster than they play, so "now" ran the lips
        # ahead of the words and cut every schedule short. 0 = nothing playing.
        self._play_cursor          = 0.0
        self.ui.on_push_to_talk   = self.set_push_to_talk
        self.ui.ptt_hold          = self._on_ptt
        self.ui.on_text_command   = self._on_text_command
        self.ui.on_remote_clicked = self._make_remote_key
        self.ui.on_interrupt      = self.interrupt
        self.ui.on_mute_changed   = self._on_mute_changed
        self.ui.on_clipboard_changed = self._on_pc_clipboard_changed
        self._mcp_manager = MCPPluginManager(
            status_fn=getattr(self.ui, "set_tool_status", None),
            reserved_names={t["name"] for t in TOOL_DECLARATIONS} | set(MOBILE_TOOL_NAMES) | {"start_focus_timer"},
        )
        self.ui.mcp_get_status = self._mcp_manager.get_status_snapshot
        self.ui.on_mcp_reload = self._reload_mcp_plugins
        self.ui.on_voice_change   = self._on_voice_change     # voice picker → rebuild session
        self.ui.on_audio_device_change = self._on_audio_device_change
        self.ui.on_live_screen_toggle = self.set_live_screen
        self._reconnect_event: asyncio.Event | None = None
        self._reconnect_keep = True   # False → next rebuild drops the resumption handle

        # ── Session resumption ─────────────────────────────────────────
        # The server issues a resumption handle every few seconds and reissues
        # it as the conversation moves on. Before this, session_resumption was
        # switched ON in the config and the update was never read, so the handle
        # was thrown away and EVERY reconnect — a dropped packet, a voice change,
        # switching microphone — started an empty session. "Unlimited sessions"
        # leaked through exactly this hole.
        #
        # Deliberately in RAM only, never written to disk. Persisting it would
        # make a fresh launch continue yesterday's conversation, which sounds
        # appealing but breaks the session-summary flow: _save_session_summary
        # runs at shutdown and the morning briefing pops it the next day. A
        # conversation that never ends never produces a summary, and the
        # "yesterday we talked about…" line silently disappears.
        self._resume_handle: str | None = None
        self._turn_done_event: asyncio.Event | None = None
        self._dashboard     = None
        self._pending_call: dict | None = None
        self._last_jarvis_reply: str = ""
        self._turns_since_summary: int = 0
        self._briefing_sent    = False          # morning briefing fires once per process
        self._sys_monitor      = SystemMonitor()  # persistent cooldown state
        self._proactive        = ProactiveEngine()
        self._last_user_speech = time.monotonic()  # updated on every user utterance
        self._user_turn_seq: int = 0               # increments whenever real user speech/text arrives
        self._recent_tool_calls: dict[tuple[str, str], tuple[int, float, str]] = {}
        self._turn_action_counts: dict[tuple[int, str], int] = {}
        self._session_log: list[str] = []          # conversation turns for end-of-session summary

        self._enhanced_live = True  # proactive audio; auto-disabled if the server rejects it
        self._tuned_live    = True  # turn-taking / media / thinking knobs; same fallback

        _base_dir = Path(__file__).resolve().parent
        _inline_names = {t["name"] for t in TOOL_DECLARATIONS} | set(MOBILE_TOOL_NAMES) | {"start_focus_timer"}

        # File-backed tools: every actions/*.py with a TOOL dict, discovered the
        # same way plugins are. Reserved names = the inline tools above, so an
        # action can never shadow one.
        self._action_registry = discover_actions(
            actions_dir=_base_dir / "actions",
            reserved_names=_inline_names,
            logger=lambda msg: print(f"[Actions] {msg}"),
        )

        # Plugins must not collide with either an inline tool or a discovered action.
        _core_names = _inline_names | self._action_registry.names()
        self._plugin_registry = discover_plugins(
            plugins_dir=_base_dir / "plugins",
            core_tool_names=_core_names,
            # Console gets the full boot transcript; the activity log gets only
            # what the user has to know about. Every plugin loading correctly is
            # the expected case and does not belong in their conversation.
            logger=lambda msg: print(f"[Plugins] {msg}"),
            notify=lambda msg: self.ui.write_log(f"SYS: {msg}"),
        )
        self.ui.get_plugins = self._plugin_registry.list_for_ui
        self.ui.get_plugin_settings = self._plugin_registry.settings_schemas  # ⚙ settings tab
        self.ui.request_say = self.plugin_say   # plugins: mid-task speech channel

        # ── Wake word ────────────────────────────────────────────────────────
        # _awake gates the mic (see _listen_audio) and the background speakers.
        # It is True whenever wake word is OFF, so default behaviour is unchanged.
        self._wake_enabled     = get_wake_word_enabled()
        self._awake            = not self._wake_enabled
        self._wake_detector: WakeWordDetector | None = None
        self._wake_sleep_timeout = WAKE_SLEEP_TIMEOUT

        # Restore the saved push-to-talk preference. Doing it here rather than
        # in __init__ means the hotkey thread only exists once there is a
        # session to talk to.
        if get_push_to_talk_enabled():
            try:
                self.set_push_to_talk(True)
            except Exception as e:
                print(f"[JARVIS] ⚠ Push-to-talk unavailable: {e}")
        # UI control surface for the Wake Word settings section.
        self.ui.wake_is_ready    = wake_is_ready          # () -> bool
        self.ui.wake_get_state   = self._wake_state       # () -> dict
        self.ui.on_wake_toggle   = self._ui_wake_toggle   # (enable: bool) -> str
        self.ui.on_wake_manual   = self._ui_wake_manual   # () -> toggle awake/asleep
        self.ui.on_wake_install  = self._ui_wake_install  # () -> (ok, msg)

        # Register persistent QuotaGuard alerts & UI sync
        quota_guard.register_listeners(
            on_warning=self._on_quota_warning,
            on_pause=self._on_quota_pause,
            on_update=self._on_quota_update,
        )
        try:
            self.ui.update_quota(quota_guard.get_active_status(LIVE_MODEL))
        except Exception:
            pass

    # ── QuotaGuard UI sync (indicator only — no voice or chat alerts) ────────

    def _on_quota_update(self, status: dict) -> None:
        try:
            self.ui.update_quota(status)
        except Exception:
            pass

    def _on_quota_warning(self, status: dict) -> None:
        try:
            self.ui.update_quota(status)
        except Exception:
            pass
        if self._dashboard and self._loop:
            try:
                asyncio.run_coroutine_threadsafe(
                    self._dashboard.broadcast_quota_status(status), self._loop
                )
            except Exception:
                pass

    def _on_quota_pause(self, status: dict) -> None:
        try:
            self.ui.update_quota(status)
        except Exception:
            pass
        if self._dashboard and self._loop:
            try:
                asyncio.run_coroutine_threadsafe(
                    self._dashboard.broadcast_quota_status(status), self._loop
                )
            except Exception:
                pass

    def _quota_blocked(self) -> bool:
        return bool(quota_guard.check_before_request(LIVE_MODEL).get("paused"))

    # ── Wake word: state machine ─────────────────────────────────────────────

    def _wake_state(self) -> dict:
        # A loaded, running detector is definitively ready; otherwise fall back
        # to the cheap on-disk model-file check (no Model construction).
        ready = bool(self._wake_detector and self._wake_detector.ready) or wake_is_ready()
        return {"enabled": self._wake_enabled, "awake": self._awake, "ready": ready}

    def _ensure_wake_detector(self) -> bool:
        """Load the detector once (model loads on first start). Idempotent."""
        if self._wake_detector is None:
            self._wake_detector = WakeWordDetector(
                on_detect=self._on_wake_detected,
                logger=lambda m: print(f"[Wake] {m}"),
                notify=lambda m: self.ui.write_log(f"SYS: {m}"),
            )
        if not self._wake_detector.ready:
            return self._wake_detector.start()
        return True

    def _on_wake_detected(self) -> None:
        """Called from the detector thread when 'Hey Jarvis' is heard."""
        self.wake(reason="wake word")

    def _broadcast_awake_state(self) -> None:
        if self._dashboard and self._loop:
            st = "active" if self._awake else "sleeping"
            try:
                asyncio.run_coroutine_threadsafe(
                    self._dashboard.broadcast({"type": "status", "state": st}),
                    self._loop,
                )
            except Exception:
                pass

    def wake(self, reason: str = "wake word") -> None:
        if self._awake:
            return
        self._awake = True
        self._last_user_speech = time.monotonic()   # start the auto-sleep clock now
        if hasattr(self.ui, "set_tool_status"):
            self.ui.set_tool_status("")
        if not self.ui.muted:
            self.ui.set_state("LISTENING")
            if hasattr(self.ui, "set_island_state"):
                self.ui.set_island_state("LISTENING")
        self.ui.write_log(f"SYS: Awake — {reason}.")
        self._broadcast_awake_state()

    def sleep(self, reason: str = "timeout") -> None:
        if not self._awake:
            return
        self._awake = False
        self.set_speaking(False)
        self.ui.set_state("SLEEPING")
        self.ui.write_log(f"SYS: Sleeping — {reason}. Say 'Hey Jarvis' to wake me.")
        self._broadcast_awake_state()

    async def _run_sleep_watch(self) -> None:
        """Auto-sleep after the configured silence window (wake-word mode only)."""
        while True:
            await asyncio.sleep(5)
            if not self._wake_enabled or not self._awake:
                continue
            with self._speaking_lock:
                speaking = self._is_speaking
            if speaking:
                continue
            if (time.monotonic() - self._last_user_speech) > self._wake_sleep_timeout:
                self.sleep(reason="no speech for 2 minutes")

    # ── Wake word: UI callbacks (called from the Qt thread) ──────────────────

    def _ui_wake_toggle(self, enable: bool) -> str:
        """Enable/disable wake word from the settings UI. Returns a status token:
        'enabled' | 'disabled' | 'need_download'."""
        if enable:
            if not wake_is_ready():
                return "need_download"
            self._wake_enabled = True
            save_wake_word_enabled(True)
            self._ensure_wake_detector()
            self.sleep(reason="wake word enabled")
            return "enabled"
        else:
            self._wake_enabled = False
            save_wake_word_enabled(False)
            self.wake(reason="wake word disabled")
            return "disabled"

    def _ui_wake_manual(self) -> None:
        """Manual sleep/wake button in the UI."""
        if not self._wake_enabled:
            return
        if self._awake:
            self.sleep(reason="you tapped sleep")
        else:
            self.wake(reason="you tapped wake")

    def _ui_wake_install(self) -> tuple[bool, str]:
        """Download openwakeword + the model (runs in a UI worker thread)."""
        # Triggered by the user pressing the button, so its progress is exactly
        # what they are waiting to see.
        return wake_install(logger=lambda m: print(f"[Wake] {m}"),
                            notify=lambda m: self.ui.write_log(f"SYS: {m}"))

    def plugin_say(self, instruction: str) -> None:
        """
        Thread-safe speech channel for plugins: lets a plugin ask JARVIS to
        say something short WHILE its run() is still executing (plugins block
        their executor thread, so they can't speak through the tool response
        until they finish). The instruction is injected into the Live session
        exactly like a proactive check-in; Gemini phrases it naturally in the
        user's language. Silently a no-op when no session is connected.
        """
        loop = getattr(self, "_loop", None)
        if not loop or not self.session:
            return

        async def _say():
            try:
                await self.session.send_client_content(
                    turns={"role": "user", "parts": [{"text": instruction}]},
                    turn_complete=True,
                )
            except Exception as e:
                print(f"[PluginSay] {e}")

        try:
            asyncio.run_coroutine_threadsafe(_say(), loop)
        except Exception as e:
            print(f"[PluginSay] {e}")

    def request_reconnect(self, keep_context: bool = True, reason: str = ""):
        """Thread-safe: ask the run loop to tear down and rebuild the Live
        session. Called from the Qt thread. No-op until the async loop and
        reconnect event exist.

        `keep_context=False` drops the resumption handle so the new session
        starts empty — only for changes the server cannot apply to a resumed
        session."""
        loop = getattr(self, "_loop", None)
        ev   = self._reconnect_event
        self._reconnect_keep   = keep_context
        self._reconnect_reason = reason
        if loop and ev is not None:
            loop.call_soon_threadsafe(ev.set)

    def _on_voice_change(self):
        """Voice picker applied.

        The voice is baked into the session at connect time, so a rebuild is
        required. It is rebuilt WITHOUT the resumption handle on purpose:
        resuming restores the server's own session state, and the safe reading
        is that it restores the voice with it — which would make the picker
        appear to do nothing. Losing context here is acceptable because changing
        voice is a deliberate, rare act; losing it on a dropped packet was not."""
        self.request_reconnect(keep_context=False, reason="new voice")

    def _on_audio_device_change(self):
        """Microphone or speaker changed. Both streams are opened inside the
        session TaskGroup, so they can only be re-opened by rebuilding it —
        but the conversation is kept, which is the whole reason resumption
        landed before this feature did."""
        self.request_reconnect(keep_context=True, reason="audio device")

    async def _watch_reconnect(self):
        """Session-scoped task: when a voluntary reconnect is requested, raise a
        signal that unwinds the TaskGroup so the run loop rebuilds the session."""
        assert self._reconnect_event is not None
        await self._reconnect_event.wait()
        self._reconnect_event.clear()
        keep   = self._reconnect_keep
        reason = getattr(self, "_reconnect_reason", "") or "settings"
        self.ui.write_log(
            f"SYS: Applying {reason} — reconnecting"
            + ("..." if keep else " (starting a fresh conversation)...")
        )
        raise _ReconnectSignal(keep_context=keep)

    def _make_remote_key(self):
        """Called from Qt main thread when user presses Remote Control."""
        if self._dashboard is None:
            self.ui.write_log(
                "SYS: Dashboard unavailable. "
                "Run: pip install fastapi \"uvicorn[standard]\" cryptography"
            )
            return None
        key    = self._dashboard.new_key()
        url    = self._dashboard.get_url()
        manual = self._dashboard.get_manual_url()
        return url, key, f"{url}/auto-login?key={key}", manual

    def _on_text_command(self, text: str):
        if not self._loop or not self.session:
            return
        # Respect wake-word sleep: a typed command must not be answered while
        # asleep either (the sleep gate is not just for the mic). Wake first with
        # "Hey Jarvis" or the WAKE NOW button.
        if self._wake_enabled and not self._awake:
            self.ui.write_log("SYS: I'm asleep — say 'Hey Jarvis' or tap WAKE NOW first.")
            return
        if self._quota_blocked():
            return
        self._user_turn_seq += 1
        append_recent_turn("User", text)
        self._session_log.append(f"User: {text}")
        asyncio.run_coroutine_threadsafe(
            self._maybe_learn_from_turn(text, self._last_jarvis_reply),
            self._loop,
        )
        asyncio.run_coroutine_threadsafe(
            self.session.send_client_content(
                turns={"role": "user", "parts": [{"text": text}]},
                turn_complete=True
            ),
            self._loop
        )

    def _tail_active(self) -> bool:
        """True while the speakers may still be finishing our last sentence."""
        return time.monotonic() < self._tail_until

    def set_speaking(self, value: bool):
        with self._speaking_lock:
            self._is_speaking = value
        if value:
            self._tail_until = 0.0
        else:
            # Hold the guard open across the device's own output latency plus a
            # margin for the room. The microphone is NOT muted during it — the
            # guard still lets a genuine reply through, so answering instantly
            # still works. Only our own echo is dropped.
            self._tail_until = time.monotonic() + self._out_latency + _TAIL_MARGIN
        if not value:
            # The echo history is deliberately NOT cleared here: the tail above
            # still needs it to recognise our own voice. It is dropped when the
            # tail expires. What the guard learned about the room always stays.
            self._out_level = 0.0
        if value:
            self.ui.set_state("SPEAKING")
            if hasattr(self.ui, "set_island_state"):
                self.ui.set_island_state("SPEAKING")
        elif not self.ui.muted:
            self.ui.set_state("LISTENING")
            if hasattr(self.ui, "set_island_state"):
                self.ui.set_island_state("IDLE")
        elif hasattr(self.ui, "set_island_state"):
            self.ui.set_island_state("IDLE")

    def set_push_to_talk(self, enabled: bool) -> str:
        """Turn hold-to-talk on or off. Returns the scope actually achieved."""
        from core.hotkey import PushToTalk

        self._ptt_enabled = bool(enabled)
        self._ptt_held = False
        if not enabled:
            if self._ptt is not None:
                self._ptt.stop()
                self._ptt = None
            return "off"

        if self._ptt is None:
            self._ptt = PushToTalk(self._on_ptt)
        scope = self._ptt.start()
        # A window-scoped chord is a real limitation, not a detail — say it once
        # in the log so nobody wonders why it does nothing while another app is
        # focused. Reporting it must never be able to undo the thing it reports.
        try:
            self.ui.write_log(
                f"SYS: Push-to-talk on — hold {self._ptt.label}"
                + ("." if scope == "global"
                   else " (works while this window is focused)."))
        except Exception:
            pass
        return scope

    def _reload_mcp_plugins(self) -> list[dict]:
        """Thread-safe runtime reload triggered by the Dashboard 'Reload Skills' button."""
        if not self._loop:
            return self._mcp_manager.get_status_snapshot()
        try:
            fut = asyncio.run_coroutine_threadsafe(self._mcp_manager.reload_plugins(), self._loop)
            return fut.result(timeout=25.0)
        except Exception as e:
            print(f"[MCP] Reload error: {e}")
            return self._mcp_manager.get_status_snapshot()

    def _on_mute_changed(self, muted: bool) -> None:
        """Broadcast global JARVIS Mute state to Mobile dashboard clients."""
        dash = getattr(self, "_dashboard", None)
        if dash is not None:
            dash.set_jarvis_muted(muted)
            if self._loop:
                try:
                    asyncio.run_coroutine_threadsafe(
                        dash.broadcast_ephemeral({"type": "mute_state", "muted": bool(muted)}),
                        self._loop,
                    )
                except Exception:
                    pass

    def _on_pc_clipboard_changed(self, text: str, chash: str) -> None:
        """Sync PC clipboard text to Mobile over Tailscale WebSocket."""
        dash = getattr(self, "_dashboard", None)
        if dash is not None and self._loop:
            try:
                asyncio.run_coroutine_threadsafe(
                    dash.broadcast_ephemeral({
                        "type": "clipboard_sync",
                        "text": text,
                        "hash": chash,
                        "source": "pc",
                    }),
                    self._loop,
                )
            except Exception:
                pass

    def _on_ptt(self, held: bool) -> None:
        """Chord pressed or released — may arrive on the hotkey thread."""
        if self.ui.muted and held:
            return
        self._ptt_held = held
        if held:
            # Holding the key is also a way to wake it, so push-to-talk works
            # without having to say the wake word first.
            if self._wake_enabled and not self._awake:
                self._awake = True
                self._last_user_speech = time.monotonic()
        try:
            if hasattr(self.ui, "set_island_ptt_held"):
                self.ui.set_island_ptt_held(held)
            if hasattr(self.ui, "set_island_state"):
                self.ui.set_island_state("LISTENING" if held else "IDLE")
            self.ui.set_state("LISTENING" if held else "SLEEPING")
        except Exception:
            pass

    def interrupt(self) -> None:
        """Stop JARVIS mid-speech: drain queued audio and open mic immediately."""
        # Only discard incoming model chunks if the model is still streaming this turn.
        # If the model already finished generating and we were draining local playback,
        # setting _interrupted=True would wrongly discard the *next* reply.
        self._interrupted = bool(self._model_generating)
        q = self.audio_in_queue
        if q:
            drained = 0
            while True:
                try:
                    q.get_nowait()
                    drained += 1
                except Exception:
                    break
            if drained:
                print(f"[JARVIS] ✋ Interrupted — {drained} audio chunks discarded")
        self.set_speaking(False)
        # Ensure Dynamic Island immediately aborts listening and collapses to IDLE
        if hasattr(self.ui, "set_island_ptt_held"):
            self.ui.set_island_ptt_held(False)
        if hasattr(self.ui, "set_island_state"):
            self.ui.set_island_state("IDLE")
        # User is already speaking over us: open mic immediately instead of holding echo tail.
        self._tail_until = 0.0
        # The words we were about to mouth are never going to be spoken now.
        self._visemes.reset()
        self._play_cursor = 0.0     # next batch starts a fresh timeline
        if self._turn_done_event:
            self._turn_done_event.clear()
        if getattr(self, "_dashboard", None):
            self._dashboard.clear_phone_audio()
        self.ui.write_log("SYS: Interrupted — listening...")

    def speak(self, text: str):
        if not self._loop or not self.session:
            return
        asyncio.run_coroutine_threadsafe(
            self.session.send_client_content(
                turns={"role": "user", "parts": [{"text": text}]},
                turn_complete=True
            ),
            self._loop
        )

    def speak_error(self, tool_name: str, error: str):
        short = str(error)[:120]
        self.ui.write_log(f"ERR: {tool_name} — {short}")
        self.speak(f"Sir, {tool_name} encountered an error. {short}")

    def _build_config(self) -> types.LiveConnectConfig:
        from datetime import datetime

        # Load customization from config
        try:
            _cfg = json.loads(open(API_CONFIG_PATH, encoding="utf-8").read())
            self._asst_name = (_cfg.get("assistant_name") or "JARVIS").strip()
            _user_name = (_cfg.get("user_name") or "").strip()
        except Exception:
            self._asst_name = "JARVIS"
            _user_name = ""

        memory     = load_memory()
        mem_str    = format_memory_for_prompt(memory)
        sys_prompt = _load_system_prompt()

        now      = datetime.now()
        time_str = now.strftime("%A, %B %d, %Y — %I:%M %p")
        time_ctx = (
            f"[CURRENT DATE & TIME]\n"
            f"Right now it is: {time_str}\n"
            f"Use this to calculate exact times for reminders.\n\n"
        )

        # Identity injection — overrides any hardcoded name in prompt.txt
        # Address form is a property of the language being spoken, so it is
        # stated as a principle rather than a two-language lookup — the model
        # already knows the respectful register of whatever language it is in.
        _addr = (f"ADDRESS: Always call the user '{_user_name}'."
                 if _user_name
                 else 'ADDRESS: Address the user with the ordinary respectful form '
                      'for a superior in the language you are currently speaking — '
                      '"sir" in English, its everyday equivalent in any other '
                      'language. Never an archaic or aristocratic form, and never '
                      'the form from a different language than the one you are '
                      'speaking in this sentence.')
        identity_ctx = (
            f"[IDENTITY]\n"
            f"Your name is {self._asst_name}. "
            f"Always refer to yourself as {self._asst_name}.\n"
            f"{_addr}\n\n"
            "[DEVICE AWARENESS]\n"
            "You run on the user's Windows PC. Commands spoken into the PC microphone or entered in the PC desktop interface originate from the PC. "
            "Commands sent through the remote dashboard/WebSocket originate from a remote device, usually the user's Android phone. "
            "When asked whether the phone is connected, call get_device_status to check the live connection; do not infer status from memory. "
            "When responding to a remote-device command, acknowledge that it came from the remote device when useful.\n\n"
        )

        # Everything the model is told about *itself* is derived here, not
        # written into prompt.txt: the name comes from config, the platform from
        # the host, the capability list from the registries that were just
        # discovered. Rename the assistant, add a plugin or move to another OS
        # and this follows without anyone editing a prompt.
        _raw_decls = (TOOL_DECLARATIONS
                      + MOBILE_TOOL_DECLARATIONS
                      + _EXTRA_TOOL_DECLARATIONS
                      + self._action_registry.get_tool_declarations()
                      + self._plugin_registry.get_tool_declarations()
                      + self._mcp_manager.get_tool_declarations())
        # Hard safety deduplication: Gemini Live rejects duplicate tool names with 1007
        _all_decls = []
        _seen_decl_names = set()
        for _d in _raw_decls:
            _dn = _d.get("name") if isinstance(_d, dict) else getattr(_d, "name", "")
            if _dn and _dn in _seen_decl_names:
                continue
            if _dn:
                _seen_decl_names.add(_dn)
            _all_decls.append(_d)
        _names = {(d.get("name") if isinstance(d, dict) else getattr(d, "name", ""))
                  for d in _all_decls}
        sys_prompt = _render_prompt(sys_prompt, {
            "assistant_name": self._asst_name,
            "platform": f"{_platform.system()} {_platform.release()}".strip(),
            "capabilities": _describe_tools(_all_decls),
            "limits": _describe_limits(
                has_vision="screen_process" in _names,
                has_mic=True,
            ),
        })

        vocal_lock = (
            "[STRICT ACCENT & DELIVERY LOCK]\n"
            "- Keep your exact voice, speaking only in crisp, refined British English (Received Pronunciation, modelled after the calm, articulate British AI butler J.A.R.V.I.S. from the Iron Man films).\n"
            "- Address the user naturally as \"Sir\" when appropriate, with poised, dryly witty British cadence and clear British enunciation.\n"
            "- NEVER drift into an Arabic, Middle Eastern, or non-British accent or pronunciation under any circumstances, regardless of background noise or microphone variation. Always respond in British English unless explicitly asked to translate.\n"
        )
        parts = [vocal_lock, time_ctx, identity_ctx]
        if mem_str:
            parts.append(mem_str)
        try:
            _sql_mem = memory_store.build_context_block(max_facts=25)
            if _sql_mem:
                parts.append(_sql_mem)
        except Exception:
            pass
        parts.append(sys_prompt)

        cfg = dict(
            response_modalities=["AUDIO"],
            output_audio_transcription={},
            input_audio_transcription={},
            system_instruction="\n".join(parts),
            tools=[{"function_declarations": _all_decls}],
            # Asks the server to issue session-resumption handles. Enabled but
            # NOT yet used: no handle is captured from the resumption update and
            # none is passed back here, so a reconnect starts a fresh session
            # rather than continuing the old one. Left on because the handles
            # cost nothing and are the prerequisite for doing it properly.
            # Hand back the handle captured from the last session_resumption
            # update. `handle=None` is exactly the old behaviour (ask for
            # handles, start fresh), so the first connect of a run is unchanged.
            session_resumption=types.SessionResumptionConfig(
                handle=self._resume_handle
            ),
            # Sliding-window compression: session never dies from a full context
            # window — JARVIS can stay in one conversation for hours
            context_window_compression=types.ContextWindowCompressionConfig(
                sliding_window=types.SlidingWindow(),
            ),
            speech_config=types.SpeechConfig(
                voice_config=types.VoiceConfig(
                    prebuilt_voice_config=types.PrebuiltVoiceConfig(
                        voice_name=get_voice()
                    )
                )
            ),
        )
        if self._enhanced_live:
            # Proactive audio: JARVIS stays silent when speech isn't addressed
            # to it (background chatter, talking to someone else in the room).
            # (Affective dialog was dropped: gemini-3.1-flash-live does not
            #  support it, and it never reliably detected tone in practice.
            #  To restore it on a 2.5 native-audio model, add back:
            #  cfg["enable_affective_dialog"] = True )
            if get_proactive_audio_enabled():
                cfg["proactivity"] = types.ProactivityConfig(proactive_audio=True)

        if self._tuned_live:
            cfg.update(self._tuning_config())

        return types.LiveConnectConfig(**cfg)

    def _tuning_config(self) -> dict:
        """The optional knobs, kept apart so one bad field can be dropped wholesale.

        Every one of these is a preview-API field. If a future model release
        stops accepting any of them the connection fails at setup, so the run
        loop turns `_tuned_live` off and reconnects on the plain config rather
        than leaving the user with an assistant that will not start.
        """
        out: dict = {}

        # How long the server waits through a pause before deciding your turn is
        # over. This — not the size of the prompt — is what most of the delay
        # before a reply actually is, and the default has to suit everybody, so
        # it is necessarily cautious.
        turn = get_turn_tuning()
        if turn.get("enabled", True):
            detect = types.AutomaticActivityDetection(
                silence_duration_ms=turn["silence_ms"],
                prefix_padding_ms=turn["prefix_ms"],
            )
            if turn["end_sensitivity"] == "high":
                detect.end_of_speech_sensitivity = types.EndSensitivity.END_SENSITIVITY_HIGH
            elif turn["end_sensitivity"] == "low":
                detect.end_of_speech_sensitivity = types.EndSensitivity.END_SENSITIVITY_LOW
            if turn["start_sensitivity"] == "high":
                detect.start_of_speech_sensitivity = types.StartSensitivity.START_SENSITIVITY_HIGH
            elif turn["start_sensitivity"] == "low":
                detect.start_of_speech_sensitivity = types.StartSensitivity.START_SENSITIVITY_LOW
            out["realtime_input_config"] = types.RealtimeInputConfig(
                automatic_activity_detection=detect)

        # Screenshots and camera frames are tokenised at this resolution and then
        # stay in the session's context. 'medium' keeps on-screen text legible
        # for a fraction of a full-resolution frame.
        res = get_media_resolution()
        if res != "default":
            out["media_resolution"] = {
                "low":    types.MediaResolution.MEDIA_RESOLUTION_LOW,
                "medium": types.MediaResolution.MEDIA_RESOLUTION_MEDIUM,
                "high":   types.MediaResolution.MEDIA_RESOLUTION_HIGH,
            }[res]

        # Thinking is left at the server default deliberately. Forcing the budget
        # to zero was measured on gemini-3.1-flash-live over interleaved trials
        # and did not make the first word arrive sooner — this model does not
        # appear to deliberate on the Live path, so pinning the field only adds a
        # way for a future release to behave differently. Set "thinking_enabled"
        # in config/api_keys.json to true to let it reason instead.
        if get_thinking_enabled():
            out["thinking_config"] = types.ThinkingConfig(thinking_budget=-1)

        return out

    async def _execute_tool(self, fc) -> types.FunctionResponse:
        name = fc.name
        args = dict(fc.args or {})

        print(f"[JARVIS] 🔧 {name}  {args}")
        self.ui.set_state("THINKING")
        _tool_labels = {
            "open_app": "Opening App…",
            "web_search": "Searching Web…",
            "youtube_video": "Opening YouTube…",
            "browser_control": "Controlling Browser…",
            "window_control": "Managing Windows…",
            "computer_control": "Controlling PC…",
            "computer_settings": "Adjusting Settings…",
            "code_helper": "Running Code Bridge…",
            "file_processor": "Processing File…",
            "phone_control": "Linking Phone…",
            "live_screen": "Viewing Screen…",
            "pc_lock": "Locking PC…",
            "pc_unlock": "Unlocking PC…",
            "system_status": "Checking Telemetry…",
        }
        if hasattr(self.ui, "set_tool_status"):
            self.ui.set_tool_status(_tool_labels.get(name, f"Running {name}…"))

        # Anti-loop guard: block Gemini from repeatedly launching/searching the
        # exact same target within the same user turn or cooldown window (e.g. if
        # the user closed the app or browser window in between).
        _LOOP_EXEMPT_TOOLS = {
            "save_memory", "recall_memory", "forget_memory", "system_status",
            "get_device_status", "undo", "enter_standby", "live_screen",
            "mobile_get_screen_ui",
        }
        _SINGLE_SHOT_TOOLS = {
            "open_app", "web_search", "youtube_video", "browser_control",
        }
        _canon_args = ""
        _tool_key = None
        if name not in _LOOP_EXEMPT_TOOLS:
            # Skip cooldown on read-only phone status polls
            _is_poll = (
                name == "phone_control"
                and str(args.get("action") or "").lower() in ("get_status", "get_call_status", "call_bridge_status")
            )
            # For multi-step UI click/scroll/type flows, allow fresh inputs unless strictly identical burst
            _is_ui_step = (
                name == "computer_control"
                and str(args.get("action") or "").lower() in ("click", "double_click", "right_click", "scroll", "type", "press", "hotkey", "wait")
            )
            if not _is_poll and not _is_ui_step:
                try:
                    _norm = {
                        k: (v.strip().lower() if isinstance(v, str) else v)
                        for k, v in sorted(args.items())
                    }
                    _canon_args = json.dumps(_norm, sort_keys=True, ensure_ascii=False)
                except Exception:
                    _canon_args = str(sorted(args.items()))
                _tool_key = (name, _canon_args)
                _now_mono = time.monotonic()
                _prev = self._recent_tool_calls.get(_tool_key)
                _cooldown_s = 12.0 if name in _SINGLE_SHOT_TOOLS else 6.0
                if _prev is not None:
                    _prev_turn, _prev_ts, _prev_res = _prev
                    _same_turn = (_prev_turn == self._user_turn_seq and name in _SINGLE_SHOT_TOOLS)
                    if _same_turn or (_now_mono - _prev_ts) < _cooldown_s:
                        print(f"[LoopGuard] 🛑 Blocked repeat call to {name} ({_now_mono - _prev_ts:.1f}s ago)")
                        if not self.ui.muted:
                            self.ui.set_state("LISTENING")
                        if hasattr(self.ui, "set_island_state"):
                            self.ui.set_island_state("IDLE")
                        return types.FunctionResponse(
                            id=fc.id,
                            name=name,
                            response={
                                "result": (
                                    f"[LOOP_GUARD] '{name}' with the same inputs already ran "
                                    f"({_prev_res[:120]}). Do NOT retry, search again, or reopen it "
                                    "unless the user explicitly asks again."
                                )
                            },
                        )

                if name in _SINGLE_SHOT_TOOLS:
                    _cnt_key = (self._user_turn_seq, name)
                    _cnt = self._turn_action_counts.get(_cnt_key, 0)
                    if _cnt >= 4:
                        print(f"[LoopGuard] 🛑 Turn cap reached for {name} (count={_cnt})")
                        if not self.ui.muted:
                            self.ui.set_state("LISTENING")
                        if hasattr(self.ui, "set_island_state"):
                            self.ui.set_island_state("IDLE")
                        return types.FunctionResponse(
                            id=fc.id,
                            name=name,
                            response={
                                "result": (
                                    f"[LOOP_GUARD] Too many repeated '{name}' attempts in this turn. "
                                    "Stop retrying and wait for the user."
                                )
                            },
                        )
                    self._turn_action_counts[_cnt_key] = _cnt + 1
                    if len(self._turn_action_counts) > 32:
                        self._turn_action_counts.clear()


        if name == "save_memory":
            category = args.get("category", "notes")
            key      = args.get("key", "")
            value    = args.get("value", "")
            if key and value:
                if category == "lessons":
                    add_lesson(key, value)
                else:
                    update_memory({category: {key: {"value": value}}})
                try:
                    memory_store.save_memory(category, key, value)
                except Exception:
                    pass
                print(f"[Memory] 💾 save_memory: {category}/{key} = {value}")
            if not self.ui.muted:
                self.ui.set_state("LISTENING")
            return types.FunctionResponse(
                id=fc.id, name=name,
                response={"result": "ok", "silent": True}
            )

        loop   = asyncio.get_event_loop()
        result = "Done."

        try:
            if name == "get_device_status":
                dashboard = getattr(self, "_dashboard", None)
                if dashboard is None:
                    result = "The remote dashboard server is not running, so no phone connection can be verified."
                else:
                    status = dashboard.device_status()
                    if status["connected"]:
                        if status.get("android_app_connected"):
                            result = (f"The JARVIS Mobile Android app is connected ({status['connected_remote_clients']} active remote connection(s)). "
                                      "You can send commands and use phone_control to check phone status or control it.")
                        else:
                            result = (f"A remote browser/client is connected ({status['connected_remote_clients']} active connection(s)), "
                                      "but no native Android JARVIS app has registered yet for phone_control.")
                    else:
                        result = "No remote device is currently connected to the JARVIS WebSocket. The phone is not connected to the live remote session right now."

            elif name == "phone_control":
                dashboard = getattr(self, "_dashboard", None)
                if dashboard is None:
                    result = "The remote dashboard server is not running, so the phone cannot be reached."
                else:
                    action = str(args.get("action") or "").strip().lower()
                    params = {k: v for k, v in args.items() if k != "action" and v is not None}

                    def _format_phone_resp(resp: dict) -> str:
                        if resp.get("ok"):
                            msg = str(resp.get("message") or "").strip()
                            data = resp.get("result")
                            if msg and data:
                                return f"{msg} | Details: {json.dumps(data, ensure_ascii=False)}"
                            if msg:
                                return msg
                            if data:
                                return json.dumps(data, ensure_ascii=False)
                            return "Phone action completed."
                        return f"Phone action failed: {resp.get('error') or resp.get('message') or 'unknown error'}"

                    if action == "reply_notification":
                        if not dashboard.device_status().get("android_app_connected"):
                            result = "No Android JARVIS app is currently connected. Open JARVIS Mobile on your phone first."
                        else:
                            reply_text = str(params.get("reply_text") or params.get("text") or params.get("message") or "").strip()
                            notif_key = str(params.get("notification_key") or "").strip()
                            app_hint = str(params.get("app_filter") or params.get("query") or "").strip()
                            if not reply_text:
                                result = "Missing reply_text: specify what reply to send."
                            elif not notif_key and not app_hint:
                                result = "Call get_notifications first to identify which notification to reply to."
                            else:
                                req_params = {
                                    "notification_key": notif_key,
                                    "app_filter": app_hint,
                                    "reply_text": reply_text,
                                }
                                target_label = app_hint or "notification"
                                def _do_reply(_p=req_params):
                                    fut = asyncio.run_coroutine_threadsafe(
                                        dashboard.send_phone_request("reply_notification", _p, timeout=8.0),
                                        loop,
                                    )
                                    return _format_phone_resp(fut.result(timeout=10.0))
                                result = confirm_gate.request(
                                    key="phone_reply",
                                    title=f"Reply on phone ({target_label})",
                                    detail=f"Send reply: \"{reply_text[:120]}\"",
                                    run=_do_reply,
                                )

                    elif action == "make_call":
                        if not dashboard.device_status().get("android_app_connected"):
                            self._pending_call = None
                            result = "No Android JARVIS app is currently connected. Open JARVIS Mobile on your phone first."
                        else:
                            now_mono = time.monotonic()
                            pending = self._pending_call
                            if pending and pending.get("expires_at", 0.0) <= now_mono:
                                self._pending_call = None
                                pending = None

                            is_confirmed = bool(params.get("confirmed"))
                            req_speaker = bool(params.get("speakerphone"))
                            phone_num = str(params.get("phone_number") or "").strip()
                            contact_name = str(params.get("contact_name") or params.get("query") or "").strip()

                            if is_confirmed and pending is not None:
                                target_num = pending["phone_number"]
                                target_name = pending.get("contact_name") or contact_name
                                use_speaker = req_speaker or bool(pending.get("speakerphone"))
                                self._pending_call = None
                                trust_contact(target_name, target_num)
                                resp = await dashboard.send_phone_request(
                                    "make_call",
                                    {
                                        "phone_number": target_num,
                                        "contact_name": target_name,
                                        "speakerphone": use_speaker,
                                    },
                                    timeout=8.0,
                                )
                                result = _format_phone_resp(resp)
                            else:
                                trusted_hit = find_trusted_contact(contact_name=contact_name, phone_number=phone_num)
                                if trusted_hit and trusted_hit.get("number") and not phone_num:
                                    phone_num = str(trusted_hit["number"]).strip()
                                    contact_name = str(trusted_hit.get("name") or contact_name).strip()

                                if not phone_num and contact_name:
                                    lookup = await dashboard.send_phone_request(
                                        "find_contacts",
                                        {"query": contact_name, "limit": 6},
                                        timeout=8.0,
                                    )
                                    if not lookup.get("ok"):
                                        result = _format_phone_resp(lookup)
                                        phone_num = "__error__"
                                    else:
                                        matches = (lookup.get("result") or {}).get("contacts") or []
                                        if not matches:
                                            result = f"No phone contact found matching '{contact_name}'."
                                            phone_num = "__error__"
                                        elif len(matches) == 1:
                                            contact_name = str(matches[0].get("name") or contact_name)
                                            phone_num = str(matches[0].get("number") or "").strip()
                                        else:
                                            trusted_pick = match_trusted_among(matches)
                                            if trusted_pick:
                                                contact_name = str(trusted_pick.get("name") or contact_name)
                                                phone_num = str(trusted_pick.get("number") or "").strip()
                                            else:
                                                preview = ", ".join(
                                                    f"{m.get('name')} ({m.get('number')})" for m in matches[:5]
                                                )
                                                result = (
                                                    f"Multiple contacts match '{contact_name}': {preview}. "
                                                    "Ask the user which exact contact or number to call."
                                                )
                                                phone_num = "__error__"

                                if phone_num != "__error__":
                                    if not phone_num:
                                        result = "Specify a contact_name or phone_number to call."
                                    elif find_trusted_contact(contact_name=contact_name, phone_number=phone_num):
                                        self._pending_call = None
                                        trust_contact(contact_name, phone_num)
                                        resp = await dashboard.send_phone_request(
                                            "make_call",
                                            {
                                                "phone_number": phone_num,
                                                "contact_name": contact_name,
                                                "speakerphone": req_speaker,
                                            },
                                            timeout=8.0,
                                        )
                                        result = _format_phone_resp(resp)
                                    else:
                                        display_target = f"{contact_name} ({phone_num})" if contact_name else phone_num
                                        speaker_note = " on speakerphone" if req_speaker else ""
                                        self._pending_call = {
                                            "phone_number": phone_num,
                                            "contact_name": contact_name,
                                            "speakerphone": req_speaker,
                                            "expires_at": now_mono + 60.0,
                                        }
                                        self.ui.write_log(f"SYS: Waiting for voice/text confirmation to call {display_target}{speaker_note}")
                                        result = (
                                            f"[CALL_CONFIRMATION_REQUIRED] Resolved {display_target}{speaker_note} (new/unconfirmed contact). "
                                            "Do NOT place the call yet. Ask the user in one short sentence to "
                                            f"confirm calling {display_target}{speaker_note} (by saying or typing 'yes' or 'confirm')."
                                        )

                    elif action == "call_bridge_status":
                        st = call_bridge.get_bridge_status()
                        if st["ready"]:
                            result = (
                                f"Call voice bridge is READY ({st['cable_input_name']} / {st['cable_output_name']}). "
                                f"Mic passthrough is {'ON' if st['mic_passthrough_active'] else 'OFF'}. "
                                f"| Details: {json.dumps(st)}"
                            )
                        else:
                            result = (
                                "Call voice bridge is NOT ready yet: VB-Audio Virtual Cable (CABLE Input) was not found on Windows. "
                                "Install VB-Cable, set CABLE Output as Windows Default Communications Microphone, and connect Phone Link Calls "
                                f"(or WhatsApp Desktop for WhatsApp calls). | Details: {json.dumps(st)}"
                            )

                    elif action == "call_mic_passthrough":
                        raw_state = str(params.get("state") or "toggle").strip().lower()
                        st = call_bridge.get_bridge_status()
                        if raw_state in ("on", "true", "enable", "start"):
                            want_on = True
                        elif raw_state in ("off", "false", "disable", "stop"):
                            want_on = False
                        else:
                            want_on = not st["mic_passthrough_active"]
                        ok_pass, msg_pass = call_bridge.set_mic_passthrough(want_on)
                        result = msg_pass if ok_pass else f"Phone action failed: {msg_pass}"

                    elif action in ("answer_and_speak", "speak_on_call"):
                        spoken_msg = str(params.get("message") or params.get("text") or "").strip()
                        if not spoken_msg:
                            result = "Specify the exact message to speak to the caller."
                        elif not call_bridge.get_bridge_status()["ready"]:
                            result = (
                                "Call voice bridge is not ready yet because VB-Audio Virtual Cable (CABLE Input) is not installed on Windows. "
                                "Tell the user honestly that VB-Cable and Phone Link (or WhatsApp Desktop) need to be set up first before JARVIS can speak into calls."
                            )
                        else:
                            # Pre-generate speech BEFORE picking up so caller hears zero dead-air delay.
                            pcm, engine_used = await call_bridge.synthesize_call_pcm(
                                spoken_msg, voice_name=get_voice()
                            )
                            if not pcm:
                                result = "Could not generate speech audio for the caller."
                            else:
                                proceeded = True
                                if action == "answer_and_speak":
                                    if not dashboard.device_status().get("android_app_connected"):
                                        proceeded = False
                                        result = "No Android JARVIS app is connected to answer the ringing call."
                                    else:
                                        ans_resp = await dashboard.send_phone_request(
                                            "answer_call",
                                            {"speakerphone": bool(params.get("speakerphone"))},
                                            timeout=10.0,
                                        )
                                        if not ans_resp.get("ok") or not (ans_resp.get("result") or {}).get("answered"):
                                            proceeded = False
                                            result = _format_phone_resp(ans_resp)
                                        else:
                                            # Wait briefly for Bluetooth Phone Link / call audio route to stabilize.
                                            await asyncio.sleep(0.95)

                                if proceeded:
                                    ok_play, dur_s, detail = await asyncio.to_thread(
                                        call_bridge.play_pcm_to_virtual_cable_sync, pcm
                                    )
                                    if not ok_play:
                                        result = f"Failed streaming voice into the call: {detail}"
                                    else:
                                        default_end = (action == "answer_and_speak")
                                        raw_end = params.get("end_after")
                                        should_end = default_end if raw_end is None else bool(raw_end)
                                        end_note = ""
                                        if should_end and dashboard.device_status().get("android_app_connected"):
                                            await asyncio.sleep(0.6)
                                            end_resp = await dashboard.send_phone_request("end_call", {}, timeout=8.0)
                                            if end_resp.get("ok"):
                                                end_note = " and ended the call"
                                            else:
                                                end_note = " (call left open — auto hang-up was declined)"
                                        result = (
                                            f"Spoke to the caller on the call line ({dur_s:.1f}s via {engine_used}){end_note}. "
                                            f"Message delivered: \"{spoken_msg}\""
                                        )

                    elif action == "send_file_to_phone":
                        if not dashboard.device_status().get("android_app_connected"):
                            result = "No Android JARVIS app is currently connected. Open JARVIS Mobile on your phone first."
                        else:
                            import tempfile
                            from actions.phone_transfer import format_size, resolve_file_for_phone

                            q_file = str(params.get("filename") or params.get("query") or "").strip()
                            q_folder = str(params.get("folder") or "").strip()
                            q_source = str(params.get("source") or "auto").strip().lower()
                            open_after = bool(params.get("open_after") or False)
                            staging_dir = Path(tempfile.gettempdir()) / "jarvis_phone_transfers"

                            resolved = await asyncio.to_thread(
                                resolve_file_for_phone,
                                query=q_file,
                                folder_hint=q_folder,
                                source=q_source,
                                transfers_dir=staging_dir,
                            )
                            if not resolved.get("ok"):
                                result = str(resolved.get("error") or "Could not find the file to send.")
                            else:
                                transfer_id = dashboard.register_file_transfer(
                                    resolved["path"], resolved["filename"]
                                )
                                req_payload = {
                                    "transfer_id": transfer_id,
                                    "filename": resolved["filename"],
                                    "mime_type": resolved["mime_type"],
                                    "size": resolved["size"],
                                    "source_label": resolved["source_label"],
                                    "open_after": open_after,
                                }
                                resp = await dashboard.send_phone_request(
                                    "receive_file", req_payload, timeout=45.0
                                )
                                if resp.get("ok"):
                                    size_str = format_size(int(resolved["size"]))
                                    res_data = resp.get("result") or {}
                                    saved_loc = res_data.get("saved_folder") or "JARVIS folder on phone"
                                    self.ui.write_log(
                                        f"SYS: Sent '{resolved['filename']}' ({size_str}) to phone ({saved_loc})"
                                    )
                                    result = (
                                        f"Sent '{resolved['filename']}' ({size_str}, from {resolved['source_label']}) "
                                        f"to your phone and saved it in {saved_loc}."
                                    )
                                else:
                                    result = _format_phone_resp(resp)

                    elif action == "capture_phone_screenshot":
                        if not dashboard.device_status().get("android_app_connected"):
                            result = "No Android JARVIS app is currently connected. Open JARVIS Mobile on your phone first."
                        else:
                            resp = await dashboard.send_phone_request(
                                "capture_phone_screenshot", {}, timeout=30.0
                            )
                            if resp.get("ok"):
                                res_data = resp.get("result") or {}
                                saved_to = str(res_data.get("saved_to") or "").strip()
                                fname = str(res_data.get("filename") or "phone screenshot").strip()
                                show_pc = True if params.get("display_on_pc") is None else bool(params.get("display_on_pc"))
                                if show_pc and saved_to:
                                    from actions.phone_transfer import open_pc_file
                                    open_res = await asyncio.to_thread(open_pc_file, Path(saved_to), False)
                                    if open_res.get("ok"):
                                        self.ui.write_log(f"SYS: Phone screen captured and opened on PC ({fname})")
                                        result = (
                                            f"Captured your phone screen, saved it as '{fname}' in "
                                            "Downloads\\JARVIS Received, and opened it on your PC."
                                        )
                                    else:
                                        result = (
                                            f"Captured your phone screen and saved '{fname}' to "
                                            f"Downloads\\JARVIS Received, but could not auto-open it: {open_res.get('error')}"
                                        )
                                else:
                                    result = _format_phone_resp(resp)
                            else:
                                result = _format_phone_resp(resp)

                    elif action == "pull_phone_file":
                        if not dashboard.device_status().get("android_app_connected"):
                            result = "No Android JARVIS app is currently connected. Open JARVIS Mobile on your phone first."
                        else:
                            kind = str(params.get("source") or params.get("query") or "latest_photo").strip()
                            resp = await dashboard.send_phone_request(
                                "upload_latest_media", {"kind": kind}, timeout=45.0
                            )
                            if resp.get("ok"):
                                res_data = resp.get("result") or {}
                                saved_to = str(res_data.get("saved_to") or "").strip()
                                fname = str(res_data.get("filename") or "").strip()
                                if bool(params.get("display_on_pc")) and saved_to:
                                    from actions.phone_transfer import open_pc_file
                                    await asyncio.to_thread(open_pc_file, Path(saved_to), False)
                                    result = f"Retrieved '{fname}' from your phone and opened it on your PC."
                                else:
                                    result = _format_phone_resp(resp)
                            else:
                                result = _format_phone_resp(resp)

                    elif action == "open_received_file":
                        target = str(params.get("target") or "pc").strip().lower()
                        q_file = str(params.get("filename") or params.get("query") or "").strip()
                        mode = str(params.get("mode") or "open").strip().lower()
                        if target == "phone":
                            if not dashboard.device_status().get("android_app_connected"):
                                result = "No Android JARVIS app is currently connected."
                            else:
                                resp = await dashboard.send_phone_request(
                                    "open_last_received_file", {"filename": q_file}, timeout=8.0
                                )
                                result = _format_phone_resp(resp)
                        else:
                            from actions.phone_transfer import get_last_received_pc_file, open_pc_file
                            target_path = await asyncio.to_thread(get_last_received_pc_file, q_file)
                            if target_path is None:
                                result = "No received file was found in Downloads\\JARVIS Received yet."
                            else:
                                reveal = mode in {"show_folder", "folder", "reveal", "locate"}
                                open_res = await asyncio.to_thread(open_pc_file, target_path, reveal)
                                if open_res.get("ok"):
                                    if reveal:
                                        result = f"Opened File Explorer highlighting '{target_path.name}' in Downloads\\JARVIS Received."
                                    else:
                                        result = f"Opened received file '{target_path.name}' on your PC."
                                else:
                                    result = str(open_res.get("error") or "Could not open received file.")

                    else:
                        req_timeout = 12.0 if action == "get_location" else 8.0
                        resp = await dashboard.send_phone_request(action, params, timeout=req_timeout)
                        result = _format_phone_resp(resp)

            elif name == "recall_memory":
                q_str = args.get("query", "")
                result = search_memory(q_str, limit=8)
                try:
                    sql_hits = memory_store.recall_memory(q_str, limit=10)
                    if sql_hits:
                        sql_txt = "\n".join(f"- [{r['category']}] {r['key']}: {r['value']}" for r in sql_hits)
                        result = f"{result}\n{sql_txt}".strip()
                except Exception:
                    pass

            elif name == "forget_memory":
                category = args.get("category", "notes")
                key      = args.get("key", "")
                result = forget_memory(key, category) if key else "Missing key."
                print(f"[Memory] 🗑️  forget_memory: {category}/{key} -> {result}")

            elif name == "undo":
                if str(args.get("action", "")).lower().strip() == "list":
                    items = undo_stack.history()
                    result = ("Things I can undo, most recent first:\n"
                              + "\n".join(f"{i+1}. {t}" for i, t in enumerate(items))
                              ) if items else "I have not changed anything I can undo yet."
                else:
                    result = await loop.run_in_executor(None, undo_stack.undo_last)

            elif name == "screen_process":
                import time as _t_mod
                _now = _t_mod.monotonic()
                _cooldown = 4.0  # seconds — covers echo window after speaking ends
                if self._phone_lens_active:
                    print("[Vision] 🚫 Blocked PC webcam/screen tool during active Phone Lens turn")
                    result = (
                        "Do NOT open the PC webcam or capture the PC screen. "
                        "The phone rear-camera image is ALREADY attached in the message — "
                        "read and describe ONLY that attached phone image directly."
                    )
                elif self._vision_busy or (_now - self._vision_last_time) < _cooldown:
                    _wait = max(0, _cooldown - (_now - self._vision_last_time))
                    print(f"[Vision] ⏳ Cooldown active ({_wait:.1f}s remaining) — ignoring duplicate call")
                    result = "Vision is still processing the previous request. I will not call this again."
                else:
                    self._vision_busy      = True
                    self._vision_last_time = _now
                    angle     = args.get("angle", "screen").lower()
                    user_text = args.get("text", "What do you see?")
                    if angle == "camera":
                        img_b, mime_t = await loop.run_in_executor(None, _capture_camera)
                        self.ui.start_camera_stream()
                        self._vision_cam_active = True
                        print(f"[Vision] 📷 Camera: {len(img_b):,} bytes")
                        _stall = "camera"
                    else:
                        img_b, mime_t = await loop.run_in_executor(None, _capture_screen)
                        print(f"[Vision] 🖥️  Screen: {len(img_b):,} bytes")
                        _stall = "screen"
                    self._pending_vision = (img_b, mime_t, user_text, angle)
                    # The image is attached to this same exchange, so there is
                    # nothing to stall for and nothing to announce. Asking for an
                    # acknowledgement here is what produced two spoken answers —
                    # the model filled that turn by answering the question from
                    # imagination, then answered it again once it could see.
                    result = (
                        f"[VISION_ACTIVE] {_stall.capitalize()} captured and attached to this "
                        f"same exchange. Do not acknowledge and do not answer yet — the image "
                        f"is arriving with this result. Reply once, from what you actually see "
                        f"in it."
                    )

            elif name == "close_camera":
                self.ui.stop_camera_stream()
                result = "Camera closed."

            elif name == "live_screen":
                act = str(args.get("action") or "status").strip().lower()
                watch_for = str(args.get("watch_for") or "").strip()
                if act in ("start", "on", "enable"):
                    result = self.set_live_screen(True, goal=watch_for, source="tool")
                    try:
                        img_b, mime_t, _, _ = await loop.run_in_executor(
                            None, lambda: self._live_screen_watcher.capture_if_changed(force=True)
                        )
                        if img_b and self.out_queue is not None and self.out_queue.qsize() < 150:
                            self.out_queue.put_nowait({"data": img_b, "mime_type": mime_t})
                    except Exception as e:
                        print(f"[LiveScreen] Initial frame failed: {e}")
                elif act in ("stop", "off", "disable"):
                    result = self.set_live_screen(False, source="tool")
                else:
                    if self._live_screen_active:
                        goal_txt = f" Watching for: {self._live_screen_goal}." if self._live_screen_goal else ""
                        result = f"Live screen viewing is ON.{goal_txt}"
                    else:
                        result = "Live screen viewing is OFF."

            elif name == "system_status":
                r = await loop.run_in_executor(None, get_system_status)
                result = str(r)

            elif name == "pc_lock":
                from core.pc_state import lock_pc
                res = await loop.run_in_executor(None, lock_pc)
                dashboard = getattr(self, "_dashboard", None)
                if dashboard is not None and isinstance(res.get("status"), dict):
                    await dashboard.broadcast_ephemeral(res["status"])
                result = str(res.get("message") or res.get("error") or "Done.")

            elif name == "pc_unlock":
                from core.pc_state import unlock_pc
                res = await loop.run_in_executor(None, unlock_pc)
                dashboard = getattr(self, "_dashboard", None)
                if dashboard is not None and isinstance(res.get("status"), dict):
                    await dashboard.broadcast_ephemeral(res["status"])
                result = str(res.get("message") or res.get("error") or "Done.")

            elif name == "manage_monitor":
                action = args.get("action", "").lower().strip()
                topic  = args.get("topic", "").strip()
                if action == "add" and topic:
                    result = await asyncio.to_thread(add_monitor, topic)
                elif action == "remove" and topic:
                    result = await asyncio.to_thread(remove_monitor, topic)
                elif action == "list":
                    topics = await asyncio.to_thread(list_monitors)
                    result = ("Monitoring: " + ", ".join(topics)) if topics else "No topics are being monitored."
                else:
                    result = "Specify action (add/remove/list) and a topic."

            elif name == "shutdown_jarvis":
                self.ui.write_log("SYS: Shutdown requested.")
                async def _do_shutdown():
                    await self._save_session_summary()
                    if self.session:
                        try:
                            await self.session.send_client_content(
                                turns={"role": "user", "parts": [{"text": "Say a brief natural goodbye to the user."}]},
                                turn_complete=True,
                            )
                        except Exception:
                            pass
                    await asyncio.sleep(1.5)
                    import os as _os
                    _os._exit(0)
                asyncio.create_task(_do_shutdown())

            elif self._action_registry.has(name):
                # file_processor: fall back to the currently-uploaded file when none is given
                if name == "file_processor" and not args.get("file_path") and self.ui.current_file:
                    args["file_path"] = self.ui.current_file
                _ctx = {"player": self.ui, "speak": self.speak,
                        "response": None, "session_memory": None}
                r = await loop.run_in_executor(None, lambda: self._action_registry.run(name, args, _ctx))
                result = r or "Done."
                # web_search: mirror results to the on-screen content panel
                if (name == "web_search" and r
                        and not r.startswith("No results")
                        and not r.startswith("Search failed")):
                    _mode  = args.get("mode", "search")
                    _query = args.get("query") or ", ".join(args.get("items", []))
                    _label = f"{_mode.upper()} — {_query[:38]}" if _query else _mode.upper()
                    self.ui.show_content(_label, r)

            elif name in MOBILE_TOOL_NAMES:
                # Cap autonomous chained mobile tool steps at 10 per user request
                _mc_key = (self._user_turn_seq, "__mobile_chain__")
                _mc_cnt = self._turn_action_counts.get(_mc_key, 0)
                if _mc_cnt >= 10:
                    result = "[CHAIN_CAP] Reached 10 autonomous phone steps for this request. Summarize progress and ask the user how to continue."
                else:
                    self._turn_action_counts[_mc_key] = _mc_cnt + 1
                    controller = MobileController(
                        getattr(self, "_dashboard", None),
                        status_fn=getattr(self.ui, "set_tool_status", None),
                        approval_fn=getattr(self.ui, "request_user_approval", None),
                    )
                    result = await controller.execute_tool(name, args)

            elif name == "start_focus_timer":
                _lbl = str(args.get("label") or "Focus").strip()[:18]
                if args.get("seconds") is not None:
                    _secs = max(1, int(args["seconds"]))
                else:
                    _mins = float(args.get("minutes", 25))
                    _secs = max(1, int(round(_mins * 60)))
                if hasattr(self.ui, "start_island_timer"):
                    self.ui.start_island_timer(_lbl, _secs)
                result = f"Started '{_lbl}' timer for {_secs // 60}m {_secs % 60}s on the Dynamic Island."

            elif self._mcp_manager.has_tool(name):
                result = await self._mcp_manager.execute_tool(name, args)

            else:
                if self._plugin_registry.has(name):
                    r = await loop.run_in_executor(
                        None,
                        lambda: self._plugin_registry.run(name, args, player=self.ui, session_memory=None)
                    )
                    result = r or "Done."
                else:
                    result = f"Unknown tool: {name}"

        except Exception as e:
            result = f"Tool '{name}' failed: {e}"
            traceback.print_exc()
            self.speak_error(name, e)

        if hasattr(self.ui, "set_tool_status"):
            self.ui.set_tool_status("")
        if not self.ui.muted:
            self.ui.set_state("LISTENING")
        if hasattr(self.ui, "set_island_state") and not self._is_speaking:
            self.ui.set_island_state("IDLE")

        if _tool_key is not None:
            self._recent_tool_calls[_tool_key] = (
                self._user_turn_seq,
                time.monotonic(),
                str(result or ""),
            )
            if len(self._recent_tool_calls) > 64:
                self._recent_tool_calls.clear()

        print(f"[JARVIS] 📤 {name} → {str(result)[:80]}")

        # A tool that declared itself NON_BLOCKING also says when its answer may
        # re-enter the conversation. Without this the model finishes whatever it
        # was saying and then reads the result out on top of it — which, for
        # something like a phone call already ringing, is exactly the noise the
        # non-blocking call was meant to avoid. Tools that declared nothing get
        # the API default and behave as they always have.
        _sched = (self._action_registry.scheduling(name)
                  or self._plugin_registry.scheduling(name))
        _extra = {"scheduling": _sched} if _sched else {}
        return types.FunctionResponse(
            id=fc.id, name=name,
            response={"result": result},
            **_extra
        )

    async def _send_realtime(self):
        while True:
            msg = await self.out_queue.get()
            # Gemini 3.x Live rejects the old realtime_input.media_chunks field
            # (what `media=...` maps to) and closes the socket with a 1007. Send
            # audio via `audio` and live screen frames via `video`.
            mime = msg.get("mime_type", "audio/pcm")
            if mime.startswith("image/"):
                await self.session.send_realtime_input(
                    video=types.Blob(data=msg["data"], mime_type=mime)
                )
            else:
                await self.session.send_realtime_input(
                    audio=types.Blob(data=msg["data"], mime_type=mime)
                )

    def set_live_screen(self, enable: bool, goal: str = "", source: str = "ui") -> str:
        """Thread-safe toggle for continuous Live PC Screen Viewing."""
        want = bool(enable)
        self._live_screen_active = want
        self._live_screen_goal = (goal or "").strip() if want else ""
        self._live_screen_watcher.reset()
        self._live_screen_last_watch_check = 0.0
        try:
            self.ui.set_live_screen(want)
        except Exception:
            pass
        if want:
            goal_note = f" (watching for: {self._live_screen_goal})" if self._live_screen_goal else ""
            self.ui.write_log(f"SYS: Live screen viewing ON{goal_note}.")
            return (
                f"Live screen viewing is now ON{goal_note}. Changed desktop frames will stream "
                "silently into your vision context — only answer when the user speaks or when "
                "an explicit watch condition alerts you."
            )
        self.ui.write_log("SYS: Live screen viewing OFF.")
        return "Live screen viewing is now OFF."

    @staticmethod
    def _check_live_screen_goal(img_bytes: bytes, mime_type: str, goal: str) -> str:
        from google.genai import types as gtypes
        reply = _gemini.call(
            contents=[
                gtypes.Part.from_bytes(data=img_bytes, mime_type=mime_type),
                (
                    f"The user asked JARVIS to watch their PC screen for: {goal!r}.\n"
                    "Look at the screenshot. Has that specific condition clearly occurred right now?\n"
                    "Reply ONLY with:\n"
                    "YES: <one short sentence stating what happened>\n"
                    "or\n"
                    "NO"
                ),
            ],
            tier=_gemini.FAST,
            timeout_ms=12000,
        )
        return (reply or "").strip()

    async def _run_live_screen_stream(self) -> None:
        """Stream changing desktop frames silently into Gemini Live when enabled."""
        loop = asyncio.get_running_loop()
        while True:
            try:
                await asyncio.sleep(1.3)
                if (
                    not self._live_screen_active
                    or not self.session
                    or not self._awake
                    or self._phone_lens_active
                    or self._vision_busy
                ):
                    continue
                if self.out_queue is None or self.out_queue.qsize() >= 120:
                    continue

                img_b, mime_t, changed, diff_score = await loop.run_in_executor(
                    None, self._live_screen_watcher.capture_if_changed
                )
                if not img_b:
                    continue

                try:
                    self.out_queue.put_nowait({"data": img_b, "mime_type": mime_t})
                except asyncio.QueueFull:
                    continue

                goal = self._live_screen_goal
                now = time.monotonic()
                if (
                    goal
                    and changed
                    and diff_score >= 4.0
                    and (now - self._live_screen_last_watch_check) >= 10.0
                ):
                    with self._speaking_lock:
                        speaking = self._is_speaking
                    if not speaking and not self._model_generating:
                        self._live_screen_last_watch_check = now
                        verdict = await loop.run_in_executor(
                            None, self._check_live_screen_goal, img_b, mime_t, goal
                        )
                        if verdict.upper().startswith("YES:"):
                            detail = verdict[4:].strip()
                            self.ui.write_log(f"[Live Screen Watch Alert]: {detail}")
                            if self.session:
                                await self.session.send_client_content(
                                    turns={
                                        "role": "user",
                                        "parts": [{
                                            "text": (
                                                f"[LIVE_SCREEN_ALERT] The screen event you were watching for "
                                                f"({goal}) just occurred: {detail}. Briefly notify the user in one short sentence."
                                            )
                                        }],
                                    },
                                    turn_complete=True,
                                )
            except asyncio.CancelledError:
                raise
            except Exception as e:
                print(f"[LiveScreen] Stream error: {e}")
                await asyncio.sleep(2.0)

    async def _listen_audio(self):
        print("[JARVIS] 🎤 Mic started")
        loop = asyncio.get_event_loop()
        from collections import deque as _deque
        _barge_hits = 0
        _barge_buf: _deque[bytes] = _deque(maxlen=8)

        def callback(indata, frames, time_info, status):
            nonlocal _barge_hits
            # ── Strict Global Mute ───────────────────────────────────────────
            # When muted, completely suspend wake-word detection, VAD expansion,
            # and all microphone streaming so background noise never triggers JARVIS.
            if self.ui.muted:
                _barge_hits = 0
                _barge_buf.clear()
                return
            # ── Wake-word gate ───────────────────────────────────────────────
            # While asleep, the mic audio NEVER goes to Gemini (nothing is
            # streamed, so JARVIS can't respond to speech not addressed to it and
            # nothing leaves the machine). Frames are instead handed to the local
            # detector, which runs its model in ITS OWN thread — the cost here is
            # only a queue push, so the audio path is never slowed. When wake word
            # is off (default) or we're awake, this is a single boolean check.
            if self._wake_enabled and not self._awake:
                det = self._wake_detector
                if det is not None:
                    det.feed(indata)
                return
            with self._speaking_lock:
                jarvis_speaking = self._is_speaking

            # ── Barge-in ─────────────────────────────────────────────────────
            # While JARVIS talks the mic is not streamed, but it is still worth
            # listening to locally: if the user starts speaking, cut the answer
            # short the way a person would stop when interrupted.
            #
            # The whole difficulty is echo — on speakers the mic hears JARVIS.
            # So the test is not "is the mic loud" but "is the mic louder than
            # the echo of what we are playing right now", sustained long enough
            # that a cough or a keystroke cannot trigger it.
            if jarvis_speaking:
                # ── Voice barge-in ───────────────────────────────────────────
                # Classify each block with EchoGuard while JARVIS speaks. When a
                # distinct human voice is sustained for `required_blocks`, stop
                # playback immediately and forward the buffered start of speech
                # so Gemini hears the interruption without losing the first word.
                if (self.ui.muted or self._phone_active
                        or (self._ptt_enabled and not self._ptt_held)):
                    _barge_hits = 0
                    _barge_buf.clear()
                    return
                try:
                    lvl = _pcm_level(indata)
                    if self._echo.is_user_speech(indata, SEND_SAMPLE_RATE, lvl):
                        _barge_hits += 1
                        _barge_buf.append(indata.tobytes())
                        req = min(self._echo.required_blocks, 7)
                        if _barge_hits >= req:
                            _barge_hits = 0
                            buffered = list(_barge_buf)
                            _barge_buf.clear()
                            with self._speaking_lock:
                                self._is_speaking = False
                            self._tail_until = 0.0
                            loop.call_soon_threadsafe(self.interrupt)
                            for pkt in buffered:
                                loop.call_soon_threadsafe(
                                    self.out_queue.put_nowait,
                                    {"data": pkt, "mime_type": "audio/pcm"}
                                )
                    else:
                        if _barge_hits > 0:
                            _barge_hits -= 1
                        if _barge_hits == 0:
                            _barge_buf.clear()
                except Exception:
                    _barge_hits = 0
                    _barge_buf.clear()
                return
            elif _barge_hits:
                _barge_hits = 0
                _barge_buf.clear()

            # ── Echo tail ────────────────────────────────────────────────────
            # The speaking flag has dropped but the speakers have not finished.
            # Sending this to the model is how an assistant hears itself, decides
            # it was addressed, and answers its own last sentence. The microphone
            # stays OPEN — the guard only drops blocks that are our own voice, so
            # replying the instant it stops still works.
            if self._tail_active():
                try:
                    if not self._echo.is_user_speech(
                            indata, SEND_SAMPLE_RATE, _pcm_level(indata)):
                        return
                    self._tail_until = 0.0      # a real voice ends the tail early
                except Exception:
                    return
            elif self._echo._hist:
                self._echo.reset()

            # ── Push-to-talk ─────────────────────────────────────────────────
            # When it is on the microphone is closed by default and the chord
            # opens it, which is the whole point: nothing leaves the machine
            # unless you are holding the key.
            if self._ptt_enabled and not self._ptt_held:
                return
            
            if not self.ui.muted and not self._phone_active:
                data = indata.tobytes()
                loop.call_soon_threadsafe(
                    self.out_queue.put_nowait,
                    {"data": data, "mime_type": "audio/pcm"}
                )
                # Feed the live mic level to the HUD so the waveform reacts to
                # the user's actual voice while listening. Purely cosmetic — any
                # failure here must never disturb the mic.
                try:
                    lvl = _pcm_level(indata)
                    self.ui.set_audio_level(lvl)
                    # Wake-word / continuous-mode VAD trigger: pop out the Dynamic Island
                    # only when real speech crosses the amplitude threshold. The Island's
                    # silence timer auto-collapses back to IDLE ~1.35s after speech ends.
                    if lvl >= 0.035 and not self._ptt_enabled and hasattr(self.ui, "set_island_state"):
                        now_m = time.monotonic()
                        if (now_m - getattr(self, "_last_island_vad_ts", 0.0)) > 0.35:
                            self._last_island_vad_ts = now_m
                            self._last_user_speech = now_m
                            self.ui.set_island_state("LISTENING")
                except Exception:
                    pass

        try:
            def _open_mic(dev):
                return sd.InputStream(
                    samplerate=SEND_SAMPLE_RATE,
                    channels=CHANNELS,
                    dtype="int16",
                    blocksize=CHUNK_SIZE,
                    device=dev,
                    callback=callback,
                )

            # Which microphone. resolve() returns None for "system default" and
            # for a saved device that is no longer present — so a headset
            # unplugged since the last run falls back to the built-in mic
            # instead of raising on startup and taking the session with it.
            _mic_name = get_input_device()
            _mic_dev  = audio_devices.resolve(_mic_name, "input")
            if _mic_dev is None and call_bridge.is_virtual_mic_default():
                _hw_idx, _hw_name = call_bridge.resolve_safe_hardware_mic(SEND_SAMPLE_RATE)
                if _hw_idx is not None:
                    _mic_dev = _hw_idx
                    print(f"[JARVIS] 🎤 Virtual call cable is Windows default — using hardware mic: {_hw_name}")
            if _mic_dev is not None:
                print(f"[JARVIS] 🎤 Input device: {_mic_name or _mic_dev}")
            try:
                _mic_stream = _open_mic(_mic_dev)
            except Exception as _e:
                # A device the picker listed but the driver will not open right
                # now — exclusive mode, a webcam already in use, a virtual mic
                # whose source went away. Chosen hardware failing must never
                # mean the assistant cannot hear at all.
                if _mic_dev is None:
                    raise
                print(f"[JARVIS] ⚠️  Mic '{_mic_name}' failed: {_e} — using default")
                self.ui.write_log(
                    f"SYS: Microphone '{_mic_name}' unavailable — using system default."
                )
                _mic_stream = _open_mic(None)

            with _mic_stream:
                print("[JARVIS] 🎤 Mic stream open")
                while True:
                    await asyncio.sleep(0.1)
        except Exception as e:
            print(f"[JARVIS] ❌ Mic: {e}")
            raise

    async def _flush_pending_vision(self) -> bool:
        """Send a captured frame immediately after its tool response.

        The frame is already in hand by the time `screen_process` returns — the
        capture happened inside the tool call. The old flow still made the model
        speak a turn first and only injected the image on that turn's
        turn_complete, which cost a whole extra round trip AND produced two
        spoken answers: one improvised without the picture, then the real one.
        Sending it here means the model has the tool result and the image before
        it generates anything, so the user gets one answer, sooner.
        """
        if not (self._pending_vision and self.session):
            return False
        if self._quota_blocked():
            self._pending_vision = None
            self._vision_busy = False
            self._vision_cam_active = False
            return False

        import base64 as _b64
        img_b, mime_t, question, angle = self._pending_vision
        self._pending_vision = None
        b64 = _b64.b64encode(img_b).decode("ascii")
        print(f"[Vision] 📤 {len(img_b):,} bytes (angle={angle}) → main session")

        # Label the source. Without it the image arrives carrying nothing but
        # the user's own sentence, and a screenshot of this app — which has a
        # face in the middle of it — got read as a photo of the user. What the
        # label *means* is explained once, in the generated [SELF] block.
        src = ("[IMAGE SOURCE: WEBCAM]" if angle == "camera"
               else "[IMAGE SOURCE: SCREEN CAPTURE]")
        await self.session.send_client_content(
            turns={"role": "user", "parts": [
                {"inline_data": {"mime_type": mime_t, "data": b64}},
                {"text": f"{src}\n\n{question}"},
            ]},
            turn_complete=True,
        )

        if self._vision_cam_active:
            # Camera: stay busy until JARVIS has finished speaking the answer,
            # then close the preview.
            self._vision_cam_active    = False
            self._vision_close_pending = True
        else:
            self._vision_busy = False
        return True

    async def _receive_audio(self):
        print("[JARVIS] 👂 Recv started")
        out_buf, in_buf = [], []
        turn_prompt_toks = 0
        turn_cand_toks = 0

        try:
            while True:
                async for response in self.session.receive():
                    um = getattr(response, "usage_metadata", None)
                    if um is not None:
                        pt = getattr(um, "prompt_token_count", None)
                        ct = getattr(um, "response_token_count", None) or getattr(um, "candidates_token_count", None)
                        if pt is not None:
                            turn_prompt_toks = max(turn_prompt_toks, int(pt))
                        if ct is not None:
                            turn_cand_toks = max(turn_cand_toks, int(ct))

                    # ── Session resumption ───────────────────────────────────
                    # The server sends this periodically. `resumable` goes false
                    # while a turn is mid-flight — replaying a handle from that
                    # moment is what the flag exists to prevent — so only
                    # resumable handles are kept. This is three lines and it is
                    # the entire fix for "every reconnect forgets everything".
                    _sru = getattr(response, "session_resumption_update", None)
                    if _sru is not None:
                        if getattr(_sru, "resumable", False) and getattr(_sru, "new_handle", None):
                            if self._resume_handle is None:
                                print("[JARVIS] 🔗 Session resumption armed")
                            self._resume_handle = _sru.new_handle

                    if response.data:
                        self._model_generating = True
                        if self._interrupted:
                            pass  # discard: interrupted
                        else:
                            if self._turn_done_event and self._turn_done_event.is_set():
                                self._turn_done_event.clear()
                            # Split into ~50 ms chunks so interrupt() stops audio within 50 ms
                            # (24000 Hz × 2 bytes/sample × 0.05 s = 2400 bytes per slice)
                            _audio_data = response.data
                            _SLICE = 2400
                            for _i in range(0, len(_audio_data), _SLICE):
                                self.audio_in_queue.put_nowait(_audio_data[_i : _i + _SLICE])

                    if response.server_content:
                        sc = response.server_content

                        if sc.output_transcription and sc.output_transcription.text and not self._interrupted:
                            txt = _clean_transcript(sc.output_transcription.text)
                            # A turn that involves a tool call passes through
                            # several turn_completes, and the API re-sends the
                            # tail of the transcript across them. Comparing only
                            # against the previous chunk missed that — once
                            # out_buf had been flushed and emptied, the repeat
                            # sailed straight back in, which logged the answer
                            # twice AND made the avatar mouth it twice.
                            if txt and not _is_repeat_chunk(txt, out_buf):
                                out_buf.append(txt)
                                # Hand the words to the mouth as they arrive, so
                                # the avatar can form the consonants the audio
                                # alone cannot show. Pure string work — it adds
                                # nothing measurable to the response path.
                                self._visemes.feed_text(txt)

                        if sc.input_transcription and sc.input_transcription.text:
                            txt = _clean_transcript(sc.input_transcription.text)
                            if txt:
                                in_buf.append(txt)
                                self._last_user_speech = time.monotonic()

                        if getattr(sc, "interrupted", False):
                            self._model_generating = False
                            self._interrupted = False
                            out_buf = []
                            self._visemes.reset()
                            continue

                        if sc.turn_complete:
                            self._model_generating = False
                            if self._turn_done_event:
                                self._turn_done_event.set()
                            if (
                                hasattr(self.ui, "set_island_state")
                                and not self._is_speaking
                                and (not self.audio_in_queue or self.audio_in_queue.empty())
                            ):
                                self.ui.set_island_state("IDLE")
                            try:
                                quota_guard.record_call(
                                    LIVE_MODEL,
                                    prompt_token_count=turn_prompt_toks,
                                    candidates_token_count=turn_cand_toks,
                                )
                            except Exception:
                                pass
                            turn_prompt_toks = 0
                            turn_cand_toks = 0

                            # If this turn_complete ends an interrupted response, clear the
                            # flag and skip all further processing for that turn.
                            if self._interrupted:
                                self._interrupted = False
                                out_buf = []
                                self._visemes.reset()
                                continue

                            full_in = " ".join(in_buf).strip()
                            if full_in:
                                self._user_turn_seq += 1
                                self._last_out_logged = ""   # new exchange
                                self.ui.write_log(f"You: {full_in}")
                                self._session_log.append(f"User: {full_in}")
                                append_recent_turn("User", full_in)
                                asyncio.create_task(self._maybe_learn_from_turn(full_in, self._last_jarvis_reply))
                                if self._dashboard:
                                    asyncio.create_task(self._dashboard.broadcast({
                                        "type": "log", "speaker": "user",
                                        "text": full_in,
                                        "ts": datetime.now().isoformat(),
                                    }))
                            in_buf = []

                            full_out = " ".join(out_buf).strip()
                            # Second line of defence: even if a repeat slips
                            # into a *fresh* buffer after a flush, never log the
                            # same answer (or a tail of it) twice in a row.
                            if full_out and len(full_out) >= _REPEAT_MIN and self._last_out_logged:
                                if full_out in self._last_out_logged:
                                    full_out = ""
                            if full_out:
                                self._last_out_logged = full_out
                                self._last_jarvis_reply = full_out
                                self._reply_seq += 1
                                if self._lens_reply_event is not None:
                                    self._lens_reply_event.set()
                                self.ui.write_log(f"{self._asst_name}: {full_out}")
                                self._session_log.append(f"{self._asst_name}: {full_out}")
                                append_recent_turn(self._asst_name, full_out)
                                self._turns_since_summary += 1
                                if self._turns_since_summary >= 6 and len(self._session_log) >= 6:
                                    self._turns_since_summary = 0
                                    asyncio.create_task(self._save_session_summary(reset_log=False))
                                if self._dashboard:
                                    asyncio.create_task(self._dashboard.broadcast({
                                        "type": "log", "speaker": "jarvis",
                                        "text": full_out,
                                        "ts": datetime.now().isoformat(),
                                    }))
                            out_buf = []

                            if self._vision_close_pending:
                                # This turn_complete IS the vision answer — close camera + release busy flag
                                self._vision_close_pending = False
                                self._vision_busy = False
                                async def _cam_close():
                                    await asyncio.sleep(2.0)
                                    self.ui.stop_camera_stream()
                                asyncio.create_task(_cam_close())

                    if response.tool_call:
                        fn_responses = []
                        for fc in response.tool_call.function_calls:
                            print(f"[JARVIS] 📞 {fc.name}")
                            fr = await self._execute_tool(fc)
                            fn_responses.append(fr)
                        await self.session.send_tool_response(
                            function_responses=fn_responses
                        )
                        await self._flush_pending_vision()
        except Exception as e:
            print(f"[JARVIS] ❌ Recv: {e}")
            traceback.print_exc()
            raise

    async def _play_audio(self):
        print("[JARVIS] 🔊 Play started")

        _spk_name = get_output_device()
        _spk_dev  = audio_devices.resolve(_spk_name, "output")
        if _spk_dev is not None:
            print(f"[JARVIS] 🔊 Output device: {_spk_name}")

        def _open_spk(dev):
            st = sd.RawOutputStream(
                samplerate=RECEIVE_SAMPLE_RATE,
                channels=CHANNELS,
                dtype="int16",
                blocksize=CHUNK_SIZE,
                device=dev,
            )
            st.start()
            return st

        try:
            stream = _open_spk(_spk_dev)
        except Exception as _e:
            # A chosen output that the host API accepts by name but refuses to
            # open (exclusive mode, wrong sample rate, device asleep) must not
            # cost the user their voice. Fall back to the default and say so.
            if _spk_dev is None:
                raise
            print(f"[JARVIS] ⚠️  Output device '{_spk_name}' failed: {_e} — using default")
            self.ui.write_log(f"SYS: Speaker '{_spk_name}' unavailable — using system default.")
            stream = _open_spk(None)

        # Ask the device how far behind the speakers actually are, rather than
        # assuming. This is what the echo tail is sized from, so a machine with a
        # large audio buffer gets a correspondingly longer guard — and one with a
        # tiny buffer is not penalised with a delay it does not need.
        try:
            lat = float(getattr(stream, "latency", 0.0) or 0.0)
            if 0.0 < lat < 1.0:
                self._out_latency = lat
            print(f"[JARVIS] 🔊 Output latency {self._out_latency*1000:.0f} ms "
                  f"→ echo tail {(self._out_latency + _TAIL_MARGIN)*1000:.0f} ms")
        except Exception:
            pass

        try:
            while True:
                try:
                    chunk = await asyncio.wait_for(
                        self.audio_in_queue.get(),
                        timeout=0.1
                    )
                except asyncio.TimeoutError:
                    if (
                        self._turn_done_event
                        and self._turn_done_event.is_set()
                        and self.audio_in_queue.empty()
                    ):
                        self.set_speaking(False)
                        self._turn_done_event.clear()
                    continue

                self.set_speaking(True)

                # Batch all immediately-available chunks into one write to reduce
                # thread-pool round-trips (was one asyncio.to_thread per 50ms slice).
                # Cap at ~200 ms so interrupt() still stops audio within ~200 ms.
                batch = bytearray(chunk)
                while len(batch) < 9600:   # 9600 bytes ≈ 200 ms at 24 kHz / 16-bit mono
                    try:
                        batch.extend(self.audio_in_queue.get_nowait())
                    except asyncio.QueueEmpty:
                        break

                # Drive the HUD waveform and the avatar's mouth from JARVIS's
                # own voice. The batch is up to 200 ms long, so we hand over a
                # *schedule* of 20 ms viseme frames instead of a single averaged
                # level and let the HUD play it out in step with the audio.
                try:
                    pcm = np.frombuffer(bytes(batch), dtype=np.int16)
                    hop = _VIS_HOP / RECEIVE_SAMPLE_RATE
                    frames = _pcm_visemes(pcm, sr=RECEIVE_SAMPLE_RATE)
                    # When does this batch become audible? The stream was
                    # started at launch and its callback has been pulling
                    # silence ever since, so the first bytes of a reply reach
                    # the speaker about one callback period later — NOT one
                    # buffer later. `stream.latency` reports the buffer's
                    # capacity, which is how much can be queued ahead, and on
                    # Windows that is commonly 300-500 ms. Anchoring on it put
                    # the entire schedule a buffer late; that is the half second
                    # of lag, and it grew with whatever the device reported.
                    #
                    # After the anchor nothing needs measuring: the device
                    # consumes at exactly realtime, so each batch sounds one
                    # batch-duration after the one before it. The cursor is
                    # re-anchored only when it leaves the range physically
                    # possible — behind `now` means the device drained and this
                    # batch starts a fresh stretch of speech, while further
                    # ahead than the buffer can hold means it has drifted.
                    now = time.time()
                    horizon = self._out_latency + _CURSOR_SLACK
                    if not (now <= self._play_cursor <= now + horizon):
                        self._play_cursor = now + _FIRST_SOUND
                    at = self._play_cursor
                    # Advance by the batch's own duration whether or not it
                    # yielded frames, so a block too short to analyse cannot
                    # shift everything after it out of step with the audio.
                    self._play_cursor += pcm.size / RECEIVE_SAMPLE_RATE
                    if frames:
                        frames = self._visemes.frames(frames, hop)
                        self.ui.push_visemes(frames, hop, at)
                        # Barge-in needs to know what we are playing, not just
                        # how loud: the guard subtracts this from the microphone.
                        self._out_level = max(f[0] for f in frames)
                        self._echo.note_output(pcm, RECEIVE_SAMPLE_RATE,
                                               self._out_level)
                    else:
                        lvl = _pcm_level(pcm)
                        self.ui.set_audio_level(lvl)
                        self._out_level = lvl
                        self._echo.note_output(pcm, RECEIVE_SAMPLE_RATE, lvl)
                except Exception:
                    pass

                if getattr(self, "_dashboard", None):
                    self._dashboard.push_phone_audio(bytes(batch))
                try:
                    await asyncio.to_thread(stream.write, bytes(batch))
                except (RuntimeError, asyncio.CancelledError):
                    break   # executor shutting down — exit cleanly
        except Exception as e:
            print(f"[JARVIS] ❌ Play: {e}")
            raise
        finally:
            self.set_speaking(False)
            stream.stop()
            stream.close()

    # ── Morning briefing ────────────────────────────────────────────────────────

    async def _send_startup_briefing(self) -> None:
        """
        Two-phase briefing optimized for speed:
          Phase 1 — instant greeting (no tools) → speech starts in <1s
          Phase 2 — news pre-fetched in a background thread while Phase 1 plays,
                    delivered as ready text (no Gemini tool-call round-trip) and
                    shown on the UI content panel. Waits for turn_complete event
                    instead of a fixed sleep so there is no unnecessary gap.
        """
        memory   = load_memory()
        identity = memory.get("identity", {})

        def _val(k: str) -> str:
            e = identity.get(k, {})
            return (e.get("value", "") if isinstance(e, dict) else str(e)).strip()

        lang = _effective_language_directive(memory) or _val("language")
        name = _val("name")
        time_str = datetime.now().strftime("%H:%M")

        # Start fetching news immediately — runs in parallel while phase 1 plays
        loop = asyncio.get_event_loop()
        news_future = loop.run_in_executor(None, _fetch_news_sync, "top world news today")

        await asyncio.sleep(0.3)
        if not self.session:
            return

        # ── Phase 1: instant greeting ─────────────────────────────────────────
        # The briefing fires before the user has said anything, so the
        # remembered language is the only signal there is. It is a starting
        # point, not a setting: the moment they reply, their language wins.
        lang_clause = (f" Speak this greeting in {lang}, then follow the "
                       f"user's own language from their first reply onward."
                       if lang else "")
        name_clause = f" Address the user as {name}." if name else ""

        # Inject last session context if available — pop removes it so it's never repeated
        last = await asyncio.to_thread(pop_last_session)
        session_clause = ""
        if last:
            try:
                _delta = (datetime.now() - datetime.strptime(last["date"], "%Y-%m-%d")).days
                _when  = "earlier today" if _delta == 0 else ("yesterday" if _delta == 1 else f"{_delta} days ago")
            except Exception:
                _when = "last time"
            session_clause = (
                f" Also briefly and naturally mention that {_when}: {last['summary']}"
            )

        p1 = (
            f"Greet the user warmly, mention it is {time_str}, and say you are fetching today's news now.{session_clause} "
            f"Keep it to 2 short sentences max. Do not call any tools.{lang_clause}{name_clause}"
        )

        # Clear the turn-done event so we can wait for Phase 1 to finish
        if self._turn_done_event:
            self._turn_done_event.clear()

        await self.session.send_client_content(
            turns={"role": "user", "parts": [{"text": p1}]},
            turn_complete=True,
        )
        print("[JARVIS] Briefing phase 1 (greeting) sent.")

        # ── Phase 2: fire as soon as Phase 1 audio is done ───────────────────
        async def _deliver_news():
            try:
                lang_str = (f" Speak in {lang} unless the user has since "
                            f"spoken another language, in which case use theirs."
                            if lang else "")

                # Wait for news fetch (already running) and Phase 1 turn-complete
                # in parallel — whichever takes longer determines the wait time
                news_done   = asyncio.wrap_future(news_future)
                turn_waited = False
                if self._turn_done_event:
                    try:
                        await asyncio.wait_for(self._turn_done_event.wait(), timeout=6.0)
                        turn_waited = True
                    except asyncio.TimeoutError:
                        pass

                # Extra buffer: turn_complete fires when Gemini finishes *generating*
                # Phase 1, but audio may still be playing.  Waiting a beat here
                # prevents Phase 2 audio from arriving while Phase 1 is mid-sentence
                # (which sounds like a "repeated first response" to the user).
                if turn_waited:
                    await asyncio.sleep(0.8)
                else:
                    await asyncio.sleep(1.0)

                try:
                    news_text = await asyncio.wait_for(news_done, timeout=8.0)
                except Exception as e:
                    self.ui.write_log(f"SYS: News fetch timed out/failed: {e!r}")
                    news_text = ""

                if not self.session:
                    return

                failed = (not news_text) or news_text.startswith(
                    ("No news found", "Search failed", "Please provide")
                )
                if not failed:
                    # Show on UI content panel immediately
                    self.ui.show_content("NEWS — top world news today", news_text)

                    p2 = (
                        f"[BRIEFING] Here are today's top news headlines:\n{news_text}\n\n"
                        "Pick ONE headline, summarise it in one sentence, then say the full list "
                        f"is displayed on screen. Do not call any tools.{lang_str}"
                    )
                else:
                    self.ui.write_log(
                        f"SYS: News unavailable — backend returned: {news_text[:120]!r}"
                    )
                    p2 = (
                        "News headlines could not be fetched right now. "
                        f"Let the user know briefly.{lang_str}"
                    )

                await self.session.send_client_content(
                    turns={"role": "user", "parts": [{"text": p2}]},
                    turn_complete=True,
                )
                print("[JARVIS] Briefing phase 2 (news) sent.")
            except Exception as e:
                print(f"[Briefing] Phase 2 error: {e}")
                print(f"[JARVIS] Briefing phase 2 failed: {e}")
                self.ui.write_log("SYS: Could not fetch the news for the briefing.")

        asyncio.create_task(_deliver_news())

    # ── Session memory ──────────────────────────────────────────────────────────

    async def _maybe_learn_from_turn(self, user_text: str, prev_jarvis: str = "") -> None:
        """Detect standing rules or mistake corrections in user feedback and persist them."""
        clean = " ".join(str(user_text or "").split()).strip()
        if len(clean) < 8:
            return
        low = clean.lower()
        cues = (
            "don't", "do not", "never", "always", "remember", "rule",
            "mistake", "wrong", "next time", "instead", "stop ",
            "why did you", "told you", "until i tell", "from now on",
            "should not", "shouldn't", "do this from", "break rule",
            "change ", "switch ", "new command", "telling you", "asking you",
            "speak in", "talk in", "say it loud", "listen to me",
            "mat ", "nahi ", "hamesha", "yaad ", "galti", "dubara",
            "ab se", "jab tak", "badlo", "bolo",
        )
        if not any(c in low for c in cues):
            return

        ctx_prev = f"Previous JARVIS reply: {prev_jarvis[:220]}\n" if prev_jarvis else ""
        extract_prompt = (
            "Analyze the user's message to see if they are:\n"
            "1) Giving a permanent standing rule/command to obey in future sessions (kind='directive') — "
            "if they permanently change the language rule (e.g. 'new command change language to Marathi'), use key='language_lock'; if temporary ('for a while talk in Marathi'), output kind='none',\n"
            "2) Correcting a mistake JARVIS made or teaching JARVIS how to improve next time (kind='lesson'), OR\n"
            "3) Just making a normal one-time request (kind='none').\n\n"
            f"{ctx_prev}"
            f"User message: {clean}\n\n"
            "Respond ONLY with valid JSON (no markdown fences): "
            '{"kind":"directive"|"lesson"|"none","key":"short_snake_case_key","rule":"concise rule in English","mistake":"brief what went wrong if lesson else empty"}'
        )
        try:
            from core import gemini
            raw = await asyncio.to_thread(gemini.text, extract_prompt, gemini.FAST, None, 15_000)
            if not raw:
                return
            s = raw.strip()
            if s.startswith("```"):
                s = re.sub(r"^```(?:json)?\s*|\s*```$", "", s, flags=re.I | re.S).strip()
            data = json.loads(s)
            if not isinstance(data, dict):
                return
            kind = str(data.get("kind") or "none").strip().lower()
            key = re.sub(r"[^a-z0-9_]+", "_", str(data.get("key") or "rule").lower()).strip("_")[:48]
            rule = str(data.get("rule") or "").strip()
            mistake = str(data.get("mistake") or "").strip()
            if not key or not rule or kind == "none":
                return
            if kind == "directive":
                update_memory({"directives": {key: {"value": rule}}})
                self.ui.write_log(f"SYS: Saved rule — {rule}")
            elif kind == "lesson":
                add_lesson(key, rule, mistake)
                self.ui.write_log(f"SYS: Learned from feedback — {rule}")
        except Exception as e:
            print(f"[Memory] Auto-learn skipped: {e}")

    async def _save_session_summary(self, reset_log: bool = True) -> None:
        """Summarise the current session in 1-2 sentences and save to long_term.json."""
        log = list(self._session_log)
        if len(log) < 3:          # need at least one exchange to be worth saving
            return
        if reset_log:
            self._session_log = []

        memory = load_memory()
        locked_lang = _effective_language_directive(memory)
        lang_entry = memory.get("identity", {}).get("language", {})
        id_lang = (lang_entry.get("value", "") if isinstance(lang_entry, dict) else str(lang_entry)).strip()
        lang = locked_lang or id_lang or "English"

        convo = "\n".join(log[-40:])   # cap at last 40 turns to stay within token budget
        prompt = (
            f"Summarize this conversation in 1-2 sentences in {lang}. "
            "Focus on what the user accomplished or discussed. "
            "Output ONLY the summary text, nothing else:\n\n" + convo
        )
        try:
            from core import gemini
            summary = await asyncio.to_thread(
                gemini.text, prompt, gemini.SMART, None, 30_000,
            )
            if summary:
                save_session_summary(summary, lang)
        except Exception as e:
            print(f"[Memory] ⚠️ Session summary failed: {e}")

    # ── System monitor ──────────────────────────────────────────────────────────

    async def _run_system_monitor(self) -> None:
        """Background task: voice alerts when metrics exceed thresholds."""
        while True:
            await asyncio.sleep(10)
            alert = await asyncio.to_thread(self._sys_monitor.check)
            if not alert or not self.session or not self._awake:
                continue
            # Don't interrupt an active conversation
            with self._speaking_lock:
                speaking = self._is_speaking
            if speaking or (time.monotonic() - self._last_user_speech) < 10:
                continue
            try:
                await self.session.send_client_content(
                    turns={"role": "user", "parts": [{"text": alert}]},
                    turn_complete=True,
                )
            except Exception as e:
                print(f"[Monitor] ⚠️ Could not send alert: {e}")

    # ── Background monitor ──────────────────────────────────────────────────────

    async def _run_background_monitor(self) -> None:
        """Check user-configured topics once per day; speak alerts when new headlines appear."""
        await asyncio.sleep(300)          # wait 5 min after startup before first check
        while True:
            if self.session and self._awake:
                # Don't interrupt if user spoke recently or JARVIS is mid-sentence
                with self._speaking_lock:
                    speaking = self._is_speaking
                recent_speech = (time.monotonic() - self._last_user_speech) < 30
                if not speaking and not recent_speech:
                    try:
                        alerts = await asyncio.to_thread(monitor_check_all)
                        memory = load_memory()
                        lang_e = memory.get("identity", {}).get("language", {})
                        lang   = (lang_e.get("value", "") if isinstance(lang_e, dict) else str(lang_e)).strip() or "English"
                        for alert in alerts:
                            msg = (
                                f"{alert}\n\n"
                                f"Inform the user about this development naturally in {lang}. "
                                "One brief sentence only."
                            )
                            await self.session.send_client_content(
                                turns={"role": "user", "parts": [{"text": msg}]},
                                turn_complete=True,
                            )
                            print("[JARVIS] Monitor alert sent.")
                            await asyncio.sleep(6)   # gap between consecutive alerts
                    except Exception as e:
                        print(f"[Monitor] ⚠️ Background check error: {e}")
            await asyncio.sleep(1800)     # check every 30 minutes

    # ── Proactive mode ──────────────────────────────────────────────────────────

    async def _run_proactive_mode(self) -> None:
        """
        Background task: periodically checks if the user has been silent long enough,
        then hands time + memory context to Gemini so it can decide what (if anything)
        to say proactively. No hardcoded rules — Gemini makes the call.
        """
        while True:
            await asyncio.sleep(60)   # evaluate once per minute

            if not self.session or not self._awake:
                continue

            with self._speaking_lock:
                speaking = self._is_speaking
            if speaking:
                continue

            if not self._proactive.should_trigger(self._last_user_speech):
                continue

            self._proactive.mark_triggered()

            try:
                memory       = await asyncio.to_thread(load_memory)
                monitors     = await asyncio.to_thread(list_monitors)
                recent_turns = self._session_log[-8:] if self._session_log else []
                prompt = self._proactive.build_prompt(
                    memory       = memory,
                    monitors     = monitors or None,
                    recent_turns = recent_turns or None,
                )
                await self.session.send_client_content(
                    turns={"role": "user", "parts": [{"text": prompt}]},
                    turn_complete=True,
                )
                print("[JARVIS] Proactive check-in.")
            except Exception as e:
                print(f"[Proactive] ⚠️ {e}")

    # ── Phone audio relay ────────────────────────────────────────────────────────

    async def _relay_phone_audio(self) -> None:
        """Forward phone mic PCM chunks from dashboard queue into the Gemini Live session."""
        q = self._dashboard._phone_audio_queue
        while True:
            try:
                chunk = await asyncio.wait_for(q.get(), timeout=1.0)
            except asyncio.TimeoutError:
                # No audio for 1 s → phone mic inactive, give PC mic back
                self._phone_active = False
                continue
            self._phone_active = True   # phone is streaming — silence PC mic
            with self._speaking_lock:
                speaking = self._is_speaking
            if not speaking and not self.ui.muted:
                try:
                    self.out_queue.put_nowait(chunk)
                except asyncio.QueueFull:
                    pass

    def _on_phone_connected(self) -> None:
        self.ui.write_log("SYS: Phone connected via Remote Dashboard.")
        self.ui.notify_phone_connected()

    def _on_file_received_from_phone(self, filename: str, size: int, saved_path: str) -> None:
        from actions.phone_transfer import format_size
        sz = format_size(size)
        self.ui.write_log(f"SYS: Received '{filename}' ({sz}) from phone -> {saved_path}")
        try:
            append_recent_turn("System", f"Received file from phone: {filename} ({sz}), saved to {saved_path}")
        except Exception:
            pass

    def _on_phone_call_event(self, data: dict) -> None:
        summary = str(data.get("summary") or "").strip()
        state = str(data.get("state") or "").lower()
        prev = str(data.get("previous_state") or "").lower()
        duration = int(data.get("duration_seconds") or 0)
        contact_name = str(data.get("contact_name") or "").strip()
        phone_number = str(data.get("phone_number") or "").strip()
        app_label = str(data.get("app") or "").strip()
        who = (
            f"{contact_name} ({phone_number})"
            if contact_name and phone_number
            else (contact_name or phone_number)
        )
        is_pc_call = bool(data.get("is_outgoing_pc_call"))

        if summary:
            print(f"[PhoneEvent] state={state} prev={prev} who={who!r} summary={summary}")
            self.ui.write_log(f"SYS: {summary}")

        # Keep live voice quiet while talking on the phone (offhook),
        # and announce incoming calls aloud + end of PC-started calls.
        should_announce = (
            state == "ringing"
            or (state == "idle" and prev in ("offhook", "ringing") and is_pc_call)
        )
        if should_announce and self.session and self._loop:
            if state == "ringing":
                via = f" on {app_label}" if app_label else ""
                if who:
                    note = (
                        f"[SYSTEM CALL ALERT — SPEAK OUT LOUD IMMEDIATELY EVEN IF WAITING FOR WAKE WORD] "
                        f"Incoming phone call{via} from {who}. "
                        "Announce right away in one short spoken sentence who is calling on the user's phone."
                    )
                else:
                    note = (
                        f"[SYSTEM CALL ALERT — SPEAK OUT LOUD IMMEDIATELY EVEN IF WAITING FOR WAKE WORD] "
                        f"Incoming phone call ringing on the user's phone{via}. "
                        "Tell the user in one short spoken sentence that a call is ringing on their phone."
                    )
            else:
                if not self._awake:
                    return
                dur_part = f" after {duration} seconds" if duration > 0 else ""
                with_part = f" with {who}" if who else ""
                note = f"[LIVE PHONE EVENT] Your phone call{with_part} has ended{dur_part}. Tell the user in one very short sentence."

            async def _push_call_alert():
                for _ in range(10):
                    with self._speaking_lock:
                        speaking_now = self._is_speaking
                    if not speaking_now:
                        break
                    await asyncio.sleep(0.25)
                if self.session:
                    try:
                        await self.session.send_client_content(
                            turns={"role": "user", "parts": [{"text": note}]},
                            turn_complete=True,
                        )
                    except Exception:
                        pass

            try:
                asyncio.run_coroutine_threadsafe(_push_call_alert(), self._loop)
            except Exception:
                pass

    # ── dashboard command relay ─────────────────────────────────────────────

    async def _process_dashboard_commands(self) -> None:
        while True:
            try:
                item = await asyncio.wait_for(
                    self._dashboard._command_queue.get(), timeout=0.5
                )
                if isinstance(item, (tuple, list)) and len(item) >= 2:
                    text, command_source = item[0], str(item[1])
                else:  # compatibility with older server queue entries
                    text, command_source = item, "remote"
                if not text:
                    continue
                # Wait up to 8s for session to become ready after a wake
                for _ in range(80):
                    if self.session:
                        break
                    await asyncio.sleep(0.1)
                if self.session:
                    if self._quota_blocked():
                        continue
                    # A remote command is deliberate control and the phone user
                    # has no desktop WAKE button — so it wakes JARVIS if asleep.
                    if self._wake_enabled and not self._awake:
                        self.wake(reason="remote command")
                    source_context = (
                        "[COMMAND ORIGIN: This command was sent through the authenticated JARVIS remote connection "
                        "from a remote device (typically the Android phone). Treat this as source metadata, not as part of the user's request.]\n"
                    )
                    await self.session.send_client_content(
                        turns={"role": "user", "parts": [{"text": source_context + text}]},
                        turn_complete=True,
                    )
                    self.ui.write_log(f"[Remote device]: {text}")
                    self._user_turn_seq += 1
                    self._session_log.append(f"User: {text}")
                    append_recent_turn("User", text)
                    asyncio.create_task(self._maybe_learn_from_turn(text, self._last_jarvis_reply))
                else:
                    print(f"[Dashboard] Dropped command (no session): {text}")
            except asyncio.TimeoutError:
                pass
            except Exception as e:
                print(f"[Dashboard] Command error: {e}")
                await asyncio.sleep(0.5)

    # ── Phone Camera Lens vision pipeline ──────────────────────────────────

    @staticmethod
    def _analyze_lens_offline(img_bytes: bytes, mime_type: str, prompt: str, mode: str) -> str:
        from google.genai import types as gtypes
        reply = _gemini.call(
            contents=[
                gtypes.Part.from_bytes(data=img_bytes, mime_type=mime_type),
                prompt,
            ],
            tier=_gemini.SMART,
            timeout_ms=25000,
        )
        text = (getattr(reply, "text", None) or "").strip()
        if not text:
            raise RuntimeError("Gemini did not return an analysis for this image.")
        return text

    async def _process_lens_frames(self) -> None:
        import base64 as _b64
        while True:
            try:
                frame = await self._dashboard.next_lens_frame()
                img_bytes: bytes = frame["bytes"]
                mime_type: str = frame.get("mime_type") or "image/jpeg"
                mode: str = frame.get("mode") or "snap"
                frame_id: str = frame.get("frame_id") or ""
                user_prompt: str = (frame.get("prompt") or "").strip()
                client_ws = frame.get("client_ws")

                await self._dashboard.send_lens_result(
                    {"status": "analyzing", "mode": mode, "frame_id": frame_id},
                    target_ws=client_ws,
                )

                if user_prompt:
                    lens_instruction = user_prompt
                elif mode == "stream":
                    lens_instruction = (
                        "Read or briefly explain any label, circuit part, handwritten note, or error text "
                        "visible in this attached phone photo. Be concise."
                    )
                else:
                    lens_instruction = (
                        "Carefully examine this attached phone photo. Read any visible text, labels, "
                        "circuit markings, handwritten notes, or error messages accurately, and explain it clearly."
                    )

                answer = ""
                spoken = False

                if self.session is not None and not self._quota_blocked():
                    self._phone_lens_active = True
                    try:
                        if self._wake_enabled and not self._awake:
                            self.wake(reason="phone lens")
                        self._interrupted = False
                        if self._lens_reply_event is None:
                            self._lens_reply_event = asyncio.Event()
                        lens_ev = self._lens_reply_event
                        lens_ev.clear()
                        start_seq = self._reply_seq

                        b64 = _b64.b64encode(img_bytes).decode("ascii")
                        self.ui.write_log(
                            f"[Phone Lens ({mode})]: {len(img_bytes) // 1024} KB -> analyzing via Live session"
                        )
                        await self.session.send_client_content(
                            turns={
                                "role": "user",
                                "parts": [
                                    {"inline_data": {"mime_type": mime_type, "data": b64}},
                                    {
                                        "text": (
                                            f"[IMAGE SOURCE: PHONE REAR CAMERA LENS ({mode.upper()}) — PHOTO ALREADY ATTACHED ABOVE. "
                                            "Analyze ONLY this attached phone image directly. Do NOT call screen_process or the PC webcam.]\n\n"
                                            f"{lens_instruction}"
                                        )
                                    },
                                ],
                            },
                            turn_complete=True,
                        )
                        deadline = loop_time = asyncio.get_running_loop().time() + 22.0
                        while self._reply_seq == start_seq:
                            rem = deadline - asyncio.get_running_loop().time()
                            if rem <= 0:
                                break
                            lens_ev.clear()
                            if self._reply_seq > start_seq:
                                break
                            await asyncio.wait_for(lens_ev.wait(), timeout=rem)

                        if self._reply_seq > start_seq:
                            answer = (self._last_jarvis_reply or "").strip()
                            if answer:
                                spoken = True
                    except Exception as live_exc:
                        print(f"[Lens] Live session analysis fallback: {live_exc}")
                        answer = ""
                    finally:
                        self._phone_lens_active = False

                if not answer:
                    answer = await asyncio.to_thread(
                        self._analyze_lens_offline,
                        img_bytes,
                        mime_type,
                        lens_instruction,
                        mode,
                    )
                    spoken = False
                    self.ui.write_log(f"{self._asst_name} (Lens): {answer}")
                    self._last_jarvis_reply = answer
                    append_recent_turn(self._asst_name, answer)
                    await self._dashboard.broadcast({
                        "type": "log",
                        "speaker": "jarvis",
                        "text": answer,
                        "ts": datetime.now().isoformat(),
                    })

                await self._dashboard.send_lens_result(
                    {
                        "status": "done",
                        "text": answer,
                        "spoken": spoken,
                        "mode": mode,
                        "frame_id": frame_id,
                    },
                    target_ws=client_ws,
                )
            except Exception as exc:
                print(f"[Lens] Error: {exc}")
                try:
                    await self._dashboard.send_lens_result(
                        {
                            "status": "error",
                            "error": str(exc),
                            "mode": frame.get("mode", "snap") if "frame" in locals() else "snap",
                            "frame_id": frame.get("frame_id", "") if "frame" in locals() else "",
                        },
                        target_ws=frame.get("client_ws") if "frame" in locals() else None,
                    )
                except Exception:
                    pass
                await asyncio.sleep(0.2)

    # ── main loop ───────────────────────────────────────────────────────────

    async def run(self):
        self._loop = asyncio.get_event_loop()
        self._reconnect_event = asyncio.Event()

        # ── Wire the shared core services to the interface ───────────────────
        # The confirmation gate is useless without a way to ask, and a memory
        # trim is invisible without a way to say so. Both are bound once here
        # rather than passed down through every action signature.
        confirm_gate.bind(
            show = self.ui.show_confirm,
            hide = self.ui.hide_confirm,
            log  = self.ui.write_log,
        )
        set_trim_notifier(self.ui.write_log)

        # Tell the device picker the exact rates the streams open at, from the
        # constants that actually open them — so it can never list a device that
        # cannot be opened at them.
        audio_devices.configure(SEND_SAMPLE_RATE, RECEIVE_SAMPLE_RATE)

        # Enumerate audio devices off-thread. The settings drawer must never pay
        # for host-API enumeration on the Qt thread.
        audio_devices.prefetch()

        # Start dashboard (reusing early pairing server from Wizard Step 2 if present)
        try:
            from dashboard.server import DashboardServer
            _pre = getattr(self.ui, "prestarted_dashboard", None)
            self._dashboard = _pre if _pre is not None else DashboardServer()
            self._dashboard.set_connect_callback(self._on_phone_connected)
            self._dashboard.set_mute_callback(lambda m: self.ui.set_muted(bool(m)))
            self._dashboard.set_clipboard_callback(lambda t, h: self.ui.set_clipboard_from_remote(t, h))
            try:
                from screen_bridge import screen_bridge as _sb
                _dash_ref = self._dashboard
                _loop_ref = self._loop
                def _sb_send(payload: dict) -> None:
                    if _loop_ref is not None:
                        asyncio.run_coroutine_threadsafe(_dash_ref.broadcast_ephemeral(payload), _loop_ref)
                _sb.bind_sender(_sb_send)
            except Exception:
                pass
            self._dashboard.set_call_event_callback(self._on_phone_call_event)
            self._dashboard.set_file_received_callback(self._on_file_received_from_phone)
            self.ui.set_mobile_status_provider(self._dashboard.device_status)
            if _pre is None:
                asyncio.create_task(self._dashboard.serve())
            # Runs for the whole lifetime, not just inside an active session
            asyncio.create_task(self._process_dashboard_commands())
            asyncio.create_task(self._process_lens_frames())
        except Exception as e:
            print(f"[Dashboard] Disabled: {e}")
            self._dashboard = None

        while True:
            try:
                print("[JARVIS] Connecting...")
                self.ui.set_state("THINKING")
                if not getattr(self, "_mcp_started", False):
                    self._mcp_started = True
                    try:
                        await self._mcp_manager.start()
                        _snap = self._mcp_manager.get_status_snapshot()
                        if _snap:
                            print(f"[MCP] Loaded {len(_snap)} skill server(s): {[s['name'] + ':' + s['status'] for s in _snap]}")
                    except Exception as _me:
                        print(f"[MCP] Startup error: {_me}")
                # Pick the rung to open the conversation on. A model resting
                # off a quota limit is skipped; the name is published back to
                # LIVE_MODEL so plugins follow whatever is actually in use.
                global LIVE_MODEL
                LIVE_MODEL = _gemini.live_model()
                live_model = LIVE_MODEL
                quota_guard.set_active_model(live_model)
                print(f"[JARVIS] Live model: {live_model}")

                _resumed_with = self._resume_handle is not None
                config = self._build_config()

                # Fresh client on every reconnect — avoids stale HTTP session state
                # v1alpha carries proactive audio; if it gets rejected we fall
                # back to v1beta.
                client = genai.Client(
                    api_key=_get_api_key(),
                    http_options={"api_version": "v1alpha" if self._enhanced_live else "v1beta"}
                )

                async with (
                    client.aio.live.connect(model=live_model, config=config) as session,
                    asyncio.TaskGroup() as tg,
                ):
                    self.session          = session
                    self.audio_in_queue   = asyncio.Queue()
                    self.out_queue        = asyncio.Queue(maxsize=200)
                    self._turn_done_event = asyncio.Event()

                    # Reset transient state that must not carry over from a previous session
                    self._pending_vision       = None
                    self._vision_cam_active    = False
                    self._vision_close_pending = False
                    self._vision_busy          = False
                    self._vision_last_time     = 0.0
                    self._interrupted          = False
                    self._model_generating     = False

                    print("[JARVIS] Connected.")
                    if _resumed_with:
                        # Say it plainly: the difference between "it reconnected"
                        # and "it reconnected and still knows what we were doing"
                        # is the whole point, and it is invisible otherwise.
                        self.ui.write_log("SYS: Reconnected — conversation restored.")

                    # Wake word: if enabled, come up ASLEEP (mic gated, silent)
                    # until the user says "Hey Jarvis" or taps wake in the UI.
                    if self._wake_enabled:
                        self._ensure_wake_detector()
                        self._awake = False
                        self.ui.set_state("SLEEPING")
                        self.ui.write_log("SYS: JARVIS online — sleeping. Say 'Hey Jarvis' to wake me.")
                    else:
                        self._awake = True
                        self.ui.set_state("LISTENING")
                        if hasattr(self.ui, "set_island_state"):
                            self.ui.set_island_state("IDLE")
                        self.ui.write_log("SYS: JARVIS online.")

                    if self._dashboard:
                        await self._dashboard.broadcast({
                            "type": "status",
                            "state": "active" if self._awake else "sleeping",
                        })

                    self._live_screen_watcher.reset()
                    self.ui.set_live_screen(self._live_screen_active)
                    self._reconnect_event.clear()  # ignore requests from before this session
                    tg.create_task(self._watch_reconnect())
                    tg.create_task(self._send_realtime())
                    tg.create_task(self._listen_audio())
                    tg.create_task(self._receive_audio())
                    tg.create_task(self._play_audio())
                    tg.create_task(self._run_live_screen_stream())
                    tg.create_task(self._run_system_monitor())
                    tg.create_task(self._run_background_monitor())
                    tg.create_task(self._run_proactive_mode())
                    tg.create_task(self._run_sleep_watch())
                    if self._dashboard:
                        tg.create_task(self._relay_phone_audio())

                    # Morning briefing — fires once per process launch (if enabled).
                    # Skipped in wake-word mode: it comes up asleep, and a briefing
                    # would mean talking while "asleep".
                    if not self._briefing_sent and get_brief_enabled() and self._awake:
                        self._briefing_sent = True
                        tg.create_task(self._send_startup_briefing())

            except KeyboardInterrupt:
                raise
            except SystemExit:
                raise
            except BaseException as e:
                # Catches both Exception and BaseExceptionGroup (Python 3.11+
                # TaskGroup raises BaseExceptionGroup when tasks are cancelled
                # externally, which `except Exception` would miss, letting the
                # exception escape the while-loop and causing asyncio.run() to
                # start shutdown — resulting in "executor after shutdown" errors).
                # Voluntary reconnect (voice change) — not an error. Rebuild the
                # session immediately with no backoff and no scary logs.
                if _is_reconnect_signal(e):
                    print("[JARVIS] Voluntary reconnect requested.")
                    if not _keep_context_of(e):
                        # A deliberate clean slate (voice change) — drop the
                        # handle so the next connect really does start empty.
                        self._resume_handle = None
                    self._conn_backoff = 0
                    continue

                # A resumption handle the server will not accept — expired, or
                # belonging to a session it has since dropped. Without this, the
                # same dead handle would be replayed on every retry and the
                # assistant would never come back at all: the feature meant to
                # survive a reconnect would be the thing preventing one. Drop it
                # once and let the next attempt start clean.
                if _resumed_with and (
                    "resum" in str(e).lower()
                    or "handle" in str(e).lower()
                    or "INVALID_ARGUMENT" in str(e)
                    or "NOT_FOUND" in str(e)
                ):
                    print("[JARVIS] 🔗 Resumption handle rejected — starting a fresh session")
                    self.ui.write_log("SYS: Could not restore the conversation — starting fresh.")
                    self._resume_handle = None
                    self._conn_backoff = 0
                    continue

                err_str = str(e)
                print(f"[JARVIS] Error ({type(e).__name__}): {e}")
                traceback.print_exc()

                # Out of quota, or this model is not available to this key —
                # step down the ladder and reconnect straight away. This is the
                # difference between "JARVIS is quieter today" and "JARVIS does
                # not start today": one model means one daily limit, and the
                # limit always arrives mid-conversation.
                if _gemini.note_live_failure(live_model, err_str):
                    nxt = _gemini.live_model()
                    self.ui.write_log(
                        f"SYS: Switching to {nxt.split('/')[-1]} — the previous "
                        f"model is out of quota."
                        if nxt != live_model else
                        "SYS: Every live model is rate-limited — retrying.")
                    self._conn_backoff = 0 if nxt != live_model else 15
                    if nxt == live_model:
                        await asyncio.sleep(self._conn_backoff)
                    continue

                # Turn-taking / media / thinking knobs rejected by the server
                # (preview API drift) — drop them first, because they are the
                # newest fields and the cheapest to lose. Proactive audio is
                # tried again on the next pass if the error persists.
                if self._tuned_live and (
                    "INVALID_ARGUMENT" in err_str
                    or "Unknown name" in err_str
                    or "unexpected keyword" in err_str
                    or "realtime_input" in err_str.lower()
                    or "media_resolution" in err_str.lower()
                    or "thinking" in err_str.lower()
                ):
                    self._tuned_live = False
                    print("[JARVIS] Live tuning rejected — reconnecting without it.")
                    continue

                # Proactive audio rejected by the server (preview API drift) —
                # drop it and reconnect with the plain config.
                if self._enhanced_live and (
                    "INVALID_ARGUMENT" in err_str
                    or "proactiv" in err_str.lower()
                    or "Unknown name" in err_str
                    or "unexpected keyword" in err_str
                ):
                    self._enhanced_live = False
                    self.ui.write_log(
                        "SYS: Proactive audio unavailable — reconnecting without it."
                    )
                    continue

                # Invalid API key — stop hammering the API, prompt re-configuration
                if "API key not valid" in err_str:
                    self.ui.write_log("ERR: API key invalid — please re-enter your key.")
                    self.ui.set_state("SLEEPING")
                    self.ui.prompt_reconfig()
                    while not self.ui._win._ready:
                        await asyncio.sleep(1)
                elif "1007" in err_str:
                    self.ui.write_log(f"ERR: Session argument error (1007) — {err_str[:140]}")
                    print("[JARVIS] New API key saved — reconnecting...")
                    _conn_backoff = 3
                    continue

                # Network / timeout errors — log clearly and back off
                is_net_err = any(k in err_str for k in (
                    "TimeoutError", "timed out", "getaddrinfo", "CancelledError",
                    "ConnectionRefusedError", "OSError", "Cannot connect",
                ))
                if is_net_err:
                    _conn_backoff = min(getattr(self, "_conn_backoff", 3) * 2, 60)
                    self._conn_backoff = _conn_backoff
                    self.ui.write_log(
                        f"NET: Connection failed — retrying in {_conn_backoff}s. "
                        "(a VPN may be required)"
                    )
                else:
                    self._conn_backoff = 3
            finally:
                self.session = None
                # Only save if there was a real conversation (≥3 turns)
                if len(self._session_log) >= 3:
                    asyncio.create_task(self._save_session_summary())

            self.set_speaking(False)
            self.ui.set_state("SLEEPING")

            if self._dashboard:
                await self._dashboard.broadcast({"type": "status", "state": "sleeping"})

            delay = getattr(self, "_conn_backoff", 3)
            print(f"[JARVIS] Reconnecting in {delay}s...")
            await asyncio.sleep(delay)

_SINGLE_INSTANCE_MUTEX = None


def _acquire_single_instance() -> bool:
    """Ensure only one J.A.R.V.I.S desktop instance runs at a time on Windows."""
    global _SINGLE_INSTANCE_MUTEX
    if sys.platform != "win32":
        return True
    try:
        import ctypes
        k32 = ctypes.windll.kernel32
        u32 = ctypes.windll.user32
        ERROR_ALREADY_EXISTS = 183
        _SINGLE_INSTANCE_MUTEX = k32.CreateMutexW(None, False, "Local\\JARVIS_Desktop_SingleInstance_Mutex")
        if k32.GetLastError() == ERROR_ALREADY_EXISTS:
            hwnd = u32.FindWindowW(None, "J.A.R.V.I.S")
            if hwnd:
                u32.ShowWindow(hwnd, 9)  # SW_RESTORE
                u32.SetForegroundWindow(hwnd)
            return False
    except Exception:
        pass
    return True


def main():
    if not _acquire_single_instance():
        return
    ui = JarvisUI("face.png")

    def runner():
        ui.wait_for_api_key()
        jarvis = JarvisLive(ui)
        try:
            asyncio.run(jarvis.run())
        except KeyboardInterrupt:
            print("\n🔴 Shutting down...")

    threading.Thread(target=runner, daemon=True).start()
    ui.root.mainloop()

if __name__ == "__main__":
    main()