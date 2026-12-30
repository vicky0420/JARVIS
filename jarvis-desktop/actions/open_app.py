import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import time

try:
    import psutil
    _PSUTIL = True
except ImportError:
    _PSUTIL = False

_SYSTEM = platform.system()

_APP_ALIASES: dict[str, dict[str, str]] = {
    "chrome":             {"Windows": "chrome",                  "Darwin": "Google Chrome",        "Linux": "google-chrome"},
    "google chrome":      {"Windows": "chrome",                  "Darwin": "Google Chrome",        "Linux": "google-chrome"},
    "firefox":            {"Windows": "firefox",                 "Darwin": "Firefox",              "Linux": "firefox"},
    "edge":               {"Windows": "msedge",                  "Darwin": "Microsoft Edge",       "Linux": "microsoft-edge"},
    "microsoft edge":     {"Windows": "msedge",                  "Darwin": "Microsoft Edge",       "Linux": "microsoft-edge"},
    "brave":              {"Windows": "brave",                   "Darwin": "Brave Browser",        "Linux": "brave-browser"},
    "safari":             {"Windows": "msedge",                  "Darwin": "Safari",               "Linux": "firefox"},
    "opera":              {"Windows": "opera",                   "Darwin": "Opera",                "Linux": "opera"},
    "whatsapp":           {"Windows": "WhatsApp",                "Darwin": "WhatsApp",             "Linux": "whatsapp"},
    "telegram":           {"Windows": "Telegram",                "Darwin": "Telegram",             "Linux": "telegram"},
    "discord":            {"Windows": "Discord",                 "Darwin": "Discord",              "Linux": "discord"},
    "slack":              {"Windows": "Slack",                   "Darwin": "Slack",                "Linux": "slack"},
    "zoom":               {"Windows": "Zoom",                    "Darwin": "zoom.us",              "Linux": "zoom"},
    "teams":              {"Windows": "msteams",                 "Darwin": "Microsoft Teams",      "Linux": "teams"},
    "skype":              {"Windows": "skype",                   "Darwin": "Skype",                "Linux": "skype"},
    "signal":             {"Windows": "signal",                  "Darwin": "Signal",               "Linux": "signal"},
    "spotify":            {"Windows": "Spotify",                 "Darwin": "Spotify",              "Linux": "spotify"},
    "vlc":                {"Windows": "vlc",                     "Darwin": "VLC",                  "Linux": "vlc"},
    "netflix":            {"Windows": "Netflix",                 "Darwin": "Netflix",              "Linux": "firefox"},
    "vscode":             {"Windows": "code",                    "Darwin": "Visual Studio Code",   "Linux": "code"},
    "visual studio code": {"Windows": "code",                    "Darwin": "Visual Studio Code",   "Linux": "code"},
    "vs code":            {"Windows": "code",                    "Darwin": "Visual Studio Code",   "Linux": "code"},
    "code":               {"Windows": "code",                    "Darwin": "Visual Studio Code",   "Linux": "code"},
    "terminal":           {"Windows": "wt",                      "Darwin": "Terminal",             "Linux": "x-terminal-emulator"},
    "cmd":                {"Windows": "cmd.exe",                 "Darwin": "Terminal",             "Linux": "bash"},
    "powershell":         {"Windows": "powershell.exe",          "Darwin": "Terminal",             "Linux": "bash"},
    "postman":            {"Windows": "Postman",                 "Darwin": "Postman",              "Linux": "postman"},
    "git":                {"Windows": "git-bash",                "Darwin": "Terminal",             "Linux": "bash"},
    "figma":              {"Windows": "Figma",                   "Darwin": "Figma",                "Linux": "figma"},
    "blender":            {"Windows": "blender",                 "Darwin": "Blender",              "Linux": "blender"},
    "word":               {"Windows": "winword",                 "Darwin": "Microsoft Word",       "Linux": "libreoffice --writer"},
    "excel":              {"Windows": "excel",                   "Darwin": "Microsoft Excel",      "Linux": "libreoffice --calc"},
    "powerpoint":         {"Windows": "powerpnt",                "Darwin": "Microsoft PowerPoint", "Linux": "libreoffice --impress"},
    "libreoffice":        {"Windows": "soffice",                 "Darwin": "LibreOffice",          "Linux": "libreoffice"},
    "notepad":            {"Windows": "notepad.exe",             "Darwin": "TextEdit",             "Linux": "gedit"},
    "textedit":           {"Windows": "notepad.exe",             "Darwin": "TextEdit",             "Linux": "gedit"},
    "explorer":           {"Windows": "explorer.exe",            "Darwin": "Finder",               "Linux": "nautilus"},
    "file explorer":      {"Windows": "explorer.exe",            "Darwin": "Finder",               "Linux": "nautilus"},
    "finder":             {"Windows": "explorer.exe",            "Darwin": "Finder",               "Linux": "nautilus"},
    "task manager":       {"Windows": "taskmgr.exe",             "Darwin": "Activity Monitor",     "Linux": "gnome-system-monitor"},
    "settings":           {"Windows": "ms-settings:",            "Darwin": "System Preferences",   "Linux": "gnome-control-center"},
    "calculator":         {"Windows": "calc.exe",                "Darwin": "Calculator",           "Linux": "gnome-calculator"},
    "paint":              {"Windows": "mspaint.exe",             "Darwin": "Preview",              "Linux": "gimp"},
    "notion":             {"Windows": "Notion",                  "Darwin": "Notion",               "Linux": "notion"},
    "obsidian":           {"Windows": "Obsidian",                "Darwin": "Obsidian",             "Linux": "obsidian"},
    "capcut":             {"Windows": "CapCut",                  "Darwin": "CapCut",               "Linux": "capcut"},
    "steam":              {"Windows": "steam",                   "Darwin": "Steam",                "Linux": "steam"},
    "epic":               {"Windows": "EpicGamesLauncher",       "Darwin": "Epic Games Launcher",  "Linux": "legendary"},
    "epic games":         {"Windows": "EpicGamesLauncher",       "Darwin": "Epic Games Launcher",  "Linux": "legendary"},
    "android studio":     {"Windows": "Android Studio",          "Darwin": "Android Studio",       "Linux": "android-studio"},
}

