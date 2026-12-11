# JARVIS — Personal AI Assistant (Windows + Android)

**Author:** Vivekanand Konkati ([@vicky0420](https://github.com/vicky0420))  
**Platforms:** Windows 11 & Android  
**Stack:** Python · Kotlin · Jetpack Compose · Google Gemini Live API · FastAPI · Tailscale  

---

## Overview

JARVIS is a unified personal AI assistant spanning a **Windows 11 desktop host** and a **native Android companion app**. The Windows desktop core handles real-time voice conversation, computer automation, persistent memory, and remote orchestration over Tailscale, while the Android companion provides a Stark HUD mobile interface with live voice streaming, background link persistence, incoming call alerts, and remote device control.

---

## Repository Structure

```text
JARVIS/
├── jarvis-desktop/   # Windows Desktop AI Assistant (Python, Gemini Live, FastAPI, OpenWakeWord + Whisper)
└── jarvis-mobile/    # Native Android Companion App (Kotlin, Jetpack Compose, Stark HUD UI)
```

---

## Key Capabilities

### `jarvis-desktop/` — Windows Desktop Assistant
- **Real-Time Voice & Vision:** Bidirectional audio with Gemini Live, barge-in interruption, and screen/camera analysis (`main.py`, `ui.py`).
- **Offline Wake-Word Launcher:** Background listener supporting **"Wake up Jarvis"** (Silero VAD + offline `faster-whisper tiny.en`) and **"Hey Jarvis"** (`openwakeword`) with sleep/wake audio recovery (`jarvis_listener.py`).
- **Persistent Memory & Rules:** Cross-session conversation recall, trusted call contacts, standing user directives, and mistake-correction lessons (`memory/memory_manager.py`).
- **Call Voice Bridge:** Routes synthesized JARVIS replies directly into a Windows virtual call microphone line (`core/call_bridge.py`).
- **Action & Plugin System:** Modular desktop control, browser automation, file operations, web search, and FastAPI/WebSocket server (`dashboard/server.py`).

### `jarvis-mobile/` — Android Companion App
- **Stark HUD Interface & Arc Reactor Icon:** Dark obsidian-and-cyan Jetpack Compose UI with animated Arc Reactor core, cut-corner message cards, matching Pairing & Settings screens, and custom adaptive launcher icon.
- **Hands-Free & Manual Voice:** Continuous `LIVE` voice mode toggle, tap-to-talk manual mic, and phone audio playback in JARVIS's voice.
- **Background Service & Auto-Reconnect:** Foreground keep-alive service (`JarvisLinkService`) with persistent device pairing over Tailscale HTTPS/WebSockets.
- **Incoming Call Alerts & Controls:** Announces cellular and app callers aloud on PC, and supports remote **Pick Up**, **Decline**, **Mute**, and **Hang Up** controls.
- **Remote Phone Controls:** Battery/network/storage/ringer telemetry, Find My Phone alarm, flashlight, clipboard sync, URL/app launch, media playback controls, notification reading & confirmed replies, DND/ringer control, GPS location, alarms/timers, and contact-aware calling.

---

## Local Setup Notes

Private configuration files—including API keys, Android pairing tokens, TLS private keys/certificates, personal memory databases, and runtime logs—are strictly excluded via `.gitignore`.

1. **Windows (`jarvis-desktop/`):** Install dependencies (`pip install -r requirements.txt`), add your Gemini API key under `config/api_keys.json`, and run `python main.py`.
2. **Android (`jarvis-mobile/`):** Open in Android Studio (JDK 17, Min SDK 26, Target SDK 35), build/install onto your device, configure your PC's Tailscale server URL in Settings, and pair via Device Pairing.

---

## Attribution

- Created, extended, and maintained by **Vivekanand Konkati** (`@vicky0420`).
- `jarvis-desktop/` builds upon the open-source *Mark LV* desktop assistant foundation (see `jarvis-desktop/LICENSE`).
