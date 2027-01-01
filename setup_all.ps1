# ============================================================
#  J.A.R.V.I.S — Automated Full Setup (PC + Mobile + Tailscale)
#  Run in PowerShell:  powershell -ExecutionPolicy Bypass -File .\setup_all.ps1
# ============================================================

$ErrorActionPreference = "Continue"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

# Support both repo layout (jarvis-desktop/ + jarvis-mobile/) and flat local layout
$DesktopDir = if (Test-Path (Join-Path $Root "jarvis-desktop\main.py")) {
    Join-Path $Root "jarvis-desktop"
} else {
    $Root
}
$MobileDir = if (Test-Path (Join-Path $Root "jarvis-mobile\gradlew.bat")) {
    Join-Path $Root "jarvis-mobile"
} elseif (Test-Path (Join-Path $Root "ANDROID\NEW FIX\gradlew.bat")) {
    Join-Path $Root "ANDROID\NEW FIX"
} else {
    ""
}

Write-Host "`n=== 1. PC Tailscale Setup ===" -ForegroundColor Cyan
$tsExe = "C:\Program Files\Tailscale\tailscale.exe"
if (-not (Test-Path $tsExe) -and -not (Get-Command tailscale -ErrorAction SilentlyContinue)) {
    Write-Host "Installing Tailscale via winget..."
    winget install -e --id Tailscale.Tailscale --accept-package-agreements --accept-source-agreements
}
if (Test-Path $tsExe) {
    Start-Process -FilePath "C:\Program Files\Tailscale\tailscale-ipn.exe" -ErrorAction SilentlyContinue
    $tsIp = (& $tsExe ip -4 2>$null | Select-Object -First 1)
    if ($tsIp) {
        Write-Host "PC Tailscale IP: $tsIp" -ForegroundColor Green
        Write-Host "Configuring Tailscale Serve (HTTPS on 443 -> local HTTP port 8000)..." -ForegroundColor Cyan
        & $tsExe serve --bg 8000 2>$null | Out-Null
        Write-Host "Tip: Enable MagicDNS & HTTPS Certificates at https://login.tailscale.com/admin/dns so Android trusts *.ts.net automatically (HTTP fallback works automatically if disabled)." -ForegroundColor Yellow
    } else {
        Write-Host "Please sign into Tailscale on your PC when the window opens." -ForegroundColor Yellow
        Write-Host "Tip: After signing in, enable MagicDNS & HTTPS Certificates at https://login.tailscale.com/admin/dns." -ForegroundColor Yellow
    }
}

Write-Host "`n=== 2. PC J.A.R.V.I.S Setup ($DesktopDir) ===" -ForegroundColor Cyan
$py = Get-Command python -ErrorAction SilentlyContinue
if (-not $py) {
    Write-Host "Python 3.10+ is required. Install from https://python.org" -ForegroundColor Red
    exit 1
}

Push-Location $DesktopDir
if (-not (Test-Path ".venv\Scripts\python.exe")) {
    Write-Host "Creating Python virtual environment (.venv)..."
    python -m venv .venv
}
Write-Host "Installing Python dependencies..."
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt pyinstaller

# Ensure clean writable user config directory (never copies personal keys)
$cfgDir = Join-Path $env:APPDATA "JARVIS\config"
New-Item -ItemType Directory -Force -Path $cfgDir | Out-Null

Write-Host "Building dist\J.A.R.V.I.S\J.A.R.V.I.S.exe..."
.\.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean J.A.R.V.I.S.spec

# Create Desktop shortcut named J.A.R.V.I.S with Arc Reactor icon
$exePath = Join-Path $DesktopDir "dist\J.A.R.V.I.S\J.A.R.V.I.S.exe"
$icoPath = Join-Path $DesktopDir "assets\jarvis.ico"
if (Test-Path $exePath) {
    $ws = New-Object -ComObject WScript.Shell
    $lnk = $ws.CreateShortcut((Join-Path ([Environment]::GetFolderPath("Desktop")) "J.A.R.V.I.S.lnk"))
    $lnk.TargetPath = $exePath
    $lnk.WorkingDirectory = Split-Path -Parent $exePath
    $lnk.IconLocation = if (Test-Path $icoPath) { $icoPath } else { $exePath }
    $lnk.Save()
    Write-Host "Created Desktop shortcut: J.A.R.V.I.S" -ForegroundColor Green
}
Pop-Location

Write-Host "`n=== 3. Android USB (ADB) Install ===" -ForegroundColor Cyan
$adb = Get-Command adb -ErrorAction SilentlyContinue
if (-not $adb) {
    Write-Host "ADB not found on PATH. Install Android Platform Tools to auto-install mobile APKs." -ForegroundColor Yellow
    exit 0
}

$devices = (adb devices | Select-String "\tdevice$")
if (-not $devices) {
    Write-Host "No authorized USB Android device detected. Enable USB Debugging and re-run." -ForegroundColor Yellow
    exit 0
}

$jarvisApk = Join-Path $Root "releases\J.A.R.V.I.S Mobile.apk"
if (Test-Path $jarvisApk) {
    Write-Host "Installing J.A.R.V.I.S Mobile.apk..."
    adb install -r $jarvisApk
} elseif ($MobileDir) {
    Write-Host "Building and installing J.A.R.V.I.S Mobile from $MobileDir..."
    Push-Location $MobileDir
    .\gradlew.bat installDebug
    Pop-Location
} else {
    Write-Host "APK not found. Download J.A.R.V.I.S-Mobile.apk from GitHub Releases." -ForegroundColor Yellow
}

# Check Tailscale on Android
$hasTs = (adb shell pm list packages com.tailscale.ipn 2>$null)
if (-not ($hasTs -match "com\.tailscale\.ipn")) {
    $tsApk = Join-Path $Root "releases\tailscale-android.apk"
    if (Test-Path $tsApk) {
        Write-Host "Installing bundled Tailscale Android APK..."
        adb install -r $tsApk
    } else {
        Write-Host "Opening Tailscale on Google Play Store..."
        adb shell am start -a android.intent.action.VIEW -d "market://details?id=com.tailscale.ipn"
    }
} else {
    Write-Host "Tailscale is already installed on phone — launching..." -ForegroundColor Green
    adb shell monkey -p com.tailscale.ipn 1 | Out-Null
}

Write-Host "`n=== Setup Complete! Sign into the same Tailscale account on both devices and launch J.A.R.V.I.S ===" -ForegroundColor Green
