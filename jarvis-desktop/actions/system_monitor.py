"""
System Monitor — background metric checks with voice alert support.
Zero subprocess calls on all platforms — uses ctypes/pynvml/psutil/wmi only.
"""
import ctypes
import platform
import time

import psutil

_OS = platform.system()  # "Windows" | "Darwin" | "Linux"

DEFAULT_THRESHOLDS = {
    "cpu":  90.0,
    "ram":  90.0,
    "temp": 85.0,
    "gpu":  95.0,
}

_COOLDOWN   = 300
_CPU_STREAK = 3

# ── NVML DLL cache (Windows: nvml.dll, Linux: libnvidia-ml.so.1) ─────────────
_nvml_lib: object = None
_nvml_ok:  object = None   # None=untested  True=works  False=unavailable
_nvml_dev: object = None
_hud_cache: dict = {}
_hud_slow_at: float = 0.0

try:
    psutil.cpu_percent(interval=None)
except Exception:
    pass


def _ensure_nvml() -> bool:
    global _nvml_lib, _nvml_ok, _nvml_dev
    if _nvml_ok is False:
        return False
    if _nvml_lib is not None and _nvml_dev is not None:
        return True
    try:
        if _OS == "Windows":
            candidates = ("nvml", r"C:\Windows\System32\nvml.dll")
            _load = ctypes.WinDLL
        else:
            candidates = (
                "libnvidia-ml.so.1",
                "libnvidia-ml.so",
                "libnvidia-ml.dylib",
            )
            _load = ctypes.CDLL
        for name in candidates:
            try:
                lib = _load(name)
                lib.nvmlInit_v2()
                dev = ctypes.c_void_p()
                lib.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(dev))
                _nvml_lib = lib
                _nvml_dev = dev
                _nvml_ok = True
                return True
            except Exception:
                continue
        _nvml_ok = False
        return False
    except Exception:
        _nvml_ok = False
        return False


