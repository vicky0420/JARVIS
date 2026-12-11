@echo off
echo Starting JARVIS Wake Listener silently in background...
start "" "C:\Users\vivek\AppData\Local\Programs\Python\Python312\pythonw.exe" "C:\Users\vivek\Downloads\JARVIS\COPY\jarvis_listener.py"
echo Listener is running.
timeout /t 2 >nul
