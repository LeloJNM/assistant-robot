"""RealtimeEngine (half-duplex): motor de voz sobre a Realtime API da OpenAI.

Continuação do item 2.6. Implementa o seam `VoiceEngine` — mesma assinatura de
`run_turn(...)` e MESMO contrato de eventos de saída do pipeline discreto
(`status`/`transcription`/`token`/`tts_start`/PCM/`tts_done`/`done`/`error`), de
modo que o device e o handler do WS ficam oblívios a qual motor rodou.

Diferença do discreto: em vez de STT→LLM→TTS em três chamadas, um único modelo
áudio↔áudio faz o turno. Por turno (stateless): abre a sessão Realtime no
`config.realtime_model`, re-injeta o `history` como itens de TEXTO (a mesma
memória multi-turno que o discreto obtém injetando `history` no prompt), sobe o
WAV do usuário (16 kHz → 24 kHz, o único formato que a Realtime aceita) e traduz
os eventos da API de volta para o contrato do seam.

Meio-duplex por decisão de escopo (design 2026-07-20): sem barge-in, o robô
mantém o ciclo escuta→fala que o firmware já faz — 1 WAV por turno, nada de
full-duplex/AEC. `context_provider` fica na assinatura mas NÃO é usado (a
Realtime tem contexto próprio). Moderação faz paridade com o discreto: só a
ENTRADA é moderada, e o portão segura os deltas de áudio até o veredito.
"""
from __future__ import annotations

import asyncio
import base64
import contextlib
import io
import time
import wave
from collections.abc import AsyncIterator

from openai import AsyncOpenAI

from ..config import settings
from ..context.provider import ContextProvider
from ..models import DeviceConfig
from ..moderation.policy import ModerationPolicy, ModerationVerdict
from .cost import log_realtime_cost_summary
from .orchestrator import _PCM_CHUNK_BYTES, _pcm, _remember, _speak, _text
from .transcode import StreamingResampler, resample_pcm16_to_24k

# Formato de áudio da Realtime API: PCM16 mono 24 kHz é o ÚNICO suportado
# (confirmado no SDK openai==2.45.0, realtime_audio_formats_param.AudioPCM).
_PCM24K = {"type": "audio/pcm", "rate": settings.tts_sample_rate}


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


def _error_text(event) -> str:
    err = getattr(event, "error", None)
    msg = getattr(err, "message", None) if err is not None else None
    return msg or "Erro no modo realtime"


class RealtimeEngine:
    """Motor de voz realtime — implementa o `VoiceEngine` (Protocol) do 2.6."""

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

        def _drain(final: bool) -> list[dict]:
            """Fatura os frames PCM prontos em out16k (emite tts_start no 1o).

            Emite só frames CHEIOS de `_PCM_CHUNK_BYTES` no meio do stream e o
            resto (parcial) só no `final=True`. Isso torna o NÚMERO de frames
            função só do total de bytes (= ceil(total/chunk)) — idêntico quer o
            áudio saia ao vivo (moderação rápida) ou de uma vez no fim (moderação
            lenta segurou tudo). É o que faz a sequência observável não depender
            da latência da moderação.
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

            Bloqueado → descarta. É o mesmo invariante do `_gate()` discreto:
            nada derivado da resposta vira som antes do veredito.
            """
            if not gate_done:
                pending.extend(evs)
                return []
            if blocked:
                return []
            return evs

        async def _resolve() -> list[dict]:
            """Resolve o veredito assim que a moderação existe; libera o buffer.

            Ao liberar, devolve o `pending` em ordem de chegada; ao bloquear,
            descarta. Enquanto a moderação não existir (transcrição da entrada
            ainda não chegou), não faz nada — os eventos seguem bufferizados.
            """
            nonlocal verdict, gate_done, blocked
            if gate_done or mod_task is None:
                return []
            verdict = await mod_task
            blocked = verdict.blocked
            gate_done = True
            if blocked:
                pending.clear()
                return []
            flushed = list(pending)
            pending.clear()
            return flushed

        try:
            async with client.realtime.connect(model=config.realtime_model) as conn:
                # 1. Configura a sessão: persona, voz, transcrição da entrada
                #    ligada (insumo da moderação), saída PCM16 24 kHz. Sem
                #    turn_detection: o device manda 1 WAV/turno e nós disparamos a
                #    resposta na mão (commit + response.create).
                await conn.session.update(
                    session={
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
                )

                # 2. Re-injeta o history como itens de texto (memória multi-turno).
                for msg in history:
                    item = _history_item(msg)
                    if item is not None:
                        await conn.conversation.item.create(item=item)

                # 3. Sobe o áudio do usuário: WAV 16 kHz → PCM 24 kHz → append/commit.
                pcm24k = resample_pcm16_to_24k(_pcm_from_wav(wav_bytes))
                await conn.input_audio_buffer.append(
                    audio=base64.b64encode(pcm24k).decode("ascii")
                )
                await conn.input_audio_buffer.commit()
                await conn.response.create()

                yield _text("status", text="processando...")

                # 4. Consome os eventos da Realtime e traduz para o contrato.
                async for event in conn:
                    etype = getattr(event, "type", "")

                    if etype == "conversation.item.input_audio_transcription.completed":
                        input_transcript = getattr(event, "transcript", "") or ""
                        yield _text("transcription", text=input_transcript)
                        if mod_task is None:
                            mod_task = asyncio.create_task(
                                moderation.check(
                                    input_transcript, config.moderation_level
                                )
                            )

                    elif etype == "response.output_audio_transcript.delta":
                        delta = getattr(event, "delta", "") or ""
                        reply_parts.append(delta)
                        for ev in _emit([_text("token", token=delta)]):
                            yield ev

                    elif etype == "response.output_audio.delta":
                        b64 = getattr(event, "delta", "") or ""
                        out16k.extend(resampler.push(base64.b64decode(b64)))
                        for ev in _emit(_drain(final=False)):
                            yield ev

                    elif etype == "error":
                        yield _text("error", text=_error_text(event))
                        yield _text("done")
                        return

                    elif etype == "response.done":
                        usage_obj = getattr(
                            getattr(event, "response", None), "usage", None
                        )
                        break

                    # Portão: resolve o veredito assim que a moderação existe e
                    # libera o que estava bufferizado, em ordem.
                    for ev in await _resolve():
                        yield ev

                # 5. Finaliza o turno.
                for ev in await _resolve():
                    yield ev
                if not gate_done:  # transcrição da entrada nunca chegou → fail-open
                    gate_done = True

                if blocked:
                    pending.clear()
                    print(f"[MOD] blocked: {verdict.reason if verdict else ''}")
                    refusal = moderation.refusal_message(config.moderation_level)
                    async for ev in _speak(client, refusal, config.voice):
                        yield ev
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
                    _remember(history, input_transcript, "".join(reply_parts))

                _log_costs(config.realtime_model, usage_obj)
                print(
                    f"[TIMING] Realtime turno completo: "
                    f"{time.monotonic() - turn_t0:.2f}s"
                )
                yield _text("done")
        finally:
            # A task da moderação não pode sobreviver ao turno, nem quando o
            # consumidor abandona o gerador (a sessão Realtime já é fechada pelo
            # `async with` acima, na propagação do GeneratorExit/aclose).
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
