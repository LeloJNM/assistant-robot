"""API e página do painel de serviços (item 2.7, PARTE 6 / T18).

Ouve só em 127.0.0.1:8090: a página tem botões de reiniciar e não pode ficar exposta
na LAN. O visual reusa o `styles.css` da PWA (`server/app/static/`).
"""
from __future__ import annotations

import json
import urllib.request
from collections.abc import Callable
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

HOST = "127.0.0.1"
PORT = 8090
STATIC_DIR = Path(__file__).with_name("static")
PWA_STATIC = Path(__file__).resolve().parent.parent / "app" / "static"
PWA_CSS = PWA_STATIC / "styles.css"
STT_HEALTH = "http://127.0.0.1:8001/health"
ACTIONS = ("start", "stop", "restart")
# Ouvir só em 127.0.0.1 não basta: uma página de outro site aberta no navegador ainda
# alcança o painel. Contra DNS rebinding, só aceita os Hosts locais. Contra CSRF, os
# POSTs exigem o cabeçalho X-Panel (outra origem só o manda depois de um preflight de
# CORS, que o painel não libera) e uma Origin, quando vem, tem de ser a do painel.
ALLOWED_HOSTS = ["127.0.0.1", "localhost"]
ALLOWED_ORIGINS = {f"http://127.0.0.1:{PORT}", f"http://localhost:{PORT}"}

_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _get_json(url: str) -> dict | None:
    try:
        with _opener.open(url, timeout=2) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception:  # noqa: BLE001 — serviço fora do ar
        return None


def default_info() -> dict:
    """Endereço na LAN (o mesmo IP que o mDNS anuncia) e o modelo de cada etapa."""
    from app.config import settings
    from app.mdns import resolve_advertise_ip

    ip = resolve_advertise_ip(settings.mdns_advertise_ip)
    base = f"http://{ip}:{settings.port}" if ip else None
    stt = _get_json(STT_HEALTH) or {}
    return {
        "lan_ip": ip,
        "server_url": base,
        "admin_url": f"{base}/app" if base else None,
        "stt_backend": stt.get("backend"),
        "stt_model": settings.local_stt_model,
        "llm_model": settings.local_llm_model,
        "moderation_model": settings.local_moderation_model,
        "tts_voice": settings.local_tts_voice,
    }


def create_app(
    supervisor,
    *,
    info_provider: Callable[[], dict] = default_info,
    on_exit: Callable[[], None] | None = None,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        supervisor.start_all()
        try:
            yield
        finally:
            await run_in_threadpool(supervisor.shutdown)

    app = FastAPI(title="Painel de serviços do robô", lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def csrf_guard(request: Request, call_next):
        if request.method not in ("GET", "HEAD"):
            origin = request.headers.get("origin")
            if request.headers.get("x-panel") != "1" or (origin and origin not in ALLOWED_ORIGINS):
                return JSONResponse({"detail": "pedido recusado (só a página do painel)"}, 403)
        return await call_next(request)

    app.add_middleware(TrustedHostMiddleware, allowed_hosts=ALLOWED_HOSTS)

    def _one(name: str) -> dict:
        for s in supervisor.snapshot():
            if s["name"] == name:
                return s
        raise HTTPException(404, f"serviço desconhecido: {name}")

    @app.get("/api/services")
    def list_services():
        return supervisor.snapshot()

    @app.post("/api/services/{name}/{action}")
    async def act(name: str, action: str):
        _one(name)
        if action not in ACTIONS:
            raise HTTPException(404, f"ação desconhecida: {action}")
        try:
            # stop/restart esperam o processo morrer: fora do event loop.
            await run_in_threadpool(getattr(supervisor, action), name)
        except PermissionError as e:
            raise HTTPException(409, str(e)) from e
        return _one(name)

    @app.get("/api/services/{name}/logs")
    def logs(name: str, tail: int = 200):
        _one(name)
        return {"lines": supervisor.logs(name, tail=max(1, min(tail, 2000)))}

    @app.get("/api/info")
    async def info():
        return await run_in_threadpool(info_provider)

    @app.post("/api/shutdown")
    def shutdown():
        if on_exit is not None:
            on_exit()
        return {"ok": True}

    @app.get("/styles.css")
    def pwa_styles():
        return FileResponse(PWA_CSS, media_type="text/css")

    app.mount("/icons", StaticFiles(directory=PWA_STATIC / "icons"), name="pwa-icons")
    app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="panel")
    return app
