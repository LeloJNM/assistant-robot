"""Provedores injetáveis do pipeline discreto (item 2.7, engine local).

O orquestrador (`run_pipeline`) falava com UM `AsyncOpenAI` em todas as etapas.
O engine local precisa apontar cada etapa para um serviço diferente em
localhost: sidecar de STT, Ollama (LLM) e Kokoro-FastAPI (TTS). Todos falam o
formato HTTP "estilo OpenAI", então cada etapa continua sendo um `AsyncOpenAI`.
Muda só o `base_url` e o nome do modelo, e as funções de `stt.py`/`llm.py`/
`tts.py` são reaproveitadas sem reescrita.

`Providers.openai(client)` reproduz o pipeline discreto de antes: o mesmo
client nas três etapas, os modelos de `settings` (campos `None`) e o resumo de
custo ligado.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any


def _same_voice(voice: str) -> str:
    return voice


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
    # Traduz a voz da config do device para uma voz que o TTS conhece (ex.: o
    # default "marin" da OpenAI não existe no Kokoro).
    resolve_voice: Callable[[str], str] = field(default=_same_voice)
    # Resumo de custo em USD/BRL (cost.py). Desligado no engine local: lá o
    # custo é zero e os nomes de modelo nem estão nas tabelas de preço.
    log_costs: bool = True

    @classmethod
    def openai(cls, client: Any) -> "Providers":
        """O pipeline discreto da OpenAI, exatamente como era antes do item 2.7."""
        return cls(stt_client=client, llm_client=client, tts_client=client)
