"""Gravar sons para virar pad.

Três fontes, todas viram um RASCUNHO (wav em recordings\\rascunhos) que o celular corta e salva:
  • replay do PC  — os últimos N s do que tocou no alto-falante (jogo, Discord…) + a sua voz
  • meu mic (PC)  — a sua voz como os outros ouvem (com o efeito atual), entre GRAVAR e PARAR
  • celular       — o microfone do próprio celular (o navegador manda um wav)
"""
from __future__ import annotations

import io
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

import numpy as np
import soundfile as sf

from engine import SR
from sounds import DIR as SOUNDS_DIR, MAX_SECONDS, load_audio, safe_filename

ROOT = Path(__file__).resolve().parent.parent
DRAFTS = ROOT / "recordings" / "rascunhos"
CREATE_NO_WINDOW = 0x08000000


class History:
    """Últimos N segundos de um sinal mono (escrito pela thread de áudio)."""

    def __init__(self, seconds: int = MAX_SECONDS + 5) -> None:
        self.buf = np.zeros(SR * seconds, np.float32)
        self.w = 0
        self.total = 0  # amostras escritas desde o início (marca de tempo)
        self.lock = threading.Lock()

    def write(self, x: np.ndarray) -> None:
        n = len(x)
        with self.lock:
            end = self.w + n
            if end <= len(self.buf):
                self.buf[self.w:end] = x
            else:
                k = len(self.buf) - self.w
                self.buf[self.w:] = x[:k]
                self.buf[: n - k] = x[k:]
            self.w = end % len(self.buf)
            self.total += n

    def since(self, mark: int) -> np.ndarray:
        """Tudo o que foi escrito depois da marca (no máximo MAX_SECONDS)."""
        with self.lock:
            n = max(0, min(self.total - mark, self.total, len(self.buf), MAX_SECONDS * SR))
            idx = (self.w - n + np.arange(n)) % len(self.buf)
            return self.buf[idx].copy()


class Replay:
    """Cuida do processo replay_capture.py (religa se morrer)."""

    def __init__(self) -> None:
        self.proc: subprocess.Popen | None = None
        self.lock = threading.Lock()

    def ensure(self) -> None:
        if self.proc and self.proc.poll() is None:
            return
        self.proc = subprocess.Popen(
            [sys.executable, "-u", str(Path(__file__).with_name("replay_capture.py"))],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, encoding="utf-8", creationflags=CREATE_NO_WINDOW,
        )

    def start(self) -> None:
        def keep():
            while True:
                try:
                    with self.lock:
                        self.ensure()
                except Exception as e:
                    print("  [replay] não consegui iniciar:", e)
                time.sleep(5)
        threading.Thread(target=keep, name="replay-keeper", daemon=True).start()

    def _ask(self, line: str) -> str:
        with self.lock:
            self.ensure()
            self.proc.stdin.write(line + "\n")
            self.proc.stdin.flush()
            return self.proc.stdout.readline().strip()

    def dump(self, secs: float, path: Path) -> float:
        r = self._ask(f"dump {secs} {path}")
        if not r.startswith("ok"):
            raise RuntimeError(r or "o gravador de replay não respondeu")
        return float(r.split()[1])

    def buffered(self) -> float:
        try:
            r = self._ask("ping")
            return float(r.split()[1]) if r.startswith("ok") else 0.0
        except Exception:
            return 0.0

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            try:
                self.proc.stdin.close()  # o processo sai sozinho
                self.proc.wait(timeout=2)
            except Exception:
                self.proc.kill()


def peaks(data: np.ndarray, n: int = 480) -> list[float]:
    mono = np.abs(data).max(axis=1) if data.ndim == 2 else np.abs(data)
    if len(mono) == 0:
        return []
    bins = np.array_split(mono, min(n, len(mono)))
    return [round(float(b.max()), 3) for b in bins]


