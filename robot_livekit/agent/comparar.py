"""Mede opções de voz com as mesmas gravações.

    python comparar.py base              # uma ou mais opções: base fish gemini qwen-flash
    python comparar.py todas
    python comparar.py base --sinteticas # usa vozes geradas, enquanto não há gravações
    python comparar.py --tabela          # só mostra o que já foi medido
"""
from __future__ import annotations

import argparse
import asyncio
import logging

from livekit.agents import utils

from tutor import config, opcoes, relatorio
from tutor.comparacao import carregar_frases, medir


async def principal(args) -> None:
    pasta = config.GRAVACOES / ("sinteticas" if args.sinteticas else "minhas")
    try:
        frases, interrupcao = carregar_frases(pasta)
    except FileNotFoundError as falta:
        raise SystemExit(f"Falta a gravação {falta.filename}. Rode primeiro: python gravar.py")
    for opcao in list(config.CHAVES) if "todas" in args.opcoes else args.opcoes:
        faltam = config.chaves_faltando(opcao)
        if faltam:
            print(f"\n{opcao}: pulada, falta no .env: {', '.join(faltam)}")
            continue
        print(f"\n{opcao}")
        async with utils.http_context.open():
            sessao, agente = opcoes.montar(opcao)
            bruto = await medir(
                sessao, agente, frases[: args.frases], interrupcao,
                repeticoes=args.interrupcoes, avisar=lambda t: print("  " + t),
            )
        tipo = "sinteticas" if args.sinteticas else "gravadas"
        print("  guardado em", relatorio.guardar(opcao, tipo, bruto))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument("opcoes", nargs="*", choices=[*config.CHAVES, "todas"], default=[])
    p.add_argument("--sinteticas", action="store_true")
    p.add_argument("--frases", type=int, default=20)
    p.add_argument("--interrupcoes", type=int, default=3)
    p.add_argument("--tabela", action="store_true")
    argumentos = p.parse_args()
    if not argumentos.opcoes and not argumentos.tabela:
        p.error("diga qual opção medir, ou use --tabela")
    logging.basicConfig(level=logging.WARNING)
    config.carregar_env()
    if argumentos.opcoes:
        asyncio.run(principal(argumentos))
    print("\n" + relatorio.tabela())
