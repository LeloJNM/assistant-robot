"""Grava com a sua voz as frases da comparação. As gravações ficam fora do git.

    python gravar.py              # grava as que faltam
    python gravar.py 12 pedido    # regrava só estas
    python gravar.py --sinteticas # gera as frases com a voz da OpenAI, para testar o medidor
"""
from __future__ import annotations

import argparse
import json

import numpy as np
import sounddevice as sd
from openai import OpenAI

from tutor import config
from tutor.audio import TAXA, gravar_wav, limites_da_fala, maior_pausa

PAUSA = 1.2  # s, no meio das frases com [pausa]


def gravar_do_microfone(entrada: int | None) -> np.ndarray:
    blocos: list[np.ndarray] = []
    with sd.InputStream(
        samplerate=TAXA, channels=1, dtype="int16", device=entrada,
        callback=lambda dados, *_: blocos.append(dados[:, 0].copy()),
    ):
        input("   gravando... Enter para parar ")
    return np.concatenate(blocos) if blocos else np.zeros(0, np.int16)


def minhas(frases: list[dict], pedidas: list[str], entrada: int | None) -> None:
    pasta = config.GRAVACOES / "minhas"
    for frase in frases:
        destino = pasta / f"{frase['id']}.wav"
        if frase["id"] not in pedidas if pedidas else destino.exists():
            continue
        com_pausa = "[pausa]" in frase["texto"]
        while True:
            print(f"\n{frase['id']}: {frase['texto'].replace('[pausa]', '(pare 1 segundo)')}")
            input("   Enter para começar ")
            pcm = gravar_do_microfone(entrada)
            try:
                limites_da_fala(pcm)
            except ValueError as erro:
                print(f"   {erro}, tente de novo")
                continue
            if com_pausa and maior_pausa(pcm) < 0.7:
                print("   a pausa ficou curta demais, tente de novo")
                continue
            gravar_wav(destino, pcm)
            break
    print("\nPronto:", pasta)


def sinteticas(frases: list[dict]) -> None:
    config.carregar_env()
    cliente = OpenAI()

    def falar(texto: str) -> np.ndarray:
        audio = cliente.audio.speech.create(
            model=config.modelo_de_voz(), voice="nova", input=texto, response_format="pcm",
            instructions="Fale em português do Brasil, como uma criança de 10 anos conversando.",
        ).read()
        pcm = np.frombuffer(audio[: len(audio) // 2 * 2], np.int16)
        inicio, fim = limites_da_fala(pcm)
        return pcm[int(inicio * TAXA) : int(fim * TAXA)]

    silencio = np.zeros(int(PAUSA * TAXA), np.int16)
    for frase in frases:
        destino = config.GRAVACOES / "sinteticas" / f"{frase['id']}.wav"
        if destino.exists():
            continue
        partes: list[np.ndarray] = []
        for parte in frase["texto"].split("[pausa]"):
            partes += [silencio, falar(parte.strip())]
        gravar_wav(destino, np.concatenate(partes[1:]))
        print(destino.name)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument("ids", nargs="*")
    p.add_argument("--sinteticas", action="store_true")
    p.add_argument("--entrada", type=int, help="número do microfone (python conversar.py --dispositivos)")
    argumentos = p.parse_args()
    lista = json.loads((config.PASTA / "tutor/frases.json").read_text(encoding="utf-8"))
    todas = lista["frases"] + lista["interrupcao"]
    if argumentos.sinteticas:
        sinteticas(todas)
    else:
        minhas(todas, argumentos.ids, argumentos.entrada)
