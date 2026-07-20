"""Dublês do `AsyncOpenAI` e dos pontos de extensão, para testar o orquestrador.

O objetivo é poder controlar a LATÊNCIA de cada etapa (STT, moderação, LLM,
TTS) de forma independente. Os testes do checklist 2.2 dependem disso: o
invariante da moderação concorrente só é interessante quando a moderação demora
MAIS que o primeiro token do LLM — com dublês instantâneos a corrida nunca
acontece e o teste passa por acidente.
"""
from __future__ import annotations

import asyncio
import base64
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


# --- Dublês da Realtime API (checklist 2.6, RealtimeEngine) -------------------
#
# Mesma filosofia dos dublês acima: a LATÊNCIA de cada etapa é controlável, para
# que a corrida da moderação (a moderação resolvendo DEPOIS de o áudio começar a
# chegar) seja exercitável de verdade — sem isso o portão nunca é testado.


def b64_pcm(pcm_bytes: bytes) -> str:
    """Codifica PCM cru como a Realtime API entrega os deltas de áudio (base64)."""
    return base64.b64encode(pcm_bytes).decode("ascii")


class RTEvent:
    """Evento de servidor da Realtime API: objeto com `.type`, campos e delay.

    Espelha o formato que o SDK entrega no `async for event in conn` — um objeto
    com `.type` discriminante e os campos do evento. `delay` roteiriza a latência
    ANTES deste evento sair, para posicionar a corrida da moderação.
    """

    def __init__(self, type: str, delay: float = 0.0, **fields):
        self.type = type
        self._delay = delay
        self.__dict__.update(fields)


class _RTSessionResource:
    def __init__(self, conn):
        self._conn = conn

    async def update(self, *, session, event_id=None):
        self._conn.session_updates.append(session)


class _RTResponseResource:
    def __init__(self, conn):
        self._conn = conn

    async def create(self, *, response=None, event_id=None):
        self._conn.response_created = True


class _RTInputAudioBufferResource:
    def __init__(self, conn):
        self._conn = conn

    async def append(self, *, audio, event_id=None):
        self._conn.audio_appended.append(audio)

    async def commit(self, *, event_id=None):
        self._conn.committed = True


class _RTConversationItemResource:
    def __init__(self, conn):
        self._conn = conn

    async def create(self, *, item, event_id=None, previous_item_id=None):
        self._conn.items_created.append(item)


class _RTConversationResource:
    def __init__(self, conn):
        self.item = _RTConversationItemResource(conn)


class FakeRealtimeConnection:
    """Dublê da conexão WebSocket da Realtime API (`client.realtime.connect`).

    É ao mesmo tempo o context manager (`async with ...`) e a conexão: expõe os
    resources que o `RealtimeEngine` usa (`session`, `conversation`,
    `input_audio_buffer`, `response`) e é async-iterável, emitindo o roteiro de
    eventos. `closed` registra o fechamento — o teste de propagação de `aclose`
    verifica que abandonar o gerador fecha a sessão.
    """

    def __init__(self, script, first_delay: float = 0.0):
        self._script = script
        self._first_delay = first_delay
        self.closed = False
        self.model: str | None = None
        # Instrumentação para as asserções do teste.
        self.session_updates: list = []
        self.items_created: list = []
        self.audio_appended: list = []
        self.committed = False
        self.response_created = False
        self.session = _RTSessionResource(self)
        self.response = _RTResponseResource(self)
        self.input_audio_buffer = _RTInputAudioBufferResource(self)
        self.conversation = _RTConversationResource(self)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        self.closed = True
        return False

    async def close(self, *, code: int = 1000, reason: str = ""):
        self.closed = True

    async def __aiter__(self):
        # Async generator method: `async for event in conn` funciona igual ao SDK
        # real (resources/realtime/realtime.py:303, também um `async def __aiter__`).
        await asyncio.sleep(self._first_delay)
        for ev in self._script:
            if ev._delay:
                await asyncio.sleep(ev._delay)
            yield ev


@dataclass
class FakeRealtimeClient:
    """Dublê do AsyncOpenAI para o RealtimeEngine.

    `client.realtime.connect(model=...)` devolve a `FakeRealtimeConnection`
    roteirizada; `client.audio.speech` reusa o `FakeSpeech` do discreto porque a
    recusa da moderação passa pelo TTS batch (`stream_pcm16k`), igual ao discreto.
    """

    script: list = field(default_factory=list)
    first_delay: float = 0.0
    tts_pcm_bytes: int = 14_400
    tts_delay: float = 0.0

    def __post_init__(self):
        self.audio = _Obj(speech=FakeSpeech(self.tts_pcm_bytes, self.tts_delay))
        self._conn = FakeRealtimeConnection(self.script, self.first_delay)
        self.realtime = _Obj(connect=self._connect)

    def _connect(self, *, model, **kwargs):
        self._conn.model = model
        return self._conn

    @property
    def conn(self) -> FakeRealtimeConnection:
        return self._conn

    @property
    def spoken(self) -> list[str]:
        return self.audio.speech.calls


def rt_script(
    *,
    transcript: str = "oi robo, tudo bem?",
    reply: tuple[str, ...] = ("Olá", "! ", "Tudo", " bem", "."),
    audio_chunks: int = 2,
    pcm_bytes_per_chunk: int = 14_400,
    event_delay: float = 0.0,
    with_done: bool = True,
) -> list[RTEvent]:
    """Monta o roteiro de um turno realtime: transcrição de entrada → deltas de
    texto → deltas de áudio → response.done (com usage para o resumo de custo).

    `event_delay` atrasa cada evento uniformemente; útil para dar tempo de a
    moderação lenta ainda não ter resolvido quando o áudio começa a chegar.
    """
    evs: list[RTEvent] = [
        RTEvent(
            "conversation.item.input_audio_transcription.completed",
            transcript=transcript,
            delay=event_delay,
        )
    ]
    for d in reply:
        evs.append(
            RTEvent("response.output_audio_transcript.delta", delta=d, delay=event_delay)
        )
    pcm24k = b"\x00" * pcm_bytes_per_chunk
    for _ in range(audio_chunks):
        evs.append(
            RTEvent(
                "response.output_audio.delta",
                delta=b64_pcm(pcm24k),
                delay=event_delay,
            )
        )
    if with_done:
        evs.append(
            RTEvent(
                "response.done",
                delay=event_delay,
                response=_Obj(
                    usage=_Obj(
                        input_tokens=120,
                        output_tokens=240,
                        input_token_details=_Obj(audio_tokens=90, text_tokens=30),
                        output_token_details=_Obj(audio_tokens=210, text_tokens=30),
                    )
                ),
            )
        )
    return evs


async def collect(gen) -> list[dict]:
    """Drena `run_pipeline` para uma lista de eventos, na ordem de emissão."""
    return [ev async for ev in gen]


def event_types(events: list[dict]) -> list[str]:
    """Sequência observável de tipos: TEXT pelo seu `type`, BINARY como 'pcm'."""
    return [
        ev["data"]["type"] if ev["kind"] == "text" else "pcm" for ev in events
    ]