# Websites/web-apps that should open directly in the user's browser instead of
# ever triggering Windows Start Menu -> Bing Search.
_WEB_URLS: dict[str, str] = {
    "youtube":        "https://www.youtube.com",
    "yt":             "https://www.youtube.com",
    "youtube music":  "https://music.youtube.com",
    "gmail":          "https://mail.google.com",
    "google":         "https://www.google.com",
    "google drive":   "https://drive.google.com",
    "drive":          "https://drive.google.com",
    "google maps":    "https://maps.google.com",
    "maps":           "https://maps.google.com",
    "google docs":    "https://docs.google.com",
    "google sheets":  "https://sheets.google.com",
    "chatgpt":        "https://chatgpt.com",
    "openai":         "https://chatgpt.com",
    "claude":         "https://claude.ai",
    "gemini":         "https://gemini.google.com",
    "perplexity":     "https://www.perplexity.ai",
    "github":         "https://github.com",
    "instagram":      "https://www.instagram.com",
    "facebook":       "https://www.facebook.com",
    "twitter":        "https://x.com",
    "x":              "https://x.com",
    "linkedin":       "https://www.linkedin.com",
    "reddit":         "https://www.reddit.com",
    "netflix":        "https://www.netflix.com",
    "prime video":    "https://www.primevideo.com",
    "amazon":         "https://www.amazon.in",
    "flipkart":       "https://www.flipkart.com",
    "canva":          "https://www.canva.com",
    "whatsapp web":   "https://web.whatsapp.com",
    "spotify web":    "https://open.spotify.com",
    "hotstar":        "https://www.hotstar.com",
    "jiohotstar":     "https://www.hotstar.com",
    "wikipedia":      "https://www.wikipedia.org",
    "stackoverflow":  "https://stackoverflow.com",
    "tiktok":         "https://www.tiktok.com",
}

_WEB_FIRST_KEYS = {
    "youtube", "yt", "youtube music", "gmail", "google", "google drive", "drive",
    "google maps", "maps", "google docs", "google sheets", "chatgpt", "openai",
    "claude", "gemini", "perplexity", "github", "amazon", "flipkart", "canva",
    "whatsapp web", "spotify web", "hotstar", "jiohotstar", "wikipedia",
    "stackoverflow", "reddit", "linkedin", "twitter", "x", "facebook", "prime video",
}

