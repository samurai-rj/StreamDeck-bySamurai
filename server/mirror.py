"""Espelha uma janela (Discord) para o celular e injeta toques nela.

- Captura: PrintWindow(PW_RENDERFULLCONTENT) — funciona com a janela atrás de outras,
  sem precisar de foco. Não funciona com a janela minimizada.
- Entrada: PostMessage direto na janela (clique, rolagem, texto). O cursor do mouse
  e o foco do jogo NÃO são mexidos.
"""
from __future__ import annotations

import ctypes
import hashlib
import io
import threading

import psutil
import win32api
import win32con
import win32gui
import win32process
import win32ui
from PIL import Image

user32 = ctypes.windll.user32
PW_CLIENTONLY, PW_RENDERFULLCONTENT = 1, 2


def set_dpi_aware() -> None:
    """Coordenadas em pixels reais (senão monitores com escala ≠ 100% desalinham os toques)."""
    try:
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # per-monitor v2
    except Exception:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            pass


def find_window(process: str = "discord.exe") -> int | None:
    found: list[tuple[int, int]] = []

    def cb(h, _):
        if not win32gui.IsWindowVisible(h) or not win32gui.GetWindowText(h):
            return True
        if win32gui.GetClassName(h) != "Chrome_WidgetWin_1":
            return True
        _, pid = win32process.GetWindowThreadProcessId(h)
        try:
            if psutil.Process(pid).name().lower() != process:
                return True
        except Exception:
            return True
        l, t, r, b = win32gui.GetWindowRect(h)
        found.append(((r - l) * (b - t), h))
        return True

    win32gui.EnumWindows(cb, None)
    return max(found)[1] if found else None


def _lparam(x: int, y: int) -> int:
    return (y & 0xFFFF) << 16 | (x & 0xFFFF)


