"""Efeitos de voz em tempo real (blocos de 10 ms, mono, 48 kHz).

Um "modo de voz" por vez (normal, robô, grave, esquilo, demônio, rádio, eco)
+ ESTOURAR por cima de qualquer modo. Trocas são suavizadas (sem estalo).
"""
from __future__ import annotations

import numpy as np
from scipy.signal import butter, lfilter, lfilter_zi

SR = 48000
MODES = ["normal", "robo", "grave", "esquilo", "demonio", "radio", "eco"]


# ---------------------------------------------------------------- blocos básicos
class Biquad:
    """Filtro com estado (continua entre blocos)."""

    def __init__(self, b, a) -> None:
        self.b, self.a = np.asarray(b, np.float64), np.asarray(a, np.float64)
        self.zi = lfilter_zi(self.b, self.a) * 0.0

    def __call__(self, x: np.ndarray) -> np.ndarray:
        y, self.zi = lfilter(self.b, self.a, x, zi=self.zi)
        return y.astype(np.float32)


def low_shelf(f0: float, gain_db: float, q: float = 0.7):
    A = 10 ** (gain_db / 40)
    w = 2 * np.pi * f0 / SR
    alpha = np.sin(w) / (2 * q)
    c = np.cos(w)
    b0 = A * ((A + 1) - (A - 1) * c + 2 * np.sqrt(A) * alpha)
    b1 = 2 * A * ((A - 1) - (A + 1) * c)
    b2 = A * ((A + 1) - (A - 1) * c - 2 * np.sqrt(A) * alpha)
    a0 = (A + 1) + (A - 1) * c + 2 * np.sqrt(A) * alpha
    a1 = -2 * ((A - 1) + (A + 1) * c)
    a2 = (A + 1) + (A - 1) * c - 2 * np.sqrt(A) * alpha
    return [b0 / a0, b1 / a0, b2 / a0], [1, a1 / a0, a2 / a0]


class Gate:
    """Porta de ruído com piso adaptativo: abre com a voz, fecha no silêncio.
    Evita que os efeitos amplifiquem o chiado do microfone. Também serve de
    detector de fala (o rádio usa para os bipes)."""

    def __init__(self, hold_ms: float = 220, closed_gain: float = 0.06) -> None:
        self.floor = 0.002
        self.open = False
        self.hold = 0
        self.HOLD = int(SR * hold_ms / 1000)
        self.g = closed_gain
        self.closed = closed_gain

    def __call__(self, x: np.ndarray) -> np.ndarray:
        n = len(x)
        r = float(np.sqrt(np.mean(x * x))) if n else 0.0
        # piso de ruído: desce rápido, sobe devagar (fala não 'vira' ruído)
        if r < self.floor:
            self.floor = 0.8 * self.floor + 0.2 * max(r, 1e-5)
        else:
            self.floor *= 1.004
        thr_open = max(self.floor * 3.5, 0.004)
        if r > thr_open:
            self.open, self.hold = True, self.HOLD
        elif self.open:
            if r < thr_open * 0.6:
                self.hold -= n
                if self.hold <= 0:
                    self.open = False
            else:
                self.hold = self.HOLD
        target = 1.0 if self.open else self.closed
        # ataque ~5 ms, soltura ~80 ms
        k = min(1.0, n / (SR * (0.005 if target > self.g else 0.08)))
        start = self.g
        self.g = start + (target - start) * k
        return x * np.linspace(start, self.g, n, dtype=np.float32)


def tone(freq: float, ms: float, amp: float = 0.35) -> np.ndarray:
    n = int(SR * ms / 1000)
    t = np.arange(n) / SR
    env = np.minimum(1, np.minimum(t, ms / 1000 - t) / 0.004)  # 4 ms de rampa
    return (np.sin(2 * np.pi * freq * t) * env * amp).astype(np.float32)


def noise_burst(ms: float, amp: float, rng, decay: bool = True) -> np.ndarray:
    n = int(SR * ms / 1000)
    env = np.linspace(1, 0, n) ** 1.5 if decay else np.ones(n)
    return (rng.normal(0, 1, n) * env * amp).astype(np.float32)


