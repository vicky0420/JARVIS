# JARVIS Pre-Deployment Audit Report

**Generated:** 2026-12-22
**Workspaces Audited:**
- Desktop (`jarvis-desktop`): `C:\Users\vivek\Downloads\JARVIS\COPY` (PyQt6, FastAPI, Python 3.12)
- Mobile (`jarvis-mobile`): `C:\Users\vivek\Downloads\JARVIS\ANDROID\NEW FIX` (Kotlin Jetpack Compose, Gradle 9.6.0)

> **Stack note:** The desktop app uses **PyQt6** (not PySide6), so all desktop tests ran against **PyQt6** offscreen.
> No production code was modified during this audit. Temporary test files (`tests/pre_deploy_audit.py`, `tests/audit_out.json`) were deleted after execution.

---

## 1. Test Pass/Fail Scorecard

| # | Test Suite | Status | Key Measured Numbers |
|---|---|---|---|
| **1** | **Desktop UI & Particle Engine (PyQt6)** | **PASS (with perf/RAM warning)** | Init: `MainWindow` **93.0 ms**, `DynamicIsland` **16.0 ms**, `MobileScreenViewer` **0.0 ms**. Coord alignment: **OK** (`[392, 78, 380, 701]` on `800×800`). Sparks: **600**, ghost `(0,0)`: **0**. Active `QTimer`s: **0 → 0**. **Slow cycle time:** avg **4,317.2 ms** (max **5,172.0 ms**) vs expected ~1,250 ms. **RAM spike during 10 cycles:** RSS `109.0 → 304.61 MB` (**+195.61 MB**), `tracemalloc` **+73.7 MB**. |
| **2** | **FastAPI Server & WebSocket Chaos** | **PASS** | Unauth HTTP latency: **0–16 ms** (`/api/system-status`, `/api/wake`, `/api/command` → `401`; invalid `/internal/screen/invalid` → `404`). 5× `/ws` connect/drop rejected cleanly with `HTTP 403` (**0–15 ms**). Post-drop `/api/system-status`: **0.0 ms**. Zombie WS clients: **0**. Server thread exited cleanly. |
| **3** | **Voice Listener, Routing & MCP Harness** | **PASS** | Silence (`0.0` RMS) rejected, 1 kHz tone (`2828.05` RMS) accepted. Conversation Window (`core/listening_window.py`) is absent (intentionally removed earlier). `open_app` routes `youtube`/`yt`/`youtube music`/`gmail` directly to URLs (no search loop). Offline MCP fallback completed in **203.0 ms** with clean `Error` status & `0` tools; missing tool returned `"Unknown MCP tool: nonexistent_tool"`. |
| **4** | **Screen Mirror Buffer Stress (200 JPEG frames)** | **PASS** | 200 × `720×1280` JPEG frames (`14.7 KB` avg) rendered in **1,063.0 ms** (**5.32 ms/frame**, **188.1 FPS**). RSS `304.7 → 316.27 MB` (**+11.57 MB**), `tracemalloc` delta only **+22.1 KB** (no byte-buffer leak). |
| **5** | **Gemini API Quota Guard** | **INTENTIONALLY DISABLED** | RPM (`20% → 120%`) and live TPM (`85% / 90% / 95%`) tracked accurately; `warning_triggered: true` fires at `>= 75%`. `paused` stays **`false`** at 90%–120% (per earlier request to disable lockouts and show the red indicator at `>= 100%`). |
| **6** | **PyInstaller Packaging & Static Audit (77 `.py` files)** | **WARN** | Hardcoded secrets: **0**. Bare `except:`: **0**. Hardcoded IPs: **1** (`dashboard/server.py:335 -> 192.168.1.1`). `_MEIPASS` usages: **0**. Subprocess calls without `CREATE_NO_WINDOW`/`STARTUPINFO`: **178** (many are macOS/Linux branches, but several Windows calls remain). Missing `.gitignore` entries: **3**. |
| **7** | **Android Gradle (`testDebugUnitTest lint`) & ADB** | **FAIL (lint)** | `testDebugUnitTest`: **`NO-SOURCE`** (0 unit tests). `lintDebug`: **5 errors, 40 warnings**. `adb devices`: **no device connected** (live logcat/runtime permissions skipped). Manifest foreground services (`dataSync`, `mediaProjection`, `NotificationListener`, `AccessibilityService`) are all declared properly. |

---

## 2. Critical Bugs & Packaging Blockers

1. **Android `MissingPermission` runtime crash risks (blocks release lint):**
   - `app/src/main/java/com/jarvis/mobile/actions/PhoneActionHandler.kt:1419` — `lm.getCurrentLocation(...)` lacks explicit permission check / `SecurityException` handling.
   - `app/src/main/java/com/jarvis/mobile/actions/PhoneActionHandler.kt:1438` — `lm.getLastKnownLocation(provider)` lacks explicit permission check / `SecurityException` handling.
   - `app/src/main/java/com/jarvis/mobile/actions/PhoneActionHandler.kt:2007` — `telecom?.silenceRinger()` requires `android.permission.MODIFY_PHONE_STATE` (a system/signature permission unavailable to normal apps; remove or guard cleanly).

