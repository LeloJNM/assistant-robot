"""Cálculo e monitoramento de custos das APIs da OpenAI (STT, LLM e TTS) em USD/BRL.

Instrumento de medida, não de faturamento: serve para dimensionar o custo por
turno de voz em ordem de grandeza. Onde a API devolve `usage`, usamos os tokens
reais; onde não devolve, caímos numa aproximação — e o resumo diz qual dos dois
foi usado, para o número nunca ter cara de exato quando não é.

Preços conferidos em developers.openai.com/api/docs/models/<modelo> e
docs.fish.audio em 2026-12-27 (mesmo procedimento do checklist 0.3).
"""
from __future__ import annotations

import logging

from ..config import settings

logger = logging.getLogger(__name__)

# --- STT ---------------------------------------------------------------------
# gpt-4o-transcribe e gpt-4o-mini-transcribe são faturados POR TOKEN (áudio de
# entrada + texto de saída). O "$0.006/min" que a página de preços exibe é uma
# aproximação de conveniência publicada pela própria OpenAI — usamos ela só
# quando a resposta não traz `usage`, e nesse caso o resumo marca "estimativa".
PRICES_STT = {
    # gpt-transcribe é faturado por duração de verdade, não por token.
    "gpt-transcribe": {
        "per_second": 0.0045 / 60.0,       # $0.0045/min (unidade real de cobrança)
    },
    "gpt-4o-transcribe": {
        "audio_input": 6.00 / 1_000_000,   # $6.00 / 1M tokens de áudio
        "text_output": 10.00 / 1_000_000,  # $10.00 / 1M tokens de texto
        "per_second": 0.006 / 60.0,        # aproximação publicada: $0.006/min
    },
    "gpt-4o-mini-transcribe": {
        "audio_input": 3.00 / 1_000_000,   # $3.00 / 1M tokens de áudio
        "text_output": 5.00 / 1_000_000,   # $5.00 / 1M tokens de texto
        "per_second": 0.003 / 60.0,        # aproximação publicada: $0.003/min
    },
    # whisper-1 é faturado por duração de verdade, não por token.
    "whisper-1": {
        "per_second": 0.006 / 60.0,        # $0.006/min (unidade real de cobrança)
    },
}

# --- LLM ---------------------------------------------------------------------
PRICES_LLM = {
    "gpt-6-luna": {
        "input": 0.10 / 1_000_000,   # $0.10 / 1M tokens
        "output": 0.50 / 1_000_000,  # $0.50 / 1M tokens
    },
    "gpt-4o-mini": {
        "input": 0.15 / 1_000_000,   # $0.15 / 1M tokens
        "output": 0.60 / 1_000_000,  # $0.60 / 1M tokens
    },
    "gpt-4o": {
        "input": 2.50 / 1_000_000,   # $2.50 / 1M tokens
        "output": 10.00 / 1_000_000,  # $10.00 / 1M tokens
    },
}

# --- TTS ---------------------------------------------------------------------
# gpt-4o-mini-tts é faturado por token ($0.60/1M texto de entrada, $12.00/1M
# tokens de áudio de saída), mas /v1/audio/speech não devolve usage — não há
# como saber quantos tokens de áudio saíram. Por isso estimamos pela duração do
# PCM gerado, usando a conversão de conveniência ~$0.015/min que a comunidade
# deriva do preço por token. É ESTIMATIVA e o resumo diz isso.
PRICES_TTS = {
    # A Fish cobra por byte UTF-8 e aqui contamos caracteres: em português os
    # acentos somam poucos por cento a mais, daí a marca de estimativa.
    "fish-audio/s3-pro": {
        "type": "characters",
        "price_per_char": 15.00 / 1_000_000,  # $15.00 / 1M bytes
        "estimated": True,
    },
    "fish-audio/s3-pro-free": {  # mesmo modelo, com limite de uso, para testes
        "type": "characters",
        "price_per_char": 0.0,
        "estimated": False,
    },
    "kokoro": {  # self-hosted
        "type": "characters",
        "price_per_char": 0.0,
        "estimated": False,
    },
    "gpt-4o-mini-tts": {
        "type": "audio_duration",
        "price_per_second": 0.015 / 60.0,
        "estimated": True,
    },
    "tts-1": {
        "type": "characters",
        "price_per_char": 15.00 / 1_000_000,  # $15.00 / 1M caracteres
        "estimated": False,
    },
    "tts-1-hd": {
        "type": "characters",
        "price_per_char": 30.00 / 1_000_000,  # $30.00 / 1M caracteres
        "estimated": False,
    },
}

