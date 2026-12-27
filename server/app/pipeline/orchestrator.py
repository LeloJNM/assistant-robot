"""Orquestrador do pipeline discreto: STT → moderação → contexto/RAG → LLM → TTS.

Expõe `run_pipeline(...)` como um gerador assíncrono de *eventos* — o handler do
WebSocket os traduz em mensagens (TEXT JSON ou BINARY PCM) para o ESP. Assim o
orquestrador não conhece o transporte, e os pontos de extensão (ContextProvider,
ModerationPolicy) entram por injeção de dependência.

Desde o item 2.7 os clients e modelos de cada etapa também são injetados, via
`Providers` (providers.py). O engine discreto usa `Providers.openai(client)` e o
engine local usa serviços em localhost.
"""
from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator

from ..config import settings
from ..context.provider import ContextProvider
from ..models import DeviceConfig
from ..moderation.policy import ModerationPolicy, ModerationVerdict
from .llm import build_messages, stream_reply
from .providers import Providers
from .sentences import SentenceAccumulator
from .speech_text import clean_for_speech
from .stt import transcribe
from .tts import stream_pcm16k
from .cost import log_cost_summary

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


async def _speak(
    providers: Providers, text: str, voice: str, tts_tracker: dict | None = None
) -> AsyncIterator[dict]:
    """Emite tts_start → frames PCM16 16 kHz → tts_done para uma frase.

    Consome `stream_pcm16k` incrementalmente: cada chunk de ~300 ms de áudio
    16 kHz é fatiado em frames de `_PCM_CHUNK_BYTES` e enviado pelo WS assim
    que fica pronto, reduzindo o tempo até o primeiro byte de áudio de ~1.6 s
    (frase inteira) para ~0.3 s (primeiro window de acumulação).
    """
    # A LLM (sobretudo a local) responde em markdown; sem isto o TTS lê
    # "asterisco asterisco". Frase que era só marcação não vira áudio.
    text = clean_for_speech(text)
    if not text:
        return
    if tts_tracker is not None:
        tts_tracker["chars"] += len(text)

    yield _text("tts_start", text=text)
    t0 = time.monotonic()
    first_audio = True
    total_bytes = 0
    try:
        async for pcm_chunk in stream_pcm16k(
            providers.tts_client,
            text,
            providers.resolve_voice(voice),
            model=providers.tts_model,
            src_rate=providers.tts_rate,
            extra_body=providers.tts_extra_body,
        ):
            if first_audio:
                print(
                    f"[TIMING] TTS first audio ({len(text)} chars): "
                    f"{time.monotonic() - t0:.2f}s"
                )
                first_audio = False
            total_bytes += len(pcm_chunk)
            if tts_tracker is not None:
                tts_tracker["bytes"] += len(pcm_chunk)
            for i in range(0, len(pcm_chunk), _PCM_CHUNK_BYTES):
                yield _pcm(pcm_chunk[i : i + _PCM_CHUNK_BYTES])
    except Exception as exc:  # não derruba o ciclo por falha de uma frase
        print(f"[TTS] synth failed: {exc}")
        yield _text("tts_done")
        return
    print(
        f"[TIMING] TTS total ({len(text)} chars, {total_bytes} bytes): "
        f"{time.monotonic() - t0:.2f}s"
    )
    yield _text("tts_done")


