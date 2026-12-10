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
        self.kwargs: dict | None = None  # kwargs da última chamada

    async def create(self, **kwargs):
        self.kwargs = kwargs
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
        self.kwargs: dict | None = None  # kwargs da última chamada

    async def create(self, **kwargs):
        self.kwargs = kwargs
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
        self.kwargs: dict | None = None  # kwargs (sem `input`) da última chamada

    @property
    def with_streaming_response(self):
        return self

    def create(self, *, input: str, **kwargs):
        self.calls.append(input)
        self.call_times.append(time.monotonic())
        self.kwargs = kwargs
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
        self._conn._maybe_fail("session.update")
        self._conn.session_updates.append(session)


class _RTResponseResource:
    def __init__(self, conn):
        self._conn = conn

    async def create(self, *, response=None, event_id=None):
        self._conn._maybe_fail("response.create")
        self._conn.response_created = True
        # Cada response.create carrega o roteiro do PRÓXIMO turno na fila de recv:
        # é o marco que separa um turno do seguinte numa conexão persistente.
        self._conn._load_turn()


class _RTInputAudioBufferResource:
    def __init__(self, conn):
        self._conn = conn

    async def append(self, *, audio, event_id=None):
        # 1ª operação de WS do turno — o ponto onde o modo de falha derruba o
        # socket (exercita o caminho de reabrir+re-hidratar+refazer, §5.5).
        self._conn._maybe_fail("append")
        self._conn.audio_appended.append(audio)

    async def commit(self, *, event_id=None):
        self._conn._maybe_fail("commit")
        self._conn.committed = True


class _RTConversationItemResource:
    def __init__(self, conn):
        self._conn = conn

    async def create(self, *, item, event_id=None, previous_item_id=None):
        self._conn._maybe_fail("item.create")
        self._conn.items_created.append(item)

    async def delete(self, *, item_id, event_id=None):
        self._conn._maybe_fail("item.delete")
        self._conn.items_deleted.append(item_id)


class _RTConversationResource:
    def __init__(self, conn):
        self.item = _RTConversationItemResource(conn)


class FakeRealtimeConnection:
    """Dublê da conexão WebSocket da Realtime API (`client.realtime.connect`).

    É ao mesmo tempo o context manager (`async with`/`__aenter__`+`__aexit__`) e a
    conexão: expõe os resources que o `RealtimeEngine` usa (`session`,
    `conversation`, `input_audio_buffer`, `response`) e responde a `recv()` (o
    primitivo que a versão persistente do engine consome — realtime.py:325).

    Persistente por design: os eventos são servidos por TURNO. Cada
    `response.create` puxa o roteiro do próximo turno do `feeder` (compartilhado
    pelo cliente entre reconexões) e o `recv()` o drena até `response.done`. Assim
    a MESMA conexão pode servir vários turnos sem replay, e uma reconexão continua
    a partir do turno certo. `closed` registra o fechamento (só no `close_device`,
    não no fim do turno — §5.1).
    """

    def __init__(self, feeder, fail_holder, first_delay: float = 0.0):
        self._feeder = feeder
        self._fail_holder = fail_holder
        self._first_delay = first_delay
        self._recv_queue: list = []
        self._recv_idx = 0
        self._first_of_turn = True
        self.closed = False
        self.model: str | None = None
        # Instrumentação para as asserções do teste.
        self.session_updates: list = []
        self.items_created: list = []
        self.items_deleted: list = []
        self.audio_appended: list = []
        self.committed = False
        self.response_created = False
        self.session = _RTSessionResource(self)
        self.response = _RTResponseResource(self)
        self.input_audio_buffer = _RTInputAudioBufferResource(self)
        self.conversation = _RTConversationResource(self)

    def _maybe_fail(self, op: str) -> None:
        """Levanta `fail_count` vezes, na operação armada, simulando a queda do socket.

        O contador vive no `fail_holder` compartilhado pelo cliente: com
        `fail_count=1` só a 1ª operação (na 1ª conexão) estoura e a conexão
        reaberta completa (retry único do §5.5); com `fail_count=2` a reabertura
        também falha, exercitando a degradação graciosa (error+done)."""
        if self._fail_holder.get("op") == op and self._fail_holder.get("remaining", 0) > 0:
            self._fail_holder["remaining"] -= 1
            raise ConnectionError(f"socket da Realtime caiu (simulado em {op})")

    def _load_turn(self) -> None:
        self._recv_queue = self._feeder.next_turn()
        self._recv_idx = 0
        self._first_of_turn = True

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        self.closed = True
        return False

    async def close(self, *, code: int = 1000, reason: str = ""):
        self.closed = True

    async def recv(self):
        """Devolve o próximo evento do turno atual, respeitando os delays.

        Espelha a latência do `__aiter__` do SDK: `first_delay` antes do 1º evento
        do turno, depois o `_delay` de cada evento — o que posiciona a corrida da
        moderação exatamente como antes.
        """
        if self._first_of_turn:
            self._first_of_turn = False
            if self._first_delay:
                await asyncio.sleep(self._first_delay)
        if self._recv_idx >= len(self._recv_queue):
            raise ConnectionError("recv() além do fim do roteiro do turno")
        ev = self._recv_queue[self._recv_idx]
        self._recv_idx += 1
        if ev._delay:
            await asyncio.sleep(ev._delay)
        return ev

    async def __aiter__(self):
        # `async for event in conn` continua funcionando (igual ao SDK real,
        # realtime.py:303) drenando o turno atual via recv(); a versão persistente
        # do engine usa recv() direto, mas manter isto preserva o modo antigo.
        while self._recv_idx < len(self._recv_queue):
            yield await self.recv()


