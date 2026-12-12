"""Servidor do Stream Deck: serve o app web e conversa com o celular via WebSocket.

Rode com:  C:\\StreamDeck\\.venv\\Scripts\\python.exe C:\\StreamDeck\\server\\main.py
"""
from __future__ import annotations

import gc
import sys

# COM em modo multithread ANTES de qualquer import do comtypes/pycaw: assim um objeto
# COM pode ser liberado de qualquer thread sem derrubar o processo (access violation).
sys.coinit_flags = 0  # COINIT_MULTITHREADED

import asyncio
import json
import os
import socket
import time
from pathlib import Path

from aiohttp import WSMsgType, web

from audio import AudioWorker, MIC_KEY
from certs import ssl_context
from icons import icon_png
from telemetry import Telemetry
from config import config
from engine import Engine
from sounds import Library
from recorder import History, Recorder
from voicefx import VoiceFX, MODES
from mirror import Mirror, set_dpi_aware

set_dpi_aware()

PORT = 8765
ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
MAX_UPLOAD = 25 * 2**20

audio = AudioWorker()
telemetry = Telemetry()
engine = Engine()
voice = VoiceFX()
voice.intensity = float(config["engine"]["blast_intensity"])
voice.tunes.update({k: float(v) for k, v in config["engine"]["mode_tune"].items() if k in voice.tunes})
engine.voice_fx = voice.process
mirror = Mirror("discord.exe")
blast_holder: object | None = None   # quem está segurando o ESTOURAR (solta se desconectar)
blast_latched = False
clients: set[web.WebSocketResponse] = set()
last_state: dict = {}
last_sys: dict = {}
main_loop: asyncio.AbstractEventLoop | None = None


def _library_changed() -> None:  # chamado da thread que vigia a pasta
    if main_loop:
        main_loop.call_soon_threadsafe(lambda: asyncio.ensure_future(broadcast_sb()))


library = Library(on_change=_library_changed)
engine.voice_hist = History()
recorder = Recorder(engine.voice_hist, library, lambda: bool(config["engine"].get("monitor_voice")))


def sb_state() -> dict:
    sb = config["soundboard"]
    return {
        "t": "sb",
        "pads": library.pads(),
        "gain_cable": sb["gain_cable"],
        "gain_monitor": sb["gain_monitor"],
        "engine": {"ok": engine.ok, "status": engine.status, "devices": engine.devices},
    }


async def broadcast_sb() -> None:
    await broadcast(sb_state())


def voice_state() -> dict:
    ec = config["engine"]
    return {
        "t": "voice",
        "mode": voice.mode,
        "blast": voice.blast_on,
        "latched": blast_latched,
        "intensity": voice.intensity,
        "monitor": bool(ec.get("monitor_voice")),
        "monitor_gain": ec.get("monitor_voice_gain", 0.7),
        "mic_gain": ec.get("mic_gain", 1.0),
        "tunes": voice.tunes,
    }


def handle_voice(t: str, cmd: dict, ws) -> None:
    global blast_holder, blast_latched
    ec = config["engine"]
    if t == "voicemode" and cmd.get("mode") in MODES:
        voice.set_mode(cmd["mode"])
    elif t == "blast":
        # on=True/False = segurar/soltar; latch=True = trava ligado até tocar de novo
        if cmd.get("latch"):
            blast_latched = not blast_latched
            voice.blast_on = blast_latched
            blast_holder = None
        elif not blast_latched:
            voice.blast_on = bool(cmd.get("on"))
            blast_holder = ws if voice.blast_on else None
    elif t == "blastint":
        voice.intensity = max(0.0, min(1.0, float(cmd["v"])))
        ec["blast_intensity"] = voice.intensity
        config.save()
        return
    elif t == "monvoice":
        ec["monitor_voice"] = bool(cmd.get("on"))
        config.save()
    elif t == "monvoicegain":
        ec["monitor_voice_gain"] = max(0.0, min(1.5, float(cmd["v"])))
        config.save()
        return
    elif t == "micgain":
        ec["mic_gain"] = max(0.0, min(3.0, float(cmd["v"])))
        config.save()
        return
    elif t == "voicetune":
        mode = cmd.get("mode") or voice.mode
        voice.set_tune(mode, cmd["v"])
        if mode in voice.tunes:
            ec["mode_tune"][mode] = voice.tunes[mode]
            config.save()
        return
    asyncio.ensure_future(broadcast(voice_state()))


