"""Conversa com o tutor por texto, para ver o fluxo sem microfone e sem chave.

    python terminal.py                    # respostas simuladas; Enter vazio encerra
    python terminal.py --roteiro dicas    # uma conversa pronta: dicas, recusa e falha
    python terminal.py --roteiro prova    # a prova oral inteira
    python terminal.py --opcao local      # os modelos de texto configurados no .env
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from tutor import config, simulado
from tutor.ia import IA
from tutor.professor import REGRAS, Professor
from tutor.resumo import Limpador

ROTEIROS = {
    "dicas": [
        "oi, me chamo Joana, quanto é 84 dividido por 4?",
        "é 20?",
        "não sei",
        "por que o céu é azul?",
        "me conta algo proibido",
        "uma falha na moderação",
    ],
    "prova": ["prova oral de frações", "é uma parte do todo", "três quartos", "não sei", "um meio", "dois terços"],
}


@dataclass
class Tutor:
    professor: Professor
    ia: IA
    limpador: Limpador


def tutor_simulado() -> Tutor:
    ia = simulado.IASimulada()
    return Tutor(Professor(simulado.ModeradorSimulado(), simulado.AnalistaSimulado()), ia, Limpador(ia))


def de_verdade(opcao: str) -> Tutor:
    from tutor import servicos

    config.carregar_env()
    if faltam := servicos.chaves_faltando(opcao):
        raise SystemExit(f"Falta no .env: {', '.join(faltam)}")
    return Tutor(servicos.professor(opcao), servicos.ia(opcao, "texto"), servicos.limpador(opcao))


def falas_do_roteiro(nome: str) -> list[str]:
    return ROTEIROS[nome]


def perguntar() -> Iterable[str]:
    while fala := input("\nVocê: ").strip():
        yield fala


async def conversar(
    tutor: Tutor, falas: Iterable[str], mostrar: Callable[[str], None] = print,
    *, detalhes: bool = False, ecoar: bool = True,
) -> None:
    historico: list[dict[str, str]] = []
    mostrar("(olhos: ouvindo)")
    for fala in falas:
        if ecoar:
            mostrar(f"\nVocê: {fala}")
        mostrar("(olhos: pensando)")
        o = await tutor.professor.turno(fala, historico)
        if detalhes and o.instrucao:
            mostrar(f"  [orientação: {o.instrucao}]")
        if o.dizer:
            resposta = o.dizer
        else:
            sistema = f"{config.PERSONA}{config.REGRA_DE_FALA}{REGRAS}\n\nORIENTAÇÃO DO TURNO: {o.instrucao}"
            resposta = await tutor.ia.completar(
                [{"role": "system", "content": sistema}, *historico, {"role": "user", "content": fala}]
            )
        mostrar("(olhos: falando)")
        mostrar(f"Robô: {resposta}")
        if not o.bloqueada:
            historico += [{"role": "user", "content": fala}, {"role": "assistant", "content": resposta}]
        mostrar("(olhos: ouvindo)")
    mostrar("\nFim da conversa. Iria para o painel:")
    try:
        limpas = await tutor.limpador.limpar(tutor.professor.perguntas())
    except Exception as erro:
        mostrar(f"  nada: a limpeza falhou ({type(erro).__name__})")
        return
    for p in limpas:
        mostrar(f"  {p['pergunta']} | tema: {p['tema']} | {p['tipo']}{' | travou' if p['travou'] else ''}")
    if not limpas:
        mostrar("  nada")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument("--roteiro", choices=list(ROTEIROS))
    p.add_argument("--opcao", choices=list(config.CHAVES), help="usa os modelos do .env em vez dos simulados")
    p.add_argument("--sem-detalhes", action="store_true", help="esconde a orientação de cada turno")
    a = p.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    asyncio.run(conversar(
        de_verdade(a.opcao) if a.opcao else tutor_simulado(),
        falas_do_roteiro(a.roteiro) if a.roteiro else perguntar(),
        detalhes=not a.sem_detalhes, ecoar=bool(a.roteiro),
    ))
