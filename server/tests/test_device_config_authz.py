"""Autorização mista em GET/PUT /devices/{id}/config (checklist 1.4).

Mesmo estilo de test_admin.py: TestClient, monkeypatch em settings, tokens reais
via create_token/create_device_token. store_file aponta o DeviceStore para um
banco SQLite de tmp_path com DOIS devices, semeado pela API do próprio store
(ver tests/conftest.py), para exercitar o cruzamento entre eles.

Regra sob teste: admin passa em qualquer device; device só no próprio id (403 em
outro); sem token/token inválido/scope desconhecido -> 401.
"""
from __future__ import annotations

import jwt
import pytest
from fastapi.testclient import TestClient

from app.auth import create_device_token, create_token
from app.config import settings
from app.main import app

ADMIN_PW = "s3cret-admin"
DEVICE_A = "robot-abc123"
DEVICE_B = "robot-def456"


@pytest.fixture
def store_file(tmp_path, monkeypatch, seed_store):
    """DeviceStore com dois devices, cada um com secret de pareamento e config."""
    path = tmp_path / "devices.db"
    seed_store(
        path,
        {
            DEVICE_A: {"secret": "secret-a", "config": {"volume": 55, "voice": "marin"}},
            DEVICE_B: {"secret": "secret-b", "config": {"volume": 40, "voice": "marin"}},
        },
    )
    monkeypatch.setattr(settings, "device_store_path", str(path))
    return path


@pytest.fixture
def client(store_file, monkeypatch):
    monkeypatch.setattr(settings, "admin_password", ADMIN_PW)
    with TestClient(app) as c:
        yield c


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


# --- admin: passa em qualquer device -----------------------------------------

def test_get_config_admin_any_device_returns_200(client):
    token = create_token("admin", scope="admin")

    r = client.get(f"/devices/{DEVICE_A}/config", headers=_auth(token))

    assert r.status_code == 200
    assert r.json()["volume"] == 55


def test_put_config_admin_any_device_returns_200(client):
    token = create_token("admin", scope="admin")

    r = client.put(f"/devices/{DEVICE_A}/config", json={"volume": 70}, headers=_auth(token))

    assert r.status_code == 200
    # PUT agora devolve o envelope {config, apply_status} (design 2026-07-21).
    assert r.json()["config"]["volume"] == 70


# --- device: só no próprio id -------------------------------------------------

def test_get_config_device_own_id_returns_200(client):
    token = create_device_token(DEVICE_A)

    r = client.get(f"/devices/{DEVICE_A}/config", headers=_auth(token))

    assert r.status_code == 200
    assert r.json()["volume"] == 55


def test_put_config_device_own_id_returns_200(client):
    # Não regride o auto-config do firmware (device escreve a própria config).
    token = create_device_token(DEVICE_A)

    r = client.put(f"/devices/{DEVICE_A}/config", json={"volume": 33}, headers=_auth(token))

    assert r.status_code == 200
    assert r.json()["config"]["volume"] == 33


def test_get_config_device_other_id_returns_403(client):
    token = create_device_token(DEVICE_B)

    r = client.get(f"/devices/{DEVICE_A}/config", headers=_auth(token))

    assert r.status_code == 403


def test_put_config_device_other_id_returns_403(client):
    token = create_device_token(DEVICE_B)

    r = client.put(f"/devices/{DEVICE_A}/config", json={"volume": 70}, headers=_auth(token))

    assert r.status_code == 403


# --- sem token / token ruim / scope desconhecido -> 401 ----------------------

def test_get_config_without_token_returns_401(client):
    assert client.get(f"/devices/{DEVICE_A}/config").status_code == 401


def test_put_config_without_token_returns_401(client):
    assert client.put(f"/devices/{DEVICE_A}/config", json={"volume": 70}).status_code == 401


def test_config_invalid_token_returns_401(client):
    r = client.get(f"/devices/{DEVICE_A}/config", headers=_auth("garbage.not.a.jwt"))

    assert r.status_code == 401


def test_config_unknown_scope_returns_401(client):
    # verify_token rejeita scope fora de (device,admin) ANTES do guard ver -> 401
    # (divergência documentada da matriz do brief, que pedia 403).
    forged = jwt.encode({"sub": DEVICE_A, "scope": "root"}, settings.jwt_secret, algorithm="HS256")

    r = client.get(f"/devices/{DEVICE_A}/config", headers=_auth(forged))

    assert r.status_code == 401
