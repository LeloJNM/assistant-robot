"""Auth de admin (checklist 1.3): POST /admin/login + GET /devices.

settings é um singleton lido no import; `verify_admin_password` lê
`settings.admin_password` em runtime (mesmo padrão de `_secret_matches` com
`device_shared_secret`), então `monkeypatch.setattr(settings, ...)` é enxergado
pela app. `device_store_path` é lido na lifespan, por isso é patchado antes de
entrar no `with TestClient(app)` (a lifespan recria o store a cada entrada).

Desde o 2.3 o store é SQLite e a fixture semeia pela API do próprio store
(fixture `seed_store` em tests/conftest.py), em vez de escrever um devices.json
literal — o teste passa a depender do contrato, não do formato em disco.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.auth import create_device_token, verify_token
from app.config import settings
from app.main import app

ADMIN_PW = "s3cret-admin"


@pytest.fixture
def store_file(tmp_path, monkeypatch, seed_store):
    """Aponta o DeviceStore para um banco com 1 device (com secret de pareamento)."""
    path = tmp_path / "devices.db"
    seed_store(
        path,
        {
            "robot-abc123": {
                "secret": "device-pairing-secret",
                "config": {"volume": 55, "voice": "marin"},
            }
        },
    )
    monkeypatch.setattr(settings, "device_store_path", str(path))
    return path


@pytest.fixture
def client(store_file, monkeypatch):
    monkeypatch.setattr(settings, "admin_password", ADMIN_PW)
    with TestClient(app) as c:
        yield c


def test_admin_login_correct_password_returns_admin_token(client):
    r = client.post("/admin/login", json={"password": ADMIN_PW})

    assert r.status_code == 200
    body = r.json()
    assert body["token_type"] == "bearer"
    payload = verify_token(body["access_token"])
    assert payload.subject == "admin"
    assert payload.scope == "admin"


def test_admin_login_wrong_password_returns_401(client):
    r = client.post("/admin/login", json={"password": "wrong-password"})

    assert r.status_code == 401


def test_admin_login_empty_admin_password_is_fail_closed(store_file, monkeypatch):
    # admin_password vazio DESABILITA o login: mesmo mandando senha vazia -> 401.
    monkeypatch.setattr(settings, "admin_password", "")
    with TestClient(app) as c:
        assert c.post("/admin/login", json={"password": ""}).status_code == 401
        assert c.post("/admin/login", json={"password": "anything"}).status_code == 401


def test_get_devices_without_token_returns_401(client):
    r = client.get("/devices")

    assert r.status_code == 401


def test_get_devices_with_device_token_returns_403(client):
    token = create_device_token("robot-abc123")

    r = client.get("/devices", headers={"Authorization": f"Bearer {token}"})

    assert r.status_code == 403


def test_get_devices_with_admin_token_lists_devices_without_secret(client):
    token = client.post("/admin/login", json={"password": ADMIN_PW}).json()["access_token"]

    r = client.get("/devices", headers={"Authorization": f"Bearer {token}"})

    assert r.status_code == 200
    devices = r.json()
    assert isinstance(devices, list)
    assert len(devices) == 1
    d = devices[0]
    assert d["device_id"] == "robot-abc123"
    assert d["config"]["volume"] == 55
    # o secret de pareamento NUNCA é serializado, nem no topo nem dentro de config.
    assert "secret" not in d
    assert "secret" not in d["config"]
