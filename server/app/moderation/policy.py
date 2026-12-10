"""Ponto de extensão de guardrails/moderação.

`ModerationPolicy` é aplicada ANTES do LLM sobre o texto transcrito do usuário.
A implementação padrão usa a **OpenAI Moderation** (gratuita) e devolve um veredito;
se bloqueado, o orquestrador NÃO chama o LLM e fala uma mensagem de recusa.

O nível de moderação vem da config por device (ex.: "kids", "teen", "off"), então a
severidade é configurável por dispositivo — cumprindo o requisito de guardrails do PRD.
A política de recusa (system prompt) fica no LLM; aqui tratamos o bloqueio pré-LLM.
"""
from __future__ import annotations

import abc
from dataclasses import dataclass

from openai import AsyncOpenAI

from ..config import settings


@dataclass
class ModerationVerdict:
    blocked: bool
    reason: str = ""


class ModerationPolicy(abc.ABC):
    @abc.abstractmethod
    async def check(self, text: str, level: str) -> ModerationVerdict:
        """Avalia o texto do usuário sob o nível de moderação do device."""

    def refusal_message(self, level: str) -> str:
        return (
            "Desculpa, não posso falar sobre isso. Que tal a gente conversar sobre "
            "os seus estudos ou algum projeto da sala maker?"
        )


class OpenAIModerationPolicy(ModerationPolicy):
    """Usa a OpenAI Moderation. Nível "off" desliga a checagem."""

    def __init__(self, client: AsyncOpenAI):
        self._client = client

    async def check(self, text: str, level: str) -> ModerationVerdict:
        if level == "off" or not text.strip():
            return ModerationVerdict(blocked=False)

        try:
            resp = await self._client.moderations.create(
                model=settings.moderation_model, input=text
            )
        except Exception as exc:  # fail-open com log — não derruba a conversa
            print(f"[MOD] Moderation call failed, allowing: {exc}")
            return ModerationVerdict(blocked=False)

        result = resp.results[0]
        if result.flagged:
            categories = result.categories.model_dump()
            flagged = [c for c, v in categories.items() if v]
            return ModerationVerdict(blocked=True, reason=",".join(flagged))
        return ModerationVerdict(blocked=False)


class LlamaGuardModerationPolicy(ModerationPolicy):
    """Moderação local com o Llama Guard 3 servido pelo Ollama (item 2.7).

    Substitui a OpenAI Moderation no engine `local`. O `client` é um
    `AsyncOpenAI` apontado para o Ollama (`/v1`), então a chamada é um chat
    completion comum: o modelo recebe a fala do usuário e responde `safe` ou
    `unsafe` seguido das categorias violadas (`S1`..`S14`).

    Mesma semântica da `OpenAIModerationPolicy`: nível "off" e texto vazio nem
    chamam o modelo. Erro na chamada ou resposta fora do formato deixam passar
    (fail-open com log), porque a moderação não pode derrubar a conversa.
    """

    def __init__(self, client: AsyncOpenAI, model: str):
        self._client = client
        self._model = model

    async def check(self, text: str, level: str) -> ModerationVerdict:
        if level == "off" or not text.strip():
            return ModerationVerdict(blocked=False)

        try:
            resp = await self._client.chat.completions.create(
                model=self._model,
                messages=[{"role": "user", "content": text}],
                temperature=0,
            )
            raw = (resp.choices[0].message.content or "").strip()
        except Exception as exc:  # fail-open com log — não derruba a conversa
            print(f"[MOD] Llama Guard call failed, allowing: {exc}")
            return ModerationVerdict(blocked=False)

        lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
        if not lines:
            print(f"[MOD] Llama Guard: resposta vazia/inesperada {raw!r}, allowing")
            return ModerationVerdict(blocked=False)
        if lines[0].lower() == "unsafe":
            reason = lines[1].replace(" ", "") if len(lines) > 1 else "unsafe"
            return ModerationVerdict(blocked=True, reason=reason)
        if lines[0].lower() != "safe":
            print(f"[MOD] Llama Guard: resposta inesperada {raw!r}, allowing")
        return ModerationVerdict(blocked=False)


class NoOpModerationPolicy(ModerationPolicy):
    async def check(self, text: str, level: str) -> ModerationVerdict:
        return ModerationVerdict(blocked=False)
