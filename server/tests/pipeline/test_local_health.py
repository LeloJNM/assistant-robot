"""Health check e aquecimento dos serviços do engine `local` no startup (T8).

Nenhum teste fala com serviço de verdade: o HTTP passa por `httpx.MockTransport`
e o aquecimento usa o `FakeClient`.
"""
from __future__ import annotations

import asyncio

import httpx
from fakes import FakeClient

from app.config import settings
from app.models import DeviceConfigUpdate
from app.pipeline import local_health
from app.pipeline.engine import LocalEngine, resolve_local_voice
from app.pipeline.providers import Providers

_URLS = {
    "local_stt_base_url": "http://stt.test/v1",
    "local_llm_base_url": "http://ollama.test/v1",
    "local_tts_base_url": "http://kokoro.test/v1",
    "local_llm_model": "qwen3.5:4b",
    "local_moderation_model": "llama-guard3:1b",
}


def _patch_settings(monkeypatch, **over):
    for k, v in {**_URLS, **over}.items():
        monkeypatch.setattr(settings, k, v)


def _transport(down: set[str] = frozenset(), models=("qwen3.5:4b", "llama-guard3:1b")):
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        if request.url.host in down:
            raise httpx.ConnectError("connection refused", request=request)
        if request.url.host == "ollama.test" and request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": m} for m in models]})
        if request.url.path == "/health":
            return httpx.Response(200, json={"status": "ok"})
        return httpx.Response(404)

    return httpx.MockTransport(handler), seen


def _check(transport):
    async def go():
        async with httpx.AsyncClient(transport=transport) as http:
            return await local_health.check_local_services(http)

    return asyncio.run(go())


def test_tudo_no_ar(monkeypatch):
    _patch_settings(monkeypatch)
    transport, seen = _transport()
    status = _check(transport)
    assert [s.name for s in status] == ["STT", "LLM", "TTS"]
    assert all(s.ok for s in status), status
    assert "http://stt.test/health" in seen
    assert "http://ollama.test/v1/models" in seen
    assert "http://kokoro.test/health" in seen


def test_servico_fora_do_ar_vira_status_nao_excecao(monkeypatch):
    _patch_settings(monkeypatch)
    transport, _ = _transport(down={"stt.test", "kokoro.test"})
    by_name = {s.name: s for s in _check(transport)}
    assert not by_name["STT"].ok and "fora do ar" in by_name["STT"].detail
    assert not by_name["TTS"].ok
    assert by_name["LLM"].ok


def test_modelo_do_ollama_nao_baixado_aponta_o_pull(monkeypatch):
    _patch_settings(monkeypatch, local_llm_model="gemma4:e4b")
    transport, _ = _transport(models=("llama-guard3:1b",))
    llm = {s.name: s for s in _check(transport)}["LLM"]
    assert not llm.ok
    assert "ollama pull gemma4:e4b" in llm.detail


def test_moderacao_nao_baixada_tambem_aparece(monkeypatch):
    _patch_settings(monkeypatch)
    transport, _ = _transport(models=("qwen3.5:4b",))
    llm = {s.name: s for s in _check(transport)}["LLM"]
    assert not llm.ok
    assert "ollama pull llama-guard3:1b" in llm.detail


def _providers(client: FakeClient) -> Providers:
    return Providers(
        stt_client=client,
        llm_client=client,
        tts_client=client,
        llm_model="qwen3.5:4b",
        llm_extra_body={"reasoning_effort": "none"},
        tts_model="kokoro",
        tts_rate=24000,
        resolve_voice=resolve_local_voice,
        log_costs=False,
    )


def test_aquecimento_pede_llm_e_uma_frase_no_tts():
    client = FakeClient()
    asyncio.run(local_health.warm_up(_providers(client)))
    kwargs = client.chat.completions.kwargs
    assert kwargs["model"] == "qwen3.5:4b"
    assert kwargs["extra_body"] == {"reasoning_effort": "none"}
    assert len(client.spoken) == 1
    assert client.audio.speech.kwargs["model"] == "kokoro"
    assert client.audio.speech.kwargs["voice"] == settings.local_tts_voice


