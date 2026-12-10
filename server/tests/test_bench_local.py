"""Benchmark do engine local (item 2.7, PARTE 4): núcleo do `bench_local.py`.

`measure_turn` roda o WAV pelo MESMO caminho do turno do robô (`run_pipeline`
com `Providers`), então os dublês de `tests/pipeline/fakes.py` servem aqui.
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "pipeline"))

from fakes import FakeClient  # noqa: E402

from app.models import DeviceConfig  # noqa: E402
from app.moderation.policy import NoOpModerationPolicy  # noqa: E402
from app.pipeline.providers import Providers  # noqa: E402
from scripts import bench_local as bl  # noqa: E402

COMBOS_JSON = Path(__file__).resolve().parents[1] / "scripts" / "bench_combos.json"


def _providers(client) -> Providers:
    return Providers(
        stt_client=client, llm_client=client, tts_client=client, log_costs=False
    )


def _sample(reference: str | None = "oi robô tudo bem") -> bl.Sample:
    return bl.Sample(name="01", wav=b"RIFF" + b"\x00" * 3200, reference=reference)


def _measure(client, sample=None) -> bl.TurnResult:
    return asyncio.run(
        bl.measure_turn(
            _providers(client), NoOpModerationPolicy(), sample or _sample(), DeviceConfig()
        )
    )


# ------------------------------------------------------------------ wer


def test_wer_ignora_maiusculas_e_pontuacao():
    assert bl.wer("Olá, robô!", "olá robô") == 0.0


def test_wer_conta_palavra_errada():
    assert bl.wer("quanto é sete vezes oito", "quanto é sete vezes nove") == 0.2


# ------------------------------------------------------------- amostras


def test_load_samples_em_ordem_com_e_sem_referencia(tmp_path):
    (tmp_path / "02.wav").write_bytes(b"dois")
    (tmp_path / "01.wav").write_bytes(b"um")
    (tmp_path / "01.txt").write_text("Olá, robô!\n", encoding="utf-8")
    (tmp_path / "notas.md").write_text("ignorado", encoding="utf-8")

    samples = bl.load_samples(tmp_path)

    assert [s.name for s in samples] == ["01", "02"]
    assert samples[0].wav == b"um"
    assert samples[0].reference == "Olá, robô!"
    assert samples[1].reference is None


def test_wav_sem_txt_da_wer_none():
    result = _measure(FakeClient(), _sample(reference=None))

    assert result.wer is None
    assert result.transcript == "oi robo, tudo bem?"


# -------------------------------------------------------------- tempos


def test_tempos_em_ordem_e_stt_pelo_menos_o_atraso():
    client = FakeClient(stt_delay=0.05, llm_first_delay=0.05)

    r = _measure(client)

    assert r.error is None
    assert r.stt_s >= 0.05
    assert r.stt_s <= r.first_token_s <= r.first_audio_s <= r.total_s
    assert r.reply_pcm_bytes > 0
    assert r.wer is not None  # "oi robô tudo bem" × "oi robo, tudo bem?"


def test_stt_que_levanta_vira_error_sem_excecao():
    client = FakeClient()

    async def boom(**kwargs):
        raise RuntimeError("sidecar fora do ar")

    client.audio.transcriptions.create = boom

    r = _measure(client)

    assert r.error
    assert r.transcript == ""
    assert r.wer is None
    assert r.first_token_s is None and r.first_audio_s is None


# ------------------------------------------------------------ combos


def test_load_combos_le_o_json_real():
    combos = bl.load_combos(COMBOS_JSON)

    assert [c.id for c in combos] == ["A0", "A1", "A2", "K1", "K2"]
    a2 = next(c for c in combos if c.id == "A2")
    assert a2.moderation_model is None
    for c in combos:
        if c.llm_model.startswith("qwen3.5"):
            assert c.llm_extra_body == {"reasoning_effort": "none"}, c.id
        assert c.tts_voice == "pf_dora"
    assert {c.id for c in combos if "pc" in c.machines} == {"A0", "A1", "A2"}
    assert {c.id for c in combos if "kaggle" in c.machines} == {"A0", "A1", "A2", "K1", "K2"}


def test_moderacao_da_combo():
    combos = {c.id: c for c in bl.load_combos(COMBOS_JSON)}
    client = FakeClient()

    assert isinstance(bl.moderation_for(combos["A2"], client), NoOpModerationPolicy)
    from app.moderation.policy import LlamaGuardModerationPolicy

    assert isinstance(bl.moderation_for(combos["A0"], client), LlamaGuardModerationPolicy)
