# J.A.R.V.I.S

**Cross-Platform Personal AI Assistant — Windows Desktop + Android Companion**

Built and maintained by **Vicky Konkati ([`@vicky0420`](https://github.com/vicky0420))**

---

## Install Everything with AI Agent (Antigravity, Cursor, Codex, Claude Code)

You don't have to install Python, PyInstaller, Tailscale, or ADB manually — let an AI coding agent (**Antigravity**, **Cursor**, **Codex**, or **Claude Code**) do it for you.

### Example: Using Google Antigravity (Recommended)
1. **Download & open Antigravity** on your Windows PC.
2. **Plug in your Android phone** via USB cable and enable **Developer Options → USB Debugging** (tap **Allow** when your phone asks *"Allow USB debugging?"*).
3. **Open a new chat** in Antigravity and paste this exact prompt:

```text
Clone https://github.com/vicky0420/JARVIS to my Windows PC and set up the **latest available release** (`releases/latest`) across both my PC and Android phone:
1. Fetch the **latest GitHub Release** from `https://github.com/vicky0420/JARVIS/releases/latest` (via the GitHub Releases API) and download the newest `J.A.R.V.I.S-Setup.exe` and `J.A.R.V.I.S Mobile.apk` assets (always pick the latest version available, ignoring older release versions).
2. Install and launch Tailscale on both my Windows PC and my USB-connected Android phone.
3. Run the downloaded latest `J.A.R.V.I.S-Setup.exe` installer on my Windows PC (or run `.\setup_all.ps1` if setting up from source) and add a **J.A.R.V.I.S** shortcut on my Desktop.
4. Install the downloaded latest `J.A.R.V.I.S Mobile.apk` onto my USB-connected Android phone via ADB (`adb install -r`).
5. Launch J.A.R.V.I.S on both devices and guide me through signing in, verifying my Gemini API key, and scanning the QR pairing code.
```

4. **Approve the commands** Antigravity asks to run, then simply:
   - Sign in to the same **Tailscale** account on both PC and phone.
   - Sign in to **J.A.R.V.I.S** (Email/Password or Google) — each account keeps its own private settings & API key automatically.
   - Enter your free **Gemini API key** (only on first login for each account).
   - Scan the **QR pairing code** from **J.A.R.V.I.S Mobile** — your Tailscale IP auto-fills and connects in one tap!

> **Using Cursor, Codex, or Claude Code?** Paste the exact same prompt into their agent chat — it works identically.

### Or Run It Yourself in PowerShell
```powershell
git clone https://github.com/vicky0420/JARVIS
cd JARVIS
powershell -ExecutionPolicy Bypass -File .\setup_all.ps1
```

---

## Hi, I'm Vicky Konkati

I built **J.A.R.V.I.S** to turn my Windows PC and Android phone into a single, seamless voice-first workspace — fast enough for everyday automation, lightweight enough to run on my own hardware, and accessible anywhere over Tailscale.

Instead of relying on cloud hubs or heavy third-party ecosystems, J.A.R.V.I.S keeps control direct: real-time **Gemini Live** voice, a floating **PC Dynamic Island**, an extensible **MCP skill/plugin engine**, and a Stark-HUD **Android companion** that stays linked to the desktop over encrypted WebSockets.

> **New here?** Check out **[How J.A.R.V.I.S Works (Architecture & Flowcharts)](./ARCHITECTURE.md)** or grab the latest installers from **[Releases (v1.0.0)](https://github.com/vicky0420/JARVIS/releases/tag/v1.0.0)** along with **`JARVIS_SETUP_AND_CAPABILITIES.txt`**.

---

## Downloads (v1.0.0)

| Platform | File | Notes |
|---|---|---|
| **Windows 10/11** | `J.A.R.V.I.S-Setup.exe` | One-click installer with Desktop & Start Menu shortcuts |
| **Android 8.0+** | `J.A.R.V.I.S-Mobile.apk` | Stark HUD companion with built-in QR pairing scanner |
| **Guide & Features** | `JARVIS_SETUP_AND_CAPABILITIES.txt` | Combined full capabilities list + step-by-step setup guide |

---

## Our Short Journey

J.A.R.V.I.S evolved step by step from a simple desktop script into a tightly connected dual-device assistant:

1. **Core Desktop & Mobile Link** — Started with a PyQt6 dashboard, Gemini Live voice, and an Android companion connected over Tailscale with live **PC Node status** (`ONLINE` / `SLEEPING`, `LOCKED` / `UNLOCKED`), remote Lock, and Tailscale Wake.
2. **Vision & Smarter PC Control** — Added **Camera Lens Mode** (`Snap` & `Stream`) on Android, replaced slow Start-Menu search loops with direct app/URL launching, and built **Smart Named Window Control**.
3. **PC Dynamic Island & Particle Morph** — Built a frameless frosted-glass **Dynamic Island** with audio-reactive listening dots, live screen capture toggle, global synced **Mute** (PC + Island + Mobile), and a 60 FPS additive **glowing blue particle morph** engine with wall-clock timing.
4. **Non-Root Mobile Control & Memory** — Added two-tier Android control (`AccessibilityService` + `NotificationListener`), multi-step autonomous tool chaining with a Dynamic Island **Approval Pill**, **bidirectional smart clipboard sync**, and persistent **SQLite memory**.
5. **Extensible MCP Ecosystem** — Integrated the official **Model Context Protocol (MCP)** with isolated `FastMCP` plugins (`dev_workspace`, `focus_modes`, `sample_utils`, `mobile_screen`, `remote_screens`) and external servers (`filesystem`, `playwright`, `windows-os`, `blender`).
6. **Production Polish & Release** — Added unified **Arc Reactor branding**, **Supabase Email Auth**, **single-scan QR pairing** with user profile sync, `%LOCALAPPDATA%` writable storage for `Program Files` installs, pre-deployment audits, and packaged **`J.A.R.V.I.S-Setup.exe`** + **`J.A.R.V.I.S-Mobile.apk`**.

---

## Key Highlights

- **Real-time Voice + Wake Word** — Local `OpenWakeWord` + `Silero VAD` + `Whisper tiny.en` + `Gemini Live`
- **Floating Dynamic Island** — Reactive listening dots, inline quick commands, file drag-and-drop, approval pill, CPU/RAM badges
- **Bidirectional Screen Mirroring** — `scrcpy` phone mirror on PC & live `mss` PC remote viewer on Android
- **Camera Lens Mode** — Point your phone at circuits, labels, notes, or errors for instant voice & text analysis
- **Non-Root Remote Phone Control** — Low-token UI tree inspection, tap, swipe, type, app launch, notifications, flashlight, media, brightness
- **Custom MCP Skills** — Hot-reloadable local Python plugins + external MCP servers
- **Seamless Sync** — Live PC status, global Mute, API Quota Indicator, Smart Clipboard, and QR user-profile pairing

---

## Documentation

- **[`ARCHITECTURE.md`](./ARCHITECTURE.md)** — Visual system diagrams, voice/agent sequence charts, screen bridge & auth flows
- **[`JARVIS_SETUP_AND_CAPABILITIES.txt`](./JARVIS_SETUP_AND_CAPABILITIES.txt)** — Complete capabilities inventory + setup & troubleshooting guide

---

## Author

**Vivek (`vicky0420`)**
GitHub: [https://github.com/vicky0420/JARVIS](https://github.com/vicky0420/JARVIS)
Instagram: (https://www.instagram.com/vicky_konkati_04/?__pwa=1)
