"""Motor de áudio em tempo real.

    microfone ──► [efeitos de voz] ──┐
                                     ├──► CABLE Input  (o Discord escuta 'CABLE Output')
    sons do deck ──────────────────┬─┘
                                   └────► seu fone (monitor, só os sons)

Três streams WASAPI independentes; o microfone passa por um buffer circular
que compensa a pequena diferença de relógio entre os dispositivos.
"""
from __future__ import annotations

import threading
import time

import numpy as np
import sounddevice as sd

from config import config

SR = 48000
BLOCK = 480  # 10 ms


def _wasapi_index() -> int:
    for i, a in enumerate(sd.query_hostapis()):
        if "WASAPI" in a["name"]:
            return i
    raise RuntimeError("WASAPI não encontrado")


def _find(kind: str, name: str) -> int:
    api = _wasapi_index()
    key = "max_output_channels" if kind == "out" else "max_input_channels"
    if name:
        cands = [(i, d) for i, d in enumerate(sd.query_devices()) if d["hostapi"] == api and d[key] > 0
                 and name.lower() in d["name"].lower() and "16ch" not in d["name"]]
        if cands:
            return cands[0][0]
        raise RuntimeError(f"dispositivo '{name}' não encontrado")
    default = sd.query_hostapis(api)["default_output_device" if kind == "out" else "default_input_device"]
    if default < 0:
        raise RuntimeError("sem dispositivo padrão")
    return default


class Ring:
    """Buffer circular mono com correção de deriva."""

    def __init__(self, size: int = SR) -> None:
        self.buf = np.zeros(size, np.float32)
        self.size = size
        self.w = 0
        self.r = 0
        self.lock = threading.Lock()

    def fill(self) -> int:
        return (self.w - self.r) % self.size

    def write(self, x: np.ndarray) -> None:
        with self.lock:
            n = len(x)
            end = self.w + n
            if end <= self.size:
                self.buf[self.w:end] = x
            else:
                k = self.size - self.w
                self.buf[self.w:] = x[:k]
                self.buf[: n - k] = x[k:]
            self.w = end % self.size

    def read(self, n: int, target: int, high: int) -> np.ndarray:
        with self.lock:
            f = self.fill()
            if f > high:                      # acumulou atraso: pula para o alvo
                self.r = (self.w - target) % self.size
                f = target
            out = np.zeros(n, np.float32)
            m = min(n, f)
            if m:
                end = self.r + m
                if end <= self.size:
                    out[:m] = self.buf[self.r:end]
                else:
                    k = self.size - self.r
                    out[:k] = self.buf[self.r:]
                    out[k:m] = self.buf[: m - k]
                self.r = end % self.size
            return out


class Voice:
    __slots__ = ("id", "data", "gain", "pos")

    def __init__(self, sid: str, data: np.ndarray, gain: float) -> None:
        self.id, self.data, self.gain = sid, data, gain
        self.pos = {"cable": 0, "mon": 0}


