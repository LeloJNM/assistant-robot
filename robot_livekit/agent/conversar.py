"""Conversa com uma opção de voz pelo microfone. Ctrl+C ou 60 s de silêncio encerram.

    python conversar.py base
    python conversar.py fish --minutos 10
    python conversar.py local --tutor     # com dicas, prova oral e moderação
    python conversar.py --dispositivos   # lista microfones e alto-falantes
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import signal
import time

import sounddevice as sd
from livekit.agents import utils

from tutor import config, opcoes, relatorio, robo, servicos
from tutor.ao_vivo import MedidorAoVivo, Microfone


async def principal(args) -> dict:
    medidor = MedidorAoVivo()
    fim = asyncio.Event()
    loop = asyncio.get_running_loop()
    signal.signal(signal.SIGINT, lambda *_: loop.call_soon_threadsafe(fim.set))
    dialogo: list[dict] = []
    erros: list[str] = []

    def item(ev) -> None:
        if getattr(ev.item, "type", "") == "message":
            quem = "Você" if ev.item.role == "user" else "Robô"
            dialogo.append({"quem": ev.item.role, "texto": ev.item.text_content})
            print(f"{quem}: {ev.item.text_content}")

    def erro(ev) -> None:
        erros.append(str(getattr(ev.error, "error", ev.error)))
        print("Erro:", erros[-1])

    async with utils.http_context.open():
        professor = servicos.professor(args.opcao) if args.tutor else None
        sessao, agente = opcoes.montar(args.opcao, professor=professor, aquecimento_do_eco=3.0)
        microfone = Microfone(medidor, args.entrada, args.saida)
        sessao.input.audio, sessao.output.audio = microfone.entrada, microfone.saida
        sessao.on("conversation_item_added", item)
        sessao.on("error", erro)
        sessao.on("close", lambda ev: fim.set())
        robo.encerrar_no_silencio(sessao, fim.set)
        if args.tutor:
            robo.acompanhar_olhos(sessao, lambda estado: print(f"  (olhos: {estado})"))
        inicio = time.time()
        await sessao.start(agente, record=False)
        microfone.iniciar()
        print("Pode falar. Use fone de ouvido para o robô não ouvir a si mesmo.\n")
        try:
            await asyncio.wait_for(fim.wait(), args.minutos * 60)
        except asyncio.TimeoutError:
            pass
        segundos = time.time() - inicio
        usos = list(sessao.usage.model_usage)
        await sessao.aclose()
        await microfone.fechar()
    return {
        "esperas": medidor.esperas, "cortes": medidor.cortes,
        "interrupcoes": medidor.interrupcoes, "segundos": segundos, "usos": usos,
        "dialogo": dialogo, "erro": erros[-1] if erros else None,
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument("opcao", nargs="?", choices=list(config.CHAVES))
    p.add_argument("--minutos", type=float, default=10)
    p.add_argument("--entrada", type=int, help="número do microfone")
    p.add_argument("--saida", type=int, help="número do alto-falante")
    p.add_argument("--tutor", action="store_true", help="liga dicas, prova oral e moderação")
    p.add_argument("--dispositivos", action="store_true")
    argumentos = p.parse_args()
    if argumentos.dispositivos:
        raise SystemExit(print(sd.query_devices()))
    if not argumentos.opcao:
        p.error("diga qual opção usar")
    logging.basicConfig(level=logging.WARNING)
    config.carregar_env()
    chaves_faltando = servicos.chaves_faltando if argumentos.tutor else config.chaves_faltando
    if faltam := chaves_faltando(argumentos.opcao):
        raise SystemExit(f"Falta no .env: {', '.join(faltam)}")
    bruto = asyncio.run(principal(argumentos))
    nota = input("\nNota de 1 a 5 para o português dele (Enter pula): ").strip()
    bruto["nota"] = int(nota) if nota in {"1", "2", "3", "4", "5"} else None
    relatorio.guardar(argumentos.opcao, "microfone", bruto)
    print("\n" + relatorio.tabela())
