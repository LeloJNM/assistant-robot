"""Do agente até o arquivo do banco: nome, idade e escola ficam pelo caminho.

Usa o código real do agente (robot_livekit/agent/tutor) contra o servidor real, sem rede.
Só a resposta da IA que reescreve as perguntas é simulada.
"""
import json
import sys
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.auth import create_token
from app.config import settings
from app.main import app

AGENTE = Path(__file__).parents[3] / "robot_livekit" / "agent"
PESSOAIS = ["joana", "prado", "monte", "verde", "nove anos", "9 anos"]
PERGUNTAS = [
    "me chamo Joana Prado e tenho nove anos, quanto é 84 dividido por 4?",
    "estudo na escola Monte Verde, por que o céu é azul?",
]


@pytest.fixture
def agente(monkeypatch):
    monkeypatch.syspath_prepend(str(AGENTE))
    monkeypatch.setitem(sys.modules, "httpx2", httpx)  # o nome da mesma biblioteca no venv do agente
    from tutor import professor, resumo

    return resumo, [professor.Registro(p, "", "pergunta") for p in PERGUNTAS]


class IA:
    def __init__(self, resposta):
        self.resposta = resposta

    async def completar(self, mensagens):
        if isinstance(self.resposta, Exception):
            raise self.resposta
        return json.dumps(self.resposta)


LIMPAS = [
    {"i": 0, "pergunta": "Quanto é 84 dividido por 4?", "tema": "divisão"},
    {"i": 1, "pergunta": "Por que o céu é azul?", "tema": "céu"},
]
ESQUECEU = [
    {"i": 0, "pergunta": "Joana, de nove anos, quer saber quanto é 84 dividido por 4", "tema": "divisão"},
    {"i": 1, "pergunta": "Aluno da Monte Verde pergunta por que o céu é azul", "tema": "céu"},
]


@pytest.mark.parametrize("resposta,no_painel", [
    (LIMPAS, 2),
    ([LIMPAS[0], {"i": 1, "descartar": True}], 1),
    (ESQUECEU, 0),
    (RuntimeError("modelo fora do ar"), 0),
    ({"erro": "não sei"}, 0),
])
def test_dados_pessoais_nao_chegam_ao_servidor_nem_ao_banco(
    agente, tmp_path, monkeypatch, seed_store, resposta, no_painel
):
    resumo, registros = agente
    banco = tmp_path / "painel.db"
    seed_store(banco, {"robot-1": {"secret": "x"}})
    monkeypatch.setattr(settings, "device_store_path", str(banco))
    monkeypatch.setattr(settings, "agent_secret", "segredo")
    chegou = []

    class Escuta(httpx.ASGITransport):
        async def handle_async_request(self, pedido):
            chegou.append(pedido.content)
            return await super().handle_async_request(pedido)

    with TestClient(app) as c:
        enviadas = c.portal.call(
            lambda: resumo.limpar_e_enviar(
                registros, resumo.Limpador(IA(resposta)), "http://painel", "segredo", "robot-1",
                transporte=Escuta(app=app),
            )
        )
        admin = {"Authorization": f"Bearer {create_token('admin', 'admin')}"}
        tela = c.get("/devices/robot-1/resumo?dias=30", headers=admin).json()
        arquivos = [a.read_bytes() for a in tmp_path.glob("painel.db*") if a.suffix != ".db-shm"]

    assert enviadas == tela["total"] == no_painel
    assert bool(chegou) == bool(no_painel)
    for conteudo in [*chegou, *arquivos, json.dumps(tela, ensure_ascii=False).encode()]:
        texto = conteudo.decode("utf-8", "ignore").lower()
        assert [p for p in PESSOAIS if p in texto] == []
