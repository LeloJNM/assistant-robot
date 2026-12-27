"""Rotas do "Resumo da turma": o agente envia, o admin vê e apaga."""
from __future__ import annotations

import hmac
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, ConfigDict, Field

from ..config import settings
from ..router import _bearer, require_admin

router = APIRouter()


class PerguntaDaTurma(BaseModel):
    """`forbid` recusa áudio, transcrição ou qualquer campo que não foi combinado."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    pergunta: str = Field(min_length=1, max_length=200)
    tema: str = Field(min_length=1, max_length=40)
    tipo: Literal["pergunta", "exercicio", "prova"]
    travou: bool = False


class EnvioDoAgente(BaseModel):
    model_config = ConfigDict(extra="forbid")

    perguntas: list[PerguntaDaTurma] = Field(min_length=1, max_length=100)


async def require_agent(credentials: HTTPAuthorizationCredentials = Depends(_bearer)) -> None:
    """Segredo compartilhado com o agente. Vazio desliga o envio, como a senha de admin."""
    if not settings.agent_secret or not hmac.compare_digest(
        credentials.credentials.encode(), settings.agent_secret.encode()
    ):
        raise HTTPException(status_code=401, detail="agente não autorizado")


@router.post("/devices/{device_id}/resumos", status_code=201)
async def receber(
    device_id: str, envio: EnvioDoAgente, request: Request, _: None = Depends(require_agent)
) -> dict:
    conhecidos = {d.device_id for d in await request.app.state.store.list_devices()}
    if device_id not in conhecidos:
        raise HTTPException(status_code=404, detail="robô desconhecido")
    guardadas = await request.app.state.resumos.guardar(
        device_id, [p.model_dump() for p in envio.perguntas]
    )
    return {"guardadas": guardadas}


@router.get("/devices/{device_id}/resumo")
async def ver(
    device_id: str, request: Request, dias: Literal["7", "30"] = "7", _: str = Depends(require_admin)
) -> dict:
    return await request.app.state.resumos.resumo(device_id, int(dias))


@router.delete("/devices/{device_id}/resumos")
async def apagar(device_id: str, request: Request, _: str = Depends(require_admin)) -> dict:
    return {"apagadas": await request.app.state.resumos.apagar_tudo(device_id)}
