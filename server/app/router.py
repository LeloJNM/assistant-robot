"""API REST: pareamento (/auth/device) e config por device (/devices/{id}/config)."""
from __future__ import annotations

import jwt
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .auth import authenticate_device, create_token, verify_token
from .models import DeviceAuthRequest, DeviceConfig, DeviceConfigUpdate, TokenResponse
from .ws.voice import hub

router = APIRouter()
_bearer = HTTPBearer(auto_error=True)


async def require_device(
    credentials: HTTPAuthorizationCredentials = Depends(_bearer),
) -> str:
    """Valida o Bearer JWT e devolve o device_id."""
    try:
        return verify_token(credentials.credentials)
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail="token inválido ou expirado")


@router.post("/auth/device", response_model=TokenResponse)
async def auth_device(req: DeviceAuthRequest, request: Request) -> TokenResponse:
    ok = await authenticate_device(request.app.state.store, req.device_id, req.device_secret)
    if not ok:
        raise HTTPException(status_code=401, detail="pareamento inválido")
    return TokenResponse(access_token=create_token(req.device_id))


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
    # MVP: só o próprio device (auto-config). TODO: auth do app de configuração
    # (identidade separada do device) para o fluxo do app — ver checklist.
    if auth_id != device_id:
        raise HTTPException(status_code=403, detail="device não autorizado")
    merged = await request.app.state.store.update_config(device_id, update)
    # Push ao vivo para o device, se estiver conectado.
    await hub.push_config(device_id, merged)
    return merged
