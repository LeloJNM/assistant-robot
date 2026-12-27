import sqlite3

import pytest
from fastapi.testclient import TestClient

from app.auth import create_device_token, create_token
from app.config import settings
from app.main import app

AGENTE = "segredo-do-agente"
P = {"pergunta": "Quanto é 7 vezes 8?", "tema": "multiplicação", "tipo": "exercicio", "travou": True}


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def cliente(tmp_path, monkeypatch, seed_store):
    caminho = tmp_path / "devices.db"
    seed_store(caminho, {"robot-1": {"secret": "x"}})
    monkeypatch.setattr(settings, "device_store_path", str(caminho))
    monkeypatch.setattr(settings, "agent_secret", AGENTE)
    with TestClient(app) as c:
        c.admin = bearer(create_token("admin", "admin"))
        c.caminho = caminho
        yield c


def test_do_envio_do_agente_ate_a_tela(cliente):
    r = cliente.post("/devices/robot-1/resumos", json={"perguntas": [P]}, headers=bearer(AGENTE))
    assert r.status_code == 201 and r.json() == {"guardadas": 1}
    r = cliente.get("/devices/robot-1/resumo?dias=7", headers=cliente.admin)
    assert r.status_code == 200
    assert r.json()["perguntas"] == [
        {"pergunta": "Quanto é 7 vezes 8?", "tema": "multiplicação", "vezes": 1, "travou": 1}]
    r = cliente.delete("/devices/robot-1/resumos", headers=cliente.admin)
    assert r.json() == {"apagadas": 1}
    assert cliente.get("/devices/robot-1/resumo", headers=cliente.admin).json()["total"] == 0


@pytest.mark.parametrize("extra", [{"transcricao": "fala inteira"}, {"audio": "UklGRg=="}, {"nome": "Joana"}])
def test_recusa_qualquer_campo_alem_do_combinado(cliente, extra):
    r = cliente.post("/devices/robot-1/resumos", json={"perguntas": [P | extra]}, headers=bearer(AGENTE))
    assert r.status_code == 422
    r = cliente.post("/devices/robot-1/resumos", json={"perguntas": [P]} | extra, headers=bearer(AGENTE))
    assert r.status_code == 422
    con = sqlite3.connect(cliente.caminho)
    assert con.execute("SELECT count(*) FROM resumos").fetchone()[0] == 0
    con.close()


@pytest.mark.parametrize("p", [
    P | {"pergunta": "x" * 201}, P | {"tema": "x" * 41}, P | {"tipo": "fala"}, P | {"pergunta": ""},
])
def test_recusa_fora_do_formato(cliente, p):
    assert cliente.post("/devices/robot-1/resumos", json={"perguntas": [p]}, headers=bearer(AGENTE)).status_code == 422


def test_so_o_agente_envia(cliente):
    for token in ("errado", create_device_token("robot-1"), create_token("admin", "admin")):
        r = cliente.post("/devices/robot-1/resumos", json={"perguntas": [P]}, headers=bearer(token))
        assert r.status_code == 401


def test_sem_segredo_configurado_ninguem_envia(cliente, monkeypatch):
    monkeypatch.setattr(settings, "agent_secret", "")
    r = cliente.post("/devices/robot-1/resumos", json={"perguntas": [P]}, headers={"Authorization": "Bearer "})
    assert r.status_code in (401, 403)
    assert cliente.post("/devices/robot-1/resumos", json={"perguntas": [P]}, headers=bearer("x")).status_code == 401


def test_robo_desconhecido(cliente):
    r = cliente.post("/devices/nao-existe/resumos", json={"perguntas": [P]}, headers=bearer(AGENTE))
    assert r.status_code == 404


def test_so_o_admin_ve_e_apaga(cliente):
    device = bearer(create_device_token("robot-1"))
    assert cliente.get("/devices/robot-1/resumo", headers=device).status_code == 403
    assert cliente.delete("/devices/robot-1/resumos", headers=device).status_code == 403


def test_periodo_so_7_ou_30(cliente):
    assert cliente.get("/devices/robot-1/resumo?dias=365", headers=cliente.admin).status_code == 422
