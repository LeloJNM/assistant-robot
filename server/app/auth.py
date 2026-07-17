"""Autenticação: JWT + pareamento de device.

O JWT carrega um claim de `scope` real (`"device"` ou `"admin"`) desde este
esqueleto — `create_token`/`verify_token` são genéricos quanto ao scope, em vez de
fixar `"device"` como o código arquivado fazia. A Fase 1 (`POST /admin/login`,
checklist 1.3) só precisa passar a emitir tokens com `scope="admin"` e adicionar um
`require_admin`/`require_admin_or_device` em `router.py`; nada aqui muda.

Contrato (firmware): POST /auth/device {device_id, device_secret} -> JWT (scope=device).
O JWT é passado como query param no WebSocket (?token=...).
"""
from __future__ import annotations

import hmac
import time
from dataclasses import dataclass
from typing import Literal

import jwt

from .config import settings
from .devices.store import DeviceStore

Scope = Literal["device", "admin"]


@dataclass(frozen=True)
class TokenPayload:
    subject: str
    scope: Scope


def create_token(subject: str, scope: Scope, ttl_seconds: int | None = None) -> str:
    """Emite um JWT para `subject` com o `scope` informado pelo chamador."""
    now = int(time.time())
    ttl = settings.jwt_ttl_seconds if ttl_seconds is None else ttl_seconds
    payload = {
        "sub": subject,
        "iat": now,
        "exp": now + ttl,
        "scope": scope,
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm="HS256")


def create_device_token(device_id: str) -> str:
    return create_token(device_id, scope="device")


def verify_token(token: str) -> TokenPayload:
    """Decodifica e valida o token; lança jwt.PyJWTError se inválido/expirado/sem
    scope reconhecido."""
    payload = jwt.decode(token, settings.jwt_secret, algorithms=["HS256"])
    scope = payload.get("scope")
    if scope not in ("device", "admin"):
        raise jwt.InvalidTokenError("token sem scope reconhecido")
    return TokenPayload(subject=payload["sub"], scope=scope)


def _secret_matches(provided: str, expected: str) -> bool:
    return hmac.compare_digest(provided.encode(), expected.encode())


def verify_admin_password(password: str) -> bool:
    """Confere a senha do painel de admin (comparação constante no tempo).

    Fail-closed: se `ADMIN_PASSWORD` estiver vazio, o login de admin fica
    desabilitado e qualquer senha é recusada — evita um admin com senha vazia
    quando a variável não foi configurada.
    """
    if not settings.admin_password:
        return False
    return hmac.compare_digest(password.encode(), settings.admin_password.encode())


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
