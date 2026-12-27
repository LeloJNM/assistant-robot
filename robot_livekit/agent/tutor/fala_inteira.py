"""Transcrição que só aceita a fala inteira, como a do sidecar local.

O adaptador do LiveKit manda um pedaço a cada pausa. Se a criança volta a falar enquanto um
pedaço ainda está sendo transcrito, o texto dele chega sozinho e o robô responde à metade da
pergunta. Aqui a transcrição em andamento é cancelada e o pedaço seguinte vai junto com o
anterior, em uma fala só. O turno só acaba depois que o texto chega: sem texto, o LiveKit
não fecha o turno.
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable

from livekit import rtc
from livekit.agents import APIError, stt, utils
from livekit.agents.vad import VADEventType

logger = logging.getLogger("tutor")


class FalaInteira(stt.StreamAdapter):
    def __init__(self, transcricao: stt.STT, vad, *, ao_falhar: Callable[[], None] = lambda: None):
        super().__init__(stt=transcricao, vad=vad)
        self.ao_falhar = ao_falhar

    def stream(self, *, language=stt.stream_adapter.NOT_GIVEN, conn_options=stt.stream_adapter.DEFAULT_API_CONNECT_OPTIONS):
        return _Fluxo(
            self, vad=self._vad, wrapped_stt=self._stt, language=language, conn_options=conn_options
        )


class _Fluxo(stt.StreamAdapterWrapper):
    async def _run(self) -> None:
        vad = self._vad.stream()
        pedacos: list[rtc.AudioFrame] = []
        transcrevendo: asyncio.Task | None = None

        async def alimentar() -> None:
            async for quadro in self._input_ch:
                if isinstance(quadro, self._FlushSentinel):
                    vad.flush()
                else:
                    vad.push_frame(quadro)
            vad.end_input()

        async def transcrever() -> None:
            try:
                evento = await self._wrapped_stt.recognize(
                    buffer=utils.merge_frames(pedacos),
                    language=self._language,
                    conn_options=self._wrapped_stt_conn_options,
                )
            except APIError as erro:
                logger.warning("transcrição falhou: %s", type(erro).__name__)
                pedacos.clear()
                self._stt.ao_falhar()
                return
            pedacos.clear()
            self._mark_provider_progress()
            if evento.alternatives and evento.alternatives[0].text:
                self._event_ch.send_nowait(stt.SpeechEvent(
                    type=stt.SpeechEventType.FINAL_TRANSCRIPT, alternatives=[evento.alternatives[0]]
                ))

        entrada = asyncio.create_task(alimentar())
        try:
            async for evento in vad:
                if evento.type == VADEventType.START_OF_SPEECH:
                    if transcrevendo and not transcrevendo.done():
                        await utils.aio.cancel_and_wait(transcrevendo)
                    self._event_ch.send_nowait(stt.SpeechEvent(stt.SpeechEventType.START_OF_SPEECH))
                elif evento.type == VADEventType.END_OF_SPEECH:
                    self._event_ch.send_nowait(stt.SpeechEvent(stt.SpeechEventType.END_OF_SPEECH))
                    pedacos.extend(evento.frames)
                    transcrevendo = asyncio.create_task(transcrever())
            if transcrevendo:
                await transcrevendo
            await entrada
        finally:
            await utils.aio.cancel_and_wait(entrada, *([transcrevendo] if transcrevendo else []))
            await vad.aclose()
