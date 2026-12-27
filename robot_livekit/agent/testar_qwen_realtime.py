"""Teste rápido de português do Qwen Omni Realtime, antes de escrever o adaptador.

    python testar_qwen_realtime.py --sinteticas

Toca cinco frases em tempo real, sem o LiveKit, e guarda em saidas/qwen-realtime/ a
voz de cada resposta para você ouvir. Mostra a transcrição, a espera e o consumo.
Protocolo: alibabacloud.com/help/en/model-studio/client-events e server-events.
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import time

import aiohttp
import numpy as np
from livekit import rtc

from tutor import config
from tutor.audio import TAXA, gravar_wav, ler_wav, limites_da_fala

FRASES = ["02", "05", "11", "15", "19"]  # duas diretas e três com pausa no meio
TAXA_ENTRADA = 16000
MODELO = "qwen3.8-omni-flash-realtime"


def configuracao(voz: str) -> dict:
    return {
        "type": "session.update",
        "session": {
            "modalities": ["text", "audio"],
            "voice": voz,
            "input_audio_format": "pcm",
            "output_audio_format": "pcm",
            "instructions": config.PERSONA + config.REGRA_DE_FALA,
            "input_audio_transcription": {"model": "qwen3-asr-flash-realtime"},
            "turn_detection": {"type": "semantic_vad"},
        },
    }


def para_16k(pcm: np.ndarray) -> bytes:
    reamostrador = rtc.AudioResampler(TAXA, TAXA_ENTRADA)
    quadros = reamostrador.push(rtc.AudioFrame(pcm.tobytes(), TAXA, 1, len(pcm)))
    return b"".join(bytes(q.data) for q in [*quadros, *reamostrador.flush()])


async def testar(ws, frase: str, pcm: np.ndarray) -> dict:
    audio = para_16k(pcm)
    _, fim = limites_da_fala(pcm)
    inicio = time.time()
    r = {"frase": frase, "ouviu": "", "disse": "", "respostas": 0, "espera": None, "consumo": []}
    voz = bytearray()

    async def enviar() -> None:
        passo = TAXA_ENTRADA // 10 * 2  # 100 ms por vez; depois da frase, silêncio
        for i in range(10_000):
            parte = audio[i * passo : (i + 1) * passo].ljust(passo, b"\0")
            await ws.send_json(
                {"type": "input_audio_buffer.append", "audio": base64.b64encode(parte).decode()}
            )
            await asyncio.sleep(max(0.0, inicio + (i + 1) * 0.1 - time.time()))

    envio = asyncio.create_task(enviar())
    try:
        while True:
            ev = await asyncio.wait_for(ws.receive_json(), 15)
            tipo = ev["type"]
            if tipo == "error":
                raise RuntimeError(ev["error"])
            if tipo == "conversation.item.input_audio_transcription.completed":
                r["ouviu"] += ev["transcript"]
            elif tipo == "response.audio.delta":
                if r["espera"] is None:
                    r["espera"] = time.time() - (inicio + fim)
                voz += base64.b64decode(ev["delta"])
            elif tipo == "response.audio_transcript.done":
                r["disse"] += ev["transcript"]
            elif tipo == "response.done":
                r["respostas"] += 1
                r["consumo"].append(ev["response"].get("usage"))
                if time.time() > inicio + fim:
                    break
    finally:
        envio.cancel()
    gravar_wav(
        config.SAIDAS / "qwen-realtime" / f"{frase}.wav",
        np.frombuffer(bytes(voz[: len(voz) // 2 * 2]), np.int16),
    )
    return r


async def principal(args) -> None:
    pasta = config.GRAVACOES / ("sinteticas" if args.sinteticas else "minhas")
    workspace = os.environ["DASHSCOPE_WORKSPACE_ID"]
    url = f"wss://{workspace}.ap-southeast-1.maas.aliyuncs.com/api-ws/v1/realtime?model={MODELO}"
    cabecalho = {"Authorization": f"Bearer {os.environ['DASHSCOPE_API_KEY']}"}
    async with aiohttp.ClientSession() as http, http.ws_connect(url, headers=cabecalho) as ws:
        await ws.send_json(configuracao(args.voz))
        for frase in FRASES:
            r = await testar(ws, frase, ler_wav(pasta / f"{frase}.wav"))
            print(json.dumps(r, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument("--sinteticas", action="store_true")
    p.add_argument("--voz", default="Tina")
    argumentos = p.parse_args()
    config.carregar_env()
    if faltam := config.chaves_faltando("qwen-flash"):
        raise SystemExit(f"Falta no .env: {', '.join(faltam)}")
    asyncio.run(principal(argumentos))
