"""DeviceStore de produção em SQLite (checklist 2.3).

Segue o padrão de teste async do repo: `asyncio.run` por teste, sem
pytest-asyncio (mesma justificativa de tests/pipeline/test_orchestrator_moderation.py
— evita uma dependência a mais para um punhado de testes).

O contrato exercitado é a ABC `DeviceStore` (get_secret, register, get_config,
update_config, list_devices), não detalhes do SQLite.
"""
from __future__ import annotations

import asyncio

import pytest

from app.devices.store import SqliteDeviceStore
from app.models import DeviceConfig, DeviceConfigUpdate


@pytest.fixture
def db_path(tmp_path):
    return str(tmp_path / "devices.db")


@pytest.fixture
def store(db_path):
    s = SqliteDeviceStore(db_path)
    yield s
    asyncio.run(s.close())


# --- get_secret / register ------------------------------------------------


def test_get_secret_unknown_device_returns_none(store):
    assert asyncio.run(store.get_secret("robot-nao-existe")) is None


def test_register_then_get_secret_returns_the_secret(store):
    async def go():
        await store.register("robot-abc", "segredo-de-pareamento")
        return await store.get_secret("robot-abc")

    assert asyncio.run(go()) == "segredo-de-pareamento"


def test_register_again_replaces_the_secret(store):
    """Re-cadastro sobrescreve — a docstring da ABC diz "cadastra (ou re-cadastra)"."""

    async def go():
        await store.register("robot-abc", "segredo-velho")
        await store.register("robot-abc", "segredo-novo")
        return await store.get_secret("robot-abc")

    assert asyncio.run(go()) == "segredo-novo"


def test_register_preserves_existing_config(store):
    """Re-parear um device não pode apagar a config dele."""

    async def go():
        await store.update_config("robot-abc", DeviceConfigUpdate(volume=42))
        await store.register("robot-abc", "segredo")
        return await store.get_config("robot-abc")

    assert asyncio.run(go()).volume == 42


# --- get_config -----------------------------------------------------------


def test_get_config_unknown_device_returns_defaults(store):
    cfg = asyncio.run(store.get_config("robot-nunca-visto"))

    assert cfg == DeviceConfig()


def test_get_config_of_registered_but_unconfigured_device_returns_defaults(store):
    async def go():
        await store.register("robot-abc", "segredo")
        return await store.get_config("robot-abc")

    assert asyncio.run(go()) == DeviceConfig()


# --- update_config --------------------------------------------------------


def test_update_config_returns_merged_and_persists(store):
    async def go():
        returned = await store.update_config("robot-abc", DeviceConfigUpdate(volume=33))
        fetched = await store.get_config("robot-abc")
        return returned, fetched

    returned, fetched = asyncio.run(go())
    assert returned.volume == 33
    assert fetched == returned


def test_partial_update_does_not_erase_absent_fields(store):
    """O invariante que 1.6/1.7 validaram ao vivo: PUT parcial preserva
    persona/vad, que a PWA não envia."""

    async def go():
        await store.update_config(
            "robot-abc",
            DeviceConfigUpdate(persona="Persona customizada do professor"),
        )
        # Update seguinte NÃO menciona persona nem vad.
        return await store.update_config(
            "robot-abc", DeviceConfigUpdate(volume=55, voice="ash")
        )

    cfg = asyncio.run(go())
    assert cfg.volume == 55
    assert cfg.voice == "ash"
    assert cfg.persona == "Persona customizada do professor"  # preservado
    assert cfg.vad == DeviceConfig().vad  # preservado


def test_update_config_creates_device_that_was_never_registered(store):
    """Semântica de hoje: update_config num id desconhecido cria a entrada
    (secret None), em vez de falhar."""

    async def go():
        await store.update_config("robot-novo", DeviceConfigUpdate(volume=12))
        return await store.get_config("robot-novo"), await store.get_secret("robot-novo")

    cfg, secret = asyncio.run(go())
    assert cfg.volume == 12
    assert secret is None


