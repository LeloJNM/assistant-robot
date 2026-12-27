"""Transcrição que recebe a fala inteira: uma pausa não pode virar duas perguntas."""
import asyncio

import numpy as np
from livekit import rtc
from livekit.agents import APIConnectionError, stt, vad
from livekit.agents.vad import VADCapabilities, VADEvent, VADEventType

from tutor.fala_inteira import FalaInteira


def quadro(amostras):
    return rtc.AudioFrame(np.zeros(amostras, np.int16).tobytes(), 16000, 1, amostras)


class VadFalso(vad.VAD):
    """Dispara os eventos que o teste mandar, sem olhar o áudio."""

    def __init__(self):
        super().__init__(capabilities=VADCapabilities(update_interval=0.1))
        self.eventos = asyncio.Queue()

    def stream(self):
        falso = self

        class Fluxo(vad.VADStream):
            async def _main_task(self):
                while (tipo := await falso.eventos.get()) is not None:
                    quadros = [quadro(1600)] if tipo == VADEventType.END_OF_SPEECH else []
                    self._event_ch.send_nowait(VADEvent(
                        type=tipo, samples_index=0, timestamp=0, speech_duration=0.1,
                        silence_duration=0, frames=quadros,
                    ))

        return Fluxo(self)


class TranscricaoLenta(stt.STT):
    def __init__(self, demora=0.0, erro=None):
        super().__init__(capabilities=stt.STTCapabilities(streaming=False, interim_results=False))
        self.demora, self.erro, self.tamanhos = demora, erro, []

    async def _recognize_impl(self, buffer, *, language=None, conn_options=None):
        self.tamanhos.append(buffer.samples_per_channel)
        await asyncio.sleep(self.demora)
        if self.erro:
            raise self.erro
        return stt.SpeechEvent(
            type=stt.SpeechEventType.FINAL_TRANSCRIPT,
            alternatives=[stt.SpeechData(text=f"{buffer.samples_per_channel} amostras", language="pt")],
        )


INICIO, FIM = VADEventType.START_OF_SPEECH, VADEventType.END_OF_SPEECH


async def ouvir(motor, roteiro, ao_falhar=lambda: None):
    detector = VadFalso()
    fluxo = FalaInteira(motor, detector, ao_falhar=ao_falhar).stream()
    textos = []

    async def coletar():
        async for ev in fluxo:
            if ev.type == stt.SpeechEventType.FINAL_TRANSCRIPT:
                textos.append(ev.alternatives[0].text)

    coleta = asyncio.create_task(coletar())
    for passo in roteiro:
        if isinstance(passo, float):
            await asyncio.sleep(passo)
        else:
            detector.eventos.put_nowait(passo)
    detector.eventos.put_nowait(None)
    fluxo.end_input()
    await asyncio.wait_for(coleta, 5)
    await fluxo.aclose()
    return textos


async def test_quem_volta_a_falar_durante_a_transcricao_vira_uma_fala_so():
    motor = TranscricaoLenta(demora=0.2)
    textos = await ouvir(motor, [INICIO, FIM, 0.05, INICIO, 0.05, FIM, 0.4])
    assert textos == ["3200 amostras"]


async def test_pausa_longa_manda_o_que_ja_tem():
    textos = await ouvir(TranscricaoLenta(), [INICIO, FIM, 0.1, INICIO, FIM, 0.1])
    assert textos == ["1600 amostras", "1600 amostras"]


async def test_transcricao_fora_do_ar_avisa_em_vez_de_calar():
    avisos = []
    erro = APIConnectionError("fora do ar", retryable=False)
    textos = await ouvir(TranscricaoLenta(erro=erro), [INICIO, FIM, 0.1], lambda: avisos.append(1))
    assert textos == [] and avisos == [1]
