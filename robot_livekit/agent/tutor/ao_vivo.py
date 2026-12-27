"""Conversa pelo microfone do notebook, com as mesmas medidas da comparação."""
from __future__ import annotations

import asyncio
import time

import sounddevice as sd
from livekit import rtc
from livekit.agents import inference, vad

# Entrada e saída do console do próprio LiveKit. São internas da biblioteca, mas a
# versão está fixa no requirements.txt.
from livekit.agents.cli._legacy import ConsoleAudioInput, ConsoleAudioOutput

from .audio import TAXA

_BLOCO = 480  # amostras: 20 ms
_QUADRO = 240  # amostras: 10 ms, o tamanho que o cancelamento de eco aceita


class MedidorAoVivo:
    """Transforma "quem começou e parou de falar" em espera, cortes e interrupções."""

    def __init__(self) -> None:
        self.esperas: list[float] = []
        self.interrupcoes: list[float] = []
        self.cortes = 0
        self._inicio_da_pessoa: float | None = None
        self._fim_da_pessoa: float | None = None
        self._pessoa_falando = False

    def pessoa_comecou(self, t: float) -> None:
        self._inicio_da_pessoa, self._pessoa_falando = t, True

    def pessoa_parou(self, t: float) -> None:
        self._fim_da_pessoa, self._pessoa_falando = t, False

    def robo_comecou(self, t: float) -> None:
        if self._pessoa_falando:
            self.cortes += 1
        elif self._fim_da_pessoa is not None:
            self.esperas.append(t - self._fim_da_pessoa)
        self._fim_da_pessoa = None

    def robo_parou(self, t: float, interrompido: bool) -> None:
        if interrompido and self._inicio_da_pessoa is not None:
            self.interrupcoes.append(max(0.0, t - self._inicio_da_pessoa))


class _Saida(ConsoleAudioOutput):
    def __init__(self, loop, medidor: MedidorAoVivo) -> None:
        super().__init__(loop)
        self._calou_em: float | None = None
        self.on("playback_started", lambda ev: medidor.robo_comecou(ev.created_at))
        self.on("playback_finished", lambda ev: self._acabou(medidor, ev.interrupted))

    def _acabou(self, medidor: MedidorAoVivo, interrompido: bool) -> None:
        medidor.robo_parou(self._calou_em or time.time(), interrompido)
        self._calou_em = None

    def pause(self) -> None:
        self._calou_em = self._calou_em or time.time()
        super().pause()

    def resume(self) -> None:
        self._calou_em = None
        super().resume()

    def clear_buffer(self) -> None:
        self._calou_em = self._calou_em or time.time()
        super().clear_buffer()


class Microfone:
    """Liga microfone e alto-falante à sessão, com cancelamento de eco."""

    def __init__(self, medidor: MedidorAoVivo, entrada: int | None, saida: int | None) -> None:
        self._loop = asyncio.get_running_loop()
        self._medidor = medidor
        self._eco = rtc.AudioProcessingModule(
            echo_cancellation=True, noise_suppression=True,
            high_pass_filter=True, auto_gain_control=True,
        )
        self._atraso_saida = 0.0
        self._fechado = False
        self.entrada = ConsoleAudioInput(self._loop)
        self.saida = _Saida(self._loop, medidor)
        self._vad = inference.VAD(model="silero").stream()
        formato = {"samplerate": TAXA, "channels": 1, "dtype": "int16", "blocksize": _BLOCO}
        self._fluxos = [
            sd.OutputStream(device=saida, callback=self._tocar, **formato),
            sd.InputStream(device=entrada, callback=self._ouvir, **formato),
        ]
        self._tarefa = asyncio.create_task(self._marcar_fala_da_pessoa())

    def iniciar(self) -> None:
        for fluxo in self._fluxos:
            fluxo.start()

    async def fechar(self) -> None:
        self._fechado = True  # ainda podem chegar quadros já agendados pela placa de som
        for fluxo in self._fluxos:
            fluxo.stop()
            fluxo.close()
        self._tarefa.cancel()
        await self._vad.aclose()

    def _quadros(self, dados):
        for i in range(0, len(dados) // _QUADRO * _QUADRO, _QUADRO):
            yield rtc.AudioFrame(dados[i : i + _QUADRO].tobytes(), TAXA, 1, _QUADRO)

    def _ouvir(self, dados, amostras, tempo, status) -> None:
        atraso = self._atraso_saida + tempo.currentTime - tempo.inputBufferAdcTime
        try:
            self._eco.set_stream_delay_ms(int(max(0.0, atraso) * 1000))
        except RuntimeError:
            pass  # o console do LiveKit também ignora: o eco se ajusta sozinho
        for quadro in self._quadros(dados[:, 0]):
            self._eco.process_stream(quadro)
            self._loop.call_soon_threadsafe(self._entregar, quadro)

    def _entregar(self, quadro: rtc.AudioFrame) -> None:
        if self._fechado:
            return
        self.entrada.push_frame(quadro)
        self._vad.push_frame(quadro)

    def _tocar(self, dados, amostras, tempo, status) -> None:
        self._atraso_saida = tempo.outputBufferDacTime - tempo.currentTime
        self.saida.read_into(dados, amostras)
        for quadro in self._quadros(dados[:, 0]):
            self._eco.process_reverse_stream(quadro)

    async def _marcar_fala_da_pessoa(self) -> None:
        async for ev in self._vad:
            if ev.type == vad.VADEventType.START_OF_SPEECH:
                self._medidor.pessoa_comecou(time.time() - ev.speech_duration)
            elif ev.type == vad.VADEventType.END_OF_SPEECH:
                self._medidor.pessoa_parou(time.time() - ev.silence_duration)
