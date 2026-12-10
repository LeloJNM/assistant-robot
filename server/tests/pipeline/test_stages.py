"""Funções de etapa com modelo explícito (item 2.7, engine local).

O engine local reusa `transcribe`/`stream_reply`/`stream_pcm16k` apontando para
serviços em localhost (sidecar STT, Ollama, Kokoro-FastAPI). Para isso cada
função aceita o modelo (e afins) por parâmetro; `None` mantém o default de
`settings` — o pipeline da OpenAI não muda.
"""
from __future__ import annotations

import asyncio

from fakes import FakeClient

from app.config import settings
from app.pipeline.llm import stream_reply
from app.pipeline.stt import transcribe
from app.pipeline.tts import stream_pcm16k

_WAV = b"RIFF" + b"\x00" * 100


async def _drain(gen) -> bytes:
    out = b""
    async for chunk in gen:
        out += chunk if isinstance(chunk, bytes) else chunk.encode()
    return out


def test_transcribe_default_usa_settings_e_sem_language():
    c = FakeClient()
    asyncio.run(transcribe(c, _WAV))
    kw = c.audio.transcriptions.kwargs
    assert kw["model"] == settings.stt_model
    assert "language" not in kw


def test_transcribe_modelo_e_idioma_explicitos():
    c = FakeClient()
    asyncio.run(transcribe(c, _WAV, model="cohere-nano", language="pt"))
    kw = c.audio.transcriptions.kwargs
    assert kw["model"] == "cohere-nano"
    assert kw["language"] == "pt"


def test_stream_reply_default_usa_settings():
    c = FakeClient()
    asyncio.run(_drain(stream_reply(c, [{"role": "user", "content": "oi"}], {})))
    kw = c.chat.completions.kwargs
    assert kw["model"] == settings.llm_model
    assert "extra_body" not in kw


def test_stream_reply_modelo_e_extra_body_explicitos():
    c = FakeClient()
    usage: dict = {}
    text = asyncio.run(
        _drain(
            stream_reply(
                c,
                [{"role": "user", "content": "oi"}],
                usage,
                model="gemma4:e4b",
                extra_body={"think": False},
            )
        )
    )
    kw = c.chat.completions.kwargs
    assert kw["model"] == "gemma4:e4b"
    assert kw["extra_body"] == {"think": False}
    assert text  # tokens continuam saindo
    assert usage["prompt_tokens"] == 42


def test_stream_pcm16k_modelo_explicito_e_taxa_de_origem():
    c = FakeClient(tts_pcm_bytes=22050 * 2)  # 1 s de silêncio "a 22.05 kHz"
    out = asyncio.run(
        _drain(stream_pcm16k(c, "Olá!", "pf_dora", model="kokoro", src_rate=22050))
    )
    kw = c.audio.speech.kwargs
    assert kw["model"] == "kokoro"
    assert kw["voice"] == "pf_dora"
    # 1 s de entrada vira ~1 s a 16 kHz (+ tail do filtro), não 2/3 disso.
    assert abs(len(out) // 2 - 16000) < 400


def test_stream_pcm16k_default_usa_settings():
    c = FakeClient()
    asyncio.run(_drain(stream_pcm16k(c, "Olá!", "marin")))
    assert c.audio.speech.kwargs["model"] == settings.tts_model
