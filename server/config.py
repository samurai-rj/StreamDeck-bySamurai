"""Configuração persistente em C:\\StreamDeck\\config.json (salva com atraso para não martelar o disco)."""
from __future__ import annotations

import json
import threading
from pathlib import Path

PATH = Path(__file__).resolve().parent.parent / "config.json"

DEFAULTS = {
    "mixer": {
        "pinned": [],          # [{key, name, path}] canais fixos, nesta ordem
    },
    "soundboard": {
        "gain_cable": 0.8,     # volume dos sons para o Discord
        "gain_monitor": 0.6,   # volume dos sons no seu fone
        "pads": {},            # arquivo -> {name, color, gain}
        "order": [],
    },
    "engine": {
        "mic_gain": 1.0,
        "monitor_voice": False,      # ouvir a própria voz (com efeito) no fone
        "monitor_voice_gain": 0.7,
        "blast_intensity": 0.7,
        "cable_device": "CABLE Input",
        "monitor_device": "",  # vazio = saída padrão do Windows
        "mic_device": "",      # vazio = microfone padrão do Windows
        "mode_tune": {},       # ajuste de cada efeito de voz (0..1)
    },
}


class Config:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._timer: threading.Timer | None = None
        try:
            data = json.loads(PATH.read_text(encoding="utf-8"))
        except Exception:
            data = {}
        self.data = self._merge(DEFAULTS, data)

    def _merge(self, base: dict, over: dict) -> dict:
        out = {}
        for k, v in base.items():
            if isinstance(v, dict) and isinstance(over.get(k), dict) and k not in ("pads",):
                out[k] = self._merge(v, over[k])
            else:
                out[k] = over.get(k, json.loads(json.dumps(v)))
        for k, v in over.items():
            out.setdefault(k, v)
        return out

    def __getitem__(self, k):
        return self.data[k]

    def save(self, delay: float = 1.0) -> None:
        with self._lock:
            if self._timer:
                self._timer.cancel()
            self._timer = threading.Timer(delay, self._write)
            self._timer.daemon = True
            self._timer.start()

    def _write(self) -> None:
        with self._lock:
            tmp = PATH.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(PATH)


config = Config()
