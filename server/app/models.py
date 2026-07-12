"""Schemas Pydantic — contratos de API compartilhados com o firmware v4."""
from __future__ import annotations

from pydantic import BaseModel, Field

from .config import settings


class VadConfig(BaseModel):
    """Parâmetros de VAD aplicados no device."""
    silence_ms: int = 1500
    threshold: int = 500


class DeviceConfig(BaseModel):
    """Config por device — servida em GET /devices/{id}/config e no push WS.

    Campos batem 1:1 com o que o firmware v4 aplica (ver
    robot_voice_assistant_v4/README.md › "Contrato com o servidor").
    """
    volume: int = Field(default_factory=lambda: settings.default_volume, ge=0, le=100)
    voice: str = Field(default_factory=lambda: settings.default_voice)
    persona: str = Field(default_factory=lambda: settings.default_persona)
    moderation_level: str = Field(default_factory=lambda: settings.default_moderation_level)
    vad: VadConfig = Field(default_factory=VadConfig)


class DeviceConfigUpdate(BaseModel):
    """PUT parcial — todos os campos opcionais (o app envia só o que muda)."""
    volume: int | None = Field(default=None, ge=0, le=100)
    voice: str | None = None
    persona: str | None = None
    moderation_level: str | None = None
    vad: VadConfig | None = None


class DeviceAuthRequest(BaseModel):
    device_id: str
    device_secret: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
