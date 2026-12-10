"""Validação dos campos de motor de voz no PUT /devices/{id}/config (2.6).

O device escolhe o motor (`voice_engine`) e, quando realtime, o modelo
(`realtime_model`), pelo app. Valor válido persiste; valor fora da allowlist
devolve 422 — no mesmo espírito do `get_engine`/boot, que derruba a subida em
vez de cair em default silencioso. Mesmo setup do test_device_config_authz.py.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.auth import create_token
from app.config import settings
from app.main import app

ADMIN_PW = "s3cret-admin"
DEVICE = "robot-abc123"


@pytest.fixture
def store_file(tmp_path, monkeypatch, seed_store):
    path = tmp_path / "devices.db"
    seed_store(
        path,
        {DEVICE: {"secret": "secret-a", "config": {"volume": 55, "voice": "marin"}}},
    )
    monkeypatch.setattr(settings, "device_store_path", str(path))
    return path


@pytest.fixture
def client(store_file, monkeypatch):
    monkeypatch.setattr(settings, "admin_password", ADMIN_PW)
    with TestClient(app) as c:
        yield c


def _auth() -> dict[str, str]:
    return {"Authorization": f"Bearer {create_token('admin', scope='admin')}"}


# --- default de fábrica ------------------------------------------------------

def test_config_traz_voice_engine_e_realtime_model_default(client):
    r = client.get(f"/devices/{DEVICE}/config", headers=_auth())
    assert r.status_code == 200
    body = r.json()
    assert body["voice_engine"] == settings.voice_engine
    assert body["realtime_model"] == settings.realtime_model


# --- valores válidos persistem ------------------------------------------------

def test_put_voice_engine_realtime_persiste(client):
    r = client.put(
        f"/devices/{DEVICE}/config",
        json={"voice_engine": "realtime"},
        headers=_auth(),
    )
    assert r.status_code == 200
    # PUT agora devolve o envelope {config, apply_status} (design 2026-07-21).
    assert r.json()["config"]["voice_engine"] == "realtime"


def test_put_realtime_model_valido_persiste(client):
    r = client.put(
        f"/devices/{DEVICE}/config",
        json={"realtime_model": "gpt-realtime-2.1"},
        headers=_auth(),
    )
    assert r.status_code == 200
    assert r.json()["config"]["realtime_model"] == "gpt-realtime-2.1"


# --- valores inválidos → 422 --------------------------------------------------

def test_put_voice_engine_invalido_retorna_422(client):
    r = client.put(
        f"/devices/{DEVICE}/config",
        json={"voice_engine": "quantico"},
        headers=_auth(),
    )
    assert r.status_code == 422


def test_put_realtime_model_invalido_retorna_422(client):
    r = client.put(
        f"/devices/{DEVICE}/config",
        json={"realtime_model": "gpt-5-turbo-fake"},
        headers=_auth(),
    )
    assert r.status_code == 422


# --- engine local (item 2.7) ---------------------------------------------------

def test_put_voice_engine_local_persiste(client):
    r = client.put(
        f"/devices/{DEVICE}/config",
        json={"voice_engine": "local", "voice": "pf_dora"},
        headers=_auth(),
    )
    assert r.status_code == 200
    body = client.get(f"/devices/{DEVICE}/config", headers=_auth()).json()
    assert body["voice_engine"] == "local"
    assert body["voice"] == "pf_dora"
