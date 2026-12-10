"""Engine `local` (item 2.7): o pipeline discreto com cada etapa num serviço
em localhost, sem nenhuma chamada à OpenAI.

O `LocalEngine` mantém a assinatura de `VoiceEngine.run_turn`, porque o
`ws/voice.py` não sabe qual engine está montado. Mas ele IGNORA o `client` e a
`moderation` da OpenAI que chegam por ali e usa os próprios (`Providers` +
`LlamaGuardModerationPolicy`). O sensor dessa promessa: um client "da OpenAI"
que explode se for tocado.
"""
from __future__ import annotations

import asyncio

from fakes import FakeClient, FakeContext, FakeModeration, collect, event_types

from app.config import settings
from app.models import VOICE_ENGINES, DeviceConfig
from app.pipeline.engine import (
    DiscretePipelineEngine,
    LocalEngine,
    VoiceEngine,
    get_engine,
    resolve_local_voice,
)
from app.pipeline.providers import Providers

_WAV = b"RIFF" + b"\x00" * 32000
_TOKENS = ["Claro", ", ", "posso", " ajudar", ". ", "Vamos", " lá", " então", "!"]


class _ClientQueExplode:
    """Faz o papel do AsyncOpenAI da OpenAI: qualquer acesso é uma falha."""

    def __getattr__(self, name):
        raise AssertionError(f"engine local tocou o client da OpenAI ({name})")


class _ModeracaoQueExplode(FakeModeration):
    async def check(self, text, level):
        raise AssertionError("engine local usou a moderação da OpenAI")


def _local(client: FakeClient, mod: FakeModeration | None = None) -> LocalEngine:
    providers = Providers(
        stt_client=client,
        llm_client=client,
        tts_client=client,
        stt_model="cohere-nano",
        stt_language="pt",
        llm_model="gemma4:e4b",
        tts_model="kokoro",
        tts_rate=24000,
        resolve_voice=resolve_local_voice,
        log_costs=False,
    )
    return LocalEngine(providers=providers, moderation=mod or FakeModeration())


def _turn(engine, openai_client, voice="marin", mod=None) -> list[dict]:
    return asyncio.run(
        collect(
            engine.run_turn(
                openai_client,
                "dev-teste",
                _WAV,
                DeviceConfig(voice=voice, persona="teste", moderation_level="kids"),
                FakeContext(),
                mod or _ModeracaoQueExplode(),
                [],
            )
        )
    )


def test_get_engine_local_e_registrado():
    assert "local" in VOICE_ENGINES
    engine = get_engine("local")
    assert isinstance(engine, LocalEngine)
    assert isinstance(engine, VoiceEngine)


def test_local_nao_toca_client_nem_moderacao_da_openai():
    local = FakeClient(tokens=_TOKENS)
    events = _turn(_local(local), _ClientQueExplode())
    assert event_types(events)[-1] == "done"
    assert local.spoken, "nenhuma frase chegou ao TTS local"


def test_local_usa_os_modelos_locais_em_cada_etapa():
    local = FakeClient(tokens=_TOKENS)
    _turn(_local(local), _ClientQueExplode())
    assert local.audio.transcriptions.kwargs["model"] == "cohere-nano"
    assert local.audio.transcriptions.kwargs["language"] == "pt"
    assert local.chat.completions.kwargs["model"] == "gemma4:e4b"
    assert local.audio.speech.kwargs["model"] == "kokoro"


def test_local_tem_o_mesmo_contrato_de_eventos_do_discreto():
    local_events = _turn(_local(FakeClient(tokens=_TOKENS)), _ClientQueExplode())
    discrete_events = asyncio.run(
        collect(
            DiscretePipelineEngine().run_turn(
                FakeClient(tokens=_TOKENS),
                "dev-teste",
                _WAV,
                DeviceConfig(voice="marin", persona="teste", moderation_level="kids"),
                FakeContext(),
                FakeModeration(),
                [],
            )
        )
    )
    assert event_types(local_events) == event_types(discrete_events)


def test_voz_da_openai_vira_a_voz_local_default():
    local = FakeClient(tokens=_TOKENS)
    _turn(_local(local), _ClientQueExplode(), voice="marin")
    assert local.audio.speech.kwargs["voice"] == settings.local_tts_voice


def test_voz_kokoro_e_respeitada():
    local = FakeClient(tokens=_TOKENS)
    _turn(_local(local), _ClientQueExplode(), voice="pm_alex")
    assert local.audio.speech.kwargs["voice"] == "pm_alex"


def test_moderacao_local_bloqueia():
    local = FakeClient(tokens=_TOKENS)
    events = _turn(_local(local, FakeModeration(blocked=True)), _ClientQueExplode())
    types = event_types(events)
    assert "token" not in types  # nada da resposta vazou
    assert types[-1] == "done"
    assert len(local.spoken) == 1  # só a recusa


def test_default_monta_providers_de_settings():
    engine = LocalEngine()
    p = engine.providers
    assert str(p.llm_client.base_url).startswith(settings.local_llm_base_url)
    assert str(p.stt_client.base_url).startswith(settings.local_stt_base_url)
    assert str(p.tts_client.base_url).startswith(settings.local_tts_base_url)
    assert p.llm_model == settings.local_llm_model
    assert p.log_costs is False
    asyncio.run(engine.close_all())


def test_clientes_locais_nao_refazem_pedido():
    """Em localhost um retry só repete a inferência na GPU (3x o tempo de um
    turno que falhou). O SDK da OpenAI tenta 2 vezes a mais por padrão."""
    from app.pipeline.engine import _local_providers_from_settings

    p = _local_providers_from_settings()
    try:
        assert {p.stt_client.max_retries, p.llm_client.max_retries, p.tts_client.max_retries} == {0}
    finally:
        async def close():
            for c in (p.stt_client, p.llm_client, p.tts_client):
                await c.close()

        asyncio.run(close())


def test_urls_locais_padrao_usam_ipv4_e_nao_localhost():
    """No Windows, o httpx com `localhost` tenta `::1` antes e leva ~2 s para
    cair no IPv4 (o sidecar e o Ollama só escutam em 127.0.0.1). Medido no
    check de saída da PARTE 2: o STT levava 1,35 s por turno em vez de 0,23 s."""
    from app.config import Settings

    fields = Settings.model_fields
    for name in ("local_stt_base_url", "local_llm_base_url", "local_tts_base_url"):
        assert fields[name].default.startswith("http://127.0.0.1:"), name
