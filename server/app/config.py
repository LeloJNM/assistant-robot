"""Configuração 12-factor via variáveis de ambiente (.env em dev)."""
from __future__ import annotations

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# Caminho absoluto para server/.env — precisa ser independente do cwd do
# processo: `uvicorn server.app.main:app` (padrão documentado no checklist)
# roda com cwd=raiz do repo, não server/, então um env_file=".env" relativo
# nunca era encontrado e todos os Settings caíam nos defaults em silêncio
# (só descoberto no 0.3, testando de verdade contra OPENAI_API_KEY real).
_ENV_FILE = Path(__file__).resolve().parent.parent / ".env"


# Persona default do tutor (o device store pode sobrescrever por device).
DEFAULT_PERSONA = (
    "Você é um robô tutor de estudos amigável para uma sala maker. "
    "Responda em português do Brasil, de forma curta, clara e encorajadora, "
    "adequada para crianças e adolescentes. Evite respostas longas: fale como "
    "em uma conversa por voz."
)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=_ENV_FILE, extra="ignore")

    # OpenAI
    openai_api_key: str = ""

    # Auth
    jwt_secret: str = "change-me"
    jwt_ttl_seconds: int = 7 * 24 * 3600
    device_shared_secret: str = ""
    auth_allow_auto_pair: bool = True
    # Senha do painel de admin (checklist 1.3). Vazio DESABILITA o login de admin
    # (fail-closed) — ver verify_admin_password em auth.py.
    admin_password: str = ""

    # Modelos
    stt_model: str = "gpt-4o-transcribe"
    llm_model: str = "gpt-4o-mini"
    tts_model: str = "gpt-4o-mini-tts"
    moderation_model: str = "omni-moderation-latest"

    # Áudio
    tts_sample_rate: int = 24000
    output_sample_rate: int = 16000

    # Defaults de config por device
    default_voice: str = "marin"
    default_persona: str = DEFAULT_PERSONA
    default_moderation_level: str = "kids"
    default_volume: int = 70
    max_history_turns: int = 6

    # Custos — taxa USD→BRL usada só no resumo de custo por turno (cost.py).
    # É uma referência de leitura, não câmbio ao vivo: ajuste via BRL_RATE no
    # .env quando o número ficar velho demais para servir de ordem de grandeza.
    brl_rate: float = 5.12

    # Persistência
    device_store_path: str = "./data/devices.json"

    # HTTP
    host: str = "0.0.0.0"
    port: int = 8000

    # Estáticos — diretório servido em /app (PWA de config do 1.6). Default
    # ABSOLUTO baseado no pacote (não no cwd): o StaticFiles checa a existência
    # do diretório na construção, e `uvicorn server.app.main:app` roda com
    # cwd=raiz do repo — um caminho relativo cairia fora (mesma lição do
    # env_file no 0.3). device_store_path pode ser relativo porque é lido tarde;
    # este não.
    static_dir: str = str(Path(__file__).resolve().parent / "static")


settings = Settings()
