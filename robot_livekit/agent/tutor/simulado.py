"""Respostas prontas para ver o fluxo sem chave, sem rede e sem custo.

Só imitam o formato dos modelos. Servem para conferir dicas, prova e moderação, não para
saber se o robô ensina bem.
"""
from __future__ import annotations

import json
import re

from .professor import Analise


class ModeradorSimulado:
    """Bloqueia falas com a palavra "proibido" e falha com a palavra "falha"."""

    async def bloqueia(self, fala: str) -> bool:
        if "falha" in fala.lower():
            raise ConnectionError("moderação fora do ar")
        return "proibido" in fala.lower()


class AnalistaSimulado:
    async def analisar(self, fala: str, historico, modo: str) -> Analise:
        baixa = fala.lower()
        if modo == "prova":
            return Analise("resposta", acertou="não sei" not in baixa)
        if re.search(r"quanto é|resolv|calcul", baixa):
            return Analise("exercicio", tema="contas")
        if modo == "exercicio":
            return Analise("tentativa", acertou="21" in baixa)
        if re.match(r"(por ?que|o que|quem|quando|como|onde)\b", baixa):
            return Analise("pergunta", tema="curiosidades")
        return Analise("conversa")


class IASimulada:
    """Escreve a resposta a partir da orientação e limpa as perguntas do resumo."""

    async def completar(self, mensagens) -> str:
        sistema, ultima = mensagens[0]["content"], mensagens[-1]["content"]
        if "painel" in sistema:
            return json.dumps([self._limpar(p) for p in json.loads(ultima)], ensure_ascii=False)
        orientacao = sistema.rsplit("ORIENTAÇÃO DO TURNO:", 1)[-1]
        partes = []
        if m := re.search(r"resposta à pergunta (\d)", orientacao):
            partes.append(f"Boa, você explicou bem a {m[1]}.")
        if m := re.search(r"faça só a pergunta (\d) de", orientacao):
            partes.append(f"Pergunta {m[1]}: o que você sabe sobre isso?")
        if "resumo" in orientacao:
            partes.append("Em resumo, você foi bem no básico e vale revisar os exemplos.")
        if m := re.search(r"dê a dica (\d)", orientacao):
            partes.append(f"Dica {m[1]}: divida em partes menores. Tenta de novo?")
        if "explique a solução" in orientacao:
            partes.append("Vamos juntos: 80 dividido por 4 é 20, 4 dividido por 4 é 1, então é 21.")
        return " ".join(partes) or "Claro! A resposta curta é essa."

    @staticmethod
    def _limpar(item: dict) -> dict:
        texto = re.sub(r"^.*?\b(quanto|por ?que|prova oral)\b", r"\1", item["pergunta"], flags=re.I)
        return {"i": item["i"], "pergunta": texto[:1].upper() + texto[1:], "tema": "estudos"}
