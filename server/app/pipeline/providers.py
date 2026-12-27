"""Provedores injetáveis do pipeline discreto (item 2.7, engine local).

O orquestrador (`run_pipeline`) falava com UM `AsyncOpenAI` em todas as etapas.
O engine local precisa apontar cada etapa para um serviço diferente em
localhost: sidecar de STT, Ollama (LLM) e Kokoro-FastAPI (TTS). Todos falam o
formato HTTP "estilo OpenAI", então cada etapa continua sendo um `AsyncOpenAI`.
Muda só o `base_url` e o nome do modelo, e as funções de `stt.py`/`llm.py`/
`tts.py` são reaproveitadas sem reescrita.

`Providers.openai(client)` é o pipeline discreto: os modelos de `settings`
(campos `None`), o resumo de custo ligado e o mesmo client nas três etapas,
menos na voz quando `TTS_BASE_URL` aponta para outro fornecedor.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

from openai import AsyncOpenAI

from ..config import settings


def _same_voice(voice: str) -> str:
    return voice


@lru_cache(maxsize=1)
def _external_tts_client(base_url: str, api_key: str) -> AsyncOpenAI:
    """Client da voz externa, reusado entre turnos (mantém a conexão aberta).

    Sem chave vai um texto qualquer: deixar vazio faria o SDK pegar a
    OPENAI_API_KEY do ambiente e mandá-la para outro fornecedor.
    """
    return AsyncOpenAI(base_url=base_url, api_key=api_key or "sem-chave")


@dataclass(frozen=True)
class Providers:
    """Um client por etapa + o modelo de cada uma (`None` = default de settings)."""

    stt_client: Any
    llm_client: Any
    tts_client: Any
    stt_model: str | None = None
    stt_language: str | None = None
    llm_model: str | None = None
    llm_extra_body: dict | None = None
    tts_model: str | None = None
    tts_rate: int | None = None  # taxa do PCM devolvido pelo TTS (None = 24 kHz)
    tts_extra_body: dict | None = None
    # Traduz a voz da config do device para uma voz que o TTS conhece (ex.: o
    # default "marin" da OpenAI não existe no Kokoro).
    resolve_voice: Callable[[str], str] = field(default=_same_voice)
    # Resumo de custo em USD/BRL (cost.py). Desligado no engine local: lá o
    # custo é zero e os nomes de modelo nem estão nas tabelas de preço.
    log_costs: bool = True

    @classmethod
    def openai(cls, client: Any) -> "Providers":
        """O pipeline discreto: OpenAI, com a voz de outro fornecedor se configurada."""
        effort = settings.llm_reasoning_effort
        if settings.llm_model.startswith("gpt-4"):
            effort = ""  # sem raciocínio: a API recusa o campo
        llm_extra_body = {"reasoning_effort": effort} if effort else None

        if not settings.tts_base_url:
            return cls(
                stt_client=client,
                llm_client=client,
                tts_client=client,
                llm_extra_body=llm_extra_body,
            )
        return cls(
            stt_client=client,
            llm_client=client,
            tts_client=_external_tts_client(settings.tts_base_url, settings.tts_api_key),
            llm_extra_body=llm_extra_body,
            tts_extra_body=settings.tts_extra_body or None,
            resolve_voice=lambda _voice: settings.tts_voice,
        )
