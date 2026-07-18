"""Dublês do `AsyncOpenAI` e dos pontos de extensão, para testar o orquestrador.

O objetivo é poder controlar a LATÊNCIA de cada etapa (STT, moderação, LLM,
TTS) de forma independente. Os testes do checklist 2.2 dependem disso: o
invariante da moderação concorrente só é interessante quando a moderação demora
MAIS que o primeiro token do LLM — com dublês instantâneos a corrida nunca
acontece e o teste passa por acidente.
"""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field

from app.context.provider import ContextProvider
from app.moderation.policy import ModerationPolicy, ModerationVerdict


class FakeTranscriptions:
    def __init__(self, text: str, delay: float, usage=None):
        self._text, self._delay, self._usage = text, delay, usage

    async def create(self, **kwargs):
        await asyncio.sleep(self._delay)
        return _Obj(text=self._text, usage=self._usage)


class _Obj:
    """Objeto de resposta genérico com atributos arbitrários."""

    def __init__(self, **kw):
        self.__dict__.update(kw)


class _FakeStream:
    """Emula o async-iterator de chat.completions com stream=True."""

    def __init__(self, tokens: list[str], delay: float, first_delay: float, owner):
        self._tokens, self._delay, self._first_delay = tokens, delay, first_delay
        self._owner = owner

    def __aiter__(self):
        return self._gen()

    async def aclose(self):
        return None

    async def _gen(self):
        await asyncio.sleep(self._first_delay)
        for i, tok in enumerate(self._tokens):
            if i:
                await asyncio.sleep(self._delay)
            yield _Obj(
                choices=[_Obj(delta=_Obj(content=tok))],
                usage=None,
            )
        # Chunk final de usage: choices vazio (contrato real da OpenAI).
        yield _Obj(
            choices=[],
            usage=_Obj(prompt_tokens=42, completion_tokens=len(self._tokens)),
        )
        # O stream do LLM se esgotou. Comparar este instante com o do último
        # TTS mostra se a geração ficou presa atrás da síntese (Etapa 2(b)).
        self._owner.finished_at = time.monotonic()


class FakeCompletions:
    def __init__(self, tokens: list[str], delay: float, first_delay: float):
        self._tokens, self._delay, self._first_delay = tokens, delay, first_delay
        self.called = False
        self.started_at: float | None = None   # quando a chamada ao LLM começou
        self.finished_at: float | None = None  # quando o stream se esgotou

    async def create(self, **kwargs):
        self.called = True
        self.started_at = time.monotonic()
        return _FakeStream(self._tokens, self._delay, self._first_delay, self)


class _FakeSpeechResponse:
    def __init__(self, pcm: bytes, delay: float):
        self._pcm, self._delay = pcm, delay

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def iter_bytes(self):
        await asyncio.sleep(self._delay)
        yield self._pcm


class FakeSpeech:
    """`client.audio.speech.with_streaming_response.create(...)` devolve um
    context manager assíncrono — não uma corrotina. Por isso `create` aqui é
    síncrono e devolve o próprio CM, igual ao SDK real."""

    def __init__(self, pcm_bytes: int, delay: float):
        # PCM16 24 kHz de silêncio; o resampler devolve ~2/3 disso a 16 kHz.
        self._pcm = b"\x00" * pcm_bytes
        self._delay = delay
        self.calls: list[str] = []
        self.call_times: list[float] = []  # quando cada frase entrou no TTS

    @property
    def with_streaming_response(self):
        return self

    def create(self, *, input: str, **kwargs):
        self.calls.append(input)
        self.call_times.append(time.monotonic())
        return _FakeSpeechResponse(self._pcm, self._delay)


@dataclass
class FakeClient:
    """Dublê mínimo do AsyncOpenAI para o que `run_pipeline` consome."""

    transcript: str = "oi robo, tudo bem?"
    stt_delay: float = 0.0
    stt_usage: object | None = None
    tokens: list[str] = field(default_factory=lambda: ["Olá", "! ", "Tudo", " bem", "."])
    llm_first_delay: float = 0.0
    llm_token_delay: float = 0.0
    tts_delay: float = 0.0
    tts_pcm_bytes: int = 14_400

    def __post_init__(self):
        self.audio = _Obj(
            transcriptions=FakeTranscriptions(
                self.transcript, self.stt_delay, self.stt_usage
            ),
            speech=FakeSpeech(self.tts_pcm_bytes, self.tts_delay),
        )
        self.chat = _Obj(
            completions=FakeCompletions(
                self.tokens, self.llm_token_delay, self.llm_first_delay
            )
        )

    @property
    def llm_called(self) -> bool:
        return self.chat.completions.called

    @property
    def spoken(self) -> list[str]:
        return self.audio.speech.calls


class FakeModeration(ModerationPolicy):
    """Moderação com latência controlada — o instrumento do teste de invariante."""

    def __init__(self, blocked: bool = False, delay: float = 0.0):
        self._blocked, self._delay = blocked, delay
        self.checked: list[str] = []
        self.resolved_at: float | None = None  # quando o veredito ficou pronto

    async def check(self, text: str, level: str) -> ModerationVerdict:
        self.checked.append(text)
        await asyncio.sleep(self._delay)
        self.resolved_at = time.monotonic()
        return ModerationVerdict(
            blocked=self._blocked, reason="teste" if self._blocked else ""
        )


class FakeContext(ContextProvider):
    def __init__(self, context: str = "", delay: float = 0.0):
        self._context, self._delay = context, delay

    async def get_context(self, device_id: str, user_text: str) -> str:
        await asyncio.sleep(self._delay)
        return self._context


async def collect(gen) -> list[dict]:
    """Drena `run_pipeline` para uma lista de eventos, na ordem de emissão."""
    return [ev async for ev in gen]


def event_types(events: list[dict]) -> list[str]:
    """Sequência observável de tipos: TEXT pelo seu `type`, BINARY como 'pcm'."""
    return [
        ev["data"]["type"] if ev["kind"] == "text" else "pcm" for ev in events
    ]
