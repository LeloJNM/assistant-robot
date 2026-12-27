"""Troca dos modelos da OpenAI que saem do ar em 2027 e voz de outro fornecedor.

gpt-4o-mini-tts sai em 06/01/2027, gpt-4o-mini em 14/01/2027 e
gpt-4o-transcribe em 26/02/2027. O substituto da voz não existe em
/v1/audio/speech, então o TTS passa a aceitar qualquer serviço "estilo OpenAI".
"""
from __future__ import annotations

import asyncio
import logging

import pytest
from fakes import FakeClient, FakeContext, FakeModeration

from app.config import Settings, settings
from app.models import DeviceConfig
from app.pipeline.cost import calculate_pipeline_cost
from app.pipeline.orchestrator import run_pipeline
from app.pipeline.providers import Providers
from app.pipeline.realtime import _session_params

_WAV = b"RIFF" + b"\x00" * 32000
_CONFIG = DeviceConfig(voice="marin", persona="teste", moderation_level="kids")


def _turno(providers: Providers) -> None:
    async def _run():
        async for _ in run_pipeline(
            providers, "esp-teste", _WAV, _CONFIG, FakeContext(), FakeModeration(), []
        ):
            pass

    asyncio.run(_run())


@pytest.fixture
def voz_externa(monkeypatch):
    monkeypatch.setattr(settings, "openai_api_key", "sk-chave-da-openai")
    monkeypatch.setattr(settings, "tts_base_url", "https://voz.exemplo/v1")
    monkeypatch.setattr(settings, "tts_api_key", "chave-da-voz")
    monkeypatch.setattr(settings, "tts_voice", "voz-pt-br")
    monkeypatch.setattr(settings, "tts_extra_body", {"sample_rate": 24000})


def test_defaults_nao_usam_stt_e_llm_que_saem_do_ar():
    padrao = Settings(_env_file=None)
    assert padrao.stt_model == "gpt-transcribe"
    assert padrao.llm_model == "gpt-6-luna"


def test_luna_responde_sem_raciocinio_para_nao_atrasar_a_fala(monkeypatch):
    monkeypatch.setattr(settings, "llm_model", "gpt-6-luna")
    c = FakeClient()
    _turno(Providers.openai(c))
    assert c.chat.completions.kwargs["extra_body"] == {"reasoning_effort": "none"}


def test_env_antigo_com_gpt_4o_mini_nao_recebe_reasoning_effort(monkeypatch):
    # O modelo antigo recusa o campo; um .env que ainda o fixe tem de funcionar.
    monkeypatch.setattr(settings, "llm_model", "gpt-4o-mini")
    c = FakeClient()
    _turno(Providers.openai(c))
    assert "extra_body" not in c.chat.completions.kwargs


def test_sem_tts_base_url_a_voz_continua_na_openai(monkeypatch):
    monkeypatch.setattr(settings, "tts_base_url", "")
    c = FakeClient()
    p = Providers.openai(c)
    assert p.tts_client is c
    assert p.resolve_voice("marin") == "marin"


def test_voz_externa_usa_endereco_chave_e_voz_proprios(voz_externa):
    c = FakeClient()
    p = Providers.openai(c)
    assert p.stt_client is c and p.llm_client is c
    assert str(p.tts_client.base_url) == "https://voz.exemplo/v1/"
    assert p.tts_client.api_key == "chave-da-voz"
    assert p.resolve_voice("marin") == "voz-pt-br"


def test_voz_externa_sem_chave_nao_recebe_a_chave_da_openai(voz_externa, monkeypatch):
    monkeypatch.setattr(settings, "tts_api_key", "")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-chave-da-openai")
    p = Providers.openai(FakeClient())
    assert "sk-chave-da-openai" not in p.tts_client.api_key


def test_cliente_da_voz_externa_e_reusado_entre_turnos(voz_externa):
    assert (
        Providers.openai(FakeClient()).tts_client
        is Providers.openai(FakeClient()).tts_client
    )


def test_opcoes_extras_chegam_na_sintese():
    # A Fish devolve PCM a 44,1 kHz se a taxa não for pedida.
    c = FakeClient()
    _turno(
        Providers(
            stt_client=c, llm_client=c, tts_client=c,
            tts_extra_body={"sample_rate": 24000},
        )
    )
    assert c.audio.speech.kwargs["extra_body"] == {"sample_rate": 24000}


def test_sessao_realtime_transcreve_com_o_modelo_novo(monkeypatch):
    monkeypatch.setattr(settings, "stt_model", "gpt-transcribe")
    entrada = _session_params(_CONFIG)["audio"]["input"]
    assert entrada["transcription"] == {"model": "gpt-transcribe"}


def _custo(**kw) -> dict:
    base = dict(
        stt_model="gpt-transcribe", llm_model="gpt-6-luna", tts_model="gpt-4o-mini-tts",
        input_wav_bytes=32000 * 60, prompt_tokens=0, completion_tokens=0,
        tts_chars=0, tts_bytes=0,
    )
    return calculate_pipeline_cost(**{**base, **kw})


def test_custo_dos_modelos_novos(caplog):
    with caplog.at_level(logging.WARNING):
        c = _custo(prompt_tokens=1_000_000, completion_tokens=1_000_000)
    assert c["stt_cost_usd"] == pytest.approx(0.0045)  # 1 minuto
    assert c["stt_estimated"] is False                 # cobrança real por duração
    assert c["llm_cost_usd"] == pytest.approx(0.10 + 0.50)
    assert not caplog.records                          # nenhum preço emprestado


def test_custo_da_voz_da_fish_e_do_kokoro(caplog):
    with caplog.at_level(logging.WARNING):
        fish = _custo(tts_model="fish-audio/s3-pro", tts_chars=1_000_000)
        kokoro = _custo(tts_model="kokoro", tts_chars=1_000_000)
        gratis = _custo(tts_model="fish-audio/s3-pro-free", tts_chars=1_000_000)
    assert fish["tts_cost_usd"] == pytest.approx(15.00)
    assert fish["tts_estimated"] is True  # cobra por byte; contamos caracteres
    assert kokoro["tts_cost_usd"] == 0
    assert gratis["tts_cost_usd"] == 0
    assert not caplog.records


def test_gpt_4o_transcribe_cobra_o_audio_a_6_dolares_por_milhao():
    c = _custo(
        stt_model="gpt-4o-transcribe",
        stt_usage={"input_tokens": 1_000_000, "output_tokens": 0},
    )
    assert c["stt_cost_usd"] == pytest.approx(6.00)
