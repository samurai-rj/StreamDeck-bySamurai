"""Assistente de áudio: confere o VB-Cable e escolhe o microfone físico do deck.

Rode com:  .venv\\Scripts\\python.exe server\\escolher_mic.py
Grava a escolha em config.json (engine.mic_device). Pode rodar de novo quando trocar de microfone.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import sounddevice as sd

CONFIG = Path(__file__).resolve().parent.parent / "config.json"


def wasapi_devices(kind: str) -> list[str]:
    api = next((i for i, a in enumerate(sd.query_hostapis()) if "WASAPI" in a["name"]), None)
    if api is None:
        return []
    key = "max_input_channels" if kind == "in" else "max_output_channels"
    return [d["name"] for d in sd.query_devices() if d["hostapi"] == api and d[key] > 0]


def main() -> int:
    print()
    print("=== Stream Deck - configuração de áudio ===")
    print()

    outs = wasapi_devices("out")
    if not any("cable input" in n.lower() for n in outs):
        print("[!] VB-Cable NÃO encontrado (falta o dispositivo 'CABLE Input').")
        print("    Instale em https://vb-audio.com/Cable/ , reinicie o PC e rode este passo de novo.")
        print("    (O deck abre mesmo assim, mas sem voz/efeitos chegando no Discord e nos jogos.)")
        print()
    else:
        print("[ok] VB-Cable encontrado.")
        print()

    mics = [n for n in wasapi_devices("in") if "cable" not in n.lower()]
    if not mics:
        print("[!] Nenhum microfone encontrado. Conecte um e rode de novo:")
        print("    .venv\\Scripts\\python.exe server\\escolher_mic.py")
        return 1

    try:
        data = json.loads(CONFIG.read_text(encoding="utf-8"))
    except Exception:
        data = {}
    atual = data.get("engine", {}).get("mic_device", "")

    print("Qual é o seu microfone de verdade? (o deck captura dele e manda para o CABLE)")
    for i, n in enumerate(mics, 1):
        marca = "  <- atual" if atual and atual.lower() in n.lower() else ""
        print(f"  {i}) {n}{marca}")
    print()

    while True:
        try:
            esc = input(f"Número (1-{len(mics)}, Enter = manter/pular): ").strip().lstrip("﻿ï»¿").strip()
        except EOFError:
            esc = ""
        if not esc:
            print("Nada alterado.")
            return 0
        if esc.isdigit() and 1 <= int(esc) <= len(mics):
            nome = mics[int(esc) - 1]
            break
        print("Opção inválida.")

    data.setdefault("engine", {})["mic_device"] = nome
    CONFIG.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[ok] Microfone salvo: {nome}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
