@echo off
echo ===================================================
echo Removing JARVIS Wake Listener from Windows Startup
echo ===================================================

powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$ShortcutPath = [System.IO.Path]::Combine($env:APPDATA, 'Microsoft\Windows\Start Menu\Programs\Startup\JARVIS Wake Listener.lnk'); " ^
  "if (Test-Path $ShortcutPath) { Remove-Item $ShortcutPath -Force; Write-Host 'Shortcut removed.' } else { Write-Host 'No startup shortcut found.' }"

pause