_DOMAIN_RE = re.compile(
    r"^(?:https?://)?[a-z0-9-]+(?:\.[a-z0-9-]+)+\b(?:/[^\s]*)?$",
    re.IGNORECASE,
)

_UWP_CACHE: tuple[float, list[dict[str, str]]] = (0.0, [])


def _normalize(raw: str) -> str:
    key = raw.lower().strip()
    if key in _APP_ALIASES:
        return _APP_ALIASES[key].get(_SYSTEM, raw)
    for alias_key, os_map in _APP_ALIASES.items():
        if len(key) >= 3 and (key == alias_key or alias_key in key):
            return os_map.get(_SYSTEM, raw)
    return raw


def _resolve_direct_web_url(raw: str) -> str | None:
    """Return a direct https:// URL if the user asked for a website or web-app."""
    clean = (raw or "").strip()
    if not clean:
        return None
    low = clean.lower()
    for prefix in ("open ", "launch ", "website "):
        if low.startswith(prefix):
            low = low[len(prefix):].strip()
            clean = clean[len(prefix):].strip()
    if low in _WEB_URLS:
        return _WEB_URLS[low]
    if low.startswith("http://") or low.startswith("https://"):
        return clean
    # Match bare domains like youtube.com, github.com/user, etc. (exclude .exe/.lnk/.bat)
    if _DOMAIN_RE.match(clean) and not low.endswith((".exe", ".lnk", ".bat", ".cmd", ".msc", ".py")):
        return f"https://{clean}"
    return None