class Engine:
    def __init__(self) -> None:
        self.ok = False
        self.status = "parado"
        self.devices: dict[str, str] = {}
        self.voices: list[Voice] = []
        self._vlock = threading.Lock()
        self.ring = Ring()
        self._streams: dict[str, sd.Stream] = {}
        self.levels = {"cable": 0.0, "mon": 0.0, "voice": 0.0}
        self.voice_fx = None  # função(bloco mono) -> bloco mono (efeitos de voz)
        self.mon_ring = Ring()  # voz processada para o 'me ouvir'
        self.voice_hist = None  # recorder.History: últimos segundos da sua voz (para gravar)
        self._stop = threading.Event()

    # ------------------------------------------------------------ controle
    def start(self) -> None:
        threading.Thread(target=self._watchdog, name="engine-watchdog", daemon=True).start()

    def play(self, sid: str, data: np.ndarray, gain: float) -> bool:
        """Toca o som; se já estiver tocando, para (botão liga/desliga). Retorna True se começou."""
        with self._vlock:
            playing = [v for v in self.voices if v.id == sid]
            if playing:
                self.voices = [v for v in self.voices if v.id != sid]
                return False
            self.voices = self.voices + [Voice(sid, data, gain)]
            return True

    def stop_all(self) -> None:
        with self._vlock:
            self.voices = []

    def progress(self) -> dict[str, float]:
        out = {}
        for v in self.voices:
            p = max(v.pos["mon"], v.pos["cable"])
            out[v.id] = round(min(1.0, p / max(1, len(v.data))), 3)
        return out

    # ------------------------------------------------------------ streams
    def _open(self) -> None:
        self._close()
        sd._terminate(); sd._initialize()  # relê a lista de dispositivos (fones trocados etc.)
        ec = config["engine"]
        ext = sd.WasapiSettings(auto_convert=True)
        mic = _find("in", ec["mic_device"])
        cable = _find("out", ec["cable_device"])
        mon = _find("out", ec["monitor_device"])
        if "cable" in sd.query_devices(mic)["name"].lower():
            # capturar do próprio cabo criaria um eco infinito (microfoniada)
            raise RuntimeError("o microfone do motor aponta para o CABLE; defina engine.mic_device no config.json")
        self.devices = {
            "mic": sd.query_devices(mic)["name"],
            "cable": sd.query_devices(cable)["name"],
            "mon": sd.query_devices(mon)["name"],
        }
        self.ring = Ring()
        self._streams["mic"] = sd.InputStream(
            device=mic, samplerate=SR, channels=1, blocksize=BLOCK, dtype="float32",
            latency="low", extra_settings=ext, callback=self._on_mic)
        self._streams["cable"] = sd.OutputStream(
            device=cable, samplerate=SR, channels=2, blocksize=BLOCK, dtype="float32",
            latency="low", extra_settings=ext, callback=self._on_cable)
        if mon != cable:
            self._streams["mon"] = sd.OutputStream(
                device=mon, samplerate=SR, channels=2, blocksize=BLOCK, dtype="float32",
                latency="low", extra_settings=ext, callback=self._on_mon)
        for s in self._streams.values():
            s.start()
        self.ok = True
        self.status = "ok"
        print(f"  [motor] mic: {self.devices['mic']}  →  {self.devices['cable']}   | fone: {self.devices['mon']}")

    def _close(self) -> None:
        for s in self._streams.values():
            try:
                s.abort(); s.close()
            except Exception:
                pass
        self._streams = {}
        self.ok = False

    def _watchdog(self) -> None:
        while not self._stop.is_set():
            if not self.ok or any(not s.active for s in self._streams.values()):
                try:
                    self._open()
                except Exception as e:
                    self.ok = False
                    self.status = f"erro: {e}"
                    print("  [motor]", self.status)
                    self._close()
                    time.sleep(5)
                    continue
            time.sleep(2)

    # ------------------------------------------------------------ callbacks (thread de áudio)
    def _on_mic(self, indata, frames, t, status) -> None:
        self.ring.write(indata[:, 0])

    def _mix(self, out: np.ndarray, sink: str, frames: int) -> None:
        voices = self.voices
        for v in voices:
            p = v.pos[sink]
            n = min(frames, len(v.data) - p)
            if n > 0:
                out[:n] += v.data[p:p + n] * v.gain
                v.pos[sink] = p + n
        # remove vozes que terminaram em todas as saídas ativas
        sinks = ["cable"] + (["mon"] if "mon" in self._streams else [])
        if any(all(v.pos[s] >= len(v.data) for s in sinks) for v in voices):
            with self._vlock:
                self.voices = [v for v in self.voices if not all(v.pos[s] >= len(v.data) for s in sinks)]

    @staticmethod
    def _limit(x: np.ndarray) -> np.ndarray:
        peak = np.max(np.abs(x)) if x.size else 0.0
        if peak > 0.95:
            np.tanh(x, out=x)  # saturação suave em vez de estalo
        return x

    def _on_cable(self, outdata, frames, t, status) -> None:
        sb = config["soundboard"]
        mic = self.ring.read(frames, target=BLOCK * 2, high=BLOCK * 8)
        fx = self.voice_fx
        if fx is not None:
            try:
                mic = fx(mic)
            except Exception:
                pass
        mic *= config["engine"]["mic_gain"]
        self.levels["voice"] = float(np.max(np.abs(mic))) if frames else 0.0
        if self.voice_hist is not None:
            self.voice_hist.write(mic)
        if config["engine"].get("monitor_voice") and "mon" in self._streams:
            self.mon_ring.write(mic)
        out = np.repeat(mic[:, None], 2, axis=1)
        snd = np.zeros((frames, 2), np.float32)
        self._mix(snd, "cable", frames)
        out += snd * sb["gain_cable"]
        self._limit(out)
        outdata[:] = out
        self.levels["cable"] = float(np.max(np.abs(out))) if frames else 0.0

    def _on_mon(self, outdata, frames, t, status) -> None:
        snd = np.zeros((frames, 2), np.float32)
        self._mix(snd, "mon", frames)
        if config["engine"].get("monitor_voice"):
            v = self.mon_ring.read(frames, target=BLOCK * 2, high=BLOCK * 8)
            snd += v[:, None] * config["engine"].get("monitor_voice_gain", 0.7)
        snd *= config["soundboard"]["gain_monitor"]
        self._limit(snd)
        outdata[:] = snd
        self.levels["mon"] = float(np.max(np.abs(snd))) if frames else 0.0
