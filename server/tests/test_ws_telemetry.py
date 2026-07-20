"""Ingestão de telemetria pela WS /esp32/voice (checklist 2.4).

Primeiro teste de WebSocket do repo. Antes do 2.4 o device era MUDO: só subia
o WAV binário, e `ws/voice.py` descartava todo frame de texto. Estes testes
fixam o contrato da primeira mensagem device→servidor.

O frame é enviado e a conexão é fechada dentro do `with`; ao sair do bloco o
servidor já consumiu a fila de mensagens, então a asserção depois do bloco vê o
efeito. Não há sleep nem polling.
"""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from app.auth import create_device_token
from app.config import settings
from app.main import app

DEVICE = "robot-abc123"


@pytest.fixture
def client(tmp_path, monkeypatch, seed_store):
    path = tmp_path / "devices.db"
    seed_store(path, {DEVICE: {"secret": "s", "config": {}}})
    monkeypatch.setattr(settings, "device_store_path", str(path))
    with TestClient(app) as c:
        yield c


def _send(client, payload: str) -> None:
    token = create_device_token(DEVICE)
    with client.websocket_connect(f"/esp32/voice?token={token}") as ws:
        ws.send_text(payload)


def _battery():
    """Lê o dict interno de propósito: aqui o que importa é "gravou ou não",
    sem envolver a janela de obsolescência (coberta em test_devices_battery)."""
    return app.state.telemetry._battery.get(DEVICE)


def test_telemetria_valida_e_registrada(client):
    _send(client, json.dumps({"type": "telemetry", "battery_volts": 3.92}))

    entry = _battery()
    assert entry is not None
    assert entry[0] == pytest.approx(3.92)


def test_frame_de_texto_invalido_nao_registra_nada(client):
    _send(client, "isto não é json")

    assert _battery() is None


def test_tensao_fora_de_faixa_nao_registra(client):
    _send(client, json.dumps({"type": "telemetry", "battery_volts": 99.0}))

    assert _battery() is None


def test_tipo_desconhecido_nao_registra(client):
    _send(client, json.dumps({"type": "outra-coisa", "battery_volts": 3.92}))

    assert _battery() is None


def test_ws_sobrevive_a_lixo_e_segue_aceitando_telemetria(client):
    """Regressão do risco real: um frame ruim não pode derrubar a conexão de voz."""
    token = create_device_token(DEVICE)
    with client.websocket_connect(f"/esp32/voice?token={token}") as ws:
        ws.send_text("{{{ lixo")
        ws.send_text(json.dumps({"type": "telemetry", "battery_volts": 4.05}))

    entry = _battery()
    assert entry is not None
    assert entry[0] == pytest.approx(4.05)
