"""Moderação da fala antes de o robô responder.

Ao contrário do server/, que deixa passar quando a moderação cai, aqui a falha é um erro:
quem chama pede para a criança repetir. Resposta fora do formato também conta como falha.
"""
from __future__ import annotations

from typing import Protocol

from openai import AsyncOpenAI

from .ia import IA


class FalhaNaModeracao(Exception):
    pass


class Moderador(Protocol):
    async def bloqueia(self, fala: str) -> bool: ...


class ModeradorOpenAI:
    """Endpoint `/v1/moderations`."""

    def __init__(self, cliente: AsyncOpenAI, modelo: str) -> None:
        self._cliente, self.modelo = cliente, modelo

    async def bloqueia(self, fala: str) -> bool:
        try:
            r = await self._cliente.moderations.create(model=self.modelo, input=fala)
            return bool(r.results[0].flagged)
        except Exception as erro:
            raise FalhaNaModeracao(type(erro).__name__) from erro


class ModeradorLlamaGuard:
    """Llama Guard por chat: responde `safe`, ou `unsafe` e as categorias."""

    def __init__(self, ia: IA) -> None:
        self._ia = ia

    async def bloqueia(self, fala: str) -> bool:
        try:
            linhas = (await self._ia.completar([{"role": "user", "content": fala}])).split()
        except Exception as erro:
            raise FalhaNaModeracao(type(erro).__name__) from erro
        veredito = linhas[0].lower() if linhas else ""
        if veredito not in ("safe", "unsafe"):
            raise FalhaNaModeracao("resposta fora do formato")
        return veredito == "unsafe"