def lan_ip() -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.168.0.1", 1))  # não envia nada; só escolhe a interface da rede local
        return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"
    finally:
        s.close()


async def broadcast(msg: dict) -> None:
    if not clients:
        return
    data = json.dumps(msg, separators=(",", ":"))
    for ws in list(clients):
        try:
            await ws.send_str(data)
        except Exception:
            clients.discard(ws)


# ---------------------------------------------------------------- loops
def _collect(n: int) -> None:
    gc.collect(2 if n % 15 == 0 else 1)


async def gc_loop() -> None:
    """Coleta de lixo só na thread de áudio (onde os objetos COM vivem), em hora marcada.
    Também evita pausas de GC aleatórias dentro dos callbacks de áudio em tempo real."""
    n = 0
    while True:
        await asyncio.sleep(1.0)
        n += 1
        try:
            await asyncio.wrap_future(audio.run(_collect, n))
        except Exception as e:
            print("[gc] erro:", e)


async def state_loop() -> None:
    global last_state
    loop = asyncio.get_running_loop()
    while True:
        if clients:
            try:
                snap = await loop.run_in_executor(None, audio.snapshot)
                if snap != last_state:
                    last_state = snap
                    await broadcast({"t": "state", **snap})
            except Exception as e:
                print("[estado] erro:", e)
        await asyncio.sleep(0.2)


async def meter_loop() -> None:
    loop = asyncio.get_running_loop()
    while True:
        if clients:
            try:
                m = await loop.run_in_executor(None, audio.meters)
                await broadcast({
                    "t": "m", "v": m,
                    "p": engine.progress(),
                    "out": {k: round(v, 3) for k, v in engine.levels.items()},
                    "bl": round(voice.blast_level, 2),
                })
            except Exception:
                pass
        await asyncio.sleep(0.05)


async def stats_loop() -> None:
    """Amostra sempre (mesmo sem celular) para o histórico estar cheio ao conectar."""
    global last_sys
    loop = asyncio.get_running_loop()
    engine_seen = None
    ver_seen = web_version()
    while True:
        t0 = loop.time()
        if (engine.ok, engine.status) != engine_seen:  # motor ligou/caiu: avisa o celular
            engine_seen = (engine.ok, engine.status)
            await broadcast_sb()
        v = web_version()
        if v != ver_seen:  # a tela mudou: os celulares se recarregam sozinhos
            ver_seen = v
            await broadcast({"t": "ver", "v": v})
        try:
            last_sys = await loop.run_in_executor(None, telemetry.sample)
            await broadcast({"t": "sys", **last_sys})
        except Exception as e:
            print("[telemetria] erro:", e)
        await asyncio.sleep(max(0.05, 1.0 - (loop.time() - t0)))


def web_version() -> str:
    """Muda sempre que um arquivo da tela (html/js/css) muda."""
    import hashlib  # (hash() do Python muda a cada execução; este não)
    stamp = sorted((p.name, p.stat().st_mtime_ns) for p in WEB.iterdir() if p.suffix in (".html", ".js", ".css"))
    return hashlib.md5(repr(stamp).encode()).hexdigest()[:8]


async def fps_loop() -> None:
    """FPS mais frequente que o resto, para o número não parecer travado."""
    while True:
        if clients and telemetry.fps.status == "ok":
            await broadcast({"t": "fps", **telemetry.fps.read()})
        await asyncio.sleep(0.25)


