"""GET /devices reflete o estado 'conectado' por device (Bloco A do design
2026-07-21). O hub é a fonte da verdade — presença de ao menos um WebSocket
registrado = online. Uma conexão WS real (TestClient) alimenta o hub; a rota
REST enriquece `online` no mesmo ponto do `battery`.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.auth import create_device_token
from app.config import settings
from app.main import app

ADMIN_PW = "s3cret-admin"
DEVICE = "robot-abc123"


@pytest.fixture
def client(tmp_path, monkeypatch, seed_store):
    path = tmp_path / "devices.db"
    seed_store(path, {DEVICE: {"secret": "s", "config": {"volume": 55}}})
    monkeypatch.setattr(settings, "device_store_path", str(path))
    monkeypatch.setattr(settings, "admin_password", ADMIN_PW)
    with TestClient(app) as c:
        yield c


def _auth(client) -> dict[str, str]:
    token = client.post("/admin/login", json={"password": ADMIN_PW}).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _device(client):
    resp = client.get("/devices", headers=_auth(client))
    assert resp.status_code == 200
    return resp.json()[0]


def test_device_sem_conexao_esta_offline(client):
    assert _device(client)["online"] is False


def test_device_com_ws_aberta_esta_online(client):
    token = create_device_token(DEVICE)
    with client.websocket_connect(f"/esp32/voice?token={token}"):
        assert _device(client)["online"] is True


def test_device_volta_a_offline_ao_fechar_a_ws(client):
    token = create_device_token(DEVICE)
    with client.websocket_connect(f"/esp32/voice?token={token}"):
        pass
    assert _device(client)["online"] is False
