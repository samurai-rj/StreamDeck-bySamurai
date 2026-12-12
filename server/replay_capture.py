"""Processo separado: grava sem parar o que sai no alto-falante padrão (loopback WASAPI)
e guarda só os últimos 62 s na memória. O servidor pede um trecho pelo stdin:

    dump <segundos> <caminho.wav>   ->  'ok <segundos_reais>' | 'err <motivo>'

Isolado em outro processo para que a biblioteca de captura (que usa COM do seu jeito)
nunca derrube o Stream Deck. Sai sozinho quando o servidor fecha (stdin acaba).
"""
from __future__ import annotations

import os
import sys
import threading
import time
import warnings

import numpy as np
import soundfile as sf

warnings.filterwarnings("ignore")  # 'data discontinuity' do soundcard
import soundcard as sc  # noqa: E402

SR = 48000
SECS = 62
CHUNK = 2400  # 50 ms

buf = np.zeros((SR * SECS, 2), np.int16)
w = 0                 # posição de escrita
filled = 0            # quantas amostras válidas existem
last_write = time.monotonic()
lock = threading.Lock()


def put(x: np.ndarray) -> None:
    global w, filled, last_write
    x = np.clip(x * 32767, -32768, 32767).astype(np.int16)
    with lock:
        n = len(x)
        if n >= len(buf):
            x, n = x[-len(buf):], len(buf)
        end = w + n
        if end <= len(buf):
            buf[w:end] = x
        else:
            k = len(buf) - w
            buf[w:] = x[:k]
            buf[: n - k] = x[k:]
        w = end % len(buf)
        filled = min(len(buf), filled + n)
        last_write = time.monotonic()


def fill_silence_until_now() -> None:
    """Sem nada tocando o Windows não entrega dados: completa o 'buraco' com silêncio."""
    gap = time.monotonic() - last_write
    if gap > 0.15:
        put(np.zeros((int(gap * SR), 2), np.float32))


def capture() -> None:
    while True:
        try:
            spk = sc.default_speaker()
            mic = sc.get_microphone(spk.id, include_loopback=True)
            with mic.recorder(samplerate=SR, channels=2, blocksize=960) as rec:
                checked = time.monotonic()
                while True:
                    t0 = time.monotonic()
                    x = rec.record(numframes=CHUNK)
                    took = time.monotonic() - t0
                    if took > CHUNK / SR + 0.25:  # ficou bloqueado em silêncio: insere o silêncio antes
                        put(np.zeros((int((took - CHUNK / SR) * SR), 2), np.float32))
                    if len(x):
                        put(x[:, :2] if x.shape[1] >= 2 else np.repeat(x, 2, axis=1))
                    if time.monotonic() - checked > 3:  # trocou o fone/caixa padrão? reabre
                        checked = time.monotonic()
                        if sc.default_speaker().id != spk.id:
                            break
        except Exception as e:
            print(f"err captura: {e}", file=sys.stderr, flush=True)
            time.sleep(2)


def dump(secs: float, path: str) -> float:
    fill_silence_until_now()
    with lock:
        n = min(filled, int(secs * SR))
        idx = (w - n + np.arange(n)) % len(buf)
        data = buf[idx]
    sf.write(path, data, SR, subtype="PCM_16")
    return n / SR


def main() -> None:
    threading.Thread(target=capture, daemon=True).start()
    for line in sys.stdin:  # acaba quando o servidor fecha
        parts = line.strip().split(" ", 2)
        try:
            if parts[0] == "dump":
                got = dump(float(parts[1]), parts[2])
                print(f"ok {got:.2f}", flush=True)
            elif parts[0] == "ping":
                print(f"ok {filled / SR:.2f}", flush=True)
        except Exception as e:
            print(f"err {e}", flush=True)
    os._exit(0)


if __name__ == "__main__":
    main()
