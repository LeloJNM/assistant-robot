"""RealtimeEngine (half-duplex): motor de voz sobre a Realtime API da OpenAI.

Continuação do item 2.6. Implementa o seam `VoiceEngine` — mesma assinatura de
`run_turn(...)` e MESMO contrato de eventos de saída do pipeline discreto
(`status`/`transcription`/`token`/`tts_start`/PCM/`tts_done`/`done`/`error`), de
modo que o device e o handler do WS ficam oblívios a qual motor rodou.

Diferença do discreto: em vez de STT→LLM→TTS em três chamadas, um único modelo
áudio↔áudio faz o turno. E, a partir do design 2026-07-21, a sessão Realtime é
**persistente por conexão de device**: o `RealtimeEngine` (singleton, montado em
`app.state.engines`) guarda `dict[device_id → _Session]` com o WebSocket vivo e o
reusa entre turnos, eliminando o `connect`+`session.update` por-turno do caminho
crítico (o único custo grande que controlávamos — 0.59s warm / 2.27s cold).

Memória gerenciada — Approach A (native trimada): o contexto server-side da
sessão NUNCA acumula áudio (caro). A cada turno os itens de ÁUDIO (do usuário e
da resposta) são apagados e substituídos por 2 itens de TEXTO (transcrito), com a
janela podada em `max_history_turns * 2`. Assim os tokens de áudio In por turno
não crescem numa conversa longa. A lista externa `history` continua sendo a
fonte-de-verdade durável (via `_remember`), usada para re-hidratar a sessão numa
reconexão.

Meio-duplex por decisão de escopo (design 2026-07-20): sem barge-in, o robô
mantém o ciclo escuta→fala que o firmware já faz — 1 WAV por turno, nada de
full-duplex/AEC. `context_provider` fica na assinatura mas NÃO é usado (a
Realtime tem contexto próprio). Moderação faz paridade com o discreto: só a
ENTRADA é moderada, e o portão segura os deltas de áudio até o veredito.
"""
from __future__ import annotations

import asyncio
import base64
import collections
import contextlib
import io
import time
import uuid
import wave
from collections.abc import AsyncIterator
from dataclasses import dataclass, field

from openai import AsyncOpenAI, WebSocketConnectionClosedError

from ..config import settings
from ..context.provider import ContextProvider
from ..models import DeviceConfig
from ..moderation.policy import ModerationPolicy, ModerationVerdict
from .cost import log_realtime_cost_summary
from .orchestrator import _PCM_CHUNK_BYTES, _pcm, _remember, _speak, _text
from .providers import Providers
from .transcode import StreamingResampler, resample_pcm16_to_24k

# Formato de áudio da Realtime API: PCM16 mono 24 kHz é o ÚNICO suportado
# (confirmado no SDK openai==2.45.0, realtime_audio_formats_param.AudioPCM).
_PCM24K = {"type": "audio/pcm", "rate": settings.tts_sample_rate}

# Exceções que sinalizam "o socket caiu" — disparam o retry único do §5.5. O
# builtin ConnectionError cobre a rede genérica (e o dublê de teste);
# WebSocketConnectionClosedError é o do SDK; websockets.ConnectionClosed é o que
# ele levanta por baixo. A sessão server-side é perdida na queda, então reconectar
# o transporte não basta — precisamos re-hidratar (por isso o retry manual, e não
# só o `on_reconnecting` do SDK).
_RECONNECT_ERRORS: tuple[type[BaseException], ...] = (
    ConnectionError,
    WebSocketConnectionClosedError,
)
try:  # websockets é dependência transitiva do openai; import defensivo
    from websockets.exceptions import ConnectionClosed as _WsConnectionClosed

    _RECONNECT_ERRORS = (*_RECONNECT_ERRORS, _WsConnectionClosed)
except Exception:  # pragma: no cover - fallback se o pacote mudar de layout
    pass


