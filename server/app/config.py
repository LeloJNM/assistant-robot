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


# Allowlist dos modelos aceitos no motor de voz "realtime" (checklist 2.6 —
# RealtimeEngine). É a ÚNICA fonte da verdade: valida o PUT de config
# (models.py) E alimenta a lista que a PWA oferece. Ambos os modelos são
# áudio↔áudio, via WebSocket em v1/realtime, janela 128k (confirmados na doc da
# OpenAI em 2026-07-20). Adicionar um modelo novo é só um item aqui.
#   gpt-realtime-2.1-mini — "distilled", mais rápido/barato (default de fábrica).
#   gpt-realtime-2.1      — completo, com esforço de raciocínio configurável.
REALTIME_MODELS = ("gpt-realtime-2.1-mini", "gpt-realtime-2.1")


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
    stt_model: str = "gpt-transcribe"
    llm_model: str = "gpt-6-luna"
    # Esforço de raciocínio do LLM_MODEL. "none" evita o atraso do "medium", que é
    # o padrão do gpt-6-luna. Não é enviado aos gpt-4*, que recusam o campo.
    llm_reasoning_effort: str = "none"
    # SAI DO AR em 06/01/2027. A OpenAI não tem substituto em /v1/audio/speech:
    # antes dessa data, aponte TTS_BASE_URL para outro serviço de voz (abaixo).
    tts_model: str = "gpt-4o-mini-tts"
    moderation_model: str = "omni-moderation-latest"

    # Voz de outro fornecedor com API "estilo OpenAI" (ex.: Fish Audio, ou o
    # Kokoro em localhost). Vazio = OpenAI. Com endereço, TTS_VOICE vale para
    # todos os devices: as vozes do app ("marin"...) só existem na OpenAI.
    tts_base_url: str = ""
    tts_api_key: str = ""
    tts_voice: str = ""
    # Campos extras do pedido (JSON no .env). A Fish precisa de
    # {"sample_rate":24000}: sem isso devolve PCM a 44,1 kHz.
    tts_extra_body: dict = {}

    # Motor de voz (seam VoiceEngine, checklist 2.6): "discrete" usa o pipeline
    # STT→LLM→TTS de hoje. Único valor implementado — "realtime" (modo áudio↔áudio
    # da OpenAI) ainda não existe; um nome desconhecido derruba o boot em vez de
    # cair em default silencioso (ver get_engine em pipeline/engine.py).
    voice_engine: str = "discrete"

    # Modelo default do motor "realtime" (checklist 2.6). É o default de fábrica
    # para device novo (DeviceConfig.realtime_model); o app pode sobrescrever por
    # device dentro da allowlist REALTIME_MODELS acima. Só tem efeito quando
    # voice_engine == "realtime" (ignorado no discreto). Espelha stt_model/
    # llm_model/tts_model em estilo e no .env.example.
    realtime_model: str = "gpt-realtime-2.1-mini"

    # Timeout (s) da espera pelo config_ack do device no PUT de config (design
    # 2026-07-21). Injetável nos testes: lido em RUNTIME no router, então um
    # monkeypatch.setattr(settings, "config_ack_timeout_secs", 0.05) evita
    # esperar 5 s reais. Fora do timeout o PUT devolve apply_status="no_ack".
    config_ack_timeout_secs: float = 5.0

    # Engine "local" (item 2.7): IA self-hosted, nenhuma chamada a terceiros.
    # Cada etapa é um serviço em localhost que fala o formato HTTP "estilo
    # OpenAI" (/v1/...), então o pipeline discreto é reaproveitado trocando só
    # base_url e modelo (ver pipeline/providers.py). Trocar modelo = trocar env.
    # Para levar uma etapa à nuvem, basta apontar o base_url dela para lá.
    local_stt_base_url: str = "http://127.0.0.1:8001/v1"   # sidecar server/sidecars/stt
    local_stt_model: str = "cohere-transcribe-2.0-nano"
    local_stt_language: str = "pt"
    local_llm_base_url: str = "http://127.0.0.1:11434/v1"  # Ollama
    local_llm_model: str = "gemma4:e4b"
    # Campos fora do schema da OpenAI repassados ao Ollama (JSON no .env), ex.:
    # LOCAL_LLM_EXTRA_BODY={"reasoning_effort":"none"} para desligar o
    # "thinking" do Qwen3 e não atrasar o primeiro token.
    local_llm_extra_body: dict = {}
    local_tts_base_url: str = "http://127.0.0.1:8880/v1"   # Kokoro-FastAPI
    local_tts_model: str = "kokoro"
    local_tts_voice: str = "pf_dora"   # voz usada quando a do device não é do Kokoro
    local_tts_sample_rate: int = 24000  # taxa do PCM que o TTS local devolve
    local_moderation_model: str = "llama-guard3:1b"  # no Ollama (mesmo base_url do LLM)

    # Benchmark (item 2.7, PARTE 4): com uma pasta aqui, cada WAV recebido da ESP
    # é salvo como <device_id>_<AAAAMMDD-HHMMSS>.wav antes do turno, para virar
    # entrada do server/scripts/bench_local.py. Vazio (o padrão) não grava nada.
    bench_record_dir: str = ""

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

    # Persistência — banco SQLite do DeviceStore de produção (checklist 2.3).
    # Default ABSOLUTO ancorado no pacote, não relativo ao cwd: resolve a dívida
    # do prd.md §14 item 9, que pedia exatamente isto "antes de depender de
    # persistência real". Um caminho de BANCO relativo é pior que um JSON
    # relativo — com o cwd errado o SQLite cria um arquivo vazio em silêncio e
    # todo device re-pareia, em vez de só não achar o arquivo. Mesmo remédio do
    # _ENV_FILE (0.3) e do static_dir (1.5).
    device_store_path: str = str(Path(__file__).resolve().parent.parent / "data" / "devices.db")

    # HTTP
    host: str = "0.0.0.0"
    port: int = 8000

    # mDNS (item 2.7, T16): anuncia `_robotvoice._tcp` na LAN para a ESP com
    # serverUrl "auto" achar o servidor sem IP fixo. Desligado por padrão (a
    # suíte de testes não abre multicast); o .bat (LAN) liga. MDNS_ADVERTISE_IP
    # força o IP anunciado (vazio = IP da rota padrão), útil quando uma VPN fica
    # com a rota padrão no lugar do Wi-Fi.
    mdns_enabled: bool = False
    mdns_advertise_ip: str = ""

    # Estáticos — diretório servido em /app (PWA de config do 1.6). Default
    # ABSOLUTO baseado no pacote (não no cwd): o StaticFiles checa a existência
    # do diretório na construção, e `uvicorn server.app.main:app` roda com
    # cwd=raiz do repo — um caminho relativo cairia fora (mesma lição do
    # env_file no 0.3). device_store_path pode ser relativo porque é lido tarde;
    # este não.
    static_dir: str = str(Path(__file__).resolve().parent / "static")


settings = Settings()
