import pytest

from app.pipeline.speech_text import clean_for_speech


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Teco fala de **futebol**!", "Teco fala de futebol!"),
        ("Teco fala de *futebol*!", "Teco fala de futebol!"),
        ("Isso é __muito__ legal.", "Isso é muito legal."),
        ("Isso é _bem_ legal.", "Isso é bem legal."),
        ("Use o `print` aqui.", "Use o print aqui."),
        ("Isso é ~~errado~~ certo.", "Isso é errado certo."),
        ("## Regras do jogo", "Regras do jogo"),
        ("- primeiro item", "primeiro item"),
        ("* segundo item", "segundo item"),
        ("• terceiro item", "terceiro item"),
        ("Veja [o site](https://exemplo.com) agora.", "Veja o site agora."),
        ("Gol! ⚽🎉", "Gol!"),
        ("Bom   dia,\n  tudo bem?", "Bom dia, tudo bem?"),
    ],
)
def test_remove_marcacao_que_o_tts_leria_em_voz_alta(raw, expected):
    assert clean_for_speech(raw) == expected


def test_preserva_underscore_dentro_de_palavra():
    assert clean_for_speech("a variável nome_completo") == "a variável nome_completo"


def test_preserva_lista_numerada():
    assert clean_for_speech("1. Primeiro passo.") == "1. Primeiro passo."


def test_texto_so_com_marcacao_vira_vazio():
    assert clean_for_speech("**") == ""
