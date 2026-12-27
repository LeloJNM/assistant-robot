"""Custo de uma sessão a partir do consumo que cada fornecedor informa.

Preços em dólar por milhão de tokens, salvo quando o nome diz outra unidade.
Conferidos em 27/12/2026:
- OpenAI: developers.openai.com/api/docs/pricing
- Google: aistudio.google.com/docs/pricing (nível pago)
- Fish Audio: docs.fish.audio/developer-guide/models-pricing/pricing-and-rate-limits
- Alibaba: alibabacloud.com/help/en/model-studio/model-pricing (Singapura)

Modelo sem preço na tabela deixa o total vazio e gera um aviso: usar o preço de
outro modelo produziria um número errado com cara de certo.
"""
from __future__ import annotations

import math
from collections.abc import Iterable, Set

from livekit.agents.metrics.usage import LLMModelUsage, ModelUsage, STTModelUsage, TTSModelUsage

from .config import REAIS_POR_DOLAR

TEXTO = {
    "gpt-4o-mini": {"entrada": 0.15, "cache": 0.075, "saida": 0.60},
    "gpt-6-luna": {"entrada": 0.10, "cache": 0.01, "saida": 0.50},
    "qwen3.8-omni-flash": {"entrada": 0.15, "cache": 0.016, "saida": 0.47},
}
# Modelos que ouvem e falam: áudio e texto têm preços diferentes.
MULTIMODAL = {
    "gemini-live-1": {
        "audio_entrada": 3.00, "audio_cache": 0.15, "audio_saida": 12.00,
        "texto_entrada": 0.75, "texto_cache": 0.0375, "texto_saida": 4.50,
    },
}
TRANSCRICAO_TOKENS = {
    "gpt-4o-transcribe": {"entrada": 6.00, "saida": 10.00, "por_minuto": 0.006},
    "gpt-4o-mini-transcribe": {"entrada": 3.00, "saida": 5.00, "por_minuto": 0.003},
}
# Recebem todo o áudio da sessão, inclusive o silêncio, e cobram por minuto.
TRANSCRICAO_AO_VIVO_MINUTO = {"gpt-live-transcribe": 0.017}
# Recebem só os trechos com fala.
TRANSCRICAO_POR_TRECHO_MINUTO = {"gpt-transcribe": 0.0045}
VOZ = {"gpt-4o-mini-tts": {"entrada": 0.60, "saida": 12.00, "por_minuto": 0.015}}

FISH_POR_HORA = 1.00

_MILHAO = 1_000_000


def _texto(uso: LLMModelUsage) -> float:
    p = TEXTO[uso.model]
    novos = uso.input_tokens - uso.input_cached_tokens
    return (
        novos * p["entrada"] + uso.input_cached_tokens * p["cache"] + uso.output_tokens * p["saida"]
    ) / _MILHAO


def _multimodal(uso: LLMModelUsage, avisos: list[str]) -> float:
    p = MULTIMODAL[uso.model]
    # O que o fornecedor não separou por modalidade entra como áudio, o mais caro.
    entrada_solta = max(0, uso.input_tokens - uso.input_audio_tokens - uso.input_text_tokens)
    saida_solta = max(0, uso.output_tokens - uso.output_audio_tokens - uso.output_text_tokens)
    if entrada_solta or saida_solta:
        avisos.append(
            f"{uso.model}: {entrada_solta + saida_solta} tokens sem modalidade, "
            "cobrados como áudio"
        )
    audio_novo = uso.input_audio_tokens + entrada_solta - uso.input_cached_audio_tokens
    texto_novo = uso.input_text_tokens - uso.input_cached_text_tokens
    return (
        audio_novo * p["audio_entrada"]
        + uso.input_cached_audio_tokens * p["audio_cache"]
        + texto_novo * p["texto_entrada"]
        + uso.input_cached_text_tokens * p["texto_cache"]
        + (uso.output_audio_tokens + saida_solta) * p["audio_saida"]
        + uso.output_text_tokens * p["texto_saida"]
    ) / _MILHAO


def _transcricao(uso: STTModelUsage, segundos: float, avisos: list[str]) -> float | None:
    if uso.model in TRANSCRICAO_AO_VIVO_MINUTO:
        return segundos / 60 * TRANSCRICAO_AO_VIVO_MINUTO[uso.model]
    if uso.model in TRANSCRICAO_POR_TRECHO_MINUTO:
        return uso.audio_duration / 60 * TRANSCRICAO_POR_TRECHO_MINUTO[uso.model]
    p = TRANSCRICAO_TOKENS.get(uso.model)
    if p is None:
        return None
    if uso.input_tokens or uso.output_tokens:
        return (uso.input_tokens * p["entrada"] + uso.output_tokens * p["saida"]) / _MILHAO
    avisos.append(f"{uso.model}: sem tokens informados, estimativa por duração")
    return uso.audio_duration / 60 * p["por_minuto"]


def _voz(uso: TTSModelUsage, avisos: list[str]) -> float | None:
    p = VOZ.get(uso.model)
    if p is None:
        return None
    if uso.input_tokens or uso.output_tokens:
        return (uso.input_tokens * p["entrada"] + uso.output_tokens * p["saida"]) / _MILHAO
    avisos.append(f"{uso.model}: sem tokens informados, estimativa por duração")
    return uso.audio_duration / 60 * p["por_minuto"]


def calcular(
    usos: Iterable[ModelUsage], segundos: float, opcao: str = "", locais: Set[str] = frozenset()
) -> dict:
    """Custo de uma sessão de `segundos`, item a item, no total e por minuto.

    `locais`: modelos que rodam no PC, sem custo por uso (a energia não entra na conta).
    """
    itens: dict[str, float | None] = {}
    avisos: list[str] = []
    if opcao == "fish":
        itens["fish live-3"] = math.ceil(segundos) / 3600 * FISH_POR_HORA
    for uso in usos:
        if getattr(uso, "model", None) in locais:
            valor = 0.0
        elif isinstance(uso, LLMModelUsage):
            if uso.model in TEXTO:
                valor = _texto(uso)
            elif uso.model in MULTIMODAL:
                valor = _multimodal(uso, avisos)
            else:
                valor = None
        elif isinstance(uso, STTModelUsage):
            valor = _transcricao(uso, segundos, avisos)
        elif isinstance(uso, TTSModelUsage):
            valor = _voz(uso, avisos)
        else:
            continue  # detector de fim de fala: roda no notebook, sem custo
        if valor is None:
            avisos.append(f"sem preço na tabela para {uso.model!r}: total não calculado")
        itens[uso.model] = valor

    completo = all(v is not None for v in itens.values())
    usd = sum(itens.values()) if completo else None
    return {
        "itens": itens,
        "usd": usd,
        "brl": usd * REAIS_POR_DOLAR if completo else None,
        "brl_por_min": usd * REAIS_POR_DOLAR / (segundos / 60) if completo else None,
        "segundos": segundos,
        "avisos": avisos,
    }
