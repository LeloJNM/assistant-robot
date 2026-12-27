"""Chamadas de texto a um modelo, sem dizer qual. Os testes trocam isto por respostas prontas."""
from __future__ import annotations

import json
from typing import Protocol

from openai import AsyncOpenAI

Mensagem = dict[str, str]  # {"role": ..., "content": ...}


class IA(Protocol):
    async def completar(self, mensagens: list[Mensagem]) -> str: ...


class IACompativel:
    """Qualquer serviço que fale o formato de chat da OpenAI, na nuvem ou no PC."""

    def __init__(self, cliente: AsyncOpenAI, modelo: str, extra: dict | None = None) -> None:
        self._cliente, self.modelo, self._extra = cliente, modelo, extra or None

    async def completar(self, mensagens: list[Mensagem]) -> str:
        r = await self._cliente.chat.completions.create(
            model=self.modelo, messages=mensagens, extra_body=self._extra
        )
        return (r.choices[0].message.content or "").strip()


def ler_json(texto: str):
    """O primeiro objeto ou lista JSON do texto. Modelos pequenos põem prosa ou ``` em volta."""
    comecos = [i for i in (texto.find("{"), texto.find("[")) if i >= 0]
    if not comecos:
        raise ValueError("a resposta não tem JSON")
    return json.JSONDecoder().raw_decode(texto[min(comecos):])[0]