def _pcm_from_wav(wav_bytes: bytes) -> bytes:
    """Extrai o PCM16 cru do WAV que o ESP sobe (16 kHz mono 16-bit).

    Usa o `wave` da stdlib para achar o chunk `data`; se o header não for
    reconhecível, cai para o header canônico de 44 bytes (o firmware sobe WAV PCM
    padrão) — nunca chuta o conteúdo inteiro como PCM.
    """
    try:
        with contextlib.closing(wave.open(io.BytesIO(wav_bytes), "rb")) as wf:
            return wf.readframes(wf.getnframes())
    except (wave.Error, EOFError):
        return wav_bytes[44:] if len(wav_bytes) > 44 else b""


def _history_item(msg: dict[str, str]) -> dict | None:
    """Converte um turno do `history` em item de conversa de TEXTO da Realtime.

    Nada de re-enviar áudio antigo: a memória multi-turno viaja como texto, igual
    ao que o discreto injeta no prompt (orchestrator._remember / build_messages).
    """
    role = msg.get("role")
    content = msg.get("content", "")
    if role == "user":
        return {
            "type": "message",
            "role": "user",
            "content": [{"type": "input_text", "text": content}],
        }
    if role == "assistant":
        return {
            "type": "message",
            "role": "assistant",
            "content": [{"type": "output_text", "text": content}],
        }
    return None


def _new_item_id() -> str:
    """Id de item gerado no cliente — a Realtime aceita ids do cliente (confirmado
    em `RealtimeConversationItemUserMessage.id`). Gerar aqui deixa a poda da janela
    apagar itens de texto pelo id sem ter que observar `conversation.item.created`.
    """
    return uuid.uuid4().hex


def _session_params(config: DeviceConfig) -> dict:
    """Parâmetros do `session.update` GA — persona, voz, transcrição da entrada
    ligada (insumo da moderação), saída PCM16 24 kHz. Sem turn_detection: o device
    manda 1 WAV/turno e nós disparamos a resposta na mão (commit + response.create).
    """
    return {
        "type": "realtime",
        "instructions": config.persona,
        "output_modalities": ["audio"],
        "audio": {
            "input": {
                "format": _PCM24K,
                "transcription": {"model": settings.stt_model},
                "turn_detection": None,
            },
            "output": {"format": _PCM24K, "voice": config.voice},
        },
    }


def _error_text(event) -> str:
    err = getattr(event, "error", None)
    msg = getattr(err, "message", None) if err is not None else None
    return msg or "Erro no modo realtime"


@dataclass
class _Session:
    """Uma sessão Realtime viva, guardada por device_id no `RealtimeEngine`.

    - `mgr`/`conn`: o `AsyncRealtimeConnectionManager` e a `AsyncRealtimeConnection`
      (abertos/fechados na mão para durar entre turnos — SDK §8).
    - `applied`: (realtime_model, persona, voice) aplicados, para reconciliar config.
    - `ctx_item_ids`: ids dos itens de TEXTO atualmente no contexto server-side
      (para podar a janela — espelha `max_history_turns * 2`).
    - `lock`: serializa turnos do mesmo device (o `conn` do SDK não é concorrente).
    """

    mgr: object
    conn: object
    applied: tuple[str, str, str]
    ctx_item_ids: "collections.deque[str]" = field(default_factory=collections.deque)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


