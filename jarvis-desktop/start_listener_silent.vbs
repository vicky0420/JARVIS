Set WshShell = CreateObject("WScript.Shell")
WshShell.CurrentDirectory = "C:\Users\vivek\Downloads\JARVIS\COPY"
WshShell.Run """C:\Users\vivek\AppData\Local\Programs\Python\Python312\pythonw.exe"" ""C:\Users\vivek\Downloads\JARVIS\COPY\jarvis_listener.py""", 0, False