# --- Realtime (checklist 2.6) ------------------------------------------------
# O modo realtime NÃO se encaixa na contabilidade STT+LLM+TTS acima: fatura por
# TOKEN DE ÁUDIO (entrada e saída), e os dois modelos têm preços BEM diferentes
# — então precisa de tarifa POR MODELO, não uma taxa única. Tokens de texto
# (entrada/saída) são muito mais baratos e informativos; ficam à parte no resumo.
# Preços conferidos em developers.openai.com/api/docs/models/<modelo> em
# 2026-07-20.
PRICES_REALTIME = {
    "gpt-realtime-2.1-mini": {
        "audio_input": 10.00 / 1_000_000,   # $10.00 / 1M tokens de áudio (in)
        "audio_output": 20.00 / 1_000_000,  # $20.00 / 1M tokens de áudio (out)
    },
    "gpt-realtime-2.1": {
        "audio_input": 32.00 / 1_000_000,   # $32.00 / 1M tokens de áudio (in)
        "audio_output": 64.00 / 1_000_000,  # $64.00 / 1M tokens de áudio (out)
    },
}

_DEFAULT_STT = "gpt-transcribe"
_DEFAULT_LLM = "gpt-6-luna"
_DEFAULT_TTS = "gpt-4o-mini-tts"
_DEFAULT_REALTIME = "gpt-realtime-2.1-mini"

# 16 kHz mono 16-bit PCM = 32.000 bytes/segundo. Vale para a entrada (WAV do
# ESP) e para a saída (PCM de stream_pcm16k) — o resample preserva a duração.
_PCM16K_BYTES_PER_SECOND = 32000.0


def _lookup(table: dict, model: str, default: str, kind: str) -> dict:
    """Busca o preço do modelo, avisando alto quando cai no default.

    Sem esse aviso, apontar LLM_MODEL para um modelo fora da tabela faz o resumo
    imprimir o preço de OUTRO modelo com cara de número certo.
    """
    prices = table.get(model)
    if prices is None:
        logger.warning(
            "Preço de %s desconhecido para o modelo %r — usando a tabela de %r. "
            "O custo abaixo NÃO corresponde ao modelo em uso; adicione %r em "
            "cost.py (preços em developers.openai.com/api/docs/models/%s).",
            kind, model, default, model, model,
        )
        return table[default]
    return prices


