"""TTS — síntese de fala (PCM 24 kHz) via OpenAI, já transcodificada para 16 kHz.

Duas APIs:
- `synthesize_pcm16k` — batch original, devolve bytes de uma vez (mantida para
  retrocompatibilidade / usos fora do pipeline de voz).
- `stream_pcm16k` — **gerador assíncrono** que yield'a chunks de PCM16 16 kHz
  conforme a OpenAI entrega, usando `StreamingResampler` para reamostrar sem
  estalos nas bordas.  Acumula ~300 ms de áudio 24 kHz antes de cada push ao
  resampler — compromisso entre latência mínima e eficiência do filtro FIR
  (chunks muito pequenos geram overhead de concatenação/overlap, chunks muito
  grandes anulam o ganho do streaming).
"""
from __future__ import annotations

from collections.abc import AsyncIterator

from openai import AsyncOpenAI

from ..config import settings
from .transcode import StreamingResampler, resample_pcm16

# ~300 ms de áudio PCM16 mono a 24 kHz = 24000 * 0.3 * 2 bytes = 14400 bytes.
# Arredondado para múltiplo de 2 (tamanho de amostra int16).
_ACCUMULATE_BYTES = 14_400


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


async def stream_pcm16k(
    client: AsyncOpenAI,
    text: str,
    voice: str,
    *,
    model: str | None = None,
    src_rate: int | None = None,
    extra_body: dict | None = None,
) -> AsyncIterator[bytes]:
    """Sintetiza `text` e yield'a chunks de PCM16 16 kHz incrementalmente.

    Cada yield é um bloco de ~300 ms (ou menos no final) já reamostrado para
    16 kHz via `StreamingResampler`, pronto para enviar pelo WebSocket.

    `model`/`src_rate` (item 2.7): o engine local aponta o `client` para o
    Kokoro-FastAPI (ou outro TTS em localhost) e informa a taxa do PCM que ele
    devolve. `None` = OpenAI (`settings.tts_model`, 24 kHz). `extra_body` leva
    campos que só alguns fornecedores têm (ex.: `sample_rate` da Fish).
    """
    extra = {"extra_body": extra_body} if extra_body else {}
    resampler = StreamingResampler(src_rate=src_rate)
    buf = bytearray()

    async with client.audio.speech.with_streaming_response.create(
        model=model or settings.tts_model,
        voice=voice,
        input=text,
        response_format="pcm",
        **extra,
    ) as resp:
        async for chunk in resp.iter_bytes():
            buf.extend(chunk)

            while len(buf) >= _ACCUMULATE_BYTES:
                # Garante que cortamos em fronteira de amostra (2 bytes/sample).
                cut = _ACCUMULATE_BYTES - (_ACCUMULATE_BYTES % 2)
                pcm16k = resampler.push(bytes(buf[:cut]))
                del buf[:cut]
                if pcm16k:
                    yield pcm16k

    # Processa o restante do buffer de acumulação.
    if buf:
        # Alinha a fronteira de amostra (descarta byte ímpar residual, se houver).
        usable = len(buf) - (len(buf) % 2)
        if usable:
            pcm16k = resampler.push(bytes(buf[:usable]))
            if pcm16k:
                yield pcm16k

    # Drena o tail do filtro FIR.
    tail = resampler.flush()
    if tail:
        yield tail
