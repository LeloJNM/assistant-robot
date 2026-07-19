"""Persistência da config por device.

Abstração `DeviceStore` (trocável) com a implementação de produção em SQLite
(checklist 2.3). O resto do servidor só depende de `DeviceStore`, mantendo a
migração local→nuvem barata: um `PostgresDeviceStore` para o 2.5 (multi-tenant)
é só implementar os mesmos 5 métodos.

Registro de device = { "secret": <segredo de pareamento ou None>, "config": DeviceConfig }.
"""
from __future__ import annotations

import abc
import asyncio
import json
import sqlite3
from pathlib import Path

from ..models import DeviceConfig, DeviceConfigUpdate, DeviceSummary


class DeviceStore(abc.ABC):
    @abc.abstractmethod
    async def get_secret(self, device_id: str) -> str | None:
        """Segredo de pareamento cadastrado para o device, ou None se desconhecido."""

    @abc.abstractmethod
    async def register(self, device_id: str, secret: str) -> None:
        """Cadastra (ou re-cadastra) um device com seu segredo de pareamento."""

    @abc.abstractmethod
    async def get_config(self, device_id: str) -> DeviceConfig:
        """Config do device (defaults se nunca configurado)."""

    @abc.abstractmethod
    async def update_config(self, device_id: str, update: DeviceConfigUpdate) -> DeviceConfig:
        """Aplica um update parcial e retorna a config resultante."""

    @abc.abstractmethod
    async def list_devices(self) -> list[DeviceSummary]:
        """Todos os devices cadastrados (device_id + config), sem o secret."""


# `config` é um blob JSON, não colunas explodidas: DeviceConfig (Pydantic) segue
# sendo a fonte única da verdade da forma da config, então acrescentar um campo
# lá não exige ALTER TABLE. Nada consulta esses campos — o único padrão de
# acesso é por device_id. `secret` é anulável de propósito: NULL = device
# conhecido e ainda não pareado (mesma semântica do store JSON anterior).
_SCHEMA = """
CREATE TABLE IF NOT EXISTS devices (
    device_id TEXT PRIMARY KEY,
    secret    TEXT,
    config    TEXT NOT NULL DEFAULT '{}'
)
"""

_SCHEMA_VERSION = 1


class SqliteDeviceStore(DeviceStore):
    """Store em SQLite — a implementação de produção (checklist 2.3).

    Usa só a stdlib (`sqlite3` + `asyncio.to_thread`): nenhuma dependência nova,
    coerente com um repo que não tem ORM nem driver de banco. aiosqlite faria
    exatamente este mesmo `to_thread` por baixo.

    Concorrência: UMA conexão (`check_same_thread=False`) e um `asyncio.Lock`
    serializando TODO acesso, leituras inclusive. Serializar leituras não custa
    nada nesta escala (admin único, LAN, poucos devices, um processo uvicorn) e
    troca corretude sutil por corretude óbvia. WAL + `BEGIN IMMEDIATE` em
    `update_config` mantêm o invariante mesmo se um segundo processo abrir o
    mesmo arquivo, onde o lock de processo não alcança.
    """

    def __init__(self, path: str):
        self._path = Path(path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = asyncio.Lock()
        # isolation_level=None desliga o gerenciamento implícito de transação do
        # módulo sqlite3: as transações passam a ser explícitas, que é o que
        # update_config precisa para o BEGIN IMMEDIATE.
        self._conn = sqlite3.connect(self._path, check_same_thread=False, isolation_level=None)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.execute(_SCHEMA)
        self._conn.execute(f"PRAGMA user_version = {_SCHEMA_VERSION}")

    async def _run(self, fn):
        """Roda `fn` (bloqueante) num thread, sob o lock do store."""
        async with self._lock:
            return await asyncio.to_thread(fn)

    async def close(self) -> None:
        await self._run(self._conn.close)

    @staticmethod
    def _decode_config(raw: str | None) -> DeviceConfig:
        if not raw:
            return DeviceConfig()
        return DeviceConfig.model_validate(json.loads(raw))

    async def get_secret(self, device_id: str) -> str | None:
        def _get():
            row = self._conn.execute(
                "SELECT secret FROM devices WHERE device_id = ?", (device_id,)
            ).fetchone()
            return row[0] if row else None

        return await self._run(_get)

    async def register(self, device_id: str, secret: str) -> None:
        def _register():
            # ON CONFLICT toca só o secret: re-parear um device não pode apagar
            # a config dele.
            self._conn.execute(
                "INSERT INTO devices (device_id, secret, config) VALUES (?, ?, '{}') "
                "ON CONFLICT(device_id) DO UPDATE SET secret = excluded.secret",
                (device_id, secret),
            )

        await self._run(_register)

    async def get_config(self, device_id: str) -> DeviceConfig:
        def _get():
            row = self._conn.execute(
                "SELECT config FROM devices WHERE device_id = ?", (device_id,)
            ).fetchone()
            return self._decode_config(row[0] if row else None)

        return await self._run(_get)

    async def update_config(self, device_id: str, update: DeviceConfigUpdate) -> DeviceConfig:
        def _update():
            # SELECT + merge + UPDATE numa transação só. Como três statements
            # soltos, dois updates parciais concorrentes leriam o mesmo estado e
            # a última escrita apagaria a outra — o update perdido apareceria
            # como um campo de volta no default.
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                row = self._conn.execute(
                    "SELECT config FROM devices WHERE device_id = ?", (device_id,)
                ).fetchone()
                current = self._decode_config(row[0] if row else None)
                patch = update.model_dump(exclude_none=True)
                # Revalida em vez de model_copy: o patch traz `vad` como dict, e
                # model_copy não valida — o campo ficaria um dict cru no modelo.
                merged = DeviceConfig.model_validate({**current.model_dump(), **patch})
                self._conn.execute(
                    "INSERT INTO devices (device_id, secret, config) VALUES (?, NULL, ?) "
                    "ON CONFLICT(device_id) DO UPDATE SET config = excluded.config",
                    (device_id, json.dumps(merged.model_dump(), ensure_ascii=False)),
                )
                self._conn.execute("COMMIT")
                return merged
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise

        return await self._run(_update)

    async def list_devices(self) -> list[DeviceSummary]:
        # Só device_id + config; o "secret" de pareamento fica de fora por
        # construção (DeviceSummary não tem esse campo) — e o SELECT nem o lê.
        def _list():
            rows = self._conn.execute(
                "SELECT device_id, config FROM devices ORDER BY device_id"
            ).fetchall()
            return [
                DeviceSummary(device_id=device_id, config=self._decode_config(raw))
                for device_id, raw in rows
            ]

        return await self._run(_list)