def calculate_pipeline_cost(
    stt_model: str,
    llm_model: str,
    tts_model: str,
    input_wav_bytes: int,
    prompt_tokens: int,
    completion_tokens: int,
    tts_chars: int,
    tts_bytes: int,
    stt_usage: dict | None = None,
) -> dict:
    """Calcula o custo estimado da execução do pipeline em USD e BRL.

    `stt_usage` é o dicionário preenchido por `transcribe()` quando a API
    devolve `usage`. Com ele, o custo de STT sai dos tokens reais; sem ele, sai
    da aproximação por duração, e `stt_estimated` volta True.
    """
    brl_rate = settings.brl_rate

    # --- STT ---
    input_seconds = input_wav_bytes / _PCM16K_BYTES_PER_SECOND
    stt_prices = _lookup(PRICES_STT, stt_model, _DEFAULT_STT, "STT")

    stt_tokens = (stt_usage or {}).get("input_tokens") is not None
    if stt_tokens and "audio_input" in stt_prices:
        stt_cost_usd = (
            stt_usage["input_tokens"] * stt_prices["audio_input"]
            + stt_usage.get("output_tokens", 0) * stt_prices["text_output"]
        )
        stt_estimated = False
    else:
        stt_cost_usd = input_seconds * stt_prices["per_second"]
        # gpt-transcribe e whisper-1 cobram por duração: ali não é estimativa.
        stt_estimated = "audio_input" in stt_prices

    # --- LLM ---
    llm_prices = _lookup(PRICES_LLM, llm_model, _DEFAULT_LLM, "LLM")
    llm_cost_usd = (
        prompt_tokens * llm_prices["input"] + completion_tokens * llm_prices["output"]
    )

    # --- TTS ---
    tts_config = _lookup(PRICES_TTS, tts_model, _DEFAULT_TTS, "TTS")
    tts_cost_usd = 0.0
    output_seconds = 0.0
    if tts_config["type"] == "audio_duration":
        output_seconds = tts_bytes / _PCM16K_BYTES_PER_SECOND
        tts_cost_usd = output_seconds * tts_config["price_per_second"]
    elif tts_config["type"] == "characters":
        tts_cost_usd = tts_chars * tts_config["price_per_char"]

    total_usd = stt_cost_usd + llm_cost_usd + tts_cost_usd

    return {
        "input_seconds": input_seconds,
        "output_seconds": output_seconds,
        "stt_cost_usd": stt_cost_usd,
        "stt_cost_brl": stt_cost_usd * brl_rate,
        "stt_estimated": stt_estimated,
        "llm_cost_usd": llm_cost_usd,
        "llm_cost_brl": llm_cost_usd * brl_rate,
        "tts_cost_usd": tts_cost_usd,
        "tts_cost_brl": tts_cost_usd * brl_rate,
        "tts_estimated": tts_config["estimated"],
        "total_usd": total_usd,
        "total_brl": total_usd * brl_rate,
        "brl_rate": brl_rate,
    }


def log_cost_summary(
    stt_model: str,
    llm_model: str,
    tts_model: str,
    input_wav_bytes: int,
    prompt_tokens: int,
    completion_tokens: int,
    tts_chars: int,
    tts_bytes: int,
    stt_usage: dict | None = None,
) -> None:
    """Calcula e imprime no console/log o resumo detalhado dos custos da chamada."""
    try:
        costs = calculate_pipeline_cost(
            stt_model=stt_model,
            llm_model=llm_model,
            tts_model=tts_model,
            input_wav_bytes=input_wav_bytes,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            tts_chars=tts_chars,
            tts_bytes=tts_bytes,
            stt_usage=stt_usage,
        )

        def _tag(estimated: bool) -> str:
            return " [ESTIMATIVA]" if estimated else ""

        print("\n" + "=" * 50)
        print("           RESUMO DE CUSTOS DA TRANSAÇÃO")
        print("=" * 50)
        print(f"STT ({stt_model}):")
        print(f"  - Duração Entrada: {costs['input_seconds']:.2f}s")
        if stt_usage and stt_usage.get("input_tokens") is not None:
            print(
                f"  - Tokens: {stt_usage['input_tokens']} áudio In / "
                f"{stt_usage.get('output_tokens', 0)} texto Out"
            )
        print(
            f"  - Custo: ${costs['stt_cost_usd']:.6f} USD "
            f"(~R$ {costs['stt_cost_brl']:.5f} BRL){_tag(costs['stt_estimated'])}"
        )

        print(f"LLM ({llm_model}):")
        print(f"  - Tokens: {prompt_tokens} In / {completion_tokens} Out")
        print(
            f"  - Custo: ${costs['llm_cost_usd']:.6f} USD "
            f"(~R$ {costs['llm_cost_brl']:.5f} BRL)"
        )

        print(f"TTS ({tts_model}):")
        if costs["output_seconds"]:
            print(f"  - Duração Saída: {costs['output_seconds']:.2f}s")
        else:
            print(f"  - Caracteres: {tts_chars} chars")
        print(
            f"  - Custo: ${costs['tts_cost_usd']:.6f} USD "
            f"(~R$ {costs['tts_cost_brl']:.5f} BRL){_tag(costs['tts_estimated'])}"
        )

        print("-" * 50)
        print(
            f"CUSTO TOTAL: ${costs['total_usd']:.6f} USD "
            f"(~R$ {costs['total_brl']:.4f} BRL @ {costs['brl_rate']:.2f})"
        )
        print("=" * 50 + "\n")
    except Exception as exc:
        logger.error(f"Erro ao gerar resumo de custos: {exc}", exc_info=True)


