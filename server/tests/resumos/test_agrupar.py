import pytest

from app.resumos.agrupar import parecidas


@pytest.mark.parametrize("a,b", [
    ("Quanto é 7 vezes 8?", "quanto é sete vezes oito"),
    ("Quanto é 7 x 8?", "Quanto é 7 vezes 8?"),
    ("Por que o céu é azul?", "Porque o ceu é azul"),
    ("O que é uma fração?", "O que são frações?"),
    ("Como funciona a fotossíntese?", "Como a fotossíntese funciona nas plantas?"),
])
def test_contam_como_uma(a, b):
    assert parecidas(a, b) and parecidas(b, a)


@pytest.mark.parametrize("a,b", [
    ("Quanto é 7 vezes 8?", "Quanto é 7 vezes 9?"),
    ("Quanto é 7 vezes 8?", "Quanto é 7 mais 8?"),
    ("Quanto é 84 dividido por 4?", "Quanto é 4 dividido por 84?"),
    ("O que é uma fração?", "O que é um átomo?"),
    ("Por que o céu é azul?", "Por que o mar é azul?"),
])
def test_continuam_separadas(a, b):
    assert not parecidas(a, b)
