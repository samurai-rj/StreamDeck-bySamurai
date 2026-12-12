"""Ícone do Stream Deck perto do relógio.

Roda o servidor (main.py) escondido, religa sozinho se ele cair, e oferece:
QR do celular, abrir no PC, log, reiniciar, iniciar com o Windows e sair.
Rode com pythonw.exe (sem janela).
"""
from __future__ import annotations

import ctypes
import os
import secrets
import subprocess
import sys
import threading
import time
import urllib.request
from datetime import datetime
from pathlib import Path

import pystray
from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
LOGS = ROOT / "logs"
LOG = LOGS / "servidor.log"
CRASHES = ROOT / "quedas.log"
PY = ROOT / ".venv" / "Scripts" / "python.exe"
PYW = ROOT / ".venv" / "Scripts" / "pythonw.exe"
ICO = ROOT / "assets" / "streamdeck.ico"
STARTUP = Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "Stream Deck.lnk"
LOCAL = os.environ.get("STREAMDECK_LOCAL", "http://127.0.0.1:8766")   # só mudam em teste
MAIN = os.environ.get("STREAMDECK_MAIN", "main.py")
CREATE_NO_WINDOW = 0x08000000
PORT_BUSY = 3

ORANGE = (255, 77, 26)
GREY = (110, 116, 124)


def make_icon(color) -> Image.Image:
    """Botão laranja com 3 'faders' — lê bem em 16 px."""
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((2, 2, 62, 62), radius=14, fill=(24, 26, 29, 255), outline=color + (255,), width=4)
    for x, y in ((18, 34), (32, 20), (46, 40)):
        d.line((x, 14, x, 50), fill=(70, 74, 80, 255), width=4)
        d.rounded_rectangle((x - 7, y - 4, x + 7, y + 4), radius=2, fill=color + (255,))
    return img


def lan_ip() -> str:
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.168.0.1", 1))
        return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"
    finally:
        s.close()


def msgbox(text: str, title="Stream Deck", flags=0x40) -> None:
    ctypes.windll.user32.MessageBoxW(None, text, title, flags | 0x10000)  # 0x10000 = em primeiro plano


