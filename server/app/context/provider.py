"""Ponto de extensão do RAG.

`ContextProvider` é a interface que uma futura camada de RAG implementa: dado o
device e o texto do usuário, devolve trechos de contexto para injetar no prompt.
O padrão é `NoOpContextProvider` (não faz retrieval) — assim o pipeline já tem o
ponto de extensão sem nenhuma dependência de vector store agora (checklist 2.1).

Para implementar RAG depois: crie p.ex. `VectorContextProvider` que consulta um
índice (por device) e retorne o texto relevante — sem tocar no orquestrador.
"""
from __future__ import annotations

import abc


class ContextProvider(abc.ABC):
    @abc.abstractmethod
    async def get_context(self, device_id: str, user_text: str) -> str:
        """Trecho de contexto para injetar no system prompt (ou "" se nenhum)."""


class NoOpContextProvider(ContextProvider):
    async def get_context(self, device_id: str, user_text: str) -> str:
        return ""
