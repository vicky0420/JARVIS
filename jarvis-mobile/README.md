# JARVIS Mobile — Android Companion App

**Author:** Vivekanand Konkati ([@vicky0420](https://github.com/vicky0420))

Native Android companion app for the Windows JARVIS assistant, built with Kotlin and Jetpack Compose in a custom Stark HUD design.

## Architecture
- **`ui/`** — Jetpack Compose screens (`ChatScreen`, `SettingsScreen`, `PairingScreen`) and Stark HUD theme/Arc Reactor (`StarkHudComponents`)
- **`network/`** — OkHttp WebSocket with exponential backoff, Retrofit REST client with isolated TLS pinning, and live voice streaming (`PhoneAudioStreamer`, `PhoneVoiceSpeaker`)
- **`service/`** — Persistent background connection (`JarvisLinkService`) and notification/call listener (`JarvisNotificationListener`)
- **`actions/`** — Allowlisted remote phone controls and call handling (`PhoneActionHandler`, `CallAnswerActivity`)
- **`auth/`** — Hardware-backed `EncryptedSharedPreferences` (`SecureStorage`) & `PairingManager`
- **`model/`** — `ChatMessage`, `JarvisCommand`, `JarvisResponse`, `ConnectionState`

## How to Run
1. Open this directory (`jarvis-mobile/`) in **Android Studio** (JDK 17, Min SDK 26, Target SDK 35).
2. Sync Gradle and install onto your Android device.
3. Open **Settings & Networking** to set your Windows JARVIS server URL (e.g. Tailscale HTTPS endpoint), allow required permissions, and pair under **Device Pairing**.
