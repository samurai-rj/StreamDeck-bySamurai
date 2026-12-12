"""Extrai ícones e nomes amigáveis de executáveis do Windows."""
from __future__ import annotations

import ctypes
import io
from ctypes import wintypes
from functools import lru_cache
from pathlib import Path

import win32api
import win32con
import win32gui
import win32ui
from PIL import Image

ICON_SIZE = 96
_user32 = ctypes.windll.user32


import re

# nomes de processo confusos -> nome que dá para reconhecer no mixer
FRIENDLY = [
    (r"^fivem_.*gtaprocess", "GTA (FiveM)"),
    (r"^fivem_chromebrowser", "FiveM Web"),
    (r"^fivem(\.exe)?$", "FiveM"),
    (r"^medalencoder", "Medal"),
    (r"^xearaudiocenter", "Xear"),
    (r"^msedge", "Edge"),
]


@lru_cache(maxsize=256)
def app_display_name(path: str, exe: str) -> str:
    """Usa a 'Descrição do arquivo' do exe (ex.: 'Discord'), senão o nome do arquivo."""
    for pat, nice in FRIENDLY:
        if re.match(pat, exe.lower()):
            return nice
    if path:
        try:
            lang, cp = win32api.GetFileVersionInfo(path, r"\VarFileInfo\Translation")[0]
            for field in ("FileDescription", "ProductName"):
                v = win32api.GetFileVersionInfo(
                    path, rf"\StringFileInfo\{lang:04x}{cp:04x}\{field}"
                )
                if v and v.strip():
                    v = v.strip()
                    return v if len(v) <= 24 else Path(exe).stem
        except Exception:
            pass
    return Path(exe).stem


def _hicon(path: str, size: int):
    hicon = wintypes.HICON()
    icon_id = wintypes.UINT()
    n = _user32.PrivateExtractIconsW(path, 0, size, size, ctypes.byref(hicon), ctypes.byref(icon_id), 1, 0)
    if n >= 1 and hicon.value:
        return hicon.value
    large, small = win32gui.ExtractIconEx(path, 0)
    for h in small:
        win32gui.DestroyIcon(h)
    if large:
        for h in large[1:]:
            win32gui.DestroyIcon(h)
        return large[0]
    return None


def _render(hicon, size: int, bg: int) -> Image.Image:
    screen = win32gui.GetDC(0)
    dc = win32ui.CreateDCFromHandle(screen)
    mem = dc.CreateCompatibleDC()
    bmp = win32ui.CreateBitmap()
    bmp.CreateCompatibleBitmap(dc, size, size)
    mem.SelectObject(bmp)
    brush = win32gui.CreateSolidBrush(bg)
    win32gui.FillRect(mem.GetSafeHdc(), (0, 0, size, size), brush)
    win32gui.DeleteObject(brush)
    win32gui.DrawIconEx(mem.GetSafeHdc(), 0, 0, hicon, size, size, 0, None, win32con.DI_NORMAL)
    raw = bmp.GetBitmapBits(True)
    img = Image.frombuffer("RGB", (size, size), raw, "raw", "BGRX", 0, 1).copy()
    mem.DeleteDC()
    dc.DeleteDC()
    win32gui.ReleaseDC(0, screen)
    win32gui.DeleteObject(bmp.GetHandle())
    return img


@lru_cache(maxsize=128)
def icon_png(path: str) -> bytes | None:
    """PNG com transparência correta: desenha em fundo preto e branco e deduz o alfa."""
    if not path:
        return None
    hicon = _hicon(path, ICON_SIZE)
    if not hicon:
        return None
    try:
        black = _render(hicon, ICON_SIZE, 0x000000)
        white = _render(hicon, ICON_SIZE, 0xFFFFFF)
    finally:
        win32gui.DestroyIcon(hicon)
    out = Image.new("RGBA", black.size)
    bp, wp = black.load(), white.load()
    op = out.load()
    for y in range(ICON_SIZE):
        for x in range(ICON_SIZE):
            b, w = bp[x, y], wp[x, y]
            a = 255 - max(0, min(255, (w[0] - b[0] + w[1] - b[1] + w[2] - b[2]) // 3))
            if a == 0:
                op[x, y] = (0, 0, 0, 0)
            else:
                op[x, y] = tuple(min(255, c * 255 // a) for c in b) + (a,)
    buf = io.BytesIO()
    out.save(buf, "PNG")
    return buf.getvalue()
