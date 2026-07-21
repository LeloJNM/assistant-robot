"""ACK 'aplicado no robô' ponta-a-ponta no servidor (Bloco B, design 2026-07-21).

Duas camadas:
  - dispatch dos frames de texto do device por `type` (_dispatch_device_text):
    telemetry → bateria, config_ack → resolve a espera, lixo → ignorado;
  - o novo comportamento do PUT (applied / offline / no_ack) via TestClient.

Para o caso 'applied' o device precisa LER o push e responder o ACK ENQUANTO o
PUT está bloqueado no await — isso exige uma thread de fundo dirigindo o
lado-device da WS, já que o PUT do TestClient bloqueia a thread do teste. O
timeout é sempre CURTO e injetado; nunca 5 s reais.
"""
from __future__ import annotations

import asyncio
import json
import threading
import types

import pytest
from fastapi.testclient import TestClient

from app.auth import create_device_token, create_token
from app.config import settings
from app.devices.telemetry import TelemetryStore
from app.main import app
from app.ws.voice import _dispatch_device_text, waiter

ADMIN_PW = "s3cret-admin"
DEVICE = "robot-abc123"


# --- Camada 1: dispatch por type (unidade, asyncio.run) ----------------------

def test_dispatch_config_ack_resolve_o_waiter():
    """Um frame config_ack com o rev pendente resolve o Future como 'applied'."""
    async def go():
        rev = waiter.next_rev("robot-dispatch")

        async def send_ack():
            await asyncio.sleep(0)  # deixa o wait registrar o Future primeiro
            _dispatch_device_text(
                None, "robot-dispatch",
                json.dumps({"type": "config_ack", "rev": rev}),
            )

        result, _ = await asyncio.gather(
            waiter.wait("robot-dispatch", rev, timeout=1.0), send_ack()
        )
        return result

    assert asyncio.run(go()) == "applied"


def test_dispatch_config_ack_sem_rev_nao_correlaciona():
    """ACK sem rev (compat firmware antigo) não resolve nada → 'no_ack'."""
    async def go():
        rev = waiter.next_rev("robot-norev")

        async def send_ack():
            await asyncio.sleep(0)
            _dispatch_device_text(
                None, "robot-norev", json.dumps({"type": "config_ack"})
            )

        result, _ = await asyncio.gather(
            waiter.wait("robot-norev", rev, timeout=0.05), send_ack()
        )
        return result

    assert asyncio.run(go()) == "no_ack"


def test_dispatch_telemetria_ainda_grava_bateria():
    """Regressão: o dispatch por type não pode quebrar a rota de telemetria (2.4)."""
    fake_app = types.SimpleNamespace(state=types.SimpleNamespace(telemetry=TelemetryStore()))
    _dispatch_device_text(
        fake_app, "robot-bat", json.dumps({"type": "telemetry", "battery_volts": 3.9})
    )
    assert fake_app.state.telemetry._battery.get("robot-bat") is not None


def test_dispatch_lixo_e_ignorado_sem_levantar():
    fake_app = types.SimpleNamespace(state=types.SimpleNamespace(telemetry=TelemetryStore()))
    _dispatch_device_text(fake_app, "robot-x", "{{{ não é json")
    _dispatch_device_text(fake_app, "robot-x", json.dumps({"type": "outra-coisa"}))
    _dispatch_device_text(fake_app, "robot-x", json.dumps(["não", "é", "dict"]))
    assert fake_app.state.telemetry._battery.get("robot-x") is None


# --- Camada 2: comportamento do PUT (TestClient) -----------------------------

@pytest.fixture
def client(tmp_path, monkeypatch, seed_store):
    path = tmp_path / "devices.db"
    seed_store(path, {DEVICE: {"secret": "s", "config": {"volume": 55}}})
    monkeypatch.setattr(settings, "device_store_path", str(path))
    monkeypatch.setattr(settings, "admin_password", ADMIN_PW)
    monkeypatch.setattr(settings, "config_ack_timeout_secs", 0.3)
    with TestClient(app) as c:
        yield c


def _admin_auth() -> dict[str, str]:
    return {"Authorization": f"Bearer {create_token('admin', scope='admin')}"}


def test_put_offline_retorna_offline_imediato(client):
    """Device não conectado → 'offline' na hora, sem esperar nem gerar rev."""
    r = client.put(f"/devices/{DEVICE}/config", json={"volume": 42}, headers=_admin_auth())
    assert r.status_code == 200
    body = r.json()
    assert body["apply_status"] == "offline"
    assert body["config"]["volume"] == 42


def test_put_online_sem_resposta_retorna_no_ack(client):
    """Device conectado que não responde config_ack → 'no_ack' após o timeout
    curto injetado (0.3 s na fixture), não 5 s reais."""
    token = create_device_token(DEVICE)
    with client.websocket_connect(f"/esp32/voice?token={token}"):
        r = client.put(
            f"/devices/{DEVICE}/config", json={"volume": 43}, headers=_admin_auth()
        )
    assert r.status_code == 200
    body = r.json()
    assert body["apply_status"] == "no_ack"
    assert body["config"]["volume"] == 43


def test_put_online_com_ack_retorna_applied(client):
    """Device que responde config_ack com o rev do push → 'applied'.

    Uma thread de fundo faz o lado-device: recebe o push (lê o rev) e devolve o
    config_ack ENQUANTO o PUT (thread do teste) está bloqueado no await.
    """
    token = create_device_token(DEVICE)
    with client.websocket_connect(f"/esp32/voice?token={token}") as ws:
        def device_side():
            push = ws.receive_json()          # {"type":"config","rev":N,...}
            assert push["type"] == "config"
            ws.send_text(json.dumps({"type": "config_ack", "rev": push["rev"]}))

        t = threading.Thread(target=device_side)
        t.start()
        r = client.put(
            f"/devices/{DEVICE}/config", json={"volume": 44}, headers=_admin_auth()
        )
        t.join(timeout=2.0)

    assert r.status_code == 200
    body = r.json()
    assert body["apply_status"] == "applied"
    assert body["config"]["volume"] == 44
