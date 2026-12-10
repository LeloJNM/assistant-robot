"""Schemas Pydantic — contratos de API compartilhados com o firmware v5."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator

from .config import REALTIME_MODELS, settings

# Motores de voz válidos (checklist 2.6). O device escolhe um; um valor fora
# disso no PUT devolve 422, no mesmo espírito do get_engine que derruba a subida
# em vez de cair em default silencioso.
# "local" (item 2.7) = pipeline discreto com IA self-hosted, sem terceiros.
VOICE_ENGINES = ("discrete", "realtime", "local")


def _validate_voice_engine(value: str) -> str:
    if value not in VOICE_ENGINES:
        raise ValueError(
            f"voice_engine inválido: {value!r} (esperado um de {VOICE_ENGINES})"
        )
    return value


def _validate_realtime_model(value: str) -> str:
    if value not in REALTIME_MODELS:
        raise ValueError(
            f"realtime_model inválido: {value!r} (esperado um de {REALTIME_MODELS})"
        )
    return value


class VadConfig(BaseModel):
    """Parâmetros de VAD aplicados no device."""
    silence_ms: int = 1500
    threshold: int = 500


class DeviceConfig(BaseModel):
    """Config por device — servida em GET /devices/{id}/config e no push WS.

    Campos batem 1:1 com o que o firmware aplica (ver prd.md §9).
    """
    volume: int = Field(default_factory=lambda: settings.default_volume, ge=0, le=100)
    voice: str = Field(default_factory=lambda: settings.default_voice)
    persona: str = Field(default_factory=lambda: settings.default_persona)
    moderation_level: str = Field(default_factory=lambda: settings.default_moderation_level)
    vad: VadConfig = Field(default_factory=VadConfig)
    # Motor de voz por device (checklist 2.6). O campo global settings.voice_engine
    # vira o DEFAULT de fábrica; o device sobrescreve. `realtime_model` só tem
    # efeito quando voice_engine == "realtime" (ignorado no discreto).
    voice_engine: str = Field(default_factory=lambda: settings.voice_engine)
    realtime_model: str = Field(default_factory=lambda: settings.realtime_model)

    _check_voice_engine = field_validator("voice_engine")(_validate_voice_engine)
    _check_realtime_model = field_validator("realtime_model")(_validate_realtime_model)


class DeviceConfigUpdate(BaseModel):
    """PUT parcial — todos os campos opcionais (o app envia só o que muda)."""
    volume: int | None = Field(default=None, ge=0, le=100)
    voice: str | None = None
    persona: str | None = None
    moderation_level: str | None = None
    vad: VadConfig | None = None
    voice_engine: str | None = None
    realtime_model: str | None = None

    @field_validator("voice_engine")
    @classmethod
    def _check_voice_engine(cls, value: str | None) -> str | None:
        return None if value is None else _validate_voice_engine(value)

    @field_validator("realtime_model")
    @classmethod
    def _check_realtime_model(cls, value: str | None) -> str | None:
        return None if value is None else _validate_realtime_model(value)


class DeviceAuthRequest(BaseModel):
    device_id: str
    device_secret: str


class AdminLoginRequest(BaseModel):
    """POST /admin/login — só a senha (single-admin no MVP; multi-tenant é o 2.5)."""
    password: str


class BatteryTelemetry(BaseModel):
    """Leitura de bateria reportada pelo device (checklist 2.4).

    `volts` tem `ge`/`le` DE PROPÓSITO. `VadConfig` acima declara os campos como
    `int` puro, sem limites, e o resultado é que o device virou a única defesa
    contra valores absurdos (ver o comentário do VAD em
    robot_voice_assistant_v5/pins.h). Aqui a faixa é validada no servidor: o
    limite superior de 6.0 V é folgado o bastante para qualquer célula Li-ion de
    uma célula e apertado o bastante para rejeitar lixo de ADC flutuante.
    """
    volts: float = Field(ge=0.0, le=6.0)
    is_low: bool


class DeviceSummary(BaseModel):
    """Item de GET /devices — device_id + config, NUNCA o secret de pareamento.

    `battery` é None quando o device nunca reportou OU quando a última leitura
    está obsoleta (ver TelemetryStore): robô desligado há 40 min não pode exibir
    bateria saudável.
    """
    device_id: str
    config: DeviceConfig
    battery: BatteryTelemetry | None = None
    # Estado 'conectado' (design 2026-07-21) — enriquecido no router a partir do
    # ConnectionHub, como o `battery` vem do TelemetryStore. Default False: o
    # store (durável) não sabe o que é conexão viva e não deve saber.
    online: bool = False


class ConfigUpdateResult(BaseModel):
    """Resposta do PUT /devices/{id}/config (design 2026-07-21).

    Antes o corpo era o próprio DeviceConfig; agora é um envelope que carrega,
    além da config mesclada, se o robô CONFIRMOU a aplicação ao vivo:
      applied — o device respondeu config_ack dentro do timeout;
      offline — o device não estava conectado (aplica no próximo boot via fetch);
      no_ack  — estava online mas não confirmou a tempo.
    O firmware não lê esta resposta (só o app); o device consome o push WS.
    """
    config: DeviceConfig
    apply_status: Literal["applied", "offline", "no_ack"]


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
