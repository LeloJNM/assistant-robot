"""Configuração 12-factor via variáveis de ambiente (.env em dev)."""
from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


# Persona default do tutor (o device store pode sobrescrever por device).
DEFAULT_PERSONA = (
    "Você é um robô tutor de estudos amigável para uma sala maker. "
    "Responda em português do Brasil, de forma curta, clara e encorajadora, "
    "adequada para crianças e adolescentes. Evite respostas longas: fale como "
    "em uma conversa por voz."
)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # OpenAI
    openai_api_key: str = ""

    # Auth
    jwt_secret: str = "change-me"
    jwt_ttl_seconds: int = 7 * 24 * 3600
    device_shared_secret: str = ""
    auth_allow_auto_pair: bool = True

    # Modelos
    stt_model: str = "gpt-4o-transcribe"
    llm_model: str = "gpt-4o-mini"
    tts_model: str = "gpt-4o-mini-tts"
    moderation_model: str = "omni-moderation-latest"

    # Áudio
    tts_sample_rate: int = 24000
    output_sample_rate: int = 16000

    # Defaults de config por device
    default_voice: str = "alloy"
    default_persona: str = DEFAULT_PERSONA
    default_moderation_level: str = "kids"
    default_volume: int = 70
    max_history_turns: int = 6

    # Persistência
    device_store_path: str = "./data/devices.json"

    # HTTP
    host: str = "0.0.0.0"
    port: int = 8000


settings = Settings()
