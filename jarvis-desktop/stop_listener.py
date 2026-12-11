"""
Stops any running instances of JARVIS Background Wake Listener.
"""
import sys
import psutil

stopped = 0
current_pid = psutil.Process().pid

for p in psutil.process_iter(["pid", "name", "cmdline"]):
    try:
        if p.pid == current_pid:
            continue
        pname = (p.info.get("name") or "").lower()
        cmdline = p.info.get("cmdline") or []
        cmd_str = " ".join(str(c) for c in cmdline).lower()
        if "python" in pname and "jarvis_listener.py" in cmd_str:
            print(f"Stopping JARVIS Listener (PID {p.pid})...")
            p.kill()
            stopped += 1
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        pass

if stopped > 0:
    print(f"Successfully stopped {stopped} listener instance(s).")
else:
    print("No running JARVIS Listener found.")