def test_local_startup_loga_e_nunca_levanta(monkeypatch, capsys):
    _patch_settings(monkeypatch)
    transport, _ = _transport(down={"stt.test", "ollama.test", "kokoro.test"})

    class _Explode:
        def __getattr__(self, name):
            raise RuntimeError("serviço caiu")

    engine = LocalEngine(providers=_providers(_Explode()))
    asyncio.run(local_health.local_startup(engine, transport=transport))
    out = capsys.readouterr().out
    assert "[LOCAL] STT" in out and "fora do ar" in out
    assert "[LOCAL] TTS" in out


def test_local_startup_so_aquece_o_que_esta_no_ar(monkeypatch, capsys):
    _patch_settings(monkeypatch)
    transport, _ = _transport(down={"kokoro.test"})
    client = FakeClient()
    asyncio.run(local_health.local_startup(LocalEngine(providers=_providers(client)), transport=transport))
    assert client.llm_called
    assert client.spoken == []  # TTS fora do ar: não tenta aquecer


def test_engine_local_em_uso(monkeypatch, tmp_path, seed_store):
    from app.devices.store import SqliteDeviceStore

    async def go():
        store = SqliteDeviceStore(str(tmp_path / "d.db"))
        try:
            monkeypatch.setattr(settings, "voice_engine", "discrete")
            await store.register("a", "s")
            antes = await local_health.local_engine_in_use(store)
            await store.update_config("a", DeviceConfigUpdate(voice_engine="local"))
            depois = await local_health.local_engine_in_use(store)
            return antes, depois
        finally:
            await store.close()

    assert asyncio.run(go()) == (False, True)


def test_engine_local_em_uso_pelo_default_global(monkeypatch, tmp_path):
    from app.devices.store import SqliteDeviceStore

    async def go():
        store = SqliteDeviceStore(str(tmp_path / "d.db"))
        try:
            return await local_health.local_engine_in_use(store)
        finally:
            await store.close()

    monkeypatch.setattr(settings, "voice_engine", "local")
    assert asyncio.run(go()) is True


def test_boot_dispara_o_startup_local_so_quando_em_uso(monkeypatch):
    from fastapi.testclient import TestClient

    from app import main

    calls: list[object] = []

    async def fake_startup(engine, **kw):
        calls.append(engine)

    monkeypatch.setattr(main, "local_startup", fake_startup)

    monkeypatch.setattr(settings, "voice_engine", "discrete")
    with TestClient(main.app) as c:
        assert c.get("/health").status_code == 200
    assert calls == []

    monkeypatch.setattr(settings, "voice_engine", "local")
    with TestClient(main.app) as c:
        assert c.get("/health").status_code == 200
    assert len(calls) == 1 and isinstance(calls[0], LocalEngine)


def test_local_startup_aquece_tambem_a_moderacao(monkeypatch):
    """Sem isso, o 1º turno após o boot pagava +5 s carregando o Llama Guard
    (medido no check de saída da PARTE 2)."""
    from fakes import FakeModeration

    class _Recorder(FakeModeration):
        def __init__(self):
            super().__init__()
            self.levels: list[str] = []

        async def check(self, text, level):
            self.levels.append(level)
            return await super().check(text, level)

    _patch_settings(monkeypatch)
    transport, _ = _transport()
    mod = _Recorder()
    engine = LocalEngine(providers=_providers(FakeClient()), moderation=mod)
    asyncio.run(local_health.local_startup(engine, transport=transport))
    assert len(mod.levels) == 1 and mod.levels[0] != "off"


def test_moderacao_nao_e_aquecida_com_ollama_fora(monkeypatch):
    from fakes import FakeModeration

    class _Explode(FakeModeration):
        async def check(self, text, level):
            raise AssertionError("não devia aquecer a moderação")

    _patch_settings(monkeypatch)
    transport, _ = _transport(down={"ollama.test"})
    engine = LocalEngine(providers=_providers(FakeClient()), moderation=_Explode())
    asyncio.run(local_health.local_startup(engine, transport=transport))