2. **Android Manifest lint errors:**
   - `app/src/main/AndroidManifest.xml:22` — `CALL_PHONE` declared without `<uses-feature android:name="android.hardware.telephony" android:required="false" />`.
   - `app/src/main/AndroidManifest.xml:28` — `QUERY_ALL_PACKAGES` flagged (acceptable for sideloaded APKs, blocker for Google Play unless replaced with `<queries>`).

3. **PyInstaller `--onefile` blocker — zero `sys._MEIPASS` resource resolution:**
   - `0` of `77` `.py` files reference `sys._MEIPASS`. Bundled read-only assets (`assets/`, `core/prompt.txt`, `dashboard/static/`) will fail to load inside a `--onefile` `.exe` unless resolved via a shared `resource_path()` helper, while writable files (`config/`, `quota_log.json`, `jarvis_memory.db`, `plugins/`) stay next to `sys.executable`.

4. **Particle animation runs in slow motion under load:**
   - `particle_transition.py:337` increments `self._elapsed += _FRAME_MS` (fixed `16 ms` per tick) instead of wall-clock time (`time.monotonic() - self._t0`). Under heavy UI load, each open+close cycle stretched to **4.3–5.2 s** instead of **~1.25 s**.

5. **Sensitive / runtime files missing from `.gitignore`:**
   - `quota_log.json`, `jarvis_memory.db`, and `config/paired_devices.json` are not matched by `.gitignore` (`config/api_keys.json` is properly ignored).

---

## 3. Edge-Case & Performance Flaws

1. **+195.6 MB RSS jump (+73.7 MB Python allocations) during `MainWindow` + 10 morph cycles:**
   - Likely driven by heavy background initialization kicked off by `MainWindow` right after `__init__` (`_SysMetrics`, `pynvml`, `HudCanvas` caches) overlapping the 10-cycle loop. Re-profile once `particle_transition.py` uses wall-clock timing to isolate one-time warm-up from per-cycle allocations.

2. **Windows console-flash risk in `--noconsole` `.exe`:**
   - Several Windows `subprocess.Popen` / `subprocess.run` calls lack `CREATE_NO_WINDOW` / `STARTUPINFO`:
     - `plugins/dev_workspace.py:17`
     - `plugins/focus_modes.py:16`, `19`, `22`
     - `dashboard/server.py:125`, `135`, `189`, `242`, `249`, `256`
     - `actions/youtube_video.py:72`

3. **Deprecated dependency warning on desktop startup:**
   - `ui.py:324` imports deprecated `pynvml` (`FutureWarning`); migrate to `nvidia-ml-py`.

4. **Android compatibility & hygiene warnings (40 total):**
   - `ExifInterface`: `CameraLensController.kt:21` uses `android.media.ExifInterface` instead of `androidx.exifinterface.media.ExifInterface`.
   - `SelectedPhotoAccess`: `AndroidManifest.xml:36` declares `READ_MEDIA_IMAGES` without Android 14+ partial-access handling.
   - `DataExtractionRules`: `AndroidManifest.xml:57` uses deprecated `android:allowBackup="false"`.
   - `MonochromeLauncherIcon`: `res/mipmap-anydpi-v26/ic_launcher.xml` and `ic_launcher_round.xml` lack `<monochrome>` tags.
   - `UnusedAttribute`: `showWhenLocked`/`turnScreenOn` (API 27+) and `canTakeScreenshot` (API 30+) with `minSdk = 26`.
   - `UnusedResources`: 5 unused strings in `res/values/strings.xml`.
   - Outdated Gradle dependencies: `agp 8.8.0`, `core-ktx 1.15.0`, `lifecycle 2.8.7`, `activity-compose 1.10.0`, `compose-bom 2025.02.00`, `navigation-compose 2.8.7`, `security-crypto 1.1.0-alpha06`.

---

## 4. Top Enhancements to Make JARVIS Production-Grade

1. **Wall-clock particle timing:** Switch `particle_transition.py:337` from `self._elapsed += _FRAME_MS` to `time.monotonic() - self._t0` so open/close morphs always finish in `650 ms` / `600 ms` regardless of CPU/frame drops.
2. **Central `paths.py` helper for PyInstaller:** Separate read-only bundled assets (`sys._MEIPASS`) from persistent user data (`%LOCALAPPDATA%\JARVIS` or `Path(sys.executable).parent`).
3. **Fix all 5 Android lint errors + add smoke unit tests:** Guard `LocationManager` calls with permission checks + `try/catch (SecurityException)`, remove/replace `telecom?.silenceRinger()`, add `<uses-feature android:name="android.hardware.telephony" android:required="false" />`, and add basic unit tests for WebSocket JSON parsing and state transitions.
4. **Shared `win_subprocess()` helper:** Wrap Windows `subprocess.run` / `Popen` calls with `CREATE_NO_WINDOW` by default so the packaged `.exe` never flashes black terminal windows.
5. **Tighten `.gitignore` and migrate `pynvml` → `nvidia-ml-py`.**
6. **Re-run live ADB check when a phone is connected** to verify runtime permissions and zero logcat crashes on launch.

---

## 5. Additional Generated Reports

- Android HTML Lint Report: `C:\Users\vivek\Downloads\JARVIS\ANDROID\NEW FIX\app\build\reports\lint-results-debug.html`
- Android Text Lint Report: `C:\Users\vivek\Downloads\JARVIS\ANDROID\NEW FIX\app\build\intermediates\lint_intermediate_text_report\debug\lintReportDebug\lint-results-debug.txt`
