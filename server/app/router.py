"""API REST: pareamento (/auth/device) e config por device (/devices/{id}/config).

Fase 1 (checklist 1.3/1.4) acrescenta aqui `POST /admin/login` e `GET /devices`, e
troca `require_device` por um `require_admin_or_device` — usando o mesmo
`verify_token`/claim de scope já suportado por `auth.py`. Não implementado nesta
rodada (0.1).
"""
from __future__ import annotations

import jwt
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .auth import (
    authenticate_device,
    create_device_token,
    create_token,
    verify_admin_password,
    verify_token,
)
from .models import (
    AdminLoginRequest,
    DeviceAuthRequest,
    DeviceConfig,
    DeviceConfigUpdate,
    DeviceSummary,
    TokenResponse,
)
from .ws.voice import hub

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


@router.post("/admin/login", response_model=TokenResponse)
async def admin_login(req: AdminLoginRequest) -> TokenResponse:
    if not verify_admin_password(req.password):
        raise HTTPException(status_code=401, detail="senha de admin inválida")
    return TokenResponse(access_token=create_token("admin", scope="admin"))


@router.get("/devices", response_model=list[DeviceSummary])
async def list_devices(
    request: Request, _admin: str = Depends(require_admin)
) -> list[DeviceSummary]:
    return await request.app.state.store.list_devices()


@router.post("/auth/device", response_model=TokenResponse)
async def auth_device(req: DeviceAuthRequest, request: Request) -> TokenResponse:
    ok = await authenticate_device(request.app.state.store, req.device_id, req.device_secret)
    if not ok:
        raise HTTPException(status_code=401, detail="pareamento inválido")
    return TokenResponse(access_token=create_device_token(req.device_id))


@router.get("/devices/{device_id}/config", response_model=DeviceConfig)
async def get_device_config(
    device_id: str, request: Request, auth_id: str = Depends(require_device)
) -> DeviceConfig:
    if auth_id != device_id:
        raise HTTPException(status_code=403, detail="device não autorizado")
    return await request.app.state.store.get_config(device_id)


@router.put("/devices/{device_id}/config", response_model=DeviceConfig)
async def put_device_config(
    device_id: str,
    update: DeviceConfigUpdate,
    request: Request,
    auth_id: str = Depends(require_device),
) -> DeviceConfig:
    # MVP: só o próprio device (auto-config). Fase 1 troca require_device por
    # require_admin_or_device para permitir o app de configuração (checklist 1.4).
    if auth_id != device_id:
        raise HTTPException(status_code=403, detail="device não autorizado")
    merged = await request.app.state.store.update_config(device_id, update)
    # Push ao vivo para o device, se estiver conectado.
    await hub.push_config(device_id, merged)
    return merged