def _nvml_details() -> dict:
    """Return GPU utilisation %, temp °C, and VRAM MB via NVML with zero subprocesses."""
    out = {
        "gpu_percent": None,
        "gpu_temp_c": None,
        "vram_used_mb": None,
        "vram_total_mb": None,
    }
    if not _ensure_nvml():
        return out
    try:
        class _Util(ctypes.Structure):
            _fields_ = [("gpu", ctypes.c_uint), ("memory", ctypes.c_uint)]

        class _Mem(ctypes.Structure):
            _fields_ = [
                ("total", ctypes.c_ulonglong),
                ("free", ctypes.c_ulonglong),
                ("used", ctypes.c_ulonglong),
            ]

        u = _Util()
        if _nvml_lib.nvmlDeviceGetUtilizationRates(_nvml_dev, ctypes.byref(u)) == 0:
            out["gpu_percent"] = float(u.gpu)

        t = ctypes.c_uint()
        if _nvml_lib.nvmlDeviceGetTemperature(_nvml_dev, 0, ctypes.byref(t)) == 0:
            out["gpu_temp_c"] = float(t.value)

        m = _Mem()
        if _nvml_lib.nvmlDeviceGetMemoryInfo(_nvml_dev, ctypes.byref(m)) == 0:
            out["vram_used_mb"] = int(m.used // (1024 * 1024))
            out["vram_total_mb"] = int(m.total // (1024 * 1024))
    except Exception:
        pass
    return out


def _get_gpu_usage() -> float:
    details = _nvml_details()
    if details["gpu_percent"] is not None:
        return float(details["gpu_percent"])
    try:
        import pynvml  # type: ignore
        pynvml.nvmlInit()
        h = pynvml.nvmlDeviceGetHandleByIndex(0)
        return float(pynvml.nvmlDeviceGetUtilizationRates(h).gpu)
    except Exception:
        return -1.0


def _get_cpu_temp() -> float:
    # psutil — works on Linux; occasionally Windows with proper drivers
    try:
        temps = psutil.sensors_temperatures()
        for name in ["coretemp", "k10temp", "cpu_thermal", "acpitz",
                     "cpu-thermal", "zenpower", "it8688"]:
            if name in temps and temps[name]:
                return temps[name][0].current
        for entries in temps.values():
            if entries:
                return entries[0].current
    except Exception:
        pass

    # Windows: wmi module (pure Python COM, zero subprocess)
    if _OS == "Windows":
        try:
            import wmi  # type: ignore
            w = wmi.WMI(namespace="root/wmi")
            tz = w.MSAcpi_ThermalZoneTemperature()
            if tz:
                return (tz[0].CurrentTemperature / 10.0) - 273.15
        except Exception:
            pass

    return -1.0


def get_system_status() -> dict:
    """Snapshot of current system metrics for the system_status tool."""
    cpu  = psutil.cpu_percent(interval=0.2)
    ram  = psutil.virtual_memory()
    temp = _get_cpu_temp()
    nv   = _nvml_details()
    gpu  = nv["gpu_percent"] if nv["gpu_percent"] is not None else _get_gpu_usage()

    boot_time   = psutil.boot_time()
    uptime_secs = time.time() - boot_time
    uptime_h    = int(uptime_secs // 3600)
    uptime_m    = int((uptime_secs % 3600) // 60)

    cpu_temp = round(temp, 1) if temp > 0 else None
    gpu_temp = round(nv["gpu_temp_c"], 1) if nv["gpu_temp_c"] is not None else None

    return {
        "cpu_percent":   round(cpu, 1),
        "ram_percent":   round(ram.percent, 1),
        "ram_used_gb":   round(ram.used   / 1024 ** 3, 1),
        "ram_total_gb":  round(ram.total  / 1024 ** 3, 1),
        "cpu_temp_c":    cpu_temp,
        "gpu_temp_c":    gpu_temp,
        "temp_c":        cpu_temp if cpu_temp is not None else gpu_temp,
        "temp_source":   "CPU" if cpu_temp is not None else ("GPU" if gpu_temp is not None else ""),
        "gpu_percent":   round(gpu, 1) if gpu is not None and gpu >= 0 else None,
        "vram_used_mb":  nv["vram_used_mb"],
        "vram_total_mb": nv["vram_total_mb"],
        "uptime":        f"{uptime_h}h {uptime_m}m",
        "process_count": len(psutil.pids()),
    }


def get_hud_telemetry() -> dict:
    """Fast non-blocking snapshot for mobile HUD streaming (caches GPU/temp for 5s)."""
    global _hud_cache, _hud_slow_at
    cpu = psutil.cpu_percent(interval=None)
    ram = psutil.virtual_memory()

    now = time.monotonic()
    if not _hud_cache or (now - _hud_slow_at) >= 5.0:
        _hud_slow_at = now
        cpu_temp_raw = _get_cpu_temp()
        nv = _nvml_details()
        gpu_val = nv["gpu_percent"] if nv["gpu_percent"] is not None else _get_gpu_usage()
        cpu_temp = round(cpu_temp_raw, 1) if cpu_temp_raw > 0 else None
        gpu_temp = round(nv["gpu_temp_c"], 1) if nv["gpu_temp_c"] is not None else None
        _hud_cache = {
            "gpu_percent":   round(gpu_val, 1) if gpu_val is not None and gpu_val >= 0 else None,
            "cpu_temp_c":    cpu_temp,
            "gpu_temp_c":    gpu_temp,
            "temp_c":        cpu_temp if cpu_temp is not None else gpu_temp,
            "temp_source":   "CPU" if cpu_temp is not None else ("GPU" if gpu_temp is not None else ""),
            "vram_used_mb":  nv["vram_used_mb"],
            "vram_total_mb": nv["vram_total_mb"],
        }

    return {
        "cpu_percent": round(cpu, 1),
        "ram_percent": round(ram.percent, 1),
        "ram_used_gb": round(ram.used / 1024 ** 3, 1),
        "ram_total_gb": round(ram.total / 1024 ** 3, 1),
        **_hud_cache,
    }


class SystemMonitor:
    """
    Stateful monitor — cooldown state persists across session reconnections.
    Call check() periodically; returns a [SYSTEM_ALERT] string or None.
    """

    def __init__(self, thresholds: dict | None = None):
        self.thresholds   = {**DEFAULT_THRESHOLDS, **(thresholds or {})}
        self._last_alert: dict[str, float] = {}
        self._cpu_streak  = 0

    def _can_alert(self, key: str) -> bool:
        return (time.monotonic() - self._last_alert.get(key, 0)) > _COOLDOWN

    def _record(self, key: str):
        self._last_alert[key] = time.monotonic()

    def check(self) -> str | None:
        try:
            cpu  = psutil.cpu_percent(interval=None)
            ram  = psutil.virtual_memory().percent
            temp = _get_cpu_temp()
            gpu  = _get_gpu_usage()
        except Exception:
            return None

        alerts: list[str] = []

        if cpu >= self.thresholds["cpu"]:
            self._cpu_streak += 1
            if self._cpu_streak >= _CPU_STREAK and self._can_alert("cpu"):
                alerts.append(
                    f"[SYSTEM_ALERT] CPU usage has been critically high ({cpu:.0f}%) "
                    "for several seconds. Warn the user in their language and suggest "
                    "closing heavy applications."
                )
                self._record("cpu")
                self._cpu_streak = 0
        else:
            self._cpu_streak = 0

        if ram >= self.thresholds["ram"] and self._can_alert("ram"):
            alerts.append(
                f"[SYSTEM_ALERT] RAM is at {ram:.0f}% — nearly exhausted. "
                "Warn the user in their language and suggest freeing memory."
            )
            self._record("ram")

        if temp > 0 and temp >= self.thresholds["temp"] and self._can_alert("temp"):
            alerts.append(
                f"[SYSTEM_ALERT] CPU temperature is {temp:.0f}°C — above the safe limit. "
                "Warn the user in their language and advise reducing system load "
                "or checking cooling."
            )
            self._record("temp")

        if gpu >= 0 and gpu >= self.thresholds["gpu"] and self._can_alert("gpu"):
            alerts.append(
                f"[SYSTEM_ALERT] GPU load is at {gpu:.0f}%. "
                "Briefly inform the user in their language."
            )
            self._record("gpu")

        return " ".join(alerts) if alerts else None
