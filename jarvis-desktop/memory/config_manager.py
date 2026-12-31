import json
import sys
from pathlib import Path

from core.paths import app_dir, atomic_write_json, settings_path, user_config_path

def get_base_dir() -> Path:
    return app_dir()

BASE_DIR      = get_base_dir()
CONFIG_DIR    = BASE_DIR / "config"
CONFIG_FILE   = CONFIG_DIR / "api_keys.json"
SETTINGS_FILE = settings_path()

def _active_config_file() -> Path:
    return user_config_path()

def _active_settings_file() -> Path:
    return settings_path()

def ensure_config_dir() -> None:
    _active_config_file().parent.mkdir(parents=True, exist_ok=True)
    _active_settings_file().parent.mkdir(parents=True, exist_ok=True)

def config_exists() -> bool:
    return _active_config_file().exists()

def _read_json_safe(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}

def load_settings() -> dict:
    """Load canonical settings from ``settings.json``, falling back to legacy keys
    in ``api_keys.json`` so upgrades from v1.0.0 preserve existing preferences."""
    merged: dict = {}
    # Legacy fallbacks (lowest priority first)
    merged.update(_read_json_safe(CONFIG_FILE))
    active_api = _active_config_file()
    if active_api != CONFIG_FILE:
        merged.update(_read_json_safe(active_api))
    # Canonical settings.json (highest priority)
    merged.update(_read_json_safe(_active_settings_file()))
    return merged

def _save_setting(key: str, value) -> None:
    """Atomically persist a single setting key to ``settings.json`` immediately."""
    sf = _active_settings_file()
    data = _read_json_safe(sf)
    data[key] = bool(value) if isinstance(value, bool) else value
    atomic_write_json(sf, data, indent=2)

def _patch_settings(**fields) -> None:
    """Atomically persist multiple setting keys to ``settings.json`` immediately."""
    sf = _active_settings_file()
    data = _read_json_safe(sf)
    data.update(fields)
    atomic_write_json(sf, data, indent=2)

def save_api_keys(gemini_api_key: str, verified: bool | None = None) -> None:
    cfg_file = _active_config_file()
    data = _read_json_safe(cfg_file)
    data["gemini_api_key"] = gemini_api_key.strip()
    if verified is not None:
        data["gemini_api_key_verified"] = bool(verified)
    atomic_write_json(cfg_file, data, indent=2)

def load_api_keys() -> dict:
    return _read_json_safe(_active_config_file())

def get_gemini_key() -> str | None:
    return load_api_keys().get("gemini_api_key")

def is_configured() -> bool:
    key = get_gemini_key()
    return bool(key and len(key) > 15)


def get_assistant_name() -> str:
    """Return the configured assistant name, or 'JARVIS' if not set."""
    return load_settings().get("assistant_name", "JARVIS") or "JARVIS"


def get_user_name() -> str:
    """Return the configured user name for addressing."""
    return load_settings().get("user_name", "")


def save_assistant_config(assistant_name: str, user_name: str) -> None:
    """Persist assistant name and user name to settings.json atomically."""
    _patch_settings(
        assistant_name=(assistant_name.strip() or "JARVIS"),
        user_name=user_name.strip(),
    )


# ── Assistant voice ──────────────────────────────────────────────────────────
# Gemini Live prebuilt voices. Names are proper nouns — identical in every
# language, so this list is safe to show verbatim in any locale.
AVAILABLE_VOICES = ["Charon", "Puck", "Kore", "Fenrir", "Aoede"]
DEFAULT_VOICE    = "Charon"


def get_voice() -> str:
    """Return the configured Live voice, falling back to the default if unset
    or if the stored value is not a voice we recognise."""
    v = load_settings().get("voice_name", DEFAULT_VOICE) or DEFAULT_VOICE
    return v if v in AVAILABLE_VOICES else DEFAULT_VOICE


def save_voice(voice_name: str) -> None:
    """Persist the chosen Live voice. Unknown names collapse to the default so a
    bad value can never reach the API and break the session."""
    v = (voice_name or "").strip()
    _save_setting("voice_name", v if v in AVAILABLE_VOICES else DEFAULT_VOICE)


def get_wake_word_enabled() -> bool:
    """Whether local wake-word gating is on (assistant sleeps until 'Hey Jarvis')."""
    return bool(load_settings().get("wake_word_enabled", False))


def save_wake_word_enabled(enabled: bool) -> None:
    _save_setting("wake_word_enabled", bool(enabled))


def get_push_to_talk_enabled() -> bool:
    """Hold-a-key-to-speak. When on, the mic is closed unless the chord is held."""
    return bool(load_settings().get("push_to_talk_enabled", False))


def save_push_to_talk_enabled(enabled: bool) -> None:
    _save_setting("push_to_talk_enabled", bool(enabled))


def get_dynamic_island_enabled() -> bool:
    """Whether the floating PC Dynamic Island overlay is enabled."""
    return bool(load_settings().get("dynamic_island_enabled", False))


def save_dynamic_island_enabled(enabled: bool) -> None:
    _save_setting("dynamic_island_enabled", bool(enabled))