def calculate_realtime_cost(
    realtime_model: str,
    audio_input_tokens: int,
    audio_output_tokens: int,
) -> dict:
    """Custo estimado de um turno realtime em USD e BRL, com tarifa por modelo.

    A Realtime fatura por token de ÁUDIO; os dois modelos têm preços diferentes,
    então a tarifa vem de `PRICES_REALTIME` pelo `realtime_model`. Modelo fora da
    tabela cai no default com aviso alto (mesmo `_lookup` do discreto).
    """
    brl_rate = settings.brl_rate
    prices = _lookup(PRICES_REALTIME, realtime_model, _DEFAULT_REALTIME, "Realtime")
    audio_in_usd = audio_input_tokens * prices["audio_input"]
    audio_out_usd = audio_output_tokens * prices["audio_output"]
    total_usd = audio_in_usd + audio_out_usd
    return {
        "audio_input_tokens": audio_input_tokens,
        "audio_output_tokens": audio_output_tokens,
        "audio_input_usd": audio_in_usd,
        "audio_output_usd": audio_out_usd,
        "total_usd": total_usd,
        "total_brl": total_usd * brl_rate,
        "brl_rate": brl_rate,
    }


def log_realtime_cost_summary(
    realtime_model: str,
    audio_input_tokens: int,
    audio_output_tokens: int,
    text_input_tokens: int = 0,
    text_output_tokens: int = 0,
) -> None:
    """Resumo de custo do turno realtime — próprio, sem forçar a conta do discreto.

    Os tokens de texto entram só como informação (muito mais baratos e não
    faturados aqui com tarifa dedicada); o custo é dominado pelos tokens de áudio.
    """
    try:
        costs = calculate_realtime_cost(
            realtime_model=realtime_model,
            audio_input_tokens=audio_input_tokens,
            audio_output_tokens=audio_output_tokens,
        )
        print("\n" + "=" * 50)
        print("        RESUMO DE CUSTOS DA TRANSAÇÃO (REALTIME)")
        print("=" * 50)
        print(f"Realtime ({realtime_model}):")
        print(
            f"  - Áudio: {audio_input_tokens} tokens In / "
            f"{audio_output_tokens} tokens Out"
        )
        if text_input_tokens or text_output_tokens:
            print(
                f"  - Texto: {text_input_tokens} tokens In / "
                f"{text_output_tokens} tokens Out (não faturado neste resumo)"
            )
        print(
            f"  - Custo áudio In: ${costs['audio_input_usd']:.6f} USD | "
            f"Out: ${costs['audio_output_usd']:.6f} USD"
        )
        print("-" * 50)
        print(
            f"CUSTO TOTAL: ${costs['total_usd']:.6f} USD "
            f"(~R$ {costs['total_brl']:.4f} BRL @ {costs['brl_rate']:.2f})"
        )
        print("=" * 50 + "\n")
    except Exception as exc:
        logger.error(f"Erro ao gerar resumo de custos realtime: {exc}", exc_info=True)