class RealtimeEngine:
    """Motor de voz realtime — implementa o `VoiceEngine` (Protocol) do 2.6.

    Estado: uma sessão Realtime viva por device (`self._sessions`). É um singleton
    por servidor (montado uma vez em `app.state.engines`), então o dict sobrevive
    entre turnos e conexões.
    """

    def __init__(self) -> None:
        self._sessions: dict[str, _Session] = {}

    # --- Ciclo de vida da sessão --------------------------------------------

    async def _open_session(
        self,
        client: AsyncOpenAI,
        device_id: str,
        config: DeviceConfig,
        history: list[dict[str, str]],
        turn_t0: float,
    ) -> _Session:
        """Abre um socket novo, aplica `session.update` e re-injeta o `history`
        como itens de texto (re-hidratação). Usado na 1ª abertura e na reconexão.
        """
        mgr = client.realtime.connect(model=config.realtime_model)
        conn = await mgr.__aenter__()
        print(f"[TIMING] RT 1.connect pronto: {time.monotonic() - turn_t0:.2f}s")

        await conn.session.update(session=_session_params(config))
        print(f"[TIMING] RT 2.session.update: {time.monotonic() - turn_t0:.2f}s")

        ctx_item_ids: collections.deque[str] = collections.deque()
        n_hist = 0
        for msg in history:
            item = _history_item(msg)
            if item is not None:
                item_id = _new_item_id()
                await conn.conversation.item.create(item={**item, "id": item_id})
                ctx_item_ids.append(item_id)
                n_hist += 1
        print(
            f"[TIMING] RT 3.history re-injetado ({n_hist} itens): "
            f"{time.monotonic() - turn_t0:.2f}s"
        )

        session = _Session(
            mgr=mgr,
            conn=conn,
            applied=(config.realtime_model, config.persona, config.voice),
            ctx_item_ids=ctx_item_ids,
            lock=asyncio.Lock(),
        )
        self._sessions[device_id] = session
        return session

    async def _get_or_open_session(
        self,
        client: AsyncOpenAI,
        device_id: str,
        config: DeviceConfig,
        history: list[dict[str, str]],
        turn_t0: float,
    ) -> tuple[_Session, bool]:
        """Get-or-create da sessão do device. Devolve (sessão, abriu_agora).

        Reusa a sessão viva se o `realtime_model` bater (persona/voz são
        reconciliados baratos no turno). Se o modelo mudou, descarta e reabre — o
        modelo é fixado no `connect`, então trocá-lo exige um socket novo.
        """
        session = self._sessions.get(device_id)
        if session is not None and session.applied[0] == config.realtime_model:
            return session, False
        if session is not None:  # modelo mudou → reconecta
            await self._discard_session(device_id)
        session = await self._open_session(client, device_id, config, history, turn_t0)
        return session, True

    async def _discard_session(self, device_id: str) -> None:
        """Fecha e remove a sessão do device (sem propagar erro do fechamento)."""
        session = self._sessions.pop(device_id, None)
        if session is not None:
            with contextlib.suppress(Exception):
                await session.mgr.__aexit__(None, None, None)

    async def close_device(self, device_id: str) -> None:
        """Teardown por-conexão: chamado no `finally` do voice_endpoint. Fecha o
        socket vivo do device e remove a sessão do dict."""
        await self._discard_session(device_id)

    async def close_all(self) -> None:
        """Fecha todas as sessões vivas (shutdown do servidor)."""
        for device_id in list(self._sessions):
            await self._discard_session(device_id)

    # --- Gerência de memória Approach A -------------------------------------

    async def _trim_audio_and_store(
        self,
        session: _Session,
        user_audio_item_id: str | None,
        assistant_audio_item_id: str | None,
        user_text: str,
        assistant_text: str,
    ) -> None:
        """Apaga os itens de ÁUDIO do turno, insere 2 itens de TEXTO e poda a janela.

        Depois disto o contexto server-side tem só texto janelado — o áudio (caro)
        nunca acumula. A janela espelha a de `_remember` (`max_history_turns * 2`).
        """
        conn = session.conn
        for audio_item_id in (user_audio_item_id, assistant_audio_item_id):
            if audio_item_id:
                await conn.conversation.item.delete(item_id=audio_item_id)

        for role, text in (("user", user_text), ("assistant", assistant_text)):
            item = _history_item({"role": role, "content": text})
            if item is None:
                continue
            item_id = _new_item_id()
            await conn.conversation.item.create(item={**item, "id": item_id})
            session.ctx_item_ids.append(item_id)

        window = settings.max_history_turns * 2
        while len(session.ctx_item_ids) > window:
            old_id = session.ctx_item_ids.popleft()
            await conn.conversation.item.delete(item_id=old_id)

    # --- Seam VoiceEngine ----------------------------------------------------

    async def run_turn(
        self,
        client: AsyncOpenAI,
        device_id: str,
        wav_bytes: bytes,
        config: DeviceConfig,
        context_provider: ContextProvider,
        moderation: ModerationPolicy,
        history: list[dict[str, str]],
    ) -> AsyncIterator[dict]:
        turn_t0 = time.monotonic()

        # Duas tentativas no máximo (retry único do §5.5): se o socket cai ANTES de
        # qualquer saída, reabre+re-hidrata+refaz; se cai depois (ou na 2ª), degrada
        # com error+done. A sessão persistente NÃO é fechada aqui no fim do turno —
        # só a task de moderação (dentro de `_run_turn_once`).
        for attempt in (0, 1):
            try:
                session, opened = await self._get_or_open_session(
                    client, device_id, config, history, turn_t0
                )
            except _RECONNECT_ERRORS as exc:
                print(f"[RT] falha ao abrir a sessão (tentativa {attempt}): {exc}")
                await self._discard_session(device_id)
                if attempt == 1:
                    yield _text("error", text="Erro no modo realtime")
                    yield _text("done")
                    return
                continue

            produced = False
            reconnect_exc: BaseException | None = None
            async with session.lock:
                inner = self._run_turn_once(
                    session, opened, client, config, moderation, history, wav_bytes,
                    turn_t0,
                )
                try:
                    async for ev in inner:
                        produced = True
                        yield ev
                    return  # turno completou
                except _RECONNECT_ERRORS as exc:
                    reconnect_exc = exc
                finally:
                    # Fecha o gerador interno de forma determinística: é o que
                    # cancela a task de moderação na hora quando o consumidor
                    # abandona o turno (GeneratorExit), SEM fechar a sessão.
                    await inner.aclose()

            # Fora do lock: o socket caiu no meio do turno.
            print(f"[RT] socket caiu no turno (tentativa {attempt}): {reconnect_exc}")
            await self._discard_session(device_id)
            if attempt == 1 or produced:
                yield _text("error", text="Erro no modo realtime")
                yield _text("done")
                return
            # senão: reabre e refaz o turno (loop para a tentativa 1)

    async def _run_turn_once(
        self,
        session: _Session,
        opened: bool,
        client: AsyncOpenAI,
        config: DeviceConfig,
        moderation: ModerationPolicy,
        history: list[dict[str, str]],
        wav_bytes: bytes,
        turn_t0: float,
    ) -> AsyncIterator[dict]:
        """Um turno sobre a sessão (já aberta). Traduz eventos → contrato do seam,
        aplica o portão de moderação e a gerência de memória Approach A.

        Levanta `_RECONNECT_ERRORS` se uma operação de WS estourar — o `run_turn`
        decide entre refazer (uma vez) ou degradar.
        """
        conn = session.conn

        # --- Estado do portão de moderação (paridade com orchestrator._gate) ---
        mod_task: asyncio.Task | None = None
        verdict: ModerationVerdict | None = None
        gate_done = False
        blocked = False

        # --- Estado da tradução Realtime → contrato do seam ---
        input_transcript = ""
        reply_parts: list[str] = []
        resampler = StreamingResampler()  # 24 kHz da Realtime → 16 kHz do ESP
        out16k = bytearray()
        pending: list[dict] = []  # eventos gated, em ordem de chegada
        tts_started = False
        usage_obj = None
        first_audio_delta_t: float | None = None
        # Ids dos itens de áudio deste turno (para a gerência de memória A).
        user_audio_item_id: str | None = None
        assistant_audio_item_id: str | None = None

        def _drain(final: bool) -> list[dict]:
            """Fatura os frames PCM prontos em out16k (emite tts_start no 1o).

            Emite só frames CHEIOS de `_PCM_CHUNK_BYTES` no meio do stream e o
            resto (parcial) só no `final=True` — o NÚMERO de frames vira função só
            do total de bytes, idêntico quer o áudio saia ao vivo ou de uma vez.
            """
            nonlocal tts_started
            evs: list[dict] = []
            while len(out16k) >= _PCM_CHUNK_BYTES:
                frame = bytes(out16k[:_PCM_CHUNK_BYTES])
                del out16k[:_PCM_CHUNK_BYTES]
                if not tts_started:
                    tts_started = True
                    evs.append(_text("tts_start", text=""))
                evs.append(_pcm(frame))
            if final and out16k:
                if not tts_started:
                    tts_started = True
                    evs.append(_text("tts_start", text=""))
                evs.append(_pcm(bytes(out16k)))
                out16k.clear()
            return evs

        def _emit(evs: list[dict]) -> list[dict]:
            """Roteia eventos gated: solta se o portão liberou, senão bufferiza.

            Bloqueado → descarta. Mesmo invariante do `_gate()` discreto: nada
            derivado da resposta vira som antes do veredito.
            """
            if not gate_done:
                pending.extend(evs)
                return []
            if blocked:
                return []
            return evs

        async def _resolve() -> list[dict]:
            """Resolve o veredito assim que a moderação existe; libera o buffer."""
            nonlocal verdict, gate_done, blocked
            if gate_done or mod_task is None:
                return []
            verdict = await mod_task
            blocked = verdict.blocked
            gate_done = True
            now = time.monotonic()
            held = f", segurou {now - first_audio_delta_t:.2f}s de áudio" \
                if first_audio_delta_t is not None else ""
            print(
                f"[TIMING] RT 5.gate liberado "
                f"(transcrição+moderação): {now - turn_t0:.2f}s{held}"
            )
            if blocked:
                pending.clear()
                return []
            flushed = list(pending)
            pending.clear()
            return flushed

        try:
            # 1. Reconcilia config numa sessão REUSADA (a aberta agora já veio
            #    com session.update + history aplicados). Modelo diferente já teria
            #    reconectado em `_get_or_open_session`; aqui só persona/voz.
            if not opened:
                if session.applied != (config.realtime_model, config.persona, config.voice):
                    await conn.session.update(session=_session_params(config))
                    session.applied = (
                        config.realtime_model, config.persona, config.voice
                    )
                    print(
                        f"[TIMING] RT 2.session.update (reconciliado): "
                        f"{time.monotonic() - turn_t0:.2f}s"
                    )
                else:
                    print(
                        f"[TIMING] RT 0.sessão reusada: "
                        f"{time.monotonic() - turn_t0:.2f}s"
                    )

            # 2. Sobe o áudio do usuário: WAV 16 kHz → PCM 24 kHz → append/commit.
            pcm24k = resample_pcm16_to_24k(_pcm_from_wav(wav_bytes))
            await conn.input_audio_buffer.append(
                audio=base64.b64encode(pcm24k).decode("ascii")
            )
            await conn.input_audio_buffer.commit()
            await conn.response.create()
            print(
                f"[TIMING] RT 4.áudio enviado (response.create): "
                f"{time.monotonic() - turn_t0:.2f}s"
            )

            yield _text("status", text="processando...")

            # 3. Consome os eventos da Realtime (loop explícito com recv() — o
            #    primitivo do SDK para uma conexão persistente) e traduz.
            while True:
                event = await conn.recv()
                etype = getattr(event, "type", "")

                if etype == "input_audio_buffer.committed":
                    user_audio_item_id = getattr(event, "item_id", None)

                elif etype == "conversation.item.input_audio_transcription.completed":
                    input_transcript = getattr(event, "transcript", "") or ""
                    yield _text("transcription", text=input_transcript)
                    if mod_task is None:
                        mod_task = asyncio.create_task(
                            moderation.check(input_transcript, config.moderation_level)
                        )

                elif etype == "response.output_audio_transcript.delta":
                    delta = getattr(event, "delta", "") or ""
                    reply_parts.append(delta)
                    for ev in _emit([_text("token", token=delta)]):
                        yield ev

                elif etype == "response.output_audio.delta":
                    if first_audio_delta_t is None:
                        first_audio_delta_t = time.monotonic()
                        print(
                            f"[TIMING] RT 5.1o delta de áudio da OpenAI: "
                            f"{first_audio_delta_t - turn_t0:.2f}s"
                        )
                    b64 = getattr(event, "delta", "") or ""
                    out16k.extend(resampler.push(base64.b64decode(b64)))
                    for ev in _emit(_drain(final=False)):
                        yield ev

                elif etype == "response.output_item.done":
                    item = getattr(event, "item", None)
                    if item is not None:
                        assistant_audio_item_id = getattr(item, "id", None)

                elif etype == "error":
                    # Erro de API (não é queda de socket): degrada este turno sem
                    # derrubar a sessão persistente.
                    yield _text("error", text=_error_text(event))
                    yield _text("done")
                    return

                elif etype == "response.done":
                    usage_obj = getattr(
                        getattr(event, "response", None), "usage", None
                    )
                    break

                # Portão: resolve o veredito assim que a moderação existe.
                for ev in await _resolve():
                    yield ev

            # 4. Finaliza o turno.
            for ev in await _resolve():
                yield ev
            if not gate_done:  # transcrição da entrada nunca chegou → fail-open
                gate_done = True

            if blocked:
                pending.clear()
                print(f"[MOD] blocked: {verdict.reason if verdict else ''}")
                refusal = moderation.refusal_message(config.moderation_level)
                async for ev in _speak(Providers.openai(client), refusal, config.voice):
                    yield ev
                # Memória: o turno bloqueado não pode deixar o áudio poluir o
                # contexto — apaga os itens de áudio e guarda só o texto
                # (pergunta + recusa), em paridade com o discreto.
                await self._trim_audio_and_store(
                    session, user_audio_item_id, assistant_audio_item_id,
                    input_transcript, refusal,
                )
                _remember(history, input_transcript, refusal)
            else:
                for ev in pending:  # segurança: resto liberado no fim
                    yield ev
                pending.clear()
                out16k.extend(resampler.flush())  # drena o tail do filtro FIR
                for ev in _emit(_drain(final=True)):
                    yield ev
                if tts_started:
                    yield _text("tts_done")
                reply = "".join(reply_parts)
                # Memória gerenciada (Approach A): apaga os itens de áudio deste
                # turno e insere só o texto, podando a janela.
                await self._trim_audio_and_store(
                    session, user_audio_item_id, assistant_audio_item_id,
                    input_transcript, reply,
                )
                _remember(history, input_transcript, reply)

            _log_costs(config.realtime_model, usage_obj)
            print(
                f"[TIMING] Realtime turno completo: "
                f"{time.monotonic() - turn_t0:.2f}s"
            )
            yield _text("done")
        finally:
            # A task da moderação não pode sobreviver ao turno, nem quando o
            # consumidor abandona o gerador (a sessão persistente sobrevive; só a
            # moderação é cancelada — o socket fecha no close_device).
            if mod_task is not None and not mod_task.done():
                mod_task.cancel()


def _log_costs(realtime_model: str, usage_obj) -> None:
    """Extrai os tokens de áudio/texto do usage e delega o resumo ao cost.py."""
    if usage_obj is None:
        return
    in_details = getattr(usage_obj, "input_token_details", None)
    out_details = getattr(usage_obj, "output_token_details", None)
    audio_in = getattr(in_details, "audio_tokens", None)
    audio_out = getattr(out_details, "audio_tokens", None)
    text_in = getattr(in_details, "text_tokens", 0) or 0
    text_out = getattr(out_details, "text_tokens", 0) or 0
    # Sem o detalhamento por modalidade, cai no total (aproximação de ordem de
    # grandeza — o áudio domina o turno realtime de qualquer forma).
    if audio_in is None:
        audio_in = getattr(usage_obj, "input_tokens", 0) or 0
    if audio_out is None:
        audio_out = getattr(usage_obj, "output_tokens", 0) or 0
    log_realtime_cost_summary(
        realtime_model=realtime_model,
        audio_input_tokens=audio_in,
        audio_output_tokens=audio_out,
        text_input_tokens=text_in,
        text_output_tokens=text_out,
    )
