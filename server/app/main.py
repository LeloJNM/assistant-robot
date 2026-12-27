"""Montagem da app FastAPI: lifespan (dependências), REST e WebSocket."""
from __future__ import annotations

import asyncio
import contextlib
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from openai import AsyncOpenAI

from . import mdns
from .config import settings
from .context.provider import NoOpContextProvider
from .devices.store import SqliteDeviceStore
from .devices.telemetry import TelemetryStore
from .models import VOICE_ENGINES
from .moderation.policy import OpenAIModerationPolicy
from .pipeline.engine import get_engine
from .pipeline.local_health import local_engine_in_use, local_startup
from .livekit import router as livekit_router
from .resumos.rotas import router as resumos_router
from .resumos.store import ResumoStore
from .router import router
from .ws.voice import voice_endpoint


async def _apagar_resumos_antigos(resumos: ResumoStore) -> None:
    """Uma vez por dia, no boot e depois: o resumo da turma some em 90 dias."""
    while True:
        try:
            await resumos.apagar_antigos()
        except Exception as e:  # noqa: BLE001: tenta de novo amanhã
            print(f"[RESUMO] limpeza dos antigos falhou: {e!r}")
        await asyncio.sleep(24 * 3600)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Dependências singleton (injetadas via app.state) — trocáveis por outras
    # implementações (store em DB, RAG real, outra política de moderação).
    # AsyncOpenAI exige uma api_key não-vazia na construção; em dev sem
    # OPENAI_API_KEY (chave real só chega no item 0.3) usamos um placeholder —
    # só falha de verdade quando uma chamada à API for feita.
    app.state.client = AsyncOpenAI(api_key=settings.openai_api_key or "sk-not-set-see-env-example")
    app.state.store = SqliteDeviceStore(settings.device_store_path)
    app.state.resumos = ResumoStore(settings.device_store_path)
    limpeza = asyncio.create_task(_apagar_resumos_antigos(app.state.resumos))
    # Telemetria é efêmera de propósito: não tem close(), não sobrevive a
    # restart e não toca o SQLite (ver devices/telemetry.py).
    app.state.telemetry = TelemetryStore()
    app.state.context_provider = NoOpContextProvider()
    app.state.moderation = OpenAIModerationPolicy(app.state.client)
    # Motores de voz atrás do seam VoiceEngine (checklist 2.6). Desde que a
    # escolha passou a ser POR DEVICE (config.voice_engine), o servidor monta
    # TODOS os motores conhecidos no boot (registro nome→instância) e o handler do
    # WS escolhe por turno. `get_engine` levanta na subida se algum nome for
    # inválido — nunca cai em default silencioso. Uma instância por nome é
    # compartilhada de propósito: o RealtimeEngine é STATEFUL (guarda a sessão
    # persistente por device, design 2026-07-21), então precisa ser o mesmo objeto
    # entre turnos e conexões; o teardown por-device acontece no voice_endpoint.
    app.state.engines = {name: get_engine(name) for name in VOICE_ENGINES}
    print(f"[BOOT] Servidor pronto (STT={settings.stt_model}, LLM={settings.llm_model}, "
          f"TTS={settings.tts_model}, realtime={settings.realtime_model}, "
          f"out={settings.output_sample_rate} Hz)")
    print(f"[BOOT] Engine local: STT={settings.local_stt_model}@{settings.local_stt_base_url}, "
          f"LLM={settings.local_llm_model}@{settings.local_llm_base_url}, "
          f"TTS={settings.local_tts_model}/{settings.local_tts_voice}@{settings.local_tts_base_url}, "
          f"MOD={settings.local_moderation_model}")
    # Engine local em uso: pinga os 3 serviços e aquece LLM/TTS em BACKGROUND
    # (o boot não espera nem cai se algo estiver fora do ar; ver local_health.py).
    local_task = None
    if await local_engine_in_use(app.state.store):
        local_task = asyncio.create_task(local_startup(app.state.engines["local"]))
    # mDNS (T16): a ESP com URL "auto" acha o servidor pela LAN. Fail-open.
    announcer = None
    try:
        if settings.mdns_enabled:
            announcer = mdns.announcer_from_settings(settings)
            await announcer.start()
        yield
    finally:
        if announcer is not None:
            await announcer.stop()
        if local_task is not None and not local_task.done():
            local_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await local_task
        # Fecha as sessões Realtime vivas antes do client (evita sockets pendurados
        # no shutdown; o teardown por-conexão já cobre o caso comum).
        for eng in app.state.engines.values():
            close_all = getattr(eng, "close_all", None)
            if close_all is not None:
                with contextlib.suppress(Exception):
                    await close_all()
        await app.state.client.close()
        limpeza.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await limpeza
        await app.state.resumos.close()
        await app.state.store.close()


app = FastAPI(title="Robot Tutor — Servidor", version="0.1.0", lifespan=lifespan)
app.include_router(router)
app.include_router(resumos_router)
app.include_router(livekit_router)
app.add_api_websocket_route("/esp32/voice", voice_endpoint)


@app.get("/health")
async def health() -> dict:
    return {"status": "ok"}


# Estáticos da PWA de config (1.6) na URL /app; html=True faz /app/ servir o
# index.html. Atenção: a URL /app e o pacote Python `app/` não têm relação — o
# mount serve o diretório settings.static_dir (server/app/static/ por default).
# Montado por último: /app é um prefixo disjunto de todas as rotas de API/WS
# (/health, /auth/device, /devices, /devices/{id}/config, /admin/login,
# /esp32/voice), então não há conflito — a ordem é só convenção do Starlette.
app.mount("/app", StaticFiles(directory=settings.static_dir, html=True), name="app")


def main() -> None:
    import uvicorn

    uvicorn.run(app, host=settings.host, port=settings.port)


if __name__ == "__main__":
    main()
