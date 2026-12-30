# J.A.R.V.I.S

**Cross-Platform Personal AI Assistant — Windows Desktop + Android Companion**

Built and maintained by **Vivek ([`@vicky0420`](https://github.com/vicky0420))**

---

## Install Everything with AI Agent (PC + Mobile + Tailscale)

Have **Antigravity**, **Cursor**, or **Claude Code**? Plug your Android phone into your PC with **USB Debugging enabled** and paste this prompt:

```text
Clone https://github.com/vicky0420/JARVIS and run .\setup_all.ps1 in PowerShell to install and configure Tailscale on both my Windows PC and my USB-connected Android phone, build J.A.R.V.I.S.exe with a Desktop shortcut, and install J.A.R.V.I.S Mobile.apk on my phone.
```

Or run it yourself in PowerShell:
```powershell
git clone https://github.com/vicky0420/JARVIS
cd JARVIS
powershell -ExecutionPolicy Bypass -File .\setup_all.ps1
```

---

## Hi, I'm Vivek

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
