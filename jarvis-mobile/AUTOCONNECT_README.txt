JARVIS Android Auto-Connect patch

This patch updates the Android source to:
- store a device token in EncryptedSharedPreferences;
- exchange that token for a fresh session token on app launch;
- automatically connect the WebSocket after automatic login;
- stop storing the one-time passkey after successful pairing.

IMPORTANT: The matching Windows dashboard/server.py change is required. The server's /login endpoint must return {"ok":true,"token":"...","device_token":"..."} and /api/device-login must accept {"device_token":"..."}.

Install:
1. Back up your Android project.
2. Copy the app/ source and Gradle configuration from this project into your existing Android project, or apply the changed Kotlin files to matching paths.
3. Open Android Studio and sync Gradle.
4. Build and install the app.
5. Pair once with the current passkey. Next app launches should use automatic login.

Limitations:
- This version's Windows server keeps device-token mappings in memory, so restarting the Windows JARVIS server invalidates them. A persistent server-side device registry is a separate follow-up.
- Android build was not verified here because Gradle 9.6.0 was not cached and this environment cannot download it. Please build in Android Studio before replacing your working APK.
