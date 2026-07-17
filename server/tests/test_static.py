"""Servir estáticos (checklist 1.5): StaticFiles montado em /app.

Prepara o seam da PWA do 1.6 — o mount + um index.html placeholder. Não depende
de admin_password nem do DeviceStore: o `TestClient(app)` dispara a lifespan
normal e o `static_dir` default já aponta para o diretório commitado em
server/app/static/.
"""
from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import app


def test_app_root_serves_html():
    # html=True faz /app/ servir o index.html do diretório estático.
    with TestClient(app) as c:
        r = c.get("/app/")

    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/html")


def test_health_still_ok_no_mount_conflict():
    # /app é um prefixo disjunto das rotas de API: montar StaticFiles não pode
    # sombrear /health (prova de ausência de conflito de mount).
    with TestClient(app) as c:
        r = c.get("/health")

    assert r.status_code == 200
    assert r.json() == {"status": "ok"}
