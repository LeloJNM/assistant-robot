"""Migração one-shot do devices.json legado para o SqliteDeviceStore (2.3).

O script vive em server/scripts/ (convenção do repo: ws_voice_test_client.py,
gen_pwa_icons.py) mas exporta `migrate()` importável, para o teste exercitar a
migração de verdade em vez de um subprocesso.

A fixture espelha a forma do data/devices.json real: 5 devices, todos com
secret, e só um com config não-vazia.
"""
from __future__ import annotations

import asyncio
import json

import pytest

from app.config import settings
from app.devices.store import SqliteDeviceStore
from app.models import DeviceConfig

from scripts.migrate_devices_json_to_sqlite import migrate

LEGACY = {
    "robot-f61b44": {"secret": "segredo-compartilhado-antigo", "config": {}},
    "timing-test-1": {"secret": "segredo-compartilhado-antigo", "config": {}},
    "test-ws-client": {"secret": "segredo-compartilhado-novo", "config": {}},
    "robot-sem-secret": {"secret": None, "config": {}},
    "robot-382685": {
        "secret": "segredo-compartilhado-novo",
        "config": {
            "volume": 71,
            "voice": "echo",
            "persona": "Persona do professor",
            "moderation_level": "adult",
            "vad": {"silence_ms": 1500, "threshold": 500},
        },
    },
}


@pytest.fixture
def legacy_json(tmp_path):
    path = tmp_path / "devices.json"
    path.write_text(json.dumps(LEGACY, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def test_migrate_copies_every_device_with_its_secret(legacy_json, tmp_path):
    db = tmp_path / "devices.db"

    count = migrate(legacy_json, db)

    async def go():
        s = SqliteDeviceStore(str(db))
        try:
            return {d.device_id: await s.get_secret(d.device_id) for d in await s.list_devices()}
        finally:
            await s.close()

    secrets = asyncio.run(go())
    assert count == 5
    assert secrets == {
        "robot-f61b44": "segredo-compartilhado-antigo",
        "timing-test-1": "segredo-compartilhado-antigo",
        "test-ws-client": "segredo-compartilhado-novo",
        "robot-sem-secret": None,
        "robot-382685": "segredo-compartilhado-novo",
    }


def test_migrate_preserves_a_non_empty_config(legacy_json, tmp_path):
    db = tmp_path / "devices.db"

    migrate(legacy_json, db)

    async def go():
        s = SqliteDeviceStore(str(db))
        try:
            return await s.get_config("robot-382685")
        finally:
            await s.close()

    cfg = asyncio.run(go())
    assert cfg.volume == 71
    assert cfg.voice == "echo"
    assert cfg.persona == "Persona do professor"
    assert cfg.moderation_level == "adult"
    assert cfg.vad.silence_ms == 1500


def test_migrate_gives_defaults_to_devices_with_empty_config(legacy_json, tmp_path):
    db = tmp_path / "devices.db"

    migrate(legacy_json, db)

    async def go():
        s = SqliteDeviceStore(str(db))
        try:
            return await s.get_config("robot-f61b44")
        finally:
            await s.close()

    assert asyncio.run(go()) == DeviceConfig()


def test_migrate_does_not_freeze_todays_defaults_into_empty_configs(
    legacy_json, tmp_path, monkeypatch
):
    """`"config": {}` no JSON significa "nada configurado, sirva os defaults do
    servidor NA LEITURA" — não "os defaults de hoje, congelados".

    Materializar na migração pinaria esses devices no valor vigente no dia da
    migração, e um DEFAULT_VOLUME novo no .env deixaria de alcançá-los em
    silêncio. Um device que o admin nunca configurou tem que continuar seguindo
    o default do servidor depois da migração.
    """
    db = tmp_path / "devices.db"
    migrate(legacy_json, db)

    monkeypatch.setattr(settings, "default_volume", 33)

    async def go():
        s = SqliteDeviceStore(str(db))
        try:
            return await s.get_config("robot-f61b44"), await s.get_config("robot-382685")
        finally:
            await s.close()

    nunca_configurado, configurado = asyncio.run(go())
    assert nunca_configurado.volume == 33  # segue o default novo
    assert configurado.volume == 71  # config explícita não se mexe


def test_migrate_leaves_the_source_json_untouched(legacy_json, tmp_path):
    """A origem é entrada somente-leitura — o data/devices.json real precisa
    sobreviver byte-idêntico à migração."""
    before = legacy_json.read_bytes()

    migrate(legacy_json, tmp_path / "devices.db")

    assert legacy_json.read_bytes() == before


def test_migrate_is_idempotent(legacy_json, tmp_path):
    """Rodar duas vezes não duplica nem falha — device_id é PRIMARY KEY."""
    db = tmp_path / "devices.db"

    migrate(legacy_json, db)
    count = migrate(legacy_json, db)

    async def go():
        s = SqliteDeviceStore(str(db))
        try:
            return await s.list_devices()
        finally:
            await s.close()

    assert count == 5
    assert len(asyncio.run(go())) == 5
