"""GET /devices expõe a telemetria de bateria (checklist 2.4).

O store de telemetria vive em app.state e é populado pela WS; aqui ele é
alimentado direto para testar só o contrato da rota. `time.monotonic()` é o
mesmo relógio que a rota usa, então gravar com `now=time.monotonic()` produz
uma leitura fresca sem depender de sleep.
"""
from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.devices.telemetry import TELEMETRY_STALE_SECONDS
from app.main import app

ADMIN_PW = "s3cret-admin"


@pytest.fixture
def client(tmp_path, monkeypatch, seed_store):
    path = tmp_path / "devices.db"
    seed_store(path, {"robot-abc123": {"secret": "s", "config": {"volume": 55}}})
    monkeypatch.setattr(settings, "device_store_path", str(path))
    monkeypatch.setattr(settings, "admin_password", ADMIN_PW)
    with TestClient(app) as c:
        yield c


def _auth(client) -> dict[str, str]:
    token = client.post("/admin/login", json={"password": ADMIN_PW}).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _first_device(client):
    resp = client.get("/devices", headers=_auth(client))
    assert resp.status_code == 200
    return resp.json()[0]


def test_device_sem_telemetria_tem_battery_null(client):
    assert _first_device(client)["battery"] is None


def test_device_com_leitura_fresca_expoe_tensao(client):
    app.state.telemetry.record_battery("robot-abc123", 3.92, now=time.monotonic())

    battery = _first_device(client)["battery"]

    assert battery is not None
    assert battery["volts"] == pytest.approx(3.92)
    assert battery["is_low"] is False


def test_tensao_baixa_marca_is_low(client):
    app.state.telemetry.record_battery("robot-abc123", 3.30, now=time.monotonic())

    assert _first_device(client)["battery"]["is_low"] is True


def test_leitura_obsoleta_volta_a_null(client):
    """Robô desligado há muito tempo não pode exibir bateria saudável."""
    stale = time.monotonic() - TELEMETRY_STALE_SECONDS - 10
    app.state.telemetry.record_battery("robot-abc123", 4.10, now=stale)

    assert _first_device(client)["battery"] is None


def test_telemetria_de_outro_device_nao_vaza(client):
    app.state.telemetry.record_battery("robot-outro", 4.10, now=time.monotonic())

    assert _first_device(client)["battery"] is None