class PitchShifter:
    """Pitch shift por linha de atraso com duas leituras cruzadas (estilo 'harmonizer')."""

    def __init__(self, ratio: float, window: int | None = None) -> None:
        self.ratio = ratio
        # janela maior soa mais liso para baixo; menor soa menos 'eco' para cima
        self.W = window or (2400 if ratio < 1 else 1440)
        self.size = 1 << 14
        self.buf = np.zeros(self.size, np.float32)
        self.w = 0
        self.phase = 0.0

    def __call__(self, x: np.ndarray) -> np.ndarray:
        n = len(x)
        idx = (self.w + np.arange(n)) % self.size
        self.buf[idx] = x
        # atraso de cada leitura varia linearmente; duas leituras defasadas em W/2
        ph = (self.phase + (1.0 - self.ratio) * np.arange(1, n + 1)) % self.W
        self.phase = float(ph[-1])
        out = np.zeros(n, np.float32)
        for off in (0.0, self.W / 2):
            d = (ph + off) % self.W
            pos = (self.w + np.arange(n)) - d - 2
            i0 = np.floor(pos).astype(np.int64)
            frac = (pos - i0).astype(np.float32)
            a = self.buf[i0 % self.size]
            b = self.buf[(i0 + 1) % self.size]
            # janela seno²: a leitura some quando o atraso 'pula'
            win = np.sin(np.pi * d / self.W).astype(np.float32) ** 2
            out += (a + (b - a) * frac) * win
        self.w = (self.w + n) % self.size
        return out


class Echo:
    def __init__(self, delay_ms: float = 260, feedback: float = 0.42, mix: float = 0.55) -> None:
        self.D = int(SR * delay_ms / 1000)
        self.fb, self.mix = feedback, mix
        self.size = 1 << 16
        self.buf = np.zeros(self.size, np.float32)  # guarda a saída 'molhada'
        self.w = 0
        self.tone = Biquad(*butter(1, 3500 / (SR / 2), "low"))  # repetições mais escuras

    def __call__(self, x: np.ndarray) -> np.ndarray:
        n = len(x)
        idx = (self.w + np.arange(n)) % self.size
        delayed = self.buf[(idx - self.D) % self.size]
        wet = self.tone(x + delayed * self.fb)
        self.buf[idx] = wet
        self.w = (self.w + n) % self.size
        return x + delayed * self.mix


class RingMod:
    def __init__(self, freq: float = 62.0) -> None:
        self.f = freq
        self.ph = 0.0

    def __call__(self, x: np.ndarray) -> np.ndarray:
        n = len(x)
        t = self.ph + 2 * np.pi * self.f * np.arange(n) / SR
        self.ph = float((t[-1] + 2 * np.pi * self.f / SR) % (2 * np.pi))
        return x * np.sin(t).astype(np.float32)


# ---------------------------------------------------------------- modos
# Cada modo tem um AJUSTE 0..1 (o 'botão de afinação' da tela). TUNE_DEFAULT = som original.
TUNE_DEFAULT = {"robo": 0.25, "grave": 0.32, "esquilo": 0.63, "demonio": 0.5, "radio": 0.5, "eco": 0.3}


class Mode:
    vad = False  # fala detectada neste bloco (preenchido pela cadeia)

    def tune(self, v: float) -> None:
        pass

    def __call__(self, x):  # pragma: no cover
        return x


class Normal(Mode):
    def __call__(self, x):
        return x


class Robo(Mode):
    def __init__(self):
        self.ring = RingMod(58)
        self.ring2 = RingMod(117)
        self.size, self.buf, self.w = 4096, np.zeros(4096, np.float32), 0
        self.hp = Biquad(*butter(2, 180 / (SR / 2), "high"))

    def tune(self, v):  # METAL: frequência do modulador 30..140 Hz
        self.ring.f = 30 + 110 * v
        self.ring2.f = self.ring.f * 2.02

    def __call__(self, x):
        y = self.ring(x) * 1.3 + self.ring2(x) * 0.5
        # pente metálico curto com realimentação (atraso > 1 bloco, senão leria dado velho)
        n = len(y)
        idx = (self.w + np.arange(n)) % self.size
        d = self.buf[(idx - 600) % self.size]
        y = y + d * 0.55
        self.buf[idx] = y
        self.w = (self.w + n) % self.size
        return np.tanh(self.hp(y) * 1.4)


