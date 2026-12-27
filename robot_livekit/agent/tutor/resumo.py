"""Transforma as perguntas da conversa em algo que o painel pode guardar.

A IA reescreve cada pergunta sem dados pessoais e descarta a que não der para limpar.
Depois o código confere o que ela devolveu: nome, idade, escola, e-mail ou telefone que
tenha escapado derruba a pergunta. Se a limpeza falhar, nada é enviado.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re

import httpx2 as httpx

from .ia import IA, ler_json
from .professor import Registro

logger = logging.getLogger("tutor")

LIMITE = 60.0  # s: acontece depois da conversa, então pode demorar
MAXIMO_POR_ENVIO = 100
_PERGUNTA, _TEMA = 200, 40  # caracteres; os mesmos limites do server/

_PEDIDO = """\
Você prepara perguntas de alunos para um painel que o professor lê.
Reescreva cada pergunta em uma frase curta e geral, só com o assunto de estudo.
Tire tudo que identifique alguém: nome, apelido, idade, escola, turma, professor, família,
cidade, endereço, contato, saúde e histórias pessoais.
Se sobrar algo pessoal, ou se não der para entender a pergunta, descarte.
Responda só com uma lista JSON, com um item para cada pergunta recebida:
[{"i": 0, "pergunta": "...", "tema": "assunto em até 3 palavras"}, {"i": 1, "descartar": true}]
"""

_NOME = r"((?:[^\W\d_]+\s*){1,4})"
_PISTAS = [
    rf"\b(?:me chamo|meu nome (?:é|e)|meu apelido (?:é|e)|sou [oa])\s+{_NOME}",
    rf"\b(?:escola|col[ée]gio|creche)\s+{_NOME}",
    rf"\b(?:professora?|prof|tia|tio|irm[ãa]o?|m[ãa]e|pai|amig[oa]|v[óo]|av[óô])\s+{_NOME}",
    rf"\bmoro (?:em|no|na)\s+{_NOME}",
    r"\b(?:tenho|fiz|fa[çc]o|vou fazer)\s+(\w+)\s+anos\b",
]
# Param a captura: depois delas o texto já não é nome.
_FIM_DO_NOME = set(
    "e que quero quer mandou pediu disse falou é tem tenho eu a o as os na no em de da do para pra "
    "com por como qual quanto quantos quando onde me minha meu uma um não hoje ontem vai foi está "
    "ta tá aqui ali muito mais mas se porque sobre estudo aluno aluna menino menina ano robô".split()
)
_SEMPRE = re.compile(
    r"\S+@\S+|\d{2}\W*9?\d{4}\W?\d{4}|\b\w+\s+anos\b.{0,20}\bidade\b|\bcom \w+ anos\b"
    r"|\btenho \w+ anos\b|\bme chamo\b|\bmeu nome\b", re.I
)


def pistas_pessoais(fala: str) -> set[str]:
    """Palavras da fala que parecem nome, escola ou idade, em minúsculas."""
    achadas: set[str] = set()
    for padrao in _PISTAS:
        for trecho in re.findall(padrao, fala, re.I):
            for palavra in trecho.lower().split():
                if palavra in _FIM_DO_NOME:
                    break
                achadas.add(palavra)
    return achadas


def _tem_dado_pessoal(texto: str, pistas: set[str]) -> bool:
    return bool(_SEMPRE.search(texto)) or bool(pistas & set(re.findall(r"\w+", texto.lower())))


class Limpador:
    def __init__(self, ia: IA, *, limite: float = LIMITE) -> None:
        self._ia, self._limite = ia, limite

    async def limpar(self, registros: list[Registro]) -> list[dict]:
        """As perguntas prontas para o painel. Levanta se a IA falhar ou fugir do formato."""
        numeradas = [{"i": i, "pergunta": r.pergunta} for i, r in enumerate(registros)]
        itens = ler_json(await asyncio.wait_for(self._ia.completar([
            {"role": "system", "content": _PEDIDO},
            {"role": "user", "content": json.dumps(numeradas, ensure_ascii=False)},
        ]), self._limite))
        if not isinstance(itens, list):
            raise ValueError("a limpeza não devolveu uma lista")
        pistas = set().union(*(pistas_pessoais(r.pergunta) for r in registros))
        limpas: dict[int, dict] = {}
        for item in itens:
            if item.get("descartar"):
                continue
            i, pergunta, tema = item["i"], item["pergunta"].strip(), item["tema"].strip()
            if type(i) is not int or not 0 <= i < len(registros) or not pergunta or not tema:
                raise ValueError("a limpeza devolveu um item inválido")
            if len(pergunta) > _PERGUNTA or len(tema) > _TEMA:
                continue
            if _tem_dado_pessoal(f"{pergunta} {tema}", pistas):
                continue
            limpas[i] = {
                "pergunta": pergunta, "tema": tema,
                "tipo": registros[i].tipo, "travou": registros[i].travou,
            }
        return [limpas[i] for i in sorted(limpas)]


async def enviar(
    perguntas: list[dict], painel: str, segredo: str, device_id: str,
    *, transporte: httpx.AsyncBaseTransport | None = None,
) -> bool:
    if not perguntas:
        return False
    async with httpx.AsyncClient(timeout=10, transport=transporte) as http:
        resposta = await http.post(
            f"{painel.rstrip('/')}/devices/{device_id}/resumos",
            headers={"Authorization": f"Bearer {segredo}"},
            json={"perguntas": perguntas},
        )
    resposta.raise_for_status()
    return True


async def limpar_e_enviar(
    registros: list[Registro], limpador: Limpador, painel: str, segredo: str, device_id: str,
    *, transporte: httpx.AsyncBaseTransport | None = None,
) -> int:
    """Quantas perguntas chegaram ao painel. Nunca levanta: a conversa já acabou.

    O log leva só o tipo do erro, porque a mensagem pode citar a fala da criança.
    """
    if not registros:
        return 0
    try:
        limpas = await limpador.limpar(registros[-MAXIMO_POR_ENVIO:])
    except Exception as erro:
        logger.warning("limpeza falhou (%s): nada foi enviado ao painel", type(erro).__name__)
        return 0
    try:
        enviou = await enviar(limpas, painel, segredo, device_id, transporte=transporte)
        return len(limpas) if enviou else 0
    except httpx.HTTPError as erro:
        logger.warning("o painel não recebeu o resumo: %s", type(erro).__name__)
        return 0