class _TurnFeeder:
    """Serve o roteiro de cada turno em ordem; compartilhado entre reconexões.

    O cursor só avança quando um `response.create` bem-sucedido puxa um turno —
    uma queda ANTES do `response.create` (modo de falha em `append`) não consome
    o roteiro, então o turno refeito na conexão reaberta serve o mesmo script.
    """

    def __init__(self, turns: list[list]):
        self._turns = turns
        self.cursor = 0

    def next_turn(self) -> list:
        turn = self._turns[self.cursor] if self.cursor < len(self._turns) else []
        self.cursor += 1
        return list(turn)


@dataclass
class FakeRealtimeClient:
    """Dublê do AsyncOpenAI para o RealtimeEngine.

    `client.realtime.connect(model=...)` devolve uma `FakeRealtimeConnection`; a
    versão persistente do engine mantém UMA conexão viva por device e a reusa
    entre turnos, então `connect` só deve ser chamado de novo numa reconexão ou
    troca de modelo — `connect_count` prova isso. `script` (um turno) ou `scripts`
    (lista de turnos) alimentam o `feeder`. `fail_on` arma a queda do socket numa
    operação (ex.: `"append"`) para exercitar o retry único do §5.5.

    `client.audio.speech` reusa o `FakeSpeech` do discreto porque a recusa da
    moderação passa pelo TTS batch (`stream_pcm16k`), igual ao discreto.
    """

    script: list | None = None
    scripts: list | None = None
    first_delay: float = 0.0
    tts_pcm_bytes: int = 14_400
    tts_delay: float = 0.0
    fail_on: str | None = None
    fail_count: int = 1

    def __post_init__(self):
        self.audio = _Obj(speech=FakeSpeech(self.tts_pcm_bytes, self.tts_delay))
        turns = self.scripts if self.scripts is not None else [self.script or []]
        self._feeder = _TurnFeeder(turns)
        self._fail_holder = {"op": self.fail_on, "remaining": self.fail_count}
        self.connect_count = 0
        self.conns: list[FakeRealtimeConnection] = []
        self.realtime = _Obj(connect=self._connect)

    def _connect(self, *, model, **kwargs):
        self.connect_count += 1
        conn = FakeRealtimeConnection(
            self._feeder, self._fail_holder, self.first_delay
        )
        conn.model = model
        self.conns.append(conn)
        return conn

    @property
    def conn(self) -> FakeRealtimeConnection | None:
        """A conexão viva (a última aberta) — o que os testes de um turno usam."""
        return self.conns[-1] if self.conns else None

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
    user_item_id: str = "user_audio_item",
    assistant_item_id: str = "assistant_audio_item",
) -> list[RTEvent]:
    """Monta o roteiro de um turno realtime: `input_audio_buffer.committed` (id do
    item de áudio do usuário) → transcrição de entrada → deltas de texto → deltas
    de áudio → `response.output_item.done` (id do item de áudio da resposta) →
    response.done (com usage para o resumo de custo).

    Os dois eventos com id (`committed` e `output_item.done`) são o insumo da
    gerência de memória Approach A: o engine apaga esses itens de ÁUDIO no fim do
    turno e insere só o texto (§5.4). `user_item_id`/`assistant_item_id` deixam os
    ids distintos por turno em roteiros multi-turno.

    `event_delay` atrasa cada evento uniformemente; útil para dar tempo de a
    moderação lenta ainda não ter resolvido quando o áudio começa a chegar.
    """
    evs: list[RTEvent] = [
        RTEvent(
            "input_audio_buffer.committed",
            item_id=user_item_id,
            delay=event_delay,
        ),
        RTEvent(
            "conversation.item.input_audio_transcription.completed",
            transcript=transcript,
            delay=event_delay,
        ),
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
    evs.append(
        RTEvent(
            "response.output_item.done",
            item=_Obj(id=assistant_item_id),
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
