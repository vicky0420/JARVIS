# How J.A.R.V.I.S Works — Architecture & Flowcharts

**Author:** Vivek ([`@vicky0420`](https://github.com/vicky0420))
**Back to:** [`README.md`](./README.md)

This page explains how **J.A.R.V.I.S Desktop** (Windows / PyQt6 / FastAPI) and **J.A.R.V.I.S Mobile** (Android / Kotlin Jetpack Compose) work together seamlessly under the hood.

---

## 1. High-Level System Architecture

```mermaid
flowchart LR
    subgraph Mobile["Android Phone (J.A.R.V.I.S Mobile)"]
        UI_M["Stark HUD (Compose)"]
        LENS["Camera Lens (Snap / Stream)"]
        ACC["Accessibility & Notifications"]
        MIR_M["Screen Stream / Remote Viewer"]
    end

    subgraph Net["Secure Tunnel (Tailscale / LAN)"]
        WS["HTTPS / WSS Port 8000\nAES-256-CBC"]
        WAKE["Wake Listener Port 8766"]
    end

    subgraph PC["Windows PC (J.A.R.V.I.S Desktop)"]
        SRV["FastAPI DashboardServer"]
        DI["Dynamic Island + Particle Morph"]
        HUB["PyQt6 MainWindow & Core Loop"]
        MIC["Local Wake Word\n(OpenWakeWord + Silero VAD + Whisper)"]
        DB["SQLite Memory + Quota Log\n(%LOCALAPPDATA%\\J.A.R.V.I.S)"]
        MCP["MCPPluginManager\n(Isolated Subprocesses)"]
    end

    subgraph AI["Cloud Services"]
        GEM["Gemini Live & Vision API"]
        SUPA["Supabase Auth (Email/Password)"]
    end

    UI_M <--> WS
    LENS --> WS
    ACC <--> WS
    MIR_M <--> WS
    UI_M --> WAKE
    WS <--> SRV
    SRV <--> HUB
    MIC --> HUB
    HUB <--> DI
    HUB <--> DB
    HUB <--> MCP
    HUB <--> GEM
    HUB <--> SUPA
```

---

## 2. Voice, Wake Word & Multi-Step Agent Flow

```mermaid
sequenceDiagram
    actor User
    participant Mic as Local Wake / Mic
    participant DI as Dynamic Island
    participant Core as Gemini Live Agent
    participant MCP as MCP / PC / Mobile Tools

    User->>Mic: "Hey Jarvis" (or Ctrl + Space)
    Mic->>DI: Morph to LISTENING (7 reactive dots)
    User->>Core: Voice or text command
    Core->>DI: Morph to THINKING + tool badge
    loop Up to 10 autonomous steps
        Core->>MCP: Execute tool (PC / Phone / MCP skill)
        opt High-impact action
            MCP->>DI: Show Approve / Deny Pill (20s timeout)
            User->>DI: Approve or Deny
        end
        MCP-->>Core: Tool result / pruned UI tree
    end
    Core->>User: Spoken + text response
    Core->>DI: Collapse smoothly to IDLE
```

---

## 3. Bidirectional Screen Mirroring & Remote Control

```mermaid
flowchart TD
    subgraph P2M["PC -> Mobile Remote Viewer"]
        MSS["mss + Pillow Capture\n(1280x720 JPEG ~18 FPS)"]
        WSS1["Tailscale WebSocket"]
        VIEW["PcRemoteScreen.kt\n(Zoomable Compose Canvas)"]
        INP["pyautogui Executor\n(click / drag / scroll / keys)"]
        MSS --> WSS1 --> VIEW
        VIEW -->|Normalized 0.0-1.0 input| WSS1 --> INP
    end

    subgraph M2P["Mobile -> PC Mirror"]
        SCR["scrcpy (Hidden Console)\nvia plugins/mobile_screen.py"]
        WIN["JARVIS // MOBILE LINK\n(Fixed Right-Side Window)"]
        PART["60 FPS Glowing Blue\nParticle Morph Overlay"]
        SCR --> WIN
        PART -.->|650ms Open / 600ms Close| WIN
    end
```

---

## 4. Dynamic Island & Window Morph State Machine

```mermaid
stateDiagram-v2
    [*] --> IDLE
    IDLE --> LISTENING: "Hey Jarvis" / Ctrl+Space
    IDLE --> EXPANDED: Hover / Click Pill
    LISTENING --> THINKING: Speech End / Command Sent
    LISTENING --> IDLE: Stop Button / Cancel
    THINKING --> SPEAKING: Gemini Response Stream
    THINKING --> APPROVAL: High-Impact Action
    APPROVAL --> THINKING: Approved / Denied / 20s Timeout
    SPEAKING --> IDLE: Playback Complete
    EXPANDED --> IDLE: Esc / Click Outside
    IDLE --> MUTED: Global Mute Toggle (PC/Island/Mobile)
    MUTED --> IDLE: Unmute
```

---

## 5. Authentication, QR Pairing & Data Separation

```mermaid
flowchart LR
    LOGIN["Email Login\n(ui_login.py)"] --> SUPA["Supabase Auth"]
    SUPA --> KR["Keyring / session.dat\n(Persistent Refresh Token)"]
    LOGIN --> SETUP["First-Run Setup\n(Gemini API Key)"]
    SETUP --> DATA["%LOCALAPPDATA%\\J.A.R.V.I.S\\\n• config/api_keys.json\n• config/certs/\n• config/paired_devices.json\n• jarvis_memory.db\n• quota_log.json"]
    QR["Desktop QR Code\n(IP + Port + Key + User Profile)"] --> SCAN["Android QR Scanner\n(PairingScreen.kt)"]
    SCAN --> STORE["Android Keystore\n(AES-256 EncryptedSharedPreferences)"]
```

---

## 6. Key Engineering Decisions

| Area | Design Choice | Why |
|---|---|---|
| **Desktop Packaging** | PyInstaller `--onedir` + Inno Setup `lzma2` | Fast startup, clean uninstall, single downloadable `.exe` installer |
| **Frozen Data Storage** | `%LOCALAPPDATA%\J.A.R.V.I.S\` | Prevents `Program Files` read-only permission crashes for non-admin users |
| **Particle Timing** | Wall-clock (`time.monotonic() - _t0`) | Always finishes in `650 ms` open / `600 ms` close regardless of CPU load |
| **MCP Plugin Safety** | Isolated `stdio` subprocesses | A failing plugin never crashes the main HUD or Dynamic Island |
| **Mobile Control** | Pruned Accessibility UI tree (max depth `12`) | Low-token, fast, non-root automation without sending heavy screenshots |
| **Connectivity** | Tailscale / LAN HTTPS + WSS | Works seamlessly over Wi-Fi or mobile data with zero port forwarding |

---

**Author:** Vivek ([`@vicky0420`](https://github.com/vicky0420)) · **[Releases (v1.0.0)](https://github.com/vicky0420/JARVIS/releases/tag/v1.0.0)**