class Pitch(Mode):
    """GRAVE (−2…−12 semitons, com corpo extra) ou ESQUILO (+3…+12, sem chiado de aliasing)."""

    def __init__(self, up: bool):
        self.up = up
        self.ps = PitchShifter(1.65 if up else 0.74)
        self.shelf = None
        # o esquilo gera agudos ásperos: corta acima de 7 kHz
        self.lp = Biquad(*butter(2, 7000 / (SR / 2), "low")) if up else None

    def semitones(self, v):
        return 3 + 9 * v if self.up else -(2 + 10 * v)

    def tune(self, v):
        st = self.semitones(v)
        self.ps.ratio = 2 ** (st / 12)
        if not self.up:  # quanto mais grave, mais 'peito' (até +7 dB em 150 Hz)
            self.shelf = Biquad(*low_shelf(150, 2 + 5 * v))

    def __call__(self, x):
        y = self.ps(x)
        if self.shelf:
            y = self.shelf(y)
        if self.lp:
            y = self.lp(y)
        return y


class Demonio(Mode):
    def __init__(self):
        self.low = PitchShifter(0.62)
        self.lower = PitchShifter(0.5)
        self.shelf = Biquad(*low_shelf(120, 9))
        self.drive = 2.2

    def tune(self, v):  # ABISMO: quanto mais alto, mais fundo e sujo
        self.low.ratio = 0.75 - 0.25 * v       # 0.75 → 0.50
        self.lower.ratio = self.low.ratio * 0.8
        self.drive = 1.4 + 1.8 * v

    def __call__(self, x):
        y = self.low(x) + 0.6 * self.lower(x) + 0.15 * x
        y = self.shelf(y)
        return np.tanh(y * self.drive) * 0.8


class Radio(Mode):
    """Rádio de polícia: banda estreita, chiado só durante a fala, 'kssht' ao abrir
    e bipe + rabo de chiado ao soltar. Em silêncio o rádio fica mudo."""

    def __init__(self):
        self.bp = Biquad(*butter(2, [380 / (SR / 2), 2900 / (SR / 2)], "band"))
        self.nbp = Biquad(*butter(2, [900 / (SR / 2), 5000 / (SR / 2)], "band"))  # cor do chiado
        self.rng = np.random.default_rng()
        self.was = False
        self.tail = np.zeros(0, np.float32)  # sons agendados (bipes / chiados)
        self.amount = 0.5
        self.lvl = 0.0

    def tune(self, v):  # CHIADO: sujeira, distorção e estática
        self.amount = v

    def _schedule(self, sig: np.ndarray) -> None:
        if len(self.tail) < len(sig):
            self.tail = np.concatenate([self.tail, np.zeros(len(sig) - len(self.tail), np.float32)])
        self.tail[: len(sig)] += sig

    def __call__(self, x):
        n = len(x)
        a = self.amount
        if self.vad and not self.was:      # apertou o botão do rádio
            self._schedule(self.nbp(noise_burst(55, 0.22 + 0.2 * a, self.rng)))
        elif self.was and not self.vad:    # soltou: bipe de 'câmbio' + rabo de chiado
            beep = np.concatenate([tone(1250, 70, 0.22), tone(1650, 80, 0.22)])
            sq = self.nbp(noise_burst(170, 0.16 + 0.2 * a, self.rng))
            self._schedule(np.concatenate([beep, sq]))
        self.was = self.vad

        # nível da transmissão (chiado aparece só com o rádio aberto)
        target = 1.0 if self.vad else 0.0
        start = self.lvl
        self.lvl = start + (target - start) * min(1.0, n / (SR * 0.03))
        env = np.linspace(start, self.lvl, n, dtype=np.float32)

        y = self.bp(x) * (2.0 + 1.5 * a)
        y = np.tanh(y * (1.4 + 2.2 * a))
        bits = 2 ** (12 - 5 * a)                 # 12 → 7 bits: rádio barato
        y = np.round(y * bits) / bits
        hiss = self.nbp(self.rng.normal(0, 0.012 + 0.03 * a, n).astype(np.float32))
        y = (y + hiss) * env

        if len(self.tail):
            k = min(n, len(self.tail))
            y[:k] += self.tail[:k]
            self.tail = self.tail[k:]
        return y.astype(np.float32)