def _open_url_native(url: str) -> bool:
    try:
        if _SYSTEM == "Windows":
            os.startfile(url)
            return True
        if _SYSTEM == "Darwin":
            subprocess.Popen(["open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
        subprocess.Popen(["xdg-open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except Exception as e:
        print(f"[open_app] Direct browser launch failed for {url}: {e}")
        return False


def _find_windows_app_path(app_name: str) -> str | None:
    """Look up an executable in Windows Registry App Paths (HKLM & HKCU)."""
    try:
        import winreg
    except ImportError:
        return None

    low = app_name.lower().strip()
    stem = low[:-4] if low.endswith(".exe") else low
    base_key = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths"

    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, base_key) as root:
                sub_count = winreg.QueryInfoKey(root)[0]
                for i in range(sub_count):
                    sub_name = winreg.EnumKey(root, i)
                    sub_stem = sub_name.lower()[:-4] if sub_name.lower().endswith(".exe") else sub_name.lower()
                    if sub_stem == stem or sub_name.lower() == low:
                        try:
                            with winreg.OpenKey(root, sub_name) as sk:
                                val, _ = winreg.QueryValueEx(sk, "")
                                exe = str(val or "").strip().strip('"')
                                if exe and Path(exe).exists():
                                    return exe
                        except Exception:
                            pass
        except Exception:
            pass
    return None


def _find_windows_shortcut(app_name: str) -> Path | None:
    """Search Start Menu Programs & User Desktop for a matching .lnk shortcut."""
    low = re.sub(r"\s+", " ", app_name.lower().strip())
    if not low:
        return None

    roots = []
    for env_key, sub in (
        ("APPDATA", Path("Microsoft") / "Windows" / "Start Menu" / "Programs"),
        ("PROGRAMDATA", Path("Microsoft") / "Windows" / "Start Menu" / "Programs"),
    ):
        base = os.environ.get(env_key)
        if base:
            p = Path(base) / sub
            if p.is_dir():
                roots.append(p)

    best_partial: Path | None = None
    for root in roots:
        try:
            for item in root.rglob("*.lnk"):
                stem = re.sub(r"\s+", " ", item.stem.lower().strip())
                if stem == low:
                    return item
                if low in stem and best_partial is None:
                    best_partial = item
        except Exception:
            continue
    return best_partial


def _get_windows_start_apps() -> list[dict[str, str]]:
    """Cached list of Windows Start Menu & Microsoft Store AUMIDs."""
    global _UWP_CACHE
    now = time.monotonic()
    if _UWP_CACHE[1] and (now - _UWP_CACHE[0]) < 300.0:
        return _UWP_CACHE[1]

    try:
        out = subprocess.check_output(
            [
                "powershell",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-Command",
                "Get-StartApps | Select-Object Name,AppID | ConvertTo-Json -Compress",
            ],
            text=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            timeout=6.0,
        )
        raw = json.loads(out) if out.strip() else []
        if isinstance(raw, dict):
            raw = [raw]
        items = [
            {"name": str(x.get("Name") or ""), "appid": str(x.get("AppID") or "")}
            for x in raw
            if isinstance(x, dict) and x.get("Name") and x.get("AppID")
        ]
        if items:
            _UWP_CACHE = (now, items)
        return items
    except Exception:
        return _UWP_CACHE[1]


def _find_windows_uwp_appid(app_name: str) -> str | None:
    low = app_name.lower().strip()
    if not low:
        return None
    apps = _get_windows_start_apps()
    for a in apps:
        if a["name"].lower().strip() == low:
            return a["appid"]
    for a in apps:
        if low in a["name"].lower():
            return a["appid"]
    return None


def _launch_windows(app_name: str, raw_name: str = "") -> str | None:
    """
    Launch an app or website cleanly on Windows without ever blindly opening
    Windows Search -> Bing. Returns a descriptive status string on success,
    or None if neither a website nor an installed app matched.
    """
    raw_clean = (raw_name or app_name).strip()
    low_raw = raw_clean.lower()

    # 1. Explicit URL, domain, or web-first service -> open directly in default browser
    direct_url = _resolve_direct_web_url(raw_clean)
    if direct_url and (
        low_raw in _WEB_FIRST_KEYS
        or low_raw.startswith(("http://", "https://"))
        or "." in raw_clean
    ):
        if _open_url_native(direct_url):
            return f"Opened {raw_clean} in your browser ({direct_url})."

    # 2. Windows URI schemes (e.g. ms-settings:)
    if ":" in app_name and not app_name.lower().startswith(("http:", "https:")):
        try:
            os.startfile(app_name)
            return f"Opened {raw_clean}."
        except Exception:
            pass

    # 3. Direct executable on PATH
    found_bin = shutil.which(app_name) or shutil.which(app_name.split(".")[0])
    if found_bin:
        try:
            proc = subprocess.Popen(
                [found_bin],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            time.sleep(0.4)
            rc = proc.poll()
            if rc is None or rc == 0:
                return f"Opened {raw_clean}."
        except Exception as e:
            print(f"[open_app] Direct binary failed: {e}")

    # 4. Windows Registry App Paths
    reg_exe = _find_windows_app_path(app_name) or (
        _find_windows_app_path(raw_clean) if raw_clean.lower() != app_name.lower() else None
    )
    if reg_exe:
        try:
            proc = subprocess.Popen(
                [reg_exe],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            time.sleep(0.4)
            rc = proc.poll()
            if rc is None or rc == 0:
                return f"Opened {raw_clean}."
        except Exception as e:
            print(f"[open_app] App Paths launch failed: {e}")

    # 5. Start Menu .lnk shortcuts
    lnk = _find_windows_shortcut(raw_clean) or (
        _find_windows_shortcut(app_name) if app_name.lower() != raw_clean.lower() else None
    )
    if lnk:
        try:
            os.startfile(str(lnk))
            time.sleep(0.5)
            return f"Opened {raw_clean}."
        except Exception as e:
            print(f"[open_app] Shortcut launch failed: {e}")

    # 6. Installed Microsoft Store / UWP AppIDs (shell:AppsFolder)
    appid = _find_windows_uwp_appid(raw_clean) or (
        _find_windows_uwp_appid(app_name) if app_name.lower() != raw_clean.lower() else None
    )
    if appid:
        try:
            subprocess.Popen(
                ["explorer.exe", f"shell:AppsFolder\\{appid}"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            time.sleep(0.6)
            return f"Opened {raw_clean}."
        except Exception as e:
            print(f"[open_app] Store app launch failed: {e}")

    # 7. Web URL fallback (e.g. Instagram / Netflix / TikTok if desktop app isn't installed)
    if direct_url:
        if _open_url_native(direct_url):
            return f"Opened {raw_clean} in your browser ({direct_url})."

    return None


def _launch_macos(app_name: str, raw_name: str = "") -> str | None:
    direct_url = _resolve_direct_web_url(raw_name or app_name)
    if direct_url and ((raw_name or app_name).lower().strip() in _WEB_FIRST_KEYS or "." in (raw_name or app_name)):
        if _open_url_native(direct_url):
            return f"Opened {raw_name or app_name} in your browser ({direct_url})."

    for candidate in (app_name, f"{app_name}.app"):
        try:
            res = subprocess.run(["open", "-a", candidate], capture_output=True, timeout=8)
            if res.returncode == 0:
                return f"Opened {raw_name or app_name}."
        except Exception:
            pass

    binary = shutil.which(app_name) or shutil.which(app_name.lower())
    if binary:
        try:
            subprocess.Popen([binary], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return f"Opened {raw_name or app_name}."
        except Exception:
            pass

    if direct_url and _open_url_native(direct_url):
        return f"Opened {raw_name or app_name} in your browser ({direct_url})."
    return None


_LINUX_TERMINAL_FALLBACKS = [
    "x-terminal-emulator", "gnome-terminal", "konsole", "xfce4-terminal",
    "xterm", "lxterminal", "mate-terminal", "tilix", "alacritty", "kitty",
]


def _launch_linux(app_name: str, raw_name: str = "") -> str | None:
    direct_url = _resolve_direct_web_url(raw_name or app_name)
    if direct_url and ((raw_name or app_name).lower().strip() in _WEB_FIRST_KEYS or "." in (raw_name or app_name)):
        if _open_url_native(direct_url):
            return f"Opened {raw_name or app_name} in your browser ({direct_url})."

    if app_name in ("x-terminal-emulator", "gnome-terminal", "terminal"):
        for term in _LINUX_TERMINAL_FALLBACKS:
            if shutil.which(term):
                try:
                    subprocess.Popen([term], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    return f"Opened {raw_name or app_name}."
                except Exception:
                    continue

    binary = (
        shutil.which(app_name)
        or shutil.which(app_name.lower())
        or shutil.which(app_name.lower().replace(" ", "-"))
        or shutil.which(app_name.lower().replace(" ", "_"))
    )
    if binary:
        try:
            subprocess.Popen([binary], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return f"Opened {raw_name or app_name}."
        except Exception:
            pass

    if direct_url and _open_url_native(direct_url):
        return f"Opened {raw_name or app_name} in your browser ({direct_url})."
    return None


_OS_LAUNCHERS = {
    "Windows": _launch_windows,
    "Darwin":  _launch_macos,
    "Linux":   _launch_linux,
}


def open_app(
    parameters=None,
    response=None,
    player=None,
    session_memory=None,
) -> str:
    app_name = (parameters or {}).get("app_name", "").strip()

    if not app_name:
        return "No application name provided."

    launcher = _OS_LAUNCHERS.get(_SYSTEM)
    if launcher is None:
        return f"Unsupported operating system: {_SYSTEM}"

    normalized = _normalize(app_name)
    print(f"[open_app] Launching: '{app_name}' → '{normalized}' ({_SYSTEM})")

    if player:
        player.write_log(f"[open_app] {app_name}")

    try:
        outcome = launcher(normalized, app_name)
        if outcome:
            return outcome
        return (
            f"Could not find '{app_name}' installed on this computer and it is not a recognized direct website. "
            "Do NOT keep retrying or opening Windows Search; tell the user clearly."
        )
    except Exception as e:
        print(f"[open_app] Error: {e}")
        return f"Failed to open {app_name}: {e}"


# ── Tool declaration (auto-discovered by core/action_loader.py) ──────────────
TOOL = {
    "name": "open_app",
    "description": (
        "Opens installed desktop applications directly (WhatsApp, Spotify, VS Code, Chrome, Settings, etc.) "
        "or major web apps/URLs directly in the browser (YouTube, Gmail, ChatGPT, GitHub, Netflix, etc.) "
        "without typing into Windows Search. Prefer browser_control for custom URLs or web searches. "
        "Call at most once per request — if it returns that an app is not installed or the user closes it, do NOT retry in a loop."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "app_name": {
                "type": "STRING",
                "description": "Name of the desktop application or web app (e.g. 'WhatsApp', 'YouTube', 'Chrome', 'Spotify')"
            }
        },
        "required": [
            "app_name"
        ]
    },
    "handler": open_app,
}
