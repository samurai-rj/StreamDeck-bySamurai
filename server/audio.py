"""Controle de áudio do Windows (Core Audio via pycaw).

Todas as chamadas COM rodam em UMA thread dedicada (AudioWorker), porque
objetos COM não podem ser compartilhados livremente entre threads.
"""
from __future__ import annotations

import concurrent.futures as cf
import os
import time

import comtypes
from comtypes import CLSCTX_ALL
from pycaw.pycaw import (
    AudioUtilities,
    IAudioEndpointVolume,
    IAudioMeterInformation,
)

from pycaw.constants import CLSID_MMDeviceEnumerator, EDataFlow
from pycaw.pycaw import IMMDeviceEnumerator

from config import config
from icons import app_display_name

SYSTEM_KEY = "__system__"
GHOST_SECONDS = 300  # app que sumiu fica apagado no lugar por 5 min (fixados ficam para sempre)
MASTER_KEY = "__master__"
MIC_KEY = "__mic__"


class AudioWorker:
    def __init__(self) -> None:
        self._pool = cf.ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="audio",
            initializer=lambda: comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED),
        )
        # Estado vivo só acessado dentro da thread de áudio
        self._speaker_vol = None
        self._speaker_meter = None
        self._mic_vol = None
        self._mic_meter = None
        self._mic_name = ""
        self._speaker_name = ""
        self._speaker_id = None
        self._mic_id = None
        self._devices_at = 0.0
        self._sessions: dict[str, dict] = {}  # key -> {name, path, controls:[(vol, meter)]}
        self._sessions_at = 0.0
        self._order: list[str] = []            # ordem de chegada (estável)
        self._seen: dict[str, dict] = {}       # key -> {name, path, last}: para canais 'fantasma'

    # ------------------------------------------------------------------ API
    def run(self, fn, *args):
        return self._pool.submit(fn, *args)

    def snapshot(self) -> dict:
        """Estado completo (lento, ~5x/s)."""
        return self.run(self._snapshot).result()

    def meters(self) -> dict:
        """Só níveis de pico (rápido, ~20x/s)."""
        return self.run(self._meters).result()

    def set_volume(self, key: str, value: float) -> None:
        self.run(self._set_volume, key, max(0.0, min(1.0, float(value))))

    def set_mute(self, key: str, muted: bool) -> None:
        self.run(self._set_mute, key, bool(muted))

    def toggle_mute(self, key: str) -> None:
        self.run(self._toggle_mute, key)

    # ------------------------------------------------------- dentro da thread
    def _refresh_devices(self, force=False) -> None:
        if not force and time.monotonic() - self._devices_at < 2.0:
            return
        self._devices_at = time.monotonic()
        # IMPORTANTE: QueryInterface (que faz AddRef), nunca ctypes.cast — cast cria um segundo
        # ponteiro sem AddRef, o objeto COM é liberado duas vezes e o processo cai (0xC0000005).
        try:
            spk = AudioUtilities.GetSpeakers()
            if spk.id != self._speaker_id:  # só recria se o dispositivo mudou
                self._speaker_vol = spk.EndpointVolume
                self._speaker_meter = spk._dev.Activate(
                    IAudioMeterInformation._iid_, CLSCTX_ALL, None).QueryInterface(IAudioMeterInformation)
                self._speaker_name = spk.FriendlyName or "Saída"
                self._speaker_id = spk.id
        except Exception:
            self._speaker_vol = self._speaker_meter = None
            self._speaker_id = None
        try:
            mic = self._pinned_mic() or AudioUtilities.GetMicrophone()
            mic_id = mic.GetId()
            if mic_id != self._mic_id:
                self._mic_vol = mic.Activate(
                    IAudioEndpointVolume._iid_, CLSCTX_ALL, None).QueryInterface(IAudioEndpointVolume)
                self._mic_meter = mic.Activate(
                    IAudioMeterInformation._iid_, CLSCTX_ALL, None).QueryInterface(IAudioMeterInformation)
                self._mic_name = AudioUtilities.CreateDevice(mic).FriendlyName or "Microfone"
                self._mic_id = mic_id
        except Exception:
            self._mic_vol = self._mic_meter = None
            self._mic_id = None

    @staticmethod
    def _pinned_mic():
        """O microfone físico fixado no config (o padrão do Windows pode ser o CABLE Output)."""
        name = config["engine"].get("mic_device") or ""
        if not name:
            return None
        enum = comtypes.CoCreateInstance(CLSID_MMDeviceEnumerator, IMMDeviceEnumerator, comtypes.CLSCTX_INPROC_SERVER)
        col = enum.EnumAudioEndpoints(EDataFlow.eCapture.value, 1)  # só ativos
        for i in range(col.GetCount()):
            dev = col.Item(i)
            if name.lower() in (AudioUtilities.CreateDevice(dev).FriendlyName or "").lower():
                return dev
        return None

    def _refresh_sessions(self, force=False) -> None:
        if not force and time.monotonic() - self._sessions_at < 1.0:
            return
        self._sessions_at = time.monotonic()
        found: dict[str, dict] = {}
        try:
            sessions = AudioUtilities.GetAllSessions()
        except Exception:
            sessions = []
        for s in sessions:
            try:
                if s.State == 2:  # expirada
                    continue
                proc = s.Process
                if proc is None:
                    if "AudioSrv.Dll" in (s.DisplayName or ""):
                        key, name, path = SYSTEM_KEY, "Sistema", ""
                    else:
                        continue
                else:
                    if proc.pid == os.getpid():
                        continue  # o próprio stream deck aparece separado depois
                    exe = proc.name()
                    key = exe.lower()
                    try:
                        path = proc.exe()
                    except Exception:
                        path = ""
                    name = app_display_name(path, exe)
                meter = s._ctl.QueryInterface(IAudioMeterInformation)
                entry = found.setdefault(key, {"name": name, "path": path, "controls": [], "active": False})
                entry["controls"].append((s.SimpleAudioVolume, meter))
                entry["active"] = entry["active"] or s.State == 1
            except Exception:
                continue
        self._sessions = found

    def _snapshot(self) -> dict:
        self._refresh_devices()
        self._refresh_sessions()
        now = time.monotonic()
        live: dict[str, dict] = {}
        for key, e in self._sessions.items():
            try:
                vol, _ = e["controls"][0]
                live[key] = {
                    "key": key,
                    "name": e["name"],
                    "volume": round(vol.GetMasterVolume(), 3),
                    "muted": bool(vol.GetMute()),
                    "active": e["active"],
                    "icon": key != SYSTEM_KEY and bool(e["path"]),
                    "offline": False,
                }
                self._seen[key] = {"name": e["name"], "path": e["path"], "last": now}
            except Exception:
                continue

        # ordem estável: quem aparece entra no fim e nunca mais troca de lugar
        new = sorted((k for k in live if k not in self._order),
                     key=lambda k: (k != SYSTEM_KEY, live[k]["name"].lower()))
        self._order.extend(new)

        pinned = config["mixer"]["pinned"]
        pinned_keys = [p["key"] for p in pinned]
        for p in pinned:  # mantém nome/caminho do fixado atualizados
            if p["key"] in self._seen:
                p["name"], p["path"] = self._seen[p["key"]]["name"], self._seen[p["key"]]["path"]

        apps = []
        for key in pinned_keys + [k for k in self._order if k not in pinned_keys]:
            if key in live:
                a = live[key]
            else:
                meta = next((p for p in pinned if p["key"] == key), None) or self._seen.get(key)
                if key not in pinned_keys:
                    seen = self._seen.get(key)
                    if not seen or now - seen["last"] > GHOST_SECONDS:
                        self._order.remove(key)
                        self._seen.pop(key, None)
                        continue
                a = {"key": key, "name": (meta or {}).get("name", key), "volume": None, "muted": False,
                     "active": False, "icon": bool((meta or {}).get("path")), "offline": True}
            a["pinned"] = key in pinned_keys
            apps.append(a)

        def endpoint(vol, name):
            if vol is None:
                return None
            try:
                return {
                    "name": name,
                    "volume": round(vol.GetMasterVolumeLevelScalar(), 3),
                    "muted": bool(vol.GetMute()),
                }
            except Exception:
                return None

        return {
            "master": endpoint(self._speaker_vol, self._speaker_name),
            "mic": endpoint(self._mic_vol, self._mic_name),
            "apps": apps,
        }

    def _meters(self) -> dict:
        out = {}

        def peak(m):
            try:
                return round(m.GetPeakValue(), 3)
            except Exception:
                return 0.0

        if self._speaker_meter is not None:
            out[MASTER_KEY] = peak(self._speaker_meter)
        if self._mic_meter is not None:
            out[MIC_KEY] = peak(self._mic_meter)
        for key, e in self._sessions.items():
            out[key] = max((peak(m) for _, m in e["controls"]), default=0.0)
        return out

    def _set_volume(self, key: str, value: float) -> None:
        if key == MASTER_KEY and self._speaker_vol is not None:
            self._speaker_vol.SetMasterVolumeLevelScalar(value, None)
        elif key == MIC_KEY and self._mic_vol is not None:
            self._mic_vol.SetMasterVolumeLevelScalar(value, None)
        elif key in self._sessions:
            for vol, _ in self._sessions[key]["controls"]:
                try:
                    vol.SetMasterVolume(value, None)
                except Exception:
                    pass

    def _get_mute(self, key: str) -> bool:
        if key == MASTER_KEY and self._speaker_vol is not None:
            return bool(self._speaker_vol.GetMute())
        if key == MIC_KEY and self._mic_vol is not None:
            return bool(self._mic_vol.GetMute())
        if key in self._sessions:
            return bool(self._sessions[key]["controls"][0][0].GetMute())
        return False

    def _set_mute(self, key: str, muted: bool) -> None:
        if key == MASTER_KEY and self._speaker_vol is not None:
            self._speaker_vol.SetMute(muted, None)
        elif key == MIC_KEY and self._mic_vol is not None:
            self._mic_vol.SetMute(muted, None)
        elif key in self._sessions:
            for vol, _ in self._sessions[key]["controls"]:
                try:
                    vol.SetMute(muted, None)
                except Exception:
                    pass

    def _toggle_mute(self, key: str) -> None:
        self._set_mute(key, not self._get_mute(key))

    def app_path(self, key: str) -> str:
        e = self._sessions.get(key) or self._seen.get(key)
        if e:
            return e["path"]
        p = next((p for p in config["mixer"]["pinned"] if p["key"] == key), None)
        return p.get("path", "") if p else ""

    # ------------------------------------------------------------ fixar canais
    def pin(self, key: str, on: bool) -> None:
        self.run(self._pin, key, on).result()

    def _pin(self, key: str, on: bool) -> None:
        pinned = config["mixer"]["pinned"]
        exists = any(p["key"] == key for p in pinned)
        if on and not exists and key not in (MASTER_KEY, MIC_KEY):
            meta = self._seen.get(key, {})
            pinned.append({"key": key, "name": meta.get("name", key), "path": meta.get("path", "")})
        elif not on and exists:
            config["mixer"]["pinned"] = [p for p in pinned if p["key"] != key]
            if key not in self._order:
                self._order.append(key)
        config.save()

    def move_pin(self, key: str, step: int) -> None:
        pinned = config["mixer"]["pinned"]
        i = next((i for i, p in enumerate(pinned) if p["key"] == key), None)
        if i is None:
            return
        j = max(0, min(len(pinned) - 1, i + step))
        pinned.insert(j, pinned.pop(i))
        config.save()
