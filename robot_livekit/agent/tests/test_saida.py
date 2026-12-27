import asyncio
import time

import numpy as np
import pytest
from livekit import rtc

from tutor.audio import TAXA, EntradaDeArquivo, SaidaMedida


def quadro(segundos: float) -> rtc.AudioFrame:
    n = int(TAXA * segundos)
    return rtc.AudioFrame(np.ones(n, np.int16).tobytes(), TAXA, 1, n)


async def test_segmento_dura_o_tempo_do_audio():
    saida = SaidaMedida()
    antes = time.time()
    await saida.capture_frame(quadro(0.3))
    saida.flush()
    fim = await saida.wait_for_playout()
    assert not fim.interrupted and fim.playback_position == pytest.approx(0.3)
    (s,) = saida.segmentos
    assert s.inicio - antes < 0.1
    assert s.fim - s.inicio == pytest.approx(0.3, abs=0.06) and not s.interrompido


async def test_limpar_interrompe_e_informa_o_que_foi_ouvido():
    saida = SaidaMedida()
    await saida.capture_frame(quadro(2.0))
    saida.flush()
    await asyncio.sleep(0.2)
    saida.clear_buffer()
    fim = await saida.wait_for_playout()
    assert fim.interrupted and fim.playback_position == pytest.approx(0.2, abs=0.08)
    (s,) = saida.segmentos
    assert s.interrompido and s.fim - s.inicio == pytest.approx(0.2, abs=0.08)


async def test_silencio_vale_desde_a_pausa_quando_ela_vira_interrupcao():
    # A base pausa a fala assim que ouve alguém e só depois confirma a interrupção.
    saida = SaidaMedida()
    await saida.capture_frame(quadro(2.0))
    saida.flush()
    await asyncio.sleep(0.1)
    saida.pause()
    await asyncio.sleep(0.3)
    saida.clear_buffer()
    await saida.wait_for_playout()
    (s,) = saida.segmentos
    assert s.interrompido and s.fim - s.inicio == pytest.approx(0.1, abs=0.08)


async def test_retomar_depois_da_pausa_nao_perde_audio():
    saida = SaidaMedida()
    await saida.capture_frame(quadro(0.3))
    saida.flush()
    await asyncio.sleep(0.1)
    saida.pause()
    await asyncio.sleep(0.2)
    saida.resume()
    fim = await saida.wait_for_playout()
    (s,) = saida.segmentos
    assert not s.interrompido and fim.playback_position == pytest.approx(0.3)
    assert s.fim - s.inicio == pytest.approx(0.5, abs=0.08)


async def test_entrada_toca_o_arquivo_em_tempo_real_e_depois_silencio():
    entrada = EntradaDeArquivo()
    pcm = np.full(TAXA // 2, 1000, np.int16)
    antes = time.time()
    tarefa = asyncio.create_task(entrada.tocar(pcm))
    recebido = [await entrada.__anext__() for _ in range(40)]  # 40 quadros de 20 ms
    inicio = await tarefa
    assert inicio - antes < 0.1
    assert time.time() - antes == pytest.approx(0.8, abs=0.1)
    amostras = np.concatenate([np.frombuffer(q.data, np.int16) for q in recebido])
    assert (amostras == 1000).sum() == len(pcm)
    assert (amostras[-TAXA // 10 :] == 0).all()
