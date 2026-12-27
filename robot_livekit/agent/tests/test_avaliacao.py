import numpy as np
import pytest

from tutor.avaliacao import Segmento, avaliar_fim_de_fala, avaliar_interrupcao, resumir
from tutor.audio import limites_da_fala


def test_resposta_unica_depois_do_fim_acerta():
    r = avaliar_fim_de_fala(10.0, [Segmento(11.2, 14.0)])
    assert r.acertou and r.espera == pytest.approx(1.2)


def test_falar_antes_do_fim_da_frase_e_corte():
    r = avaliar_fim_de_fala(10.0, [Segmento(8.0, 9.0), Segmento(11.0, 14.0)])
    assert not r.acertou and r.motivo == "cortou"


def test_ficar_mudo_e_erro():
    r = avaliar_fim_de_fala(10.0, [])
    assert not r.acertou and r.motivo == "não respondeu" and r.espera is None


def test_demorar_demais_e_erro_mas_guarda_a_espera():
    r = avaliar_fim_de_fala(10.0, [Segmento(19.0, 20.0)])
    assert not r.acertou and r.motivo == "demorou" and r.espera == pytest.approx(9.0)


def test_interrupcao_mede_do_comeco_da_fala_ate_o_silencio():
    r = avaliar_interrupcao(5.0, [Segmento(2.0, 5.8, interrompido=True)])
    assert r == pytest.approx(0.8)


def test_robo_que_continua_falando_nao_foi_interrompido():
    assert avaliar_interrupcao(5.0, [Segmento(2.0, 12.0)]) is None


def test_robo_que_ja_tinha_terminado_nao_conta_como_interrupcao():
    assert avaliar_interrupcao(5.0, [Segmento(2.0, 4.0)]) is None


def test_resumo_usa_mediana():
    a = [avaliar_fim_de_fala(0.0, [Segmento(t, t + 1)]) for t in (1.0, 2.0, 9.5)]
    r = resumir(a)
    assert r["acertos"] == 2 and r["total"] == 3
    assert r["espera_mediana"] == pytest.approx(2.0)


def test_limites_da_fala_ignoram_silencio_das_pontas():
    taxa = 24000
    tom = (np.sin(np.arange(taxa) * 0.05) * 8000).astype(np.int16)
    pcm = np.concatenate([np.zeros(taxa // 2, np.int16), tom, np.zeros(taxa, np.int16)])
    inicio, fim = limites_da_fala(pcm, taxa)
    assert inicio == pytest.approx(0.5, abs=0.05) and fim == pytest.approx(1.5, abs=0.05)


def test_audio_mudo_e_recusado():
    with pytest.raises(ValueError):
        limites_da_fala(np.zeros(24000, np.int16), 24000)
