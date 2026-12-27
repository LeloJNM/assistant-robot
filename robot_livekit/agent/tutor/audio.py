"""Entrada e saída de áudio: arquivos no lugar do microfone, e medição da saída."""
from __future__ import annotations

import asyncio
import time
import wave
from pathlib import Path

import numpy as np
from livekit import rtc
from livekit.agents.voice import io

from .avaliacao import Segmento

TAXA = 24000  # Hz, mono, 16 bits: o mesmo formato em toda a comparação


def _janelas_com_fala(pcm: np.ndarray, taxa: int) -> tuple[np.ndarray, int]:
    """Índices das janelas de 20 ms com voz, e o tamanho da janela em amostras."""
    janela = taxa // 50
    blocos = pcm[: len(pcm) // janela * janela].astype(np.float32).reshape(-1, janela)
    volume = np.sqrt((blocos**2).mean(axis=1)) if len(blocos) else np.zeros(1)
    pico = float(volume.max())
    if pico < 100:
        raise ValueError("a gravação está muda")
    return np.flatnonzero(volume > pico * 0.05), janela


def limites_da_fala(pcm: np.ndarray, taxa: int = TAXA) -> tuple[float, float]:
    """Onde a fala começa e termina, em segundos."""
    com_fala, janela = _janelas_com_fala(pcm, taxa)
    return com_fala[0] * janela / taxa, (com_fala[-1] + 1) * janela / taxa


def maior_pausa(pcm: np.ndarray, taxa: int = TAXA) -> float:
    """O silêncio mais longo no meio da fala, em segundos."""
    com_fala, janela = _janelas_com_fala(pcm, taxa)
    return max(0, int(np.diff(com_fala).max(initial=1)) - 1) * janela / taxa


def ler_wav(caminho: Path) -> np.ndarray:
    with wave.open(str(caminho), "rb") as arquivo:
        formato = (arquivo.getframerate(), arquivo.getnchannels(), arquivo.getsampwidth())
        if formato != (TAXA, 1, 2):
            raise ValueError(f"{caminho.name}: esperado {TAXA} Hz mono 16 bits, veio {formato}")
        return np.frombuffer(arquivo.readframes(arquivo.getnframes()), dtype=np.int16)


def gravar_wav(caminho: Path, pcm: np.ndarray, taxa: int = TAXA) -> None:
    caminho.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(caminho), "wb") as arquivo:
        arquivo.setnchannels(1)
        arquivo.setsampwidth(2)
        arquivo.setframerate(taxa)
        arquivo.writeframes(pcm.astype(np.int16).tobytes())


_QUADRO = TAXA // 50  # 20 ms


class EntradaDeArquivo(io.AudioInput):
    """Microfone de mentira: silêncio contínuo, com gravações tocadas em tempo real."""

    def __init__(self) -> None:
        super().__init__(label="arquivo")
        self._fila = np.zeros(0, np.int16)
        self._proximo: float | None = None
        self._comecou: asyncio.Future[float] | None = None

    async def tocar(self, pcm: np.ndarray) -> float:
        """Enfileira a gravação e devolve o instante (time.time()) da primeira amostra."""
        self._comecou = asyncio.get_running_loop().create_future()
        self._fila = pcm
        return await self._comecou

    async def __anext__(self) -> rtc.AudioFrame:
        agora = time.time()
        if self._proximo is None or agora - self._proximo > 0.5:
            self._proximo = agora
        # Um quadro só existe depois de falado, por isso a espera vem antes da entrega.
        inicio, self._proximo = self._proximo, self._proximo + 0.02
        await asyncio.sleep(max(0.0, self._proximo - agora))
        parte, self._fila = self._fila[:_QUADRO], self._fila[_QUADRO:]
        if len(parte) and self._comecou and not self._comecou.done():
            self._comecou.set_result(inicio)
        parte = np.pad(parte, (0, _QUADRO - len(parte)))
        return rtc.AudioFrame(parte.tobytes(), TAXA, 1, _QUADRO)


class SaidaMedida(io.AudioOutput):
    """Alto-falante de mentira: gasta o tempo real do áudio e anota quando se ouviu voz.

    `segmentos` guarda cada fala do robô; `falas` guarda o áudio de cada uma, para
    montar depois um WAV da conversa.
    """

    def __init__(self) -> None:
        super().__init__(
            label="medida",
            capabilities=io.AudioOutputCapabilities(pause=True),
            sample_rate=TAXA,
        )
        self.segmentos: list[Segmento] = []
        self.falas: list[list[np.ndarray]] = []
        self._enviado = 0.0
        self._fim_previsto = 0.0
        self._pausado_em: float | None = None
        self._limpou = asyncio.Event()
        self._limpou_em = 0.0
        self._tocando: asyncio.Task[None] | None = None

    @property
    def falando(self) -> bool:
        return self._enviado > 0 and self._pausado_em is None

    async def capture_frame(self, frame: rtc.AudioFrame) -> None:
        if self._tocando:
            await self._tocando
        await super().capture_frame(frame)
        agora = time.time()
        if not self._enviado:
            self._limpou.clear()
            self._fim_previsto = agora
            self.segmentos.append(Segmento(agora))
            self.falas.append([])
            self.on_playback_started(created_at=agora)
        self._enviado += frame.duration
        self._fim_previsto = max(self._fim_previsto, self._pausado_em or agora) + frame.duration
        self.falas[-1].append(np.frombuffer(frame.data, np.int16).copy())

    def flush(self) -> None:
        super().flush()
        if self._enviado and not self._tocando:
            self._tocando = asyncio.create_task(self._tocar_ate_o_fim())

    def clear_buffer(self) -> None:
        if self._enviado and not self._limpou.is_set():
            self._limpou_em = time.time()
            self._limpou.set()

    def pause(self) -> None:
        super().pause()
        if self._pausado_em is None:
            self._pausado_em = time.time()

    def resume(self) -> None:
        super().resume()
        if self._pausado_em is not None:
            self._fim_previsto += time.time() - self._pausado_em
            self._pausado_em = None

    async def _tocar_ate_o_fim(self) -> None:
        while not self._limpou.is_set():
            falta = self._fim_previsto - time.time()
            if self._pausado_em is None and falta <= 0:
                break
            espera = 0.02 if self._pausado_em is not None else min(falta, 0.02)
            try:
                await asyncio.wait_for(self._limpou.wait(), espera)
            except asyncio.TimeoutError:
                pass
        interrompido = self._limpou.is_set()
        parou = self._pausado_em or (self._limpou_em if interrompido else time.time())
        ouvido = self._enviado
        if interrompido:
            ouvido = min(max(0.0, ouvido - (self._fim_previsto - parou)), ouvido)
        segmento = self.segmentos[-1]
        segmento.fim, segmento.interrompido = parou, interrompido
        self._enviado = 0.0
        self._pausado_em = None
        self._tocando = None
        self.on_playback_finished(playback_position=ouvido, interrupted=interrompido)