class Tray:
    def __init__(self):
        self.proc: subprocess.Popen | None = None
        self.token = secrets.token_urlsafe(16)
        self.stopping = False
        self.gen = 0
        self.restarts: list[float] = []
        self.icon = pystray.Icon("streamdeck", make_icon(GREY), "Stream Deck — iniciando…", self.menu())

    # ---------------------------------------------------------------- servidor
    def start_server(self):
        LOGS.mkdir(exist_ok=True)
        if LOG.exists() and LOG.stat().st_size > 2_000_000:
            LOG.replace(LOG.with_suffix(".old.log"))
        log = open(LOG, "a", encoding="utf-8", buffering=1)
        log.write(f"\n===== {datetime.now():%d/%m/%Y %H:%M:%S} iniciando =====\n")
        env = dict(os.environ, STREAMDECK_TOKEN=self.token, PYTHONIOENCODING="utf-8")
        self.proc = subprocess.Popen(
            [str(PY), "-u", "-X", "faulthandler", MAIN], cwd=HERE, env=env,
            stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW,
        )
        log.close()  # o filho tem a própria cópia do arquivo
        self.started_at = time.monotonic()

    def watch(self, gen: int):
        """Fica de olho no servidor; se cair, religa. Cada vigia tem uma 'geração':
        se o usuário reiniciar, o vigia antigo percebe e sai sem religar nada."""
        self.start_server()
        ready = False
        while True:
            if gen != self.gen:
                return
            code = self.proc.poll()
            if code is None:
                if not ready and self.alive():
                    ready = True
                    self.set_state(True)
                time.sleep(0.5)
                continue
            if self.stopping or gen != self.gen:
                return
            ready = False
            self.set_state(False)
            if code == PORT_BUSY:
                msgbox("O Stream Deck já está rodando em outra janela.\n\n"
                       "Feche a outra (a janela preta do servidor) e abra de novo pelo atalho.")
                self.icon.stop()
                return
            with open(CRASHES, "a", encoding="utf-8") as f:
                f.write(f"{datetime.now():%d/%m/%Y %H:%M:%S} - queda codigo {code}\n")
            now = time.monotonic()
            self.restarts = [t for t in self.restarts if now - t < 60] + [now]
            if len(self.restarts) > 5:  # caindo sem parar: não fica em loop infinito
                self.notify("O servidor caiu 5 vezes em 1 minuto e foi pausado. Veja o log.")
                self.icon.title = "Stream Deck — PARADO (erro)"
                return
            self.notify("O servidor caiu e está religando…")
            time.sleep(2)
            if gen != self.gen or self.stopping:
                return
            self.start_server()

    def alive(self) -> bool:
        try:
            urllib.request.urlopen(LOCAL + "/", timeout=1).close()
            return True
        except Exception:
            return False

    def stop_server(self):
        p = self.proc
        if not p or p.poll() is not None:
            return
        try:  # pede com educação (devolve a janela do Discord, fecha o áudio)
            req = urllib.request.Request(f"{LOCAL}/quit?token={self.token}", method="POST")
            urllib.request.urlopen(req, timeout=2).close()
            p.wait(timeout=6)
        except Exception:
            # o python.exe da venv é só um lançador: matar só ele deixaria o servidor órfão
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)],
                           capture_output=True, creationflags=CREATE_NO_WINDOW)
            p.wait()

    # ---------------------------------------------------------------- visual
    def set_state(self, on: bool):
        self.icon.icon = make_icon(ORANGE if on else GREY)
        self.icon.title = f"Stream Deck — no ar ({lan_ip()})" if on else "Stream Deck — religando…"

    def notify(self, text: str):
        try:
            self.icon.notify(text, "Stream Deck")
        except Exception:
            pass

    # ---------------------------------------------------------------- menu
    def menu(self):
        return pystray.Menu(
            pystray.MenuItem("Mostrar QR do celular", self.show_qr, default=True),
            pystray.MenuItem("Abrir no PC", lambda: os.startfile(LOCAL)),
            pystray.MenuItem("Ver log", lambda: os.startfile(LOG)),
            pystray.MenuItem("Reiniciar servidor", self.restart),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Iniciar com o Windows", self.toggle_startup, checked=lambda _: STARTUP.exists()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Sair (desliga o deck)", self.quit),
        )

    def show_qr(self):
        import qrcode
        url = f"https://{lan_ip()}:8765"
        qr = qrcode.make(url, border=2, box_size=12).convert("RGB")
        w, h = qr.size
        img = Image.new("RGB", (w, h + 70), "white")
        img.paste(qr, (0, 0))
        d = ImageDraw.Draw(img)
        try:
            font = ImageFont.truetype("consola.ttf", 26)
        except Exception:
            font = ImageFont.load_default()
        tw = d.textlength(url, font=font)
        d.text(((w - tw) / 2, h + 12), url, fill="black", font=font)
        out = LOGS / "qr.png"
        LOGS.mkdir(exist_ok=True)
        img.save(out)
        os.startfile(out)

    def spawn_watch(self):
        self.gen += 1
        threading.Thread(target=self.watch, args=(self.gen,), daemon=True).start()

    def restart(self):
        def go():
            self.gen += 1  # aposenta o vigia atual antes de parar o servidor
            self.set_state(False)
            self.stop_server()
            self.restarts.clear()
            self.spawn_watch()
        threading.Thread(target=go, daemon=True).start()

    def toggle_startup(self):
        if STARTUP.exists():
            STARTUP.unlink()
        else:
            make_shortcut(STARTUP)

    def quit(self):
        self.stopping = True
        self.icon.title = "Stream Deck — desligando…"
        self.stop_server()
        self.icon.stop()

    def run(self):
        def setup(icon):
            icon.visible = True
            self.spawn_watch()
        self.icon.run(setup)


def make_shortcut(path: Path):
    """Atalho que abre a bandeja sem janela (pythonw)."""
    ps = (
        "$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:LNK);"
        "$s.TargetPath=$env:TGT; $s.Arguments='\"'+$env:SCRIPT+'\"'; $s.WorkingDirectory=$env:WD;"
        "$s.IconLocation=$env:ICO; $s.Description='Stream Deck'; $s.Save()"
    )
    env = dict(os.environ, LNK=str(path), TGT=str(PYW), SCRIPT=str(HERE / "tray.py"), WD=str(HERE), ICO=str(ICO))
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], env=env, creationflags=CREATE_NO_WINDOW, check=True)


def ensure_ico():
    if not ICO.exists():
        ICO.parent.mkdir(exist_ok=True)
        make_icon(ORANGE).resize((256, 256), Image.LANCZOS).save(ICO, sizes=[(16, 16), (32, 32), (48, 48), (256, 256)])


def main():
    # uma bandeja só
    ctypes.windll.kernel32.CreateMutexW(None, False, "Local\\StreamDeckTray")
    if ctypes.windll.kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
        msgbox("O Stream Deck já está rodando — procure o ícone laranja perto do relógio\n"
               "(talvez dentro da setinha ^ de ícones ocultos).")
        return
    ensure_ico()
    if "--install" in sys.argv:  # cria os atalhos (inicialização + área de trabalho)
        make_shortcut(STARTUP)
    Tray().run()


if __name__ == "__main__":
    main()