class Mirror:
    def __init__(self, process: str = "discord.exe") -> None:
        self.process = process
        self.hwnd: int | None = None
        self.size = (0, 0)            # tamanho do cliente na última captura
        self._lock = threading.Lock()
        self._saved_rect = None       # posição original antes do 'ajustar ao celular'
        self._last_hash = None

    # ------------------------------------------------------------ janela
    def _target(self) -> int | None:
        h = self.hwnd
        if h and win32gui.IsWindow(h) and win32gui.IsWindowVisible(h):
            return h
        self.hwnd = find_window(self.process)
        return self.hwnd

    def status(self) -> dict:
        h = self._target()
        if not h:
            return {"ok": False, "why": "nao_aberto"}
        if win32gui.IsIconic(h):
            return {"ok": False, "why": "minimizado"}
        return {"ok": True, "title": win32gui.GetWindowText(h)[:80], "fitted": self._saved_rect is not None}

    # ------------------------------------------------------------ captura
    def grab(self, max_w: int, max_h: int, quality: int = 72, force: bool = False) -> bytes | None:
        """JPEG do conteúdo da janela, ou None se não mudou (e force=False) / indisponível."""
        h = self._target()
        if not h or win32gui.IsIconic(h):
            return None
        with self._lock:
            l, t, r, b = win32gui.GetClientRect(h)
            w, hh = r - l, b - t
            if w <= 0 or hh <= 0:
                return None
            hdc = win32gui.GetWindowDC(h)
            src = win32ui.CreateDCFromHandle(hdc)
            mem = src.CreateCompatibleDC()
            bmp = win32ui.CreateBitmap()
            try:
                bmp.CreateCompatibleBitmap(src, w, hh)
                mem.SelectObject(bmp)
                user32.PrintWindow(h, mem.GetSafeHdc(), PW_CLIENTONLY | PW_RENDERFULLCONTENT)
                raw = bmp.GetBitmapBits(True)
            finally:
                mem.DeleteDC(); src.DeleteDC()
                win32gui.ReleaseDC(h, hdc)
                win32gui.DeleteObject(bmp.GetHandle())
            self.size = (w, hh)
        img = Image.frombuffer("RGB", (w, hh), raw, "raw", "BGRX", 0, 1)
        # pula quadros idênticos (economiza Wi-Fi e bateria do celular)
        thumb = img.resize((96, 54), Image.NEAREST).tobytes()
        digest = hashlib.blake2b(thumb, digest_size=8).digest()
        if not force and digest == self._last_hash:
            return None
        self._last_hash = digest
        scale = min(max_w / w, max_h / hh, 1.0)
        if scale < 1.0:
            img = img.resize((max(1, int(w * scale)), max(1, int(hh * scale))), Image.BILINEAR, reducing_gap=2.0)
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=quality, optimize=False)
        return buf.getvalue()

    def invalidate(self) -> None:
        self._last_hash = None

    # ------------------------------------------------------------ entrada
    def _pt(self, nx: float, ny: float) -> tuple[int, int]:
        w, h = self.size
        return int(max(0, min(1, nx)) * (w - 1)), int(max(0, min(1, ny)) * (h - 1))

    def click(self, nx: float, ny: float, right: bool = False) -> None:
        h = self._target()
        if not h:
            return
        x, y = self._pt(nx, ny)
        lp = _lparam(x, y)
        down, up, flag = ((win32con.WM_RBUTTONDOWN, win32con.WM_RBUTTONUP, win32con.MK_RBUTTON) if right
                          else (win32con.WM_LBUTTONDOWN, win32con.WM_LBUTTONUP, win32con.MK_LBUTTON))
        win32api.PostMessage(h, win32con.WM_MOUSEMOVE, 0, lp)
        win32api.PostMessage(h, down, flag, lp)
        win32api.PostMessage(h, up, 0, lp)
        self.invalidate()

    def hover(self, nx: float, ny: float) -> None:
        h = self._target()
        if h:
            x, y = self._pt(nx, ny)
            win32api.PostMessage(h, win32con.WM_MOUSEMOVE, 0, _lparam(x, y))

    def wheel(self, nx: float, ny: float, delta: int) -> None:
        """delta > 0 rola para cima (padrão do Windows: 120 por 'clique' da rodinha)."""
        h = self._target()
        if not h or not delta:
            return
        x, y = self._pt(nx, ny)
        sx, sy = win32gui.ClientToScreen(h, (x, y))   # WM_MOUSEWHEEL usa coordenadas de tela
        win32api.PostMessage(h, win32con.WM_MOUSEMOVE, 0, _lparam(x, y))
        win32api.PostMessage(h, win32con.WM_MOUSEWHEEL, (int(delta) & 0xFFFF) << 16, _lparam(sx, sy))
        self.invalidate()

    def text(self, s: str, enter: bool = False) -> None:
        h = self._target()
        if not h:
            return
        for ch in s:
            code = ord(ch)
            if code > 0xFFFF:  # emoji: par de surrogates UTF-16
                code -= 0x10000
                win32api.PostMessage(h, win32con.WM_CHAR, 0xD800 + (code >> 10), 1)
                win32api.PostMessage(h, win32con.WM_CHAR, 0xDC00 + (code & 0x3FF), 1)
            else:
                win32api.PostMessage(h, win32con.WM_CHAR, code, 1)
        if enter:
            self.key("enter")
        self.invalidate()

    KEYS = {"enter": win32con.VK_RETURN, "backspace": win32con.VK_BACK, "esc": win32con.VK_ESCAPE,
            "up": win32con.VK_UP, "down": win32con.VK_DOWN, "tab": win32con.VK_TAB}

    def key(self, name: str) -> None:
        h = self._target()
        vk = self.KEYS.get(name)
        if not h or not vk:
            return
        scan = win32api.MapVirtualKey(vk, 0)
        win32api.PostMessage(h, win32con.WM_KEYDOWN, vk, 1 | (scan << 16))
        if vk == win32con.VK_RETURN:
            win32api.PostMessage(h, win32con.WM_CHAR, 13, 1 | (scan << 16))
        win32api.PostMessage(h, win32con.WM_KEYUP, vk, 1 | (scan << 16) | (0xC0 << 24))
        self.invalidate()

    # ------------------------------------------------------------ ajustar ao celular
    def fit(self, on: bool, w: int = 1280, h_: int = 688) -> None:
        """Redimensiona a janela para a proporção da tela do celular (texto fica 1:1, nítido).
        Desligar volta a janela exatamente para onde estava."""
        h = self._target()
        if not h:
            return
        if on and self._saved_rect is None:
            placement = win32gui.GetWindowPlacement(h)
            self._saved_rect = (placement, win32gui.GetWindowRect(h))
            if placement[1] == win32con.SW_SHOWMAXIMIZED:
                win32gui.ShowWindow(h, win32con.SW_SHOWNOACTIVATE)  # desmaximiza sem roubar o foco do jogo
            # mantém no mesmo monitor; ajusta pela borda (janela - cliente)
            wl, wt, wr, wb = win32gui.GetWindowRect(h)
            cl, ct, cr, cb = win32gui.GetClientRect(h)
            bw, bh = (wr - wl) - (cr - cl), (wb - wt) - (cb - ct)
            win32gui.SetWindowPos(h, 0, wl, wt, w + bw, h_ + bh,
                                  win32con.SWP_NOZORDER | win32con.SWP_NOACTIVATE)
        elif not on and self._saved_rect is not None:
            placement, rect = self._saved_rect
            self._saved_rect = None
            l, t, r, b = rect
            # volta exatamente para o mesmo retângulo. Não re-maximiza de propósito:
            # maximizar sempre ativa a janela e tiraria o foco do jogo em tela cheia.
            win32gui.SetWindowPos(h, 0, l, t, r - l, b - t, win32con.SWP_NOZORDER | win32con.SWP_NOACTIVATE)
        self.invalidate()
