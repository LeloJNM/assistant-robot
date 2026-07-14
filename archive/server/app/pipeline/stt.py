"""STT — transcrição do WAV recebido do ESP via OpenAI."""
from __future__ import annotations

from openai import AsyncOpenAI

from ..config import settings


async def transcribe(client: AsyncOpenAI, wav_bytes: bytes) -> str:
    """Transcreve um WAV (16 kHz mono 16-bit) e devolve o texto."""
    resp = await client.audio.transcriptions.create(
        model=settings.stt_model,
        file=("audio.wav", wav_bytes, "audio/wav"),
    )
    return (resp.text or "").strip()
