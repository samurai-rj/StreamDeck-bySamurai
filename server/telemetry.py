"""Telemetria do PC: CPU, RAM, rede (psutil), GPU NVIDIA (NVML),
temperatura/clock da CPU (LibreHardwareMonitor, opcional) e FPS (PresentMon, opcional).
"""
from __future__ import annotations

import json
import re
import time
import urllib.request
from collections import deque

import psutil

from fps import FpsMonitor

HISTORY = 120  # amostras (1/s) = 2 minutos


class Gpu:
    def __init__(self) -> None:
        self.ok = False
        try:
            import pynvml as n
            n.nvmlInit()
            self.n = n
            self.h = n.nvmlDeviceGetHandleByIndex(0)
            name = n.nvmlDeviceGetName(self.h)
            self.name = name.decode() if isinstance(name, bytes) else name
            self.name = self.name.replace("NVIDIA ", "").replace("GeForce ", "")
            try:
                self.limit = n.nvmlDeviceGetEnforcedPowerLimit(self.h) / 1000
            except Exception:
                self.limit = None
            self.ok = True
        except Exception as e:
            print("  [gpu] NVML indisponível:", e)

    def read(self) -> dict | None:
        if not self.ok:
            return None
        n, h = self.n, self.h

        def safe(fn, default=None):
            try:
                return fn()
            except Exception:
                return default

        mem = safe(lambda: n.nvmlDeviceGetMemoryInfo(h))
        return {
            "name": self.name,
            "load": safe(lambda: n.nvmlDeviceGetUtilizationRates(h).gpu, 0),
            "temp": safe(lambda: n.nvmlDeviceGetTemperature(h, 0)),
            "vram": round(mem.used / 2**30, 2) if mem else None,
            "vram_total": round(mem.total / 2**30, 1) if mem else None,
            "power": safe(lambda: round(n.nvmlDeviceGetPowerUsage(h) / 1000)),
            "power_limit": round(self.limit) if self.limit else None,
            "clock": safe(lambda: n.nvmlDeviceGetClockInfo(h, 0)),
            "fan": safe(lambda: n.nvmlDeviceGetFanSpeed(h)),
        }


class Lhm:
    """Lê o servidor web do LibreHardwareMonitor (Opções → Remote Web Server)."""
    URL = "http://127.0.0.1:8085/data.json"

    def __init__(self) -> None:
        self.ok = False
        self._next_try = 0.0

    @staticmethod
    def _num(v: str):
        m = re.search(r"-?\d+(?:[.,]\d+)?", v or "")
        return float(m.group().replace(",", ".")) if m else None

    def read(self) -> dict | None:
        if not self.ok and time.monotonic() < self._next_try:
            return None
        try:
            with urllib.request.urlopen(self.URL, timeout=0.4) as r:
                tree = json.load(r)
            self.ok = True
        except Exception:
            self.ok = False
            self._next_try = time.monotonic() + 10
            return None

        out: dict = {}
        # acha o nó de hardware da CPU (ícone cpu.png ou nome AMD/Intel)
        def walk(node, cpu=False):
            text = node.get("Text", "")
            img = node.get("ImageURL", "")
            is_cpu = cpu or "cpu" in img.lower() or bool(re.search(r"ryzen|intel|amd ", text, re.I))
            val = node.get("Value", "")
            if is_cpu and val:
                t = text.lower()
                if "°c" in val.lower() or "c" == val.strip()[-1:].lower():
                    temp = self._num(val)
                    if temp is not None and ("tctl" in t or "tdie" in t or "package" in t):
                        out.setdefault("cpu_temp", temp)
                    elif temp is not None and t.startswith("core") and "cpu_temp_core" not in out:
                        out["cpu_temp_core"] = temp
                elif "mhz" in val.lower() and re.match(r"core #\d+", t):
                    c = self._num(val)
                    if c:
                        out["cpu_clock"] = max(out.get("cpu_clock", 0), c)
                elif val.lower().endswith(" w") and "package" in t:
                    out.setdefault("cpu_power", self._num(val))
            for ch in node.get("Children", []):
                walk(ch, is_cpu and not ("gpu" in img.lower()))

        walk(tree)
        if "cpu_temp" not in out and "cpu_temp_core" in out:
            out["cpu_temp"] = out["cpu_temp_core"]
        out.pop("cpu_temp_core", None)
        return out


class Telemetry:
    def __init__(self) -> None:
        psutil.cpu_percent(None)
        self.gpu = Gpu()
        self.lhm = Lhm()
        self.fps = FpsMonitor()
        self.fps.start()
        self._net = psutil.net_io_counters()
        self._net_t = time.monotonic()
        try:
            import platform, winreg
            k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0")
            self.cpu_name = winreg.QueryValueEx(k, "ProcessorNameString")[0].strip()
            self.cpu_name = re.sub(r"\s+\d+-Core Processor|\(R\)|\(TM\)|AMD |Intel ", "", self.cpu_name).strip()
        except Exception:
            self.cpu_name = "CPU"
        self.history: deque = deque(maxlen=HISTORY)

    def sample(self) -> dict:
        now = time.monotonic()
        net = psutil.net_io_counters()
        dt = max(0.001, now - self._net_t)
        down = (net.bytes_recv - self._net.bytes_recv) / dt
        up = (net.bytes_sent - self._net.bytes_sent) / dt
        self._net, self._net_t = net, now
        mem = psutil.virtual_memory()
        cores = psutil.cpu_percent(None, percpu=True)
        cpu = round(sum(cores) / len(cores), 1) if cores else 0.0

        s = {
            "cpu": cpu,
            "cpu_name": self.cpu_name,
            "cores": [round(c) for c in cores],
            "ram": round(mem.percent, 1),
            "ram_used": round(mem.used / 2**30, 1),
            "ram_total": round(mem.total / 2**30, 1),
            "down": int(down),
            "up": int(up),
            "gpu": self.gpu.read(),
            "lhm": self.lhm.ok,
        }
        l = self.lhm.read()
        if l:
            s.update(l)
        if "cpu_clock" not in s:
            f = psutil.cpu_freq()
            s["cpu_clock"] = round(f.current) if f else None
            s["cpu_clock_est"] = True
        s["fps"] = self.fps.read()
        self.history.append(self._compact(s))
        return s

    @staticmethod
    def _compact(s: dict) -> dict:
        g = s.get("gpu") or {}
        f = s.get("fps") or {}
        return {
            "cpu": s["cpu"], "ct": s.get("cpu_temp"),
            "gpu": g.get("load"), "gt": g.get("temp"),
            "ram": s["ram"], "fps": f.get("fps"),
            "down": s["down"], "up": s["up"],
        }