# --- list_devices ---------------------------------------------------------


def test_list_devices_empty_store_returns_empty_list(store):
    assert asyncio.run(store.list_devices()) == []


def test_list_devices_returns_all_registered_devices(store):
    async def go():
        await store.register("robot-aaa", "s1")
        await store.register("robot-bbb", "s2")
        await store.update_config("robot-bbb", DeviceConfigUpdate(volume=77))
        return await store.list_devices()

    devices = asyncio.run(go())
    by_id = {d.device_id: d for d in devices}
    assert set(by_id) == {"robot-aaa", "robot-bbb"}
    assert by_id["robot-bbb"].config.volume == 77
    assert by_id["robot-aaa"].config == DeviceConfig()


def test_list_devices_never_leaks_the_pairing_secret(store):
    """DeviceSummary não tem o campo `secret` — a não-exposição é por
    construção (1.3). Este teste confere no payload SERIALIZADO, que é o que
    chega no cliente, para pegar qualquer regressão que reintroduza o campo."""

    async def go():
        await store.register("robot-aaa", "SEGREDO-SUPER-SECRETO")
        return await store.list_devices()

    devices = asyncio.run(go())
    payload = [d.model_dump() for d in devices]

    assert "SEGREDO-SUPER-SECRETO" not in str(payload)
    assert all("secret" not in d for d in payload)


# --- concorrência ---------------------------------------------------------


def test_concurrent_partial_updates_do_not_lose_any_field(store):
    """Read-modify-write ingênuo (SELECT, merge e UPDATE soltos) perde updates
    sob asyncio.gather: cada corrotina lê o mesmo estado e a última escrita
    sobrescreve as outras. Cada update aqui toca um campo DIFERENTE, então um
    update perdido aparece como um campo com o valor default."""

    async def go():
        await asyncio.gather(
            store.update_config("robot-abc", DeviceConfigUpdate(volume=11)),
            store.update_config("robot-abc", DeviceConfigUpdate(voice="ash")),
            store.update_config("robot-abc", DeviceConfigUpdate(persona="p-concorrente")),
            store.update_config("robot-abc", DeviceConfigUpdate(moderation_level="teen")),
        )
        return await store.get_config("robot-abc")

    cfg = asyncio.run(go())
    assert cfg.volume == 11
    assert cfg.voice == "ash"
    assert cfg.persona == "p-concorrente"
    assert cfg.moderation_level == "teen"


def test_concurrent_writes_across_devices_do_not_corrupt_the_store(store):
    async def go():
        await asyncio.gather(
            *[store.register(f"robot-{i:03d}", f"secret-{i}") for i in range(25)],
            *[
                store.update_config(f"robot-{i:03d}", DeviceConfigUpdate(volume=i))
                for i in range(25)
            ],
        )
        return await store.list_devices()

    devices = asyncio.run(go())
    assert len(devices) == 25
    by_id = {d.device_id: d.config.volume for d in devices}
    assert by_id == {f"robot-{i:03d}": i for i in range(25)}


# --- persistência real ----------------------------------------------------


def test_data_survives_closing_and_reopening_the_store(db_path):
    """O ponto do item 2.3: persistência de produção. Espelha o reinício de
    servidor da verificação manual."""

    async def write():
        s = SqliteDeviceStore(db_path)
        await s.register("robot-abc", "segredo")
        await s.update_config("robot-abc", DeviceConfigUpdate(volume=64, voice="echo"))
        await s.close()

    async def read_back():
        s = SqliteDeviceStore(db_path)
        try:
            return await s.get_secret("robot-abc"), await s.get_config("robot-abc")
        finally:
            await s.close()

    asyncio.run(write())
    secret, cfg = asyncio.run(read_back())

    assert secret == "segredo"
    assert cfg.volume == 64
    assert cfg.voice == "echo"
