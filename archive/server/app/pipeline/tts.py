"""TTS — síntese de fala (PCM 24 kHz) via OpenAI, já transcodificada para 16 kHz."""
from __future__ import annotations

from openai import AsyncOpenAI

from ..config import settings
from .transcode import resample_pcm16


async def synthesize_pcm16k(client: AsyncOpenAI, text: str, voice: str) -> bytes:
    """Sintetiza `text` e devolve PCM16 mono já em output_sample_rate (16 kHz).

    Pede `response_format="pcm"` (PCM16 mono 24 kHz na OpenAI) e reamostra no servidor.
    """
    async with client.audio.speech.with_streaming_response.create(
        model=settings.tts_model,
        voice=voice,
        input=text,
        response_format="pcm",
    ) as resp:
        chunks: list[bytes] = []
        async for chunk in resp.iter_bytes():
            chunks.append(chunk)

    pcm24k = b"".join(chunks)
    return resample_pcm16(pcm24k)