HUD_STYLES = ("face", "core")


def get_hud_style() -> str:
    """Which centrepiece the HUD draws: the Neural Voice Sphere ('core'), or avatar ('face')."""
    v = str(load_settings().get("hud_style", "core")).strip().lower()
    return v if v in HUD_STYLES else "core"


def save_hud_style(style: str) -> None:
    s = str(style or "").strip().lower()
    _save_setting("hud_style", s if s in HUD_STYLES else "face")


def get_ui_color() -> str:
    return str(load_settings().get("ui_color", "") or "").strip().lower()


def save_ui_color(color: str) -> None:
    _save_setting("ui_color", str(color or "").strip().lower())


# ── Live-session tuning ──────────────────────────────────────────────────────

def get_thinking_enabled() -> bool:
    return bool(load_settings().get("thinking_enabled", False))


def save_thinking_enabled(enabled: bool) -> None:
    _save_setting("thinking_enabled", bool(enabled))


def get_turn_tuning() -> dict:
    cfg = load_settings().get("turn_tuning")
    cfg = cfg if isinstance(cfg, dict) else {}

    def _int(key, default, lo, hi):
        try:
            return max(lo, min(hi, int(cfg.get(key, default))))
        except (TypeError, ValueError):
            return default

    return {
        "enabled":    bool(cfg.get("enabled", False)),
        "silence_ms": _int("silence_ms", 550, 200, 3000),
        "prefix_ms":  _int("prefix_ms", 150, 0, 1000),
        "end_sensitivity":   str(cfg.get("end_sensitivity", "high")).lower(),
        "start_sensitivity": str(cfg.get("start_sensitivity", "default")).lower(),
    }


def save_turn_tuning(values: dict) -> None:
    sf = _active_settings_file()
    data = _read_json_safe(sf)
    cur = data.get("turn_tuning")
    cur = dict(cur) if isinstance(cur, dict) else {}
    cur.update(values or {})
    data["turn_tuning"] = cur
    atomic_write_json(sf, data, indent=2)


def get_proactive_audio_enabled() -> bool:
    return bool(load_settings().get("proactive_audio", True))


def save_proactive_audio_enabled(enabled: bool) -> None:
    _save_setting("proactive_audio", bool(enabled))


MEDIA_RESOLUTIONS = ("default", "low", "medium", "high")


def get_media_resolution() -> str:
    v = str(load_settings().get("media_resolution", "medium")).strip().lower()
    return v if v in MEDIA_RESOLUTIONS else "medium"


def save_media_resolution(value: str) -> None:
    v = str(value or "").strip().lower()
    _save_setting("media_resolution", v if v in MEDIA_RESOLUTIONS else "medium")


def _save_flag(key: str, value) -> None:
    """Persist one flag atomically to settings.json."""
    _save_setting(key, value)


def get_brief_enabled() -> bool:
    return bool(load_settings().get("morning_brief_enabled", True))


def save_brief_enabled(enabled: bool) -> None:
    _save_setting("morning_brief_enabled", bool(enabled))


def _patch_config(**fields) -> None:
    """Persist one or more settings atomically to settings.json."""
    _patch_settings(**fields)


def get_input_device() -> str:
    """Microphone device name, or '' for the system default."""
    return (load_settings().get("input_device", "") or "").strip()


def save_input_device(name: str) -> None:
    _save_setting("input_device", (name or "").strip())


def get_output_device() -> str:
    """Speaker device name, or '' for the system default."""
    return (load_settings().get("output_device", "") or "").strip()


def save_output_device(name: str) -> None:
    _save_setting("output_device", (name or "").strip())


def get_plugin_enabled(plugin_name: str) -> bool:
    """Plugins are enabled by default the moment they're discovered (opt-out model)."""
    return bool((load_settings().get("plugins_enabled") or {}).get(plugin_name, True))


def get_plugin_config(namespace: str) -> dict:
    cfg = load_settings().get("plugin_config")
    val = cfg.get(namespace) if isinstance(cfg, dict) else None
    return dict(val) if isinstance(val, dict) else {}


def get_plugin_setting(namespace: str, key: str, default=None):
    return get_plugin_config(namespace).get(key, default)


def save_plugin_config(namespace: str, values: dict) -> None:
    sf = _active_settings_file()
    data = _read_json_safe(sf)
    pc = data.get("plugin_config")
    if not isinstance(pc, dict):
        pc = {}
    cur = pc.get(namespace)
    if not isinstance(cur, dict):
        cur = {}
    cur.update(values)
    pc[namespace] = cur
    data["plugin_config"] = pc
    atomic_write_json(sf, data, indent=2)


def save_plugin_enabled(plugin_name: str, enabled: bool) -> None:
    sf = _active_settings_file()
    data = _read_json_safe(sf)
    plugins_cfg = data.get("plugins_enabled")
    if not isinstance(plugins_cfg, dict):
        plugins_cfg = {}
    plugins_cfg[plugin_name] = bool(enabled)
    data["plugins_enabled"] = plugins_cfg
    atomic_write_json(sf, data, indent=2)