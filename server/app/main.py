"""Montagem da app FastAPI: lifespan (dependências), REST e WebSocket."""
from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from openai import AsyncOpenAI

from .config import settings
from .context.provider import NoOpContextProvider
from .devices.store import JSONDeviceStore
from .moderation.policy import OpenAIModerationPolicy
from .router import router
from .ws.voice import voice_endpoint


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Dependências singleton (injetadas via app.state) — trocáveis por outras
    # implementações (store em DB, RAG real, outra política de moderação).
    # AsyncOpenAI exige uma api_key não-vazia na construção; em dev sem
    # OPENAI_API_KEY (chave real só chega no item 0.3) usamos um placeholder —
    # só falha de verdade quando uma chamada à API for feita.
    app.state.client = AsyncOpenAI(api_key=settings.openai_api_key or "sk-not-set-see-env-example")
    app.state.store = JSONDeviceStore(settings.device_store_path)
    app.state.context_provider = NoOpContextProvider()
    app.state.moderation = OpenAIModerationPolicy(app.state.client)
    print(f"[BOOT] Servidor pronto (STT={settings.stt_model}, LLM={settings.llm_model}, "
          f"TTS={settings.tts_model}, out={settings.output_sample_rate} Hz)")
    try:
        yield
    finally:
        await app.state.client.close()


app = FastAPI(title="Robot Tutor — Servidor", version="0.1.0", lifespan=lifespan)
app.include_router(router)
app.add_api_websocket_route("/esp32/voice", voice_endpoint)


@app.get("/health")
async def health() -> dict:
    return {"status": "ok"}


def main() -> None:
    import uvicorn

    uvicorn.run(app, host=settings.host, port=settings.port)


if __name__ == "__main__":
    main()