class Eco(Mode):
    def __init__(self):
        self.echo = Echo()

    def tune(self, v):  # DISTÂNCIA: 120..600 ms, mais repetições quanto mais longe
        self.echo.D = int(SR * (120 + 480 * v) / 1000)
        self.echo.fb = 0.3 + 0.28 * v

    def __call__(self, x):
        return self.echo(x)


def make_mode(name: str, tune: float | None = None) -> Mode:
    m = {
        "normal": Normal,
        "robo": Robo,
        "grave": lambda: Pitch(up=False),
        "esquilo": lambda: Pitch(up=True),
        "demonio": Demonio,
        "radio": Radio,
        "eco": Eco,
    }[name]()
    if name in TUNE_DEFAULT:
        m.tune(TUNE_DEFAULT[name] if tune is None else tune)
    return m


# ---------------------------------------------------------------- estourar
class Blast:
    """Voz estourada: ganho absurdo + grave inflado + clipping duro + bitcrush."""

    def __init__(self) -> None:
        self.bass = Biquad(*low_shelf(110, 14))
        self.hp = Biquad(*butter(1, 60 / (SR / 2), "high"))
        self.hold = 0.0
        self.k = 0

    def __call__(self, x: np.ndarray, intensity: float) -> np.ndarray:
        g = 4 + 60 * intensity ** 1.5
        y = self.bass(self.hp(x) * g)
        y = np.clip(y, -0.45, 0.45) / 0.45          # clipping duro
        bits = 9 - 5 * intensity                     # 9 → 4 bits
        q = 2 ** bits
        y = np.round(y * q) / q                      # bitcrush
        # reduz taxa de amostragem (sample & hold) nos níveis altos
        step = 1 + int(intensity * 5)
        if step > 1:
            y = np.repeat(y[::step], step)[: len(x)]
        return np.clip(y, -0.98, 0.98).astype(np.float32)


# ---------------------------------------------------------------- cadeia completa
class VoiceFX:
    FADE = 480  # 10 ms de transição

    def __init__(self) -> None:
        self.mode = "normal"
        self._cur = make_mode("normal")
        self._old: Mode | None = None
        self._fade = 0
        self.blast_on = False
        self.blast_level = 0.0   # envelope suave 0..1
        self.intensity = 0.7
        self.blast = Blast()
        self.tunes: dict[str, float] = dict(TUNE_DEFAULT)
        self.gate = Gate()

    def set_mode(self, name: str) -> None:
        if name not in MODES or name == self.mode:
            return
        self._old, self._cur = self._cur, make_mode(name, self.tunes.get(name))
        self.mode = name
        self._fade = self.FADE

    def set_tune(self, mode: str, v: float) -> None:
        if mode not in TUNE_DEFAULT:
            return
        self.tunes[mode] = max(0.0, min(1.0, float(v)))
        if mode == self.mode:
            self._cur.tune(self.tunes[mode])

    def process(self, x: np.ndarray) -> np.ndarray:
        n = len(x)
        gated = self.gate(x)            # sempre roda (mantém o piso de ruído atualizado)
        vad = self.gate.open
        cur = self._cur
        cur.vad = vad
        # NORMAL é a voz crua; os efeitos recebem a voz já sem o chiado de fundo
        y = cur(x if self.mode == "normal" else gated)
        if self._old is not None:
            ramp = np.clip((self.FADE - self._fade + np.arange(n)) / self.FADE, 0, 1).astype(np.float32)
            self._old.vad = vad
            y = y * ramp + self._old(x if isinstance(self._old, Normal) else gated) * (1 - ramp)
            self._fade -= n
            if self._fade <= 0:
                self._old = None
        # envelope do estouro: entra em ~15 ms, sai em ~40 ms
        target = 1.0 if self.blast_on else 0.0
        if target or self.blast_level > 0:
            step = (n / (SR * 0.015)) if target else (n / (SR * 0.04))
            start = self.blast_level
            self.blast_level = min(1.0, start + step) if target else max(0.0, start - step)
            env = np.linspace(start, self.blast_level, n, dtype=np.float32)
            y = y * (1 - env) + self.blast(y, self.intensity) * env
        return y
