"""Helpers compartilhados de teste.

`seed_store` semeia um DeviceStore pela API PÚBLICA do store (register /
update_config), não escrevendo o formato de armazenamento na mão. Antes do 2.3
as fixtures escreviam um devices.json literal, o que acoplava o teste ao formato
em disco — um detalhe do store, não do contrato. Semeando pela ABC, estes testes
continuam válidos se a persistência trocar de novo (Postgres no 2.5).
"""
from __future__ import annotations

import asyncio

import pytest

from app.config import settings
from app.devices.store import SqliteDeviceStore
from app.models import DeviceConfigUpdate


@pytest.fixture(autouse=True)
def isolate_device_store(tmp_path, monkeypatch):
    """Nenhum teste pode abrir o store no caminho REAL de produção.

    O SqliteDeviceStore cria o arquivo já no __init__ (mkdir + CREATE TABLE), ao
    contrário do JSONDeviceStore, que só escrevia no _flush(). Então qualquer
    teste que suba a app sem patchar `device_store_path` — test_static.py, por
    exemplo, que não tem nada a ver com o store — materializa um banco em
    server/data/devices.db dentro do repo. Autouse porque a proteção precisa
    valer para todo teste FUTURO também, não só para os que existem hoje.

    Testes que precisam de um caminho próprio continuam podendo sobrescrever.
    """
    monkeypatch.setattr(settings, "device_store_path", str(tmp_path / "autouse-devices.db"))


@pytest.fixture
def seed_store():
    """Exposto como fixture (e não como função importável) para os testes não
    dependerem de `tests/` ser um pacote."""
    return _seed_store


def _seed_store(db_path, devices: dict[str, dict]) -> None:
    """devices: {device_id: {"secret": str | None, "config": dict}}"""

    async def go():
        store = SqliteDeviceStore(str(db_path))
        try:
            for device_id, entry in devices.items():
                await store.update_config(
                    device_id, DeviceConfigUpdate.model_validate(entry.get("config") or {})
                )
                secret = entry.get("secret")
                if secret is not None:
                    await store.register(device_id, secret)
        finally:
            await store.close()

    asyncio.run(go())
