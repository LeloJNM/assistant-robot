"""Nada pessoal sai do agente, e nada sai quando a limpeza falha."""
import json

import httpx2 as httpx
import pytest

from tutor.professor import Registro
from tutor.resumo import Limpador, enviar, limpar_e_enviar, pistas_pessoais

FALAS = [
    Registro("me chamo Joana Prado, quanto é 84 dividido por 4?", "divisão", "exercicio", True),
    Registro("estudo na escola Monte Verde e tenho 9 anos, por que o céu é azul?", "céu", "pergunta"),
    Registro("minha professora Marta mandou a prova oral de frações", "frações", "prova"),
]


class IAFalsa:
    def __init__(self, resposta):
        self.resposta = resposta

    async def completar(self, mensagens):
        if isinstance(self.resposta, Exception):
            raise self.resposta
        return self.resposta if isinstance(self.resposta, str) else json.dumps(self.resposta)


def item(i, pergunta, tema="matemática"):
    return {"i": i, "pergunta": pergunta, "tema": tema}


async def test_fica_so_a_pergunta_reescrita():
    limpas = await Limpador(IAFalsa([
        item(0, "Quanto é 84 dividido por 4?", "divisão"),
        item(1, "Por que o céu é azul?", "céu"),
        item(2, "Prova oral de frações", "frações"),
    ])).limpar(FALAS)
    assert limpas == [
        {"pergunta": "Quanto é 84 dividido por 4?", "tema": "divisão", "tipo": "exercicio", "travou": True},
        {"pergunta": "Por que o céu é azul?", "tema": "céu", "tipo": "pergunta", "travou": False},
        {"pergunta": "Prova oral de frações", "tema": "frações", "tipo": "prova", "travou": False},
    ]


@pytest.mark.parametrize("vazou", [
    "Joana quer saber quanto é 84 dividido por 4?",
    "Quanto é 84 dividido por 4? (aluna da Monte Verde)",
    "Quanto é 84 dividido por 4, de alguém com 9 anos?",
    "A professora Marta pediu 84 dividido por 4",
    "Mande para mae@exemplo.com quanto é 84 dividido por 4",
    "Ligue 11 98765-4321",
])
async def test_o_que_a_ia_deixou_passar_e_descartado_pela_conferencia(vazou):
    assert await Limpador(IAFalsa([item(0, vazou)])).limpar(FALAS) == []


async def test_dado_pessoal_no_tema_tambem_descarta():
    assert await Limpador(IAFalsa([item(0, "Quanto é 84 dividido por 4?", "Joana")])).limpar(FALAS) == []


async def test_pergunta_que_a_ia_mandou_descartar_nao_sai():
    limpas = await Limpador(IAFalsa([{"i": 0, "descartar": True}, item(1, "Por que o céu é azul?")])).limpar(FALAS)
    assert [p["pergunta"] for p in limpas] == ["Por que o céu é azul?"]


def test_pistas_pessoais():
    assert pistas_pessoais("oi, meu nome é joão pedro e quero ajuda") >= {"joão", "pedro"}
    assert "nove" in pistas_pessoais("tenho nove anos")
    assert pistas_pessoais("quanto é 9 vezes 7?") == set()
    assert pistas_pessoais("sou bom em matemática, estudo frações na escola") == set()


# ---- envio


class Servidor:
    def __init__(self, status=201):
        self.pedidos, self.status = [], status

    def __call__(self, pedido: httpx.Request) -> httpx.Response:
        self.pedidos.append(pedido)
        return httpx.Response(self.status, json={})


@pytest.fixture
def servidor():
    return Servidor()


async def rodar(ia, servidor, registros=FALAS):
    return await limpar_e_enviar(
        registros, Limpador(ia), "http://painel", "segredo", "robot-1",
        transporte=httpx.MockTransport(servidor),
    )


@pytest.mark.parametrize("falha", [
    RuntimeError("modelo caiu"), "não consegui", "[{", "{}", "[1, 2]", [{"i": 99, "pergunta": "x", "tema": "y"}],
    [{"i": 0, "tema": "sem pergunta"}], "",
])
async def test_limpeza_que_falha_nao_envia_nada(falha, servidor):
    assert await rodar(IAFalsa(falha), servidor) == 0
    assert servidor.pedidos == []


async def test_limpeza_que_trava_nao_envia_nada(servidor):
    import asyncio

    class Trava:
        async def completar(self, mensagens):
            await asyncio.sleep(5)

    enviados = await limpar_e_enviar(
        FALAS, Limpador(Trava(), limite=0.05), "http://painel", "s", "robot-1",
        transporte=httpx.MockTransport(servidor),
    )
    assert enviados == 0 and servidor.pedidos == []


async def test_so_a_versao_limpa_viaja(servidor):
    assert await rodar(IAFalsa([item(0, "Quanto é 84 dividido por 4?", "divisão")]), servidor) == 1
    (pedido,) = servidor.pedidos
    assert str(pedido.url) == "http://painel/devices/robot-1/resumos"
    assert pedido.headers["authorization"] == "Bearer segredo"
    corpo = pedido.content.decode("utf-8")
    for pessoal in ("Joana", "Prado", "Monte", "Verde", "Marta", "9 anos"):
        assert pessoal not in corpo
    assert set(json.loads(corpo)) == {"perguntas"}


async def test_conversa_sem_pergunta_nao_chama_nada(servidor):
    assert await rodar(IAFalsa(RuntimeError("não era para chamar")), servidor, []) == 0
    assert servidor.pedidos == []


async def test_servidor_fora_do_ar_nao_derruba_o_robo():
    assert await rodar(IAFalsa([item(0, "Quanto é 2 mais 2?")]), Servidor(status=503)) == 0
    assert await enviar([], "http://painel", "s", "robot-1") is False


async def test_na_duvida_a_conferencia_prefere_descartar():
    # "Azul" é parte do nome da escola, então a pergunta sobre o céu azul se perde.
    falas = [Registro("estudo na escola Monte Azul", "", "pergunta")]
    assert await Limpador(IAFalsa([item(0, "Por que o céu é azul?")])).limpar(falas) == []