class Recorder:
    def __init__(self, voice_hist: History, library, get_monitor_voice) -> None:
        self.voice = voice_hist
        self.replay = Replay()
        self.library = library
        self.get_monitor_voice = get_monitor_voice
        self.mic_mark: int | None = None
        self.mic_started = 0.0
        DRAFTS.mkdir(parents=True, exist_ok=True)
        for f in DRAFTS.glob("*.wav"):  # rascunhos de ontem pra trás somem
            if time.time() - f.stat().st_mtime > 86400:
                f.unlink(missing_ok=True)

    def start(self) -> None:
        self.replay.start()

    # ------------------------------------------------------------ fontes
    def from_replay(self, secs: float, with_voice: bool) -> dict:
        secs = max(3.0, min(60.0, float(secs)))
        tmp = DRAFTS / f"_lb_{uuid.uuid4().hex[:6]}.wav"
        got = self.replay.dump(secs, tmp)
        mark = self.voice.total
        data, _ = sf.read(str(tmp), dtype="float32", always_2d=True)
        tmp.unlink(missing_ok=True)
        # a sua voz não sai no alto-falante (a menos que 'me ouvir' esteja ligado): mistura aqui
        if with_voice and not self.get_monitor_voice():
            # a mesma janela de tempo do replay: [marca − duração, marca]
            # (a voz continua chegando enquanto o arquivo é lido; o excesso fica de fora)
            v = self.voice.since(mark - len(data))[: len(data)]
            if len(v):
                data[-len(v):] += v[:, None]
        if got < 0.5 or float(np.abs(data).max(initial=0)) < 1e-4:
            raise RuntimeError("nada tocou no PC nesse tempo")
        return self._draft(data, "replay")

    def mic_start(self) -> dict:
        self.mic_mark = self.voice.total
        self.mic_started = time.time()
        return {"recording": True}

    def mic_stop(self) -> dict:
        if self.mic_mark is None:
            raise RuntimeError("não estava gravando")
        v = self.voice.since(self.mic_mark)
        self.mic_mark = None
        if len(v) < SR * 0.3:
            raise RuntimeError("gravação curta demais")
        return self._draft(np.repeat(v[:, None], 2, axis=1), "mic")

    def from_phone(self, wav: bytes) -> dict:
        data, sr = sf.read(io.BytesIO(wav), dtype="float32", always_2d=True)
        tmp = DRAFTS / f"_ph_{uuid.uuid4().hex[:6]}.wav"
        sf.write(str(tmp), data, sr)
        try:
            data = load_audio(tmp)  # vira estéreo 48 kHz
        finally:
            tmp.unlink(missing_ok=True)
        if len(data) < SR * 0.3:
            raise RuntimeError("gravação curta demais")
        return self._draft(data, "celular")

    # ------------------------------------------------------------ rascunhos
    def _draft(self, data: np.ndarray, src: str) -> dict:
        did = time.strftime("%H%M%S") + "_" + uuid.uuid4().hex[:5]
        np.clip(data, -1, 1, out=data)
        sf.write(str(DRAFTS / f"{did}.wav"), data, SR, subtype="PCM_16")
        return {"id": did, "dur": round(len(data) / SR, 3), "peaks": peaks(data), "src": src}

    def draft_path(self, did: str) -> Path:
        p = DRAFTS / f"{Path(did).name}.wav"
        if not p.exists() or p.name.startswith("_"):
            raise FileNotFoundError(did)
        return p

    def discard(self, did: str) -> None:
        self.draft_path(did).unlink(missing_ok=True)

    def save(self, did: str, start: float, end: float, name: str, color: str | None) -> str:
        src = self.draft_path(did)
        data, _ = sf.read(str(src), dtype="float32", always_2d=True)
        a = max(0, int(float(start) * SR))
        b = min(len(data), int(float(end) * SR))
        if b - a < SR * 0.1:
            raise ValueError("trecho curto demais")
        clip = data[a:b].copy()
        peak = float(np.abs(clip).max())
        if peak > 1e-3:
            clip *= 0.89 / peak  # normaliza: todo pad gravado sai com o mesmo volume (−1 dB)
        f = min(int(SR * 0.008), len(clip) // 4)  # 8 ms de fade nas pontas
        ramp = np.linspace(0, 1, f, dtype=np.float32)[:, None]
        clip[:f] *= ramp
        clip[-f:] *= ramp[::-1]
        name = (name or "").strip()[:28] or time.strftime("Gravação %H%M")
        fname = safe_filename(name + ".wav")
        dst = SOUNDS_DIR / fname
        i = 2
        while dst.exists():
            dst = SOUNDS_DIR / f"{Path(fname).stem} ({i}).wav"
            i += 1
        sf.write(str(dst), clip, SR, subtype="PCM_16")
        src.unlink(missing_ok=True)
        self.library.scan()
        fields = {"name": name}
        if color:
            fields["color"] = color
        self.library.update(dst.name, **fields)
        return dst.name
