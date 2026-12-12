"""Biblioteca de sons: pasta C:\\StreamDeck\\sounds vigiada + metadados no config."""
from __future__ import annotations

import hashlib
import re
import shutil
import threading
import time
from pathlib import Path

import numpy as np
import soundfile as sf

from config import config
from engine import SR

DIR = Path(__file__).resolve().parent.parent / "sounds"
TRASH = DIR / "_removidos"
EXTS = {".wav", ".mp3", ".ogg", ".flac", ".opus", ".aiff", ".aif"}
MAX_SECONDS = 90
COLORS = ["#ff4d1a", "#ffb020", "#c6f432", "#3ddc84", "#28d7e6", "#4d8dff", "#a874ff", "#ff5fa2"]


def nice_name(fname: str) -> str:
    stem = Path(fname).stem
    stem = re.sub(r"[_\-]+", " ", stem)
    stem = re.sub(r"\s+", " ", stem).strip()
    return stem[:28] or "Som"


def safe_filename(name: str) -> str:
    name = Path(name).name
    stem, ext = Path(name).stem, Path(name).suffix.lower()
    stem = re.sub(r"[^\w\- .()À-ÿ]", "", stem).strip(" .") or "som"
    return f"{stem[:60]}{ext}"


def load_audio(path: Path) -> np.ndarray:
    data, sr = sf.read(str(path), dtype="float32", always_2d=True, frames=MAX_SECONDS * 192000)
    if data.shape[1] == 1:
        data = np.repeat(data, 2, axis=1)
    elif data.shape[1] > 2:
        data = data[:, :2]
    data = data[: MAX_SECONDS * sr]
    if sr != SR and len(data):
        n = int(round(len(data) * SR / sr))
        x_old = np.linspace(0, 1, len(data), endpoint=False)
        x_new = np.linspace(0, 1, n, endpoint=False)
        data = np.stack([np.interp(x_new, x_old, data[:, c]) for c in range(2)], axis=1).astype(np.float32)
    # micro fade nas pontas para não estalar
    f = min(64, len(data) // 2)
    if f:
        ramp = np.linspace(0, 1, f, dtype=np.float32)[:, None]
        data[:f] *= ramp
        data[-f:] *= ramp[::-1]
    return np.ascontiguousarray(data)


class Library:
    def __init__(self, on_change) -> None:
        DIR.mkdir(exist_ok=True)
        self.audio: dict[str, np.ndarray] = {}
        self._mtimes: dict[str, float] = {}
        self._lock = threading.Lock()
        self.on_change = on_change

    @property
    def sb(self) -> dict:
        return config["soundboard"]

    def start(self) -> None:
        self.scan()
        threading.Thread(target=self._watch, name="sounds-watch", daemon=True).start()

    def _watch(self) -> None:
        while True:
            time.sleep(3)
            try:
                if self.scan():
                    self.on_change()
            except Exception as e:
                print("  [sons] erro ao vigiar pasta:", e)

    def scan(self) -> bool:
        files = {p.name: p.stat().st_mtime for p in DIR.iterdir() if p.is_file() and p.suffix.lower() in EXTS}
        changed = False
        for name, mt in files.items():
            if self._mtimes.get(name) != mt:
                try:
                    data = load_audio(DIR / name)
                except Exception as e:
                    print(f"  [sons] não consegui abrir {name}: {e}")
                    self._mtimes[name] = mt
                    continue
                with self._lock:
                    self.audio[name] = data
                self._mtimes[name] = mt
                self._ensure_meta(name)
                changed = True
        for name in list(self.audio):
            if name not in files:
                with self._lock:
                    self.audio.pop(name, None)
                self._mtimes.pop(name, None)
                changed = True
        if changed:
            order = [n for n in self.sb["order"] if n in self.audio]
            order += sorted(n for n in self.audio if n not in order)
            self.sb["order"] = order
            config.save()
        return changed

    def _ensure_meta(self, name: str) -> None:
        pads = self.sb["pads"]
        if name not in pads:
            h = int(hashlib.md5(name.encode()).hexdigest(), 16)
            pads[name] = {"name": nice_name(name), "color": COLORS[h % len(COLORS)], "gain": 1.0}

    # ------------------------------------------------------------ API
    def pads(self) -> list[dict]:
        out = []
        for name in self.sb["order"]:
            data = self.audio.get(name)
            if data is None:
                continue
            m = self.sb["pads"].get(name, {})
            out.append({
                "id": name,
                "name": m.get("name", nice_name(name)),
                "color": m.get("color", COLORS[0]),
                "gain": m.get("gain", 1.0),
                "dur": round(len(data) / SR, 1),
            })
        return out

    def get(self, name: str):
        data = self.audio.get(name)
        if data is None:
            return None, 1.0
        return data, float(self.sb["pads"].get(name, {}).get("gain", 1.0))

    def update(self, sound_id: str, /, **fields) -> None:
        # (o '/' deixa passar name=... como campo sem colidir com o id do arquivo)
        if sound_id not in self.audio:
            return
        m = self.sb["pads"].setdefault(sound_id, {})
        if "name" in fields:
            m["name"] = str(fields["name"]).strip()[:28] or nice_name(sound_id)
        if "color" in fields and re.fullmatch(r"#[0-9a-fA-F]{6}", str(fields["color"])):
            m["color"] = fields["color"]
        if "gain" in fields:
            m["gain"] = max(0.0, min(2.0, float(fields["gain"])))
        config.save()

    def move(self, name: str, index: int) -> None:
        order = self.sb["order"]
        if name in order:
            order.remove(name)
            order.insert(max(0, min(len(order), int(index))), name)
            config.save()

    def remove(self, name: str) -> None:
        """Não apaga: move para sounds\\_removidos (dá para recuperar)."""
        src = DIR / Path(name).name
        if src.exists():
            TRASH.mkdir(exist_ok=True)
            dst = TRASH / src.name
            if dst.exists():
                dst = TRASH / f"{src.stem}_{int(time.time())}{src.suffix}"
            shutil.move(str(src), str(dst))
        self.scan()

    def save_upload(self, filename: str, data: bytes) -> str:
        name = safe_filename(filename)
        if Path(name).suffix.lower() not in EXTS:
            raise ValueError("formato não suportado (use mp3, wav, ogg, flac ou opus)")
        dst = DIR / name
        i = 2
        while dst.exists():
            dst = DIR / f"{Path(name).stem} ({i}){Path(name).suffix}"
            i += 1
        dst.write_bytes(data)
        try:
            load_audio(dst)
        except Exception as e:
            dst.unlink(missing_ok=True)
            raise ValueError(f"arquivo de áudio inválido: {e}")
        self.scan()
        return dst.name