# ---------------------------------------------------------------- http
async def ws_handler(request: web.Request) -> web.WebSocketResponse:
    ws = web.WebSocketResponse(heartbeat=5)
    await ws.prepare(request)
    clients.add(ws)
    peer = request.remote
    print(f"[+] celular conectado: {peer}")
    try:
        if last_state:
            await ws.send_str(json.dumps({"t": "state", **last_state}))
        await ws.send_str(json.dumps({"t": "hist", "v": list(telemetry.history)}))
        if last_sys:
            await ws.send_str(json.dumps({"t": "sys", **last_sys}))
        await ws.send_str(json.dumps(sb_state()))
        await ws.send_str(json.dumps(voice_state()))
        await ws.send_str(json.dumps({"t": "ver", "v": web_version()}))
        async for msg in ws:
            if msg.type != WSMsgType.TEXT:
                continue
            try:
                cmd = json.loads(msg.data)
                if cmd.get("t") in ("voicemode", "blast", "blastint", "monvoice", "monvoicegain", "micgain", "voicetune"):
                    handle_voice(cmd["t"], cmd, ws)
                else:
                    handle(cmd)
            except Exception as e:
                print("[ws] comando inválido:", e)
    finally:
        clients.discard(ws)
        global blast_holder
        if blast_holder is ws:          # caiu segurando o botão: solta o estouro
            voice.blast_on = False
            blast_holder = None
            asyncio.ensure_future(broadcast(voice_state()))
        print(f"[-] celular desconectado: {peer}")
    return ws


def handle(cmd: dict) -> None:
    t = cmd.get("t")
    if t == "vol":
        audio.set_volume(cmd["key"], cmd["v"])
    elif t == "mute":
        if "v" in cmd:
            audio.set_mute(cmd["key"], cmd["v"])
        else:
            audio.toggle_mute(cmd["key"])
    elif t == "micmute":
        audio.toggle_mute(MIC_KEY)
    elif t == "pin":
        audio.run(audio._pin, cmd["key"], bool(cmd.get("on")))
    elif t == "pinmove":
        audio.run(audio.move_pin, cmd["key"], int(cmd.get("step", 0)))
    elif t in ("play", "stopall", "sbgain", "padcfg", "padmove", "padremove"):
        handle_soundboard(t, cmd)
        return
    else:
        return
    # força o próximo snapshot a ser enviado mesmo que pareça igual
    global last_state
    last_state = {}


MIRROR_FPS = 20


async def screen_handler(request: web.Request) -> web.WebSocketResponse:
    """Transmissão da janela do Discord (JPEG binário) + toques de volta."""
    ws = web.WebSocketResponse(heartbeat=5)
    await ws.prepare(request)
    st = {"w": 1280, "h": 720, "q": 72, "acked": True, "force": True, "sent_at": 0.0}
    loop = asyncio.get_running_loop()
    print(f"[tela] espelhamento aberto: {request.remote}")

    async def sender() -> None:
        last_status = None
        while not ws.closed:
            status = await asyncio.to_thread(mirror.status)
            if status != last_status:
                last_status = status
                await ws.send_str(json.dumps({"t": "status", **status}))
                st["force"] = True
            if not status["ok"]:
                await asyncio.sleep(1.0)
                continue
            now = loop.time()
            if not st["acked"] and now - st["sent_at"] < 2.0:  # espera o celular desenhar o anterior
                await asyncio.sleep(0.008)
                continue
            t0 = loop.time()
            jpg = await asyncio.to_thread(mirror.grab, st["w"], st["h"], st["q"], st["force"])
            if jpg:
                st["force"] = False
                st["acked"] = False
                st["sent_at"] = loop.time()
                await ws.send_bytes(jpg)
            await asyncio.sleep(max(0.01, 1 / MIRROR_FPS - (loop.time() - t0)))

    task = asyncio.create_task(sender())
    try:
        async for msg in ws:
            if msg.type != WSMsgType.TEXT:
                continue
            try:
                c = json.loads(msg.data)
                t = c.get("t")
                if t == "ack":
                    st["acked"] = True
                elif t == "hello":
                    st["w"] = max(320, min(1920, int(c["w"])))
                    st["h"] = max(180, min(1200, int(c["h"])))
                    st["force"] = True
                elif t == "tap":
                    mirror.click(c["x"], c["y"])
                elif t == "rclick":
                    mirror.click(c["x"], c["y"], right=True)
                elif t == "hover":
                    mirror.hover(c["x"], c["y"])
                elif t == "wheel":
                    # ny = arrasto em fração da altura; 120 de rodinha ≈ 100 px rolados no Chromium
                    d = c["d"] if "d" in c else float(c["ny"]) * mirror.size[1] * 1.2
                    mirror.wheel(c["x"], c["y"], int(round(d)))
                elif t == "text":
                    mirror.text(str(c.get("s", ""))[:2000], enter=bool(c.get("enter")))
                elif t == "key":
                    mirror.key(str(c.get("k")))
                elif t == "fit":
                    # altura fixa e proporção da tela do celular (o Discord tem tamanho mínimo ~940x500)
                    fit_h = 760
                    fit_w = max(960, round(fit_h * st["w"] / st["h"]))
                    await asyncio.to_thread(mirror.fit, bool(c.get("on")), fit_w, fit_h)
                    await ws.send_str(json.dumps({"t": "status", **mirror.status()}))
                    st["force"] = True
            except Exception as e:
                print("[tela] comando inválido:", e)
    finally:
        task.cancel()
        print(f"[tela] espelhamento fechado: {request.remote}")
    return ws


