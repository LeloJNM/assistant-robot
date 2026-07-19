"""Guarda: a suíte não pode materializar o banco real dentro do repo.

Regressão encontrada ao implementar o 2.3: o SqliteDeviceStore cria o arquivo já
no __init__ (mkdir + CREATE TABLE), diferente do JSONDeviceStore, que só escrevia
no _flush(). Com isso, qualquer teste que suba a app sem patchar
`device_store_path` (test_static.py é o caso: não tem relação com o store)
passava a criar server/data/devices.db no caminho de PRODUÇÃO.

A proteção é o fixture autouse `isolate_device_store` em conftest.py; estes
testes existem para que a proteção não suma em silêncio.
"""
from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.config import settings
from app.main import app

# O default empacotado (server/app/../data/devices.db) — o que o servidor de
# verdade usa quando DEVICE_STORE_PATH não está setado.
PACKAGED_DEFAULT = Path(__file__).resolve().parent.parent / "data" / "devices.db"


def test_device_store_path_is_never_the_packaged_default_during_tests():
    assert Path(settings.device_store_path) != PACKAGED_DEFAULT


def test_starting_the_app_does_not_create_the_production_database():
    """test_static.py sobe a app sem se importar com o store — este é o caminho
    exato pelo qual o banco de produção era criado."""
    existed_before = PACKAGED_DEFAULT.exists()

    with TestClient(app) as c:
        assert c.get("/health").status_code == 200

    assert PACKAGED_DEFAULT.exists() == existed_before
