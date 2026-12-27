import numpy as np
import pytest

from tutor.ao_vivo import MedidorAoVivo
from tutor.audio import TAXA, maior_pausa


def test_espera_conta_do_ultimo_fim_de_fala():
    m = MedidorAoVivo()
    m.pessoa_comecou(1.0); m.pessoa_parou(2.0)
    m.pessoa_comecou(3.0); m.pessoa_parou(4.0)
    m.robo_comecou(5.5)
    assert m.esperas == [pytest.approx(1.5)] and m.cortes == 0


def test_robo_que_fala_por_cima_conta_como_corte():
    m = MedidorAoVivo()
    m.pessoa_comecou(1.0)
    m.robo_comecou(2.0)
    assert m.esperas == [] and m.cortes == 1


def test_segundo_trecho_da_mesma_resposta_nao_vira_nova_espera():
    m = MedidorAoVivo()
    m.pessoa_comecou(1.0); m.pessoa_parou(2.0)
    m.robo_comecou(3.0); m.robo_parou(4.0, False)
    m.robo_comecou(9.0)
    assert m.esperas == [pytest.approx(1.0)]


def test_interrupcao_mede_ate_o_robo_calar():
    m = MedidorAoVivo()
    m.robo_comecou(1.0)
    m.pessoa_comecou(3.0)
    m.robo_parou(3.6, True)
    assert m.interrupcoes == [pytest.approx(0.6)]


def test_maior_pausa_ignora_as_pontas():
    fala = np.full(TAXA, 5000, np.int16)
    mudo = lambda s: np.zeros(int(TAXA * s), np.int16)
    pcm = np.concatenate([mudo(2), fala, mudo(1.2), fala, mudo(3)])
    assert maior_pausa(pcm) == pytest.approx(1.2, abs=0.05)
