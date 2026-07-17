"""Persistência da config por device.

Abstração `DeviceStore` (trocável) com uma implementação padrão em JSON para dev.
Em produção, troque por SQLite/Postgres/Redis implementando a mesma interface — o
resto do servidor só depende de `DeviceStore`, mantendo a migração local→nuvem barata
(ver checklist 2.3).

Registro de device = { "secret": <segredo de pareamento ou None>, "config": DeviceConfig }.
"""
from __future__ import annotations

import abc
import asyncio
import json
import os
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


class JSONDeviceStore(DeviceStore):
    """Store simples em arquivo JSON. Bom para dev/LAN; não é concorrente-seguro
    entre processos. Serializa escritas com um lock e reescreve o arquivo inteiro."""

    def __init__(self, path: str):
        self._path = Path(path)
        self._lock = asyncio.Lock()
        self._data: dict[str, dict] = {}
        self._load()

    def _load(self) -> None:
        if self._path.exists():
            try:
                self._data = json.loads(self._path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                self._data = {}
        else:
            self._data = {}

    def _flush(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(self._path.suffix + ".tmp")
        tmp.write_text(json.dumps(self._data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self._path)  # troca atômica

    def _entry(self, device_id: str) -> dict:
        return self._data.setdefault(device_id, {"secret": None, "config": {}})

    async def get_secret(self, device_id: str) -> str | None:
        entry = self._data.get(device_id)
        return entry.get("secret") if entry else None

    async def register(self, device_id: str, secret: str) -> None:
        async with self._lock:
            self._entry(device_id)["secret"] = secret
            self._flush()

    async def get_config(self, device_id: str) -> DeviceConfig:
        entry = self._data.get(device_id)
        raw = entry.get("config") if entry else None
        return DeviceConfig.model_validate(raw) if raw else DeviceConfig()

    async def update_config(self, device_id: str, update: DeviceConfigUpdate) -> DeviceConfig:
        async with self._lock:
            entry = self._entry(device_id)
            current = DeviceConfig.model_validate(entry.get("config") or {})
            patch = update.model_dump(exclude_none=True)
            merged = current.model_copy(update=patch)
            entry["config"] = merged.model_dump()
            self._flush()
            return merged

    async def list_devices(self) -> list[DeviceSummary]:
        # Só device_id + config; o "secret" de pareamento fica de fora por
        # construção (DeviceSummary não tem esse campo).
        return [
            DeviceSummary(
                device_id=device_id,
                config=DeviceConfig.model_validate(entry.get("config") or {}),
            )
            for device_id, entry in self._data.items()
        ]
