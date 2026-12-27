"""O robô entra na sala do LiveKit com um token gerado aqui, usando a autenticação de device."""
import jwt
import pytest
from fastapi.testclient import TestClient

from app.auth import create_device_token, create_token
from app.config import settings
from app.main import app

SEGREDO = "segredo-do-livekit-com-32-caracteres!"


@pytest.fixture
def cliente(monkeypatch):
    monkeypatch.setattr(settings, "livekit_url", "ws://192.168.0.7:7880")
    monkeypatch.setattr(settings, "livekit_api_key", "chave")
    monkeypatch.setattr(settings, "livekit_api_secret", SEGREDO)
    with TestClient(app) as c:
        yield c


def pedir(cliente, token, device="robot-1"):
    return cliente.post(f"/devices/{device}/livekit-token", headers={"Authorization": f"Bearer {token}"})


def test_token_vale_so_para_uma_sala_nova(cliente):
    a, b = (pedir(cliente, create_device_token("robot-1")).json() for _ in range(2))
    assert a["server_url"] == "ws://192.168.0.7:7880"
    dados = jwt.decode(a["participant_token"], SEGREDO, algorithms=["HS256"], issuer="chave")
    assert dados["sub"] == "robot-1"
    assert dados["video"] == {
        "roomJoin": True, "room": a["room_name"], "canPublish": True, "canSubscribe": True,
        "canPublishData": False, "canPublishSources": ["microphone"],
    }
    assert 3600 < dados["exp"] - dados["nbf"] <= 3 * 3600  # uma aula, com reconexões
    assert a["room_name"] != b["room_name"]


def test_um_robo_nao_pega_o_token_de_outro(cliente):
    assert pedir(cliente, create_device_token("robot-2")).status_code == 403


def test_admin_nao_entra_no_lugar_do_robo(cliente):
    assert pedir(cliente, create_token("admin", "admin")).status_code == 403


def test_sem_login(cliente):
    assert cliente.post("/devices/robot-1/livekit-token").status_code == 401
    assert pedir(cliente, "lixo").status_code == 401


@pytest.mark.parametrize("campo", ["livekit_url", "livekit_api_key", "livekit_api_secret"])
def test_sem_configuracao_avisa(cliente, monkeypatch, campo):
    monkeypatch.setattr(settings, campo, "")
    assert pedir(cliente, create_device_token("robot-1")).status_code == 503
