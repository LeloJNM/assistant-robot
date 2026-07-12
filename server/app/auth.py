"""Autenticação: JWT + pareamento de device.

Contrato (firmware v4): POST /auth/device {device_id, device_secret} -> JWT.
O JWT é passado como query param no WebSocket (?token=...).
"""
from __future__ import annotations

import hmac
import time

import jwt

from .config import settings
from .devices.store import DeviceStore


def create_token(device_id: str) -> str:
    now = int(time.time())
    payload = {
        "sub": device_id,
        "iat": now,
        "exp": now + settings.jwt_ttl_seconds,
        "scope": "device",
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm="HS256")


def verify_token(token: str) -> str:
    """Retorna o device_id do token válido; lança jwt.PyJWTError se inválido/expirado."""
    payload = jwt.decode(token, settings.jwt_secret, algorithms=["HS256"])
    return payload["sub"]


def _secret_matches(provided: str, expected: str) -> bool:
    return hmac.compare_digest(provided.encode(), expected.encode())


async def authenticate_device(store: DeviceStore, device_id: str, device_secret: str) -> bool:
    """Confere o pareamento.

    - Device já cadastrado: o segredo precisa bater com o registrado.
    - Device novo + AUTH_ALLOW_AUTO_PAIR: aceita se bater com DEVICE_SHARED_SECRET
      e cadastra o par (fluxo de dev / bootstrap com o BOOT_DEVICE_SECRET do firmware).
    - Caso contrário: negado.
    """
    registered = await store.get_secret(device_id)
    if registered is not None:
        return _secret_matches(device_secret, registered)

    if settings.auth_allow_auto_pair and settings.device_shared_secret:
        if _secret_matches(device_secret, settings.device_shared_secret):
            await store.register(device_id, device_secret)
            return True

    return False
