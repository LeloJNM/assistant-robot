"""Orquestrador do pipeline discreto: STT → moderação → contexto/RAG → LLM → TTS.

Expõe `run_pipeline(...)` como um gerador assíncrono de *eventos* — o handler do
WebSocket os traduz em mensagens (TEXT JSON ou BINARY PCM) para o ESP. Assim o
orquestrador não conhece o transporte, e os pontos de extensão (ContextProvider,
ModerationPolicy) entram por injeção de dependência.
"""
from __future__ import annotations

from collections.abc import AsyncIterator

from openai import AsyncOpenAI

from ..config import settings
from ..context.provider import ContextProvider
from ..models import DeviceConfig
from ..moderation.policy import ModerationPolicy
from .llm import build_messages, stream_reply
from .sentences import SentenceAccumulator
from .stt import transcribe
from .tts import synthesize_pcm16k

# Tamanho dos frames PCM enviados por mensagem binária do WS.
_PCM_CHUNK_BYTES = 8192


def _text(msg_type: str, **fields) -> dict:
    return {"kind": "text", "data": {"type": msg_type, **fields}}


def _pcm(data: bytes) -> dict:
    return {"kind": "pcm", "data": data}


def _remember(history: list[dict[str, str]], user_text: str, reply: str) -> None:
    history.append({"role": "user", "content": user_text})
    history.append({"role": "assistant", "content": reply})
    max_msgs = settings.max_history_turns * 2
    if len(history) > max_msgs:
        del history[: len(history) - max_msgs]


async def _speak(client: AsyncOpenAI, text: str, voice: str) -> AsyncIterator[dict]:
    """Emite tts_start → frames PCM16 16 kHz → tts_done para uma frase."""
    yield _text("tts_start", text=text)
    try:
        pcm = await synthesize_pcm16k(client, text, voice)
    except Exception as exc:  # não derruba o ciclo por falha de uma frase
        print(f"[TTS] synth failed: {exc}")
        yield _text("tts_done")
        return
    for i in range(0, len(pcm), _PCM_CHUNK_BYTES):
        yield _pcm(pcm[i : i + _PCM_CHUNK_BYTES])
    yield _text("tts_done")


async def run_pipeline(
    client: AsyncOpenAI,
    device_id: str,
    wav_bytes: bytes,
    config: DeviceConfig,
    context_provider: ContextProvider,
    moderation: ModerationPolicy,
    history: list[dict[str, str]],
) -> AsyncIterator[dict]:
    # --- STT ---
    yield _text("status", text="transcrevendo...")
    try:
        user_text = await transcribe(client, wav_bytes)
    except Exception as exc:
        print(f"[STT] failed: {exc}")
        yield _text("error", text="Falha na transcrição")
        yield _text("done")
        return

    yield _text("transcription", text=user_text)
    if not user_text:
        yield _text("done")
        return

    # --- Moderação (pré-LLM) ---
    verdict = await moderation.check(user_text, config.moderation_level)
    if verdict.blocked:
        print(f"[MOD] blocked: {verdict.reason}")
        refusal = moderation.refusal_message(config.moderation_level)
        async for ev in _speak(client, refusal, config.voice):
            yield ev
        _remember(history, user_text, refusal)
        yield _text("done")
        return

    # --- Contexto/RAG (no-op por padrão) ---
    yield _text("status", text="processando...")
    try:
        context = await context_provider.get_context(device_id, user_text)
    except Exception as exc:
        print(f"[CTX] provider failed, sem contexto: {exc}")
        context = ""

    # --- LLM em streaming + TTS por frase ---
    messages = build_messages(config.persona, context, history, user_text)
    acc = SentenceAccumulator()
    full: list[str] = []
    try:
        async for token in stream_reply(client, messages):
            full.append(token)
            yield _text("token", token=token)
            for sentence in acc.push(token):
                async for ev in _speak(client, sentence, config.voice):
                    yield ev
        rest = acc.flush()
        if rest:
            async for ev in _speak(client, rest, config.voice):
                yield ev
    except Exception as exc:
        print(f"[LLM] failed: {exc}")
        yield _text("error", text="Falha ao gerar resposta")
        yield _text("done")
        return

    _remember(history, user_text, "".join(full))
    yield _text("done")
