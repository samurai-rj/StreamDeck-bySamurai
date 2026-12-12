"""FPS do jogo em primeiro plano via PresentMon (Intel, código aberto).

Coloque o executável do PresentMon em C:\\StreamDeck\\tools\\ (qualquer nome
começando com 'PresentMon' e terminando em .exe). Para ler os eventos de quadros
(ETW) sem rodar o deck como administrador, o usuário precisa estar no grupo
'Usuários de log de desempenho' (SID S-1-5-32-559) — vale depois de sair e entrar.
"""
from __future__ import annotations

import csv
import io
import subprocess
import threading
import time
from collections import defaultdict, deque
from pathlib import Path

import psutil
import win32gui
import win32process

TOOLS = Path(__file__).resolve().parent.parent / "tools"
IGNORE = {"dwm.exe", "explorer.exe", "searchhost.exe", "startmenuexperiencehost.exe",
          "shellexperiencehost.exe", "textinputhost.exe", "applicationframehost.exe"}
SESSION = "StreamDeckFPS"


def find_presentmon() -> Path | None:
    if not TOOLS.exists():
        return None
    exes = sorted(TOOLS.glob("PresentMon*.exe"), reverse=True)
    return exes[0] if exes else None


class FpsMonitor:
    def __init__(self) -> None:
        self.status = "missing"  # missing | starting | ok | admin | error
        self.error = ""
        self._frames: dict[int, deque] = defaultdict(lambda: deque(maxlen=2000))
        self._names: dict[int, str] = {}
        self._last: dict[int, float] = {}
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None
        self._pid_cache: dict[int, str] = {}

    def start(self) -> None:
        threading.Thread(target=self._run, name="presentmon", daemon=True).start()

    def stop(self) -> None:
        if self._proc and self._proc.poll() is None:
            self._proc.terminate()

    def _run(self) -> None:
        while True:
            exe = find_presentmon()
            if not exe:
                self.status = "missing"
                time.sleep(10)
                continue
            self.status = "starting"
            try:
                self._proc = subprocess.Popen(
                    [str(exe), "--output_stdout", "--stop_existing_session",
                     "--session_name", SESSION, "--no_console_stats"],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
                self._read(self._proc)
                err = self._proc.stderr.read().decode("utf-8", "replace") if self._proc.stderr else ""
                self._proc.wait()
                low = err.lower()
                # (o 'warning: requires elevated privilege' aparece sempre sem admin e não impede;
                #  o que impede é o 'failed to start trace session: access denied')
                if "access denied" in low or "performance log users" in low:
                    self.status, self.error = "admin", err.strip()[:200]
                    time.sleep(30)
                else:
                    self.status, self.error = "error", err.strip()[:200]
                    time.sleep(5)
            except Exception as e:
                self.status, self.error = "error", str(e)
                time.sleep(10)

    def _read(self, proc: subprocess.Popen) -> None:
        header = None
        idx_app = idx_pid = idx_ft = None
        for raw in io.TextIOWrapper(proc.stdout, encoding="utf-8", errors="replace"):
            row = next(csv.reader([raw]))
            if header is None:
                if "Application" not in row:
                    continue
                header = row
                idx_app = row.index("Application")
                idx_pid = row.index("ProcessID")
                for col in ("MsBetweenPresents", "FrameTime", "msBetweenPresents"):
                    if col in row:
                        idx_ft = row.index(col)
                        break
                if idx_ft is None:
                    self.status, self.error = "error", "coluna de tempo de quadro não encontrada"
                    return
                self.status = "ok"
                continue
            try:
                pid = int(row[idx_pid])
                ft = float(row[idx_ft])
            except (ValueError, IndexError):
                continue
            if ft <= 0 or ft > 1000:
                continue
            now = time.monotonic()
            name = row[idx_app]
            if not name or name.startswith("<"):  # sem admin o PresentMon não sabe o nome: descobre pelo PID
                name = self._pid_name(pid)
            with self._lock:
                self._frames[pid].append(ft)
                self._names[pid] = name
                self._last[pid] = now

    def _pid_name(self, pid: int) -> str:
        cached = self._pid_cache.get(pid)
        if cached is not None:
            return cached
        try:
            name = psutil.Process(pid).name()
        except Exception:
            name = "<unknown>"
        if len(self._pid_cache) > 500:
            self._pid_cache.clear()
        self._pid_cache[pid] = name
        return name

    def _foreground_pid(self) -> int | None:
        try:
            _, pid = win32process.GetWindowThreadProcessId(win32gui.GetForegroundWindow())
            return pid
        except Exception:
            return None

    def read(self) -> dict:
        out = {"status": self.status}
        if self.status != "ok":
            if self.error:
                out["error"] = self.error
            return out
        now = time.monotonic()
        with self._lock:
            live = {p: t for p, t in self._last.items()
                    if now - t < 2.0 and self._names.get(p, "").lower() not in IGNORE}
            for p in [p for p, t in self._last.items() if now - t > 30]:
                self._frames.pop(p, None); self._names.pop(p, None); self._last.pop(p, None)
            if not live:
                return out
            fg = self._foreground_pid()
            if fg in live:
                pid = fg
            else:  # o que mais renderiza
                pid = max(live, key=lambda p: len(self._frames[p]))
            frames = list(self._frames[pid])
            name = self._names.get(pid, "")
        # média do último ~1s de quadros
        acc, n = 0.0, 0
        for ft in reversed(frames):
            acc += ft; n += 1
            if acc >= 1000:
                break
        fps = 1000 * n / acc if acc else 0
        recent = sorted(frames[-1000:], reverse=True)
        k = max(1, len(recent) // 100)
        low1 = 1000 / (sum(recent[:k]) / k) if recent else 0
        out.update({
            "fps": round(fps),
            "low1": round(low1),
            "frametime": round(acc / n, 2) if n else None,
            "app": name.rsplit(".", 1)[0],
            "recent": [round(f, 1) for f in frames[-90:]],
        })
        return out
