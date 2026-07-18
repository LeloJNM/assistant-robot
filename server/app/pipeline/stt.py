"""STT — transcrição do WAV recebido do ESP via OpenAI."""
from __future__ import annotations

from openai import AsyncOpenAI

from ..config import settings


async def transcribe(
    client: AsyncOpenAI, wav_bytes: bytes, usage_out: dict | None = None
) -> str:
    """Transcreve um WAV (16 kHz mono 16-bit) e devolve o texto.

    Se `usage_out` for passado e a API devolver `usage` do tipo "tokens",
    preenche `input_tokens`/`output_tokens` para o cálculo de custo sair dos
    tokens faturados de verdade em vez da aproximação por duração (cost.py).
    Mesmo padrão de acumulador por parâmetro já usado em `stream_reply` e
    `_speak` — mantém o tipo de retorno estável para quem só quer o texto.
    """
    resp = await client.audio.transcriptions.create(
        model=settings.stt_model,
        file=("audio.wav", wav_bytes, "audio/wav"),
    )
    usage = getattr(resp, "usage", None)
    if usage_out is not None and getattr(usage, "type", None) == "tokens":
        usage_out["input_tokens"] = usage.input_tokens
        usage_out["output_tokens"] = usage.output_tokens
    return (resp.text or "").strip()
