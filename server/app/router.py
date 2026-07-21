"""API REST: pareamento (/auth/device) e config por device (/devices/{id}/config).

Fase 1 acrescenta aqui `POST /admin/login` e `GET /devices` (checklist 1.3) e troca
`require_device` por `require_admin_or_device` em GET/PUT /devices/{id}/config
(checklist 1.4, autorização mista: admin em qualquer device, device só no próprio) —
usando o mesmo `verify_token`/claim de scope já suportado por `auth.py`.
"""
from __future__ import annotations

import time

import jwt
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .auth import (
    TokenPayload,
    authenticate_device,
    create_device_token,
    create_token,
    verify_admin_password,
    verify_token,
)
from .config import settings
from .models import (
    AdminLoginRequest,
    ConfigUpdateResult,
    DeviceAuthRequest,
    DeviceConfig,
    DeviceConfigUpdate,
    DeviceSummary,
    TokenResponse,
)
from .ws.voice import hub, waiter

router = APIRouter()
_bearer = HTTPBearer(auto_error=True)


async def require_device(
    credentials: HTTPAuthorizationCredentials = Depends(_bearer),
) -> str:
    """Valida o Bearer JWT de um device (scope="device") e devolve o device_id."""
    try:
        payload = verify_token(credentials.credentials)
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail="token inválido ou expirado")
    if payload.scope != "device":
        raise HTTPException(status_code=403, detail="token sem escopo de device")
    return payload.subject


async def require_admin(
    credentials: HTTPAuthorizationCredentials = Depends(_bearer),
) -> str:
    """Valida o Bearer JWT de admin (scope="admin") e devolve o subject.

    Espelha require_device: 401 se o token é inválido/expirado, 403 se é válido
    mas não tem escopo de admin (ex.: um token de device).
    """
    try:
        payload = verify_token(credentials.credentials)
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail="token inválido ou expirado")
    if payload.scope != "admin":
        raise HTTPException(status_code=403, detail="token sem escopo de admin")
    return payload.subject


async def require_admin_or_device(
    device_id: str,
    credentials: HTTPAuthorizationCredentials = Depends(_bearer),
) -> TokenPayload:
    """Autorização mista para /devices/{device_id}/config (checklist 1.4).

    Admin passa em qualquer device; um device só no próprio id. O FastAPI injeta
    aqui o path param `device_id`, então a decisão inteira mora neste dependency —
    os handlers não repetem a checagem.

    401 se o token é inválido/expirado ou tem scope desconhecido (verify_token
    rejeita antes daqui). 403 se é um device válido tentando OUTRO id.
    """
    try:
        payload = verify_token(credentials.credentials)
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail="token inválido ou expirado")
    if payload.scope == "admin":
        return payload
    if payload.subject != device_id:
        raise HTTPException(status_code=403, detail="device não autorizado")
    return payload


@router.post("/admin/login", response_model=TokenResponse)
async def admin_login(req: AdminLoginRequest) -> TokenResponse:
    if not verify_admin_password(req.password):
        raise HTTPException(status_code=401, detail="senha de admin inválida")
    return TokenResponse(access_token=create_token("admin", scope="admin"))


@router.get("/devices", response_model=list[DeviceSummary])
async def list_devices(
    request: Request, _admin: str = Depends(require_admin)
) -> list[DeviceSummary]:
    """Config (durável, do store) + bateria (efêmera, da memória) num só payload.

    O enriquecimento é feito AQUI, e não no store, de propósito: o DeviceStore não
    sabe o que é telemetria e não deve saber — ele persiste, e telemetria não é
    persistida. Um `now` só para a lista inteira mantém a janela de obsolescência
    coerente entre os devices do mesmo response.
    """
    summaries = await request.app.state.store.list_devices()
    telemetry = request.app.state.telemetry
    now = time.monotonic()
    return [
        summary.model_copy(
            update={
                "battery": telemetry.get_battery(summary.device_id, now=now),
                "online": hub.is_online(summary.device_id),
            }
        )
        for summary in summaries
    ]


@router.post("/auth/device", response_model=TokenResponse)
async def auth_device(req: DeviceAuthRequest, request: Request) -> TokenResponse:
    ok = await authenticate_device(request.app.state.store, req.device_id, req.device_secret)
    if not ok:
        raise HTTPException(status_code=401, detail="pareamento inválido")
    return TokenResponse(access_token=create_device_token(req.device_id))


@router.get("/devices/{device_id}/config", response_model=DeviceConfig)
async def get_device_config(
    device_id: str,
    request: Request,
    _auth: TokenPayload = Depends(require_admin_or_device),
) -> DeviceConfig:
    return await request.app.state.store.get_config(device_id)


@router.put("/devices/{device_id}/config", response_model=ConfigUpdateResult)
async def put_device_config(
    device_id: str,
    update: DeviceConfigUpdate,
    request: Request,
    _auth: TokenPayload = Depends(require_admin_or_device),
) -> ConfigUpdateResult:
    """Persiste a config e, se o device estiver online, espera ele confirmar a
    aplicação ao vivo antes de declarar sucesso (design 2026-07-21).

    offline → responde na hora, sem gerar rev nem esperar (no boot o device pega
    a config persistida via config-fetch). online → push com um rev novo e espera
    o config_ack: dentro do timeout = applied; estouro = no_ack.
    """
    merged = await request.app.state.store.update_config(device_id, update)

    if not hub.is_online(device_id):
        return ConfigUpdateResult(config=merged, apply_status="offline")

    rev = waiter.next_rev(device_id)
    await hub.push_config(device_id, merged, rev)
    status = await waiter.wait(device_id, rev, settings.config_ack_timeout_secs)
    return ConfigUpdateResult(config=merged, apply_status=status)