async def run_pipeline(
    providers: Providers,
    device_id: str,
    wav_bytes: bytes,
    config: DeviceConfig,
    context_provider: ContextProvider,
    moderation: ModerationPolicy,
    history: list[dict[str, str]],
) -> AsyncIterator[dict]:
    pipeline_t0 = time.monotonic()

    # Acumuladores de uso das APIs para o resumo de custo do turno (cost.py).
    tts_tracker = {"chars": 0, "bytes": 0}
    llm_tracker = {"prompt_tokens": 0, "completion_tokens": 0}
    stt_tracker: dict = {}

    def _log_costs() -> None:
        """Resumo de custo do turno — chamado em todas as saídas do pipeline."""
        if not providers.log_costs:
            print("[CUSTO] custo zero (engine local, sem APIs pagas)")
            return
        log_cost_summary(
            stt_model=settings.stt_model,
            llm_model=settings.llm_model,
            tts_model=settings.tts_model,
            input_wav_bytes=len(wav_bytes),
            prompt_tokens=llm_tracker["prompt_tokens"],
            completion_tokens=llm_tracker["completion_tokens"],
            tts_chars=tts_tracker["chars"],
            tts_bytes=tts_tracker["bytes"],
            stt_usage=stt_tracker,
        )

    # --- STT ---
    yield _text("status", text="transcrevendo...")
    t0 = time.monotonic()
    try:
        user_text = await transcribe(
            providers.stt_client,
            wav_bytes,
            stt_tracker,
            model=providers.stt_model,
            language=providers.stt_language,
        )
    except Exception as exc:
        print(f"[STT] failed: {exc}")
        yield _text("error", text="Falha na transcrição")
        yield _text("done")
        return
    print(f"[TIMING] STT ({len(wav_bytes)} bytes WAV): {time.monotonic() - t0:.2f}s")

    yield _text("transcription", text=user_text)
    if not user_text:
        _log_costs()  # transcrição vazia ainda foi faturada
        yield _text("done")
        return

    # --- Moderação: disparada aqui, aguardada só no portão de saída ---
    # Em série entre o STT e o LLM ela somava um round-trip HTTP inteiro ao
    # caminho crítico à toa: o veredito não é insumo do prompt, é autorização
    # para FALAR. Então dispara agora e corre junto com o contexto e com o
    # time-to-first-token do LLM; `_gate()` segura qualquer saída derivada da
    # resposta até o veredito chegar. Como a moderação costuma voltar antes de
    # a 1a frase fechar, na prática o portão custa ~0.
    mod_t0 = time.monotonic()
    mod_task = asyncio.create_task(moderation.check(user_text, config.moderation_level))
    verdict: ModerationVerdict | None = None

    async def _gate() -> ModerationVerdict:
        """Bloqueia até o veredito. Chamado antes de QUALQUER token ou áudio.

        É este portão que impede conteúdo bloqueado de vazar como som — sem
        ele, a concorrência viraria um furo de segurança, não uma otimização.
        """
        nonlocal verdict
        if verdict is None:
            gate_t0 = time.monotonic()
            verdict = await mod_task
            print(
                f"[TIMING] Moderação: {time.monotonic() - mod_t0:.2f}s total, "
                f"{time.monotonic() - gate_t0:.2f}s de espera no portão"
            )
        return verdict

    try:
        # --- Contexto/RAG (no-op por padrão) --- corre junto com a moderação.
        yield _text("status", text="processando...")
        t0 = time.monotonic()
        try:
            context = await context_provider.get_context(device_id, user_text)
        except Exception as exc:
            print(f"[CTX] provider failed, sem contexto: {exc}")
            context = ""
        print(f"[TIMING] Contexto/RAG: {time.monotonic() - t0:.2f}s")

        # --- LLM em streaming + TTS por frase, desacoplados por fila ---
        # Antes, o `async for ev in _speak(...)` ficava DENTRO do laço de
        # tokens: enquanto o TTS da frase N era sintetizado e drenado, o stream
        # do LLM ficava parado — e, como cada yield sobe até
        # `websocket.send_bytes`, o backpressure TCP do ESP32 congelava também a
        # geração. Agora o LLM só empurra frases fechadas numa fila e uma task
        # de TTS consome; o LLM termina cedo e os buracos entre frases somem.
        # Não muda o time-to-first-audio (a 1a frase continua sendo o gargalo).
        messages = build_messages(config.persona, context, history, user_text)
        acc = SentenceAccumulator()
        full: list[str] = []
        llm_t0 = time.monotonic()
        blocked = False

        sentence_q: asyncio.Queue = asyncio.Queue()  # LLM  -> TTS  (frases)
        event_q: asyncio.Queue = asyncio.Queue()     # ambos -> WS  (eventos)

        async def _llm_worker() -> None:
            """Consome o stream do LLM; emite tokens e enfileira frases fechadas."""
            nonlocal blocked
            first_token_at: float | None = None
            first_sentence_at: float | None = None
            stream = stream_reply(
                providers.llm_client,
                messages,
                llm_tracker,
                model=providers.llm_model,
                extra_body=providers.llm_extra_body,
            )
            try:
                async for token in stream:
                    if first_token_at is None:
                        first_token_at = time.monotonic()
                        print(
                            f"[TIMING] LLM primeiro token: "
                            f"{first_token_at - llm_t0:.2f}s"
                        )
                        # Portão: primeiro ponto em que algo derivado da
                        # resposta sairia para o device. Nada foi emitido ainda.
                        if (await _gate()).blocked:
                            blocked = True
                            return
                    full.append(token)
                    await event_q.put(_text("token", token=token))
                    for sentence in acc.push(token):
                        if first_sentence_at is None:
                            first_sentence_at = time.monotonic()
                            print(
                                "[TIMING] LLM 1a frase completa: "
                                f"{first_sentence_at - llm_t0:.2f}s"
                            )
                        await sentence_q.put(sentence)
                # Resposta vazia (nenhum token): o portão ainda precisa rodar,
                # senão um turno bloqueado terminaria sem recusa.
                if (await _gate()).blocked:
                    blocked = True
                    return
                rest = acc.flush()
                if rest:
                    await sentence_q.put(rest)
                print(f"[TIMING] LLM stream completo: {time.monotonic() - llm_t0:.2f}s")
            finally:
                # Fecha o stream explicitamente: no caminho de bloqueio a
                # conexão HTTP ficaria pendurada até a coleta de lixo.
                await stream.aclose()
                await sentence_q.put(None)  # fim da produção de frases

        async def _tts_worker() -> None:
            """Sintetiza as frases na ordem em que o LLM as fechou."""
            try:
                while True:
                    sentence = await sentence_q.get()
                    if sentence is None:
                        return
                    async for ev in _speak(
                        providers, sentence, config.voice, tts_tracker
                    ):
                        await event_q.put(ev)
            finally:
                await event_q.put(None)  # fim da produção de eventos

        llm_task = asyncio.create_task(_llm_worker())
        tts_task = asyncio.create_task(_tts_worker())
        try:
            while True:
                ev = await event_q.get()
                if ev is None:
                    break  # o TTS drenou tudo: nenhum evento fica para trás
                yield ev
            # Só depois de drenar: propaga exceção das tasks em vez de engolir.
            await llm_task
            await tts_task
        finally:
            for task in (llm_task, tts_task):
                if not task.done():
                    task.cancel()

        if blocked:
            print(f"[MOD] blocked: {verdict.reason}")
            refusal = moderation.refusal_message(config.moderation_level)
            async for ev in _speak(providers, refusal, config.voice, tts_tracker):
                yield ev
            _remember(history, user_text, refusal)
            _log_costs()  # bloqueado ainda gastou STT, LLM parcial e o TTS da recusa
            yield _text("done")
            return

    except Exception as exc:
        print(f"[LLM] failed: {exc}")
        yield _text("error", text="Falha ao gerar resposta")
        _log_costs()  # custos parciais acumulados até o erro
        yield _text("done")
        return
    finally:
        # A task da moderação não pode sobreviver ao turno — nem quando o
        # consumidor abandona o gerador no meio (device desconectado).
        if not mod_task.done():
            mod_task.cancel()

    _remember(history, user_text, "".join(full))
    print(f"[TIMING] Pipeline total (STT->fim): {time.monotonic() - pipeline_t0:.2f}s")
    _log_costs()
    yield _text("done")