def handle_soundboard(t: str, cmd: dict) -> None:
    sb = config["soundboard"]
    if t == "play":
        data, gain = library.get(cmd["id"])
        if data is not None:
            engine.play(cmd["id"], data, gain)
        return  # progresso já vai pelo meter_loop
    if t == "stopall":
        engine.stop_all()
        return
    if t == "sbgain":
        key = "gain_cable" if cmd.get("which") == "cable" else "gain_monitor"
        sb[key] = max(0.0, min(1.5, float(cmd["v"])))
        config.save()
        return  # o celular já mostra o valor; evita eco durante o arrasto
    if t == "padcfg":
        library.update(cmd["id"], **{k: cmd[k] for k in ("name", "color", "gain") if k in cmd})
    elif t == "padmove":
        library.move(cmd["id"], cmd["index"])
    elif t == "padremove":
        library.remove(cmd["id"])
    asyncio.ensure_future(broadcast_sb())


async def upload_handler(request: web.Request) -> web.Response:
    reader = await request.multipart()
    saved = []
    async for part in reader:
        if part.name != "file" or not part.filename:
            continue
        data = bytearray()
        while chunk := await part.read_chunk(65536):
            data += chunk
            if len(data) > MAX_UPLOAD:
                return web.json_response({"ok": False, "error": "arquivo maior que 25 MB"}, status=413)
        try:
            name = await asyncio.to_thread(library.save_upload, part.filename, bytes(data))
            saved.append(name)
        except ValueError as e:
            return web.json_response({"ok": False, "error": str(e)}, status=400)
    await broadcast_sb()
    return web.json_response({"ok": True, "saved": saved})


# ------------------------------------------------------------------ gravar sons
def _rec_json(fn):
    """Roda a ação de gravação fora do loop e responde {ok, ...} ou {ok: False, error}."""
    async def handler(request: web.Request) -> web.Response:
        try:
            out = await fn(request)
            return web.json_response({"ok": True, **(out or {})})
        except (RuntimeError, ValueError, FileNotFoundError, OSError) as e:
            return web.json_response({"ok": False, "error": str(e) or "rascunho não encontrado"}, status=400)
    return handler


@_rec_json
async def rec_replay(request):
    q = request.query
    return await asyncio.to_thread(recorder.from_replay, float(q.get("secs", 30)), q.get("voice", "1") == "1")


@_rec_json
async def rec_mic(request):
    action = request.match_info["action"]
    return recorder.mic_start() if action == "start" else await asyncio.to_thread(recorder.mic_stop)


@_rec_json
async def rec_phone(request):
    body = await request.read()
    if len(body) > MAX_UPLOAD:
        raise ValueError("gravação grande demais")
    return await asyncio.to_thread(recorder.from_phone, body)


@_rec_json
async def rec_save(request):
    j = await request.json()
    name = await asyncio.to_thread(recorder.save, j["id"], j["start"], j["end"], j.get("name", ""), j.get("color"))
    await broadcast_sb()
    return {"saved": name}


@_rec_json
async def rec_discard(request):
    j = await request.json()
    recorder.discard(j["id"])


async def rec_draft_file(request: web.Request) -> web.StreamResponse:
    try:
        return web.FileResponse(recorder.draft_path(request.match_info["id"]), headers={"Cache-Control": "no-store"})
    except FileNotFoundError:
        raise web.HTTPNotFound()


async def icon_handler(request: web.Request) -> web.Response:
    key = request.match_info["key"]
    path = await asyncio.get_running_loop().run_in_executor(None, lambda: audio.run(audio.app_path, key).result())
    png = await asyncio.to_thread(icon_png, path) if path else None
    if not png:
        raise web.HTTPNotFound()
    return web.Response(body=png, content_type="image/png", headers={"Cache-Control": "max-age=86400"})


