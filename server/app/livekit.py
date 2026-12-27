"""Acesso do robô à sala do LiveKit (item 2.8).

O robô se autentica como hoje (`POST /auth/device`) e troca o JWT dele por um token do
LiveKit, que é um JWT assinado com a chave do servidor de salas. Cada pedido abre uma sala
nova, e o agente entra sozinho nela.
"""
from __future__ import annotations

import secrets
import time

import jwt
from fastapi import APIRouter, Depends, HTTPException

from .config import settings
from .router import require_device

router = APIRouter()

_VALIDADE = 2 * 3600  # s. A placa reusa o mesmo token ao reconectar: cobre uma aula inteira


def criar_token(device_id: str, sala: str) -> str:
    agora = int(time.time())
    return jwt.encode({
        "iss": settings.livekit_api_key,
        "sub": device_id,
        "nbf": agora - 10,
        "exp": agora + _VALIDADE,
        "video": {
            "roomJoin": True, "room": sala, "canPublish": True, "canSubscribe": True,
            "canPublishData": False, "canPublishSources": ["microphone"],
        },
    }, settings.livekit_api_secret, algorithm="HS256")


@router.post("/devices/{device_id}/livekit-token")
async def token_da_sala(device_id: str, robo: str = Depends(require_device)) -> dict:
    if robo != device_id:
        raise HTTPException(status_code=403, detail="device não autorizado")
    if not (settings.livekit_url and settings.livekit_api_key and settings.livekit_api_secret):
        raise HTTPException(status_code=503, detail="LiveKit não configurado no servidor")
    sala = f"{device_id}-{secrets.token_hex(4)}"
    return {
        "server_url": settings.livekit_url, "room_name": sala,
        "participant_token": criar_token(device_id, sala),
    }
