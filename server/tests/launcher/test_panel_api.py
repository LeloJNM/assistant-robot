"""API e página do painel de serviços (item 2.7, PARTE 6 / T18), com um supervisor falso."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from launcher import app as panel


class FakeSupervisor:
    def __init__(self):
        self.calls: list[tuple[str, str]] = []
        self.started_all = False
        self.shut = False

    def snapshot(self):
        return [
            {"name": "stt", "label": "STT", "port": 8001, "state": "no ar", "pid": 10,
             "own": True, "detached": False, "uptime_s": 5, "error": None, "note": None},
            {"name": "ollama", "label": "Ollama", "port": 11434, "state": "externo", "pid": None,
             "own": False, "detached": True, "uptime_s": 9, "error": None, "note": None},
        ]

    def _act(self, action, name):
        if name not in ("stt", "ollama"):
            raise KeyError(name)
        if name == "ollama" and action in ("stop", "restart"):
            raise PermissionError("ollama foi aberto fora do painel")
        self.calls.append((action, name))

    def start(self, name): self._act("start", name)
    def stop(self, name): self._act("stop", name)
    def restart(self, name): self._act("restart", name)

    def logs(self, name, tail=200):
        if name not in ("stt", "ollama"):
            raise KeyError(name)
        return [f"linha {i} ção" for i in range(500)][-tail:]

    def start_all(self): self.started_all = True
    def shutdown(self): self.shut = True


@pytest.fixture
def ctx():
    sup = FakeSupervisor()
    exits = []
    app = panel.create_app(sup, info_provider=lambda: {"lan_ip": "192.168.0.3"},
                           on_exit=lambda: exits.append(1))
    # Como o navegador do painel: Host 127.0.0.1:8090 e o cabeçalho X-Panel nos POSTs.
    with TestClient(app, base_url="http://127.0.0.1:8090", headers={"X-Panel": "1"}) as client:
        yield client, sup, exits
    assert sup.shut  # o lifespan encerra o supervisor


def test_lifespan_starts_everything(ctx):
    _, sup, _ = ctx
    assert sup.started_all


def test_list_services(ctx):
    client, _, _ = ctx
    r = client.get("/api/services")
    assert r.status_code == 200
    assert [s["name"] for s in r.json()] == ["stt", "ollama"]


@pytest.mark.parametrize("action", ["start", "stop", "restart"])
def test_actions_reach_the_supervisor(ctx, action):
    client, sup, _ = ctx
    r = client.post(f"/api/services/stt/{action}")
    assert r.status_code == 200
    assert sup.calls == [(action, "stt")]
    assert r.json()["name"] == "stt"


def test_unknown_service_or_action_is_404(ctx):
    client, sup, _ = ctx
    assert client.post("/api/services/nada/start").status_code == 404
    assert client.post("/api/services/stt/explodir").status_code == 404
    assert client.get("/api/services/nada/logs").status_code == 404
    assert sup.calls == []


def test_refused_action_on_external_service_is_409(ctx):
    client, _, _ = ctx
    r = client.post("/api/services/ollama/restart")
    assert r.status_code == 409
    assert "fora do painel" in r.json()["detail"]


def test_logs_tail(ctx):
    client, _, _ = ctx
    r = client.get("/api/services/stt/logs?tail=3")
    assert r.status_code == 200
    assert r.json()["lines"] == ["linha 497 ção", "linha 498 ção", "linha 499 ção"]


def test_info(ctx):
    client, _, _ = ctx
    assert client.get("/api/info").json() == {"lan_ip": "192.168.0.3"}


def test_shutdown_calls_on_exit(ctx):
    client, _, exits = ctx
    assert client.post("/api/shutdown").status_code == 200
    assert exits == [1]


def test_page_and_shared_pwa_stylesheet_are_served(ctx):
    client, _, _ = ctx
    page = client.get("/")
    assert page.status_code == 200 and "panel.js" in page.text and "styles.css" in page.text
    css = client.get("/styles.css")
    assert css.status_code == 200 and "--accent" in css.text  # o mesmo da PWA
    assert client.get("/panel.js").status_code == 200
    assert client.get("/panel.css").status_code == 200


def test_panel_listens_only_on_loopback():
    assert panel.HOST == "127.0.0.1"
    assert panel.PORT == 8090


def test_default_info_uses_settings_and_stt_health(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "mdns_advertise_ip", "192.168.0.3")
    monkeypatch.setattr(settings, "local_llm_model", "qwen3.5:4b")
    monkeypatch.setattr(panel, "_get_json", lambda url: {"status": "ok", "backend": "cohere-nano"})
    info = panel.default_info()
    assert info["lan_ip"] == "192.168.0.3"
    assert info["server_url"] == "http://192.168.0.3:8000"
    assert info["admin_url"] == "http://192.168.0.3:8000/app"
    assert info["stt_backend"] == "cohere-nano"
    assert info["llm_model"] == "qwen3.5:4b"
    assert {"moderation_model", "tts_voice", "stt_model"} <= info.keys()


def test_default_info_survives_stt_down(monkeypatch):
    monkeypatch.setattr(panel, "_get_json", lambda url: None)
    assert panel.default_info()["stt_backend"] is None


def test_pwa_icon_is_served(ctx):
    client, _, _ = ctx
    r = client.get("/icons/icon-192.png")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"


def test_post_without_panel_header_is_refused(ctx):
    """CSRF: um <form> ou fetch no-cors de outro site não manda cabeçalho próprio."""
    client, sup, exits = ctx
    raw = TestClient(client.app, base_url="http://127.0.0.1:8090")
    assert raw.post("/api/shutdown").status_code == 403
    assert raw.post("/api/services/stt/stop").status_code == 403
    assert exits == [] and sup.calls == []


def test_post_from_another_origin_is_refused(ctx):
    client, sup, exits = ctx
    r = client.post("/api/shutdown", headers={"Origin": "http://evil.example"})
    assert r.status_code == 403 and exits == []
    ok = client.post("/api/shutdown", headers={"Origin": "http://127.0.0.1:8090"})
    assert ok.status_code == 200


def test_foreign_host_is_refused(ctx):
    """DNS rebinding: o Host é o domínio do atacante, não 127.0.0.1/localhost."""
    client, _, _ = ctx
    evil = TestClient(client.app, base_url="http://rebind.evil.example:8090")
    assert evil.get("/api/services/stt/logs").status_code == 400
    assert evil.get("/api/info").status_code == 400
    local = TestClient(client.app, base_url="http://localhost:8090")
    assert local.get("/api/services").status_code == 200


def test_panel_js_sends_the_panel_header():
    js = (panel.STATIC_DIR / "panel.js").read_text(encoding="utf-8")
    assert '"X-Panel": "1"' in js