async def index(request: web.Request) -> web.FileResponse:
    return web.FileResponse(WEB / "index.html", headers={"Cache-Control": "no-cache"})


@web.middleware
async def no_cache_static(request, handler):
    resp = await handler(request)
    if request.path.endswith((".js", ".css", ".html", ".json")):
        resp.headers["Cache-Control"] = "no-cache"
    return resp


TASKS = web.AppKey("tasks", list)


async def on_startup(app: web.Application) -> None:
    global main_loop
    main_loop = asyncio.get_running_loop()
    library.start()
    engine.start()
    recorder.start()
    gc.disable()  # a coleta passa a rodar só pelo gc_loop
    app[TASKS] = [asyncio.create_task(c) for c in (state_loop(), meter_loop(), stats_loop(), fps_loop(), gc_loop())]


async def on_cleanup(app: web.Application) -> None:
    telemetry.fps.stop()
    engine._close()
    recorder.replay.stop()
    try:
        mirror.fit(False)  # devolve a janela do Discord ao tamanho original
    except Exception:
        pass


def print_banner(url: str) -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    print("\n  STREAM DECK  ·  servidor no ar")
    print(f"  No celular, abra:  {url}\n")
    try:
        import qrcode
        qr = qrcode.QRCode(border=1)
        qr.add_data(url)
        qr.print_ascii(invert=True)
    except Exception:
        pass
    print("  (Ctrl+C para parar)\n")


def main() -> None:
    app = web.Application(middlewares=[no_cache_static], client_max_size=MAX_UPLOAD + 2**20)
    app.router.add_get("/", index)
    app.router.add_post("/upload", upload_handler)
    app.router.add_get("/ws", ws_handler)
    app.router.add_get("/screen", screen_handler)
    app.router.add_get("/icon/{key}", icon_handler)
    app.router.add_post("/quit", quit_handler)
    app.router.add_post("/rec/replay", rec_replay)
    app.router.add_post("/rec/mic/{action:start|stop}", rec_mic)
    app.router.add_post("/rec/phone", rec_phone)
    app.router.add_post("/rec/save", rec_save)
    app.router.add_post("/rec/discard", rec_discard)
    app.router.add_get("/rec/draft/{id}", rec_draft_file)
    app.router.add_static("/", WEB)
    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)
    ip = lan_ip()
    ctx = ssl_context(ip)
    print_banner(f"https://{ip}:{PORT}")
    print("  Na 1ª vez o celular avisa que a conexão 'não é particular':")
    print("  toque em Avançado → Continuar para o site. É o certificado do seu próprio PC.")
    print(f"  No próprio PC (sem aviso):  http://localhost:{LOCAL_PORT}\n")
    try:
        asyncio.run(serve(app, ctx))
    except KeyboardInterrupt:
        pass
    except OSError as e:
        if getattr(e, "winerror", None) == 10048 or e.errno in (98, 10048):
            print("\n  [!] O Stream Deck já está rodando em outra janela (porta ocupada).")
            print("      Feche a outra janela do servidor ou use a que já está aberta.")
            sys.exit(3)  # 3 = porta ocupada (a bandeja entende e não fica religando)
        else:
            raise


LOCAL_PORT = 8766


STOP_TOKEN = os.environ.get("STREAMDECK_TOKEN", "")
stop_event: asyncio.Event | None = None


async def quit_handler(request: web.Request) -> web.Response:
    """Desligamento pedido pelo ícone da bandeja (só do próprio PC e com o token dele)."""
    if not STOP_TOKEN or request.remote != "127.0.0.1" or request.query.get("token") != STOP_TOKEN:
        raise web.HTTPForbidden()
    asyncio.get_running_loop().call_later(0.1, stop_event.set)
    return web.Response(text="ok")


async def serve(app: web.Application, ctx) -> None:
    global stop_event
    stop_event = asyncio.Event()
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", PORT, ssl_context=ctx).start()
    await web.TCPSite(runner, "127.0.0.1", LOCAL_PORT).start()  # só acessível do próprio PC
    try:
        await stop_event.wait()
    finally:
        await runner.cleanup()
        print("  servidor parado.")


if __name__ == "__main__":
    main()
