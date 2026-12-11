@echo off
echo ===================================================
echo Installing JARVIS Wake Listener to Windows Startup
echo ===================================================

powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$WshShell = New-Object -ComObject WScript.Shell; " ^
  "$ShortcutPath = [System.IO.Path]::Combine($env:APPDATA, 'Microsoft\Windows\Start Menu\Programs\Startup\JARVIS Wake Listener.lnk'); " ^
  "$Shortcut = $WshShell.CreateShortcut($ShortcutPath); " ^
  "$Shortcut.TargetPath = 'C:\Users\vivek\AppData\Local\Programs\Python\Python312\pythonw.exe'; " ^
  "$Shortcut.Arguments = '\"C:\Users\vivek\Downloads\JARVIS\COPY\jarvis_listener.py\"'; " ^
  "$Shortcut.WorkingDirectory = 'C:\Users\vivek\Downloads\JARVIS\COPY'; " ^
  "$Shortcut.Description = 'JARVIS Background Wake Listener'; " ^
  "$Shortcut.Save(); " ^
  "$reg = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\StartupFolder'; " ^
  "if (-not (Test-Path $reg)) { New-Item -Path $reg -Force | Out-Null }; " ^
  "$bytes = [byte[]](2,0,0,0,0,0,0,0,0,0,0,0); " ^
  "Set-ItemProperty -Path $reg -Name 'JARVIS Wake Listener.lnk' -Value $bytes -Type Binary; " ^
  "Write-Host 'Startup shortcut enabled and installed to:' $ShortcutPath"

pause
