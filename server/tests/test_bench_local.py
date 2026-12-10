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


# ================================================================ T13: CLI

import json as _json  # noqa: E402

import httpx  # noqa: E402
from openai import AsyncOpenAI  # noqa: E402


def _combo(id_, *, llm="qwen3.5:4b", mod="llama-guard3:1b", backend="cohere-nano",
           machines=("pc", "kaggle")) -> bl.Combo:
    return bl.Combo(id=id_, stt_backend=backend, llm_model=llm, llm_extra_body={},
                    moderation_model=mod, tts_voice="pf_dora", machines=list(machines))


def test_parse_nvidia_smi_soma_as_gpus():
    assert bl.parse_nvidia_smi("3180\n512\n") == 3692
    assert bl.parse_nvidia_smi("  800 \n") == 800


def test_select_combos_por_maquina_e_backend():
    combos = [
        _combo("A0"),
        _combo("K1", backend="cohere-2b", machines=("kaggle",)),
        _combo("K0", machines=("kaggle",)),
    ]

    assert [c.id for c in bl.select_combos(combos, "pc", "cohere-nano")] == ["A0"]
    assert [c.id for c in bl.select_combos(combos, "kaggle", "cohere-nano")] == ["A0", "K0"]
    assert [c.id for c in bl.select_combos(combos, "kaggle", "cohere-2b")] == ["K1"]


def test_stt_backend_le_o_health_do_sidecar():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/health"
        return httpx.Response(200, json={"status": "ok", "backend": "cohere-2b"})

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            return await bl.stt_backend(http, "http://127.0.0.1:8001/v1")

    assert asyncio.run(go()) == "cohere-2b"


def _ollama_recorder(calls: list):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":  # /api/tags: todos os modelos "baixados"
            names = ["qwen3.5:4b", "qwen3.5:9b", "llama-guard3:1b", "x:99b"]
            return httpx.Response(200, json={"models": [{"name": n} for n in names]})
        calls.append((request.url.path, _json.loads(request.content)))
        return httpx.Response(200, json={"done": True})

    return httpx.MockTransport(handler)


def test_unload_manda_keep_alive_zero_para_cada_modelo():
    calls: list = []

    async def go():
        async with httpx.AsyncClient(transport=_ollama_recorder(calls)) as http:
            await bl.unload_models(http, "http://127.0.0.1:11434/v1", _combo("A0"))

    asyncio.run(go())

    assert calls == [
        ("/api/generate", {"model": "qwen3.5:4b", "keep_alive": 0}),
        ("/api/generate", {"model": "llama-guard3:1b", "keep_alive": 0}),
    ]


def _fake_providers(_combo_):
    return _providers(FakeClient())


def test_run_bench_aquece_descarrega_e_grava_csv_e_replies(tmp_path):
    calls: list = []
    samples = [_sample(), bl.Sample(name="02", wav=b"RIFF" + b"\x00" * 3200, reference=None)]
    combos = [_combo("A0"), _combo("A2", llm="qwen3.5:9b", mod=None)]

    async def go():
        async with httpx.AsyncClient(transport=_ollama_recorder(calls)) as http:
            return await bl.run_bench(
                combos, samples, machine="pc", gpu="RTX 2070", out_dir=tmp_path, http=http,
                llm_base_url="http://127.0.0.1:11434/v1",
                providers_factory=_fake_providers, vram_sampler=lambda: _StubVram(1234),
            )

    rows = asyncio.run(go())

    assert [(r.combo, r.sample, r.warmup) for r in rows] == [
        ("A0", "01", True), ("A0", "02", False), ("A2", "01", True), ("A2", "02", False),
    ]
    # Entre A0 e A2 (e no fim), descarrega os modelos da combinação anterior.
    models = [body["model"] for _, body in calls]
    assert models == ["qwen3.5:4b", "llama-guard3:1b", "qwen3.5:9b"]

    import csv

    with open(tmp_path / "results.csv", newline="", encoding="utf-8") as f:
        lines = list(csv.DictReader(f))
    assert len(lines) == 4
    assert list(lines[0])[-1] == "vram_peak_mib"
    assert list(lines[0])[:3] == ["combo", "sample", "machine"]
    assert {ln["vram_peak_mib"] for ln in lines} == {"1234"}
    assert (tmp_path / "replies" / "A0" / "01.wav").stat().st_size > 44

    # Append: uma 2ª rodada (ex.: sidecar com cohere-2b) soma linhas sem 2º cabeçalho.
    asyncio.run(go())
    with open(tmp_path / "results.csv", newline="", encoding="utf-8") as f:
        assert len(list(csv.DictReader(f))) == 8


class _StubVram:
    def __init__(self, peak):
        self.peak = peak

    def start(self):
        return self

    def stop(self):
        return self.peak


def test_modelo_inexistente_vira_erro_e_a_proxima_combo_roda(tmp_path):
    def ollama(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "x:99b"}, {"name": "qwen3.5:4b"}]})
        if request.url.path.endswith("/chat/completions"):
            return httpx.Response(404, json={"error": {"message": "model 'x:99b' not found"}})
        return httpx.Response(200, json={"done": True})

    transport = httpx.MockTransport(ollama)

    def factory(combo):
        if combo.id == "BAD":
            fake = FakeClient()
            llm = AsyncOpenAI(base_url="http://127.0.0.1:11434/v1", api_key="local",
                              max_retries=0, http_client=httpx.AsyncClient(transport=transport))
            return Providers(stt_client=fake, llm_client=llm, tts_client=fake, log_costs=False)
        return _providers(FakeClient())

    async def go():
        async with httpx.AsyncClient(transport=transport) as http:
            return await bl.run_bench(
                [_combo("BAD", llm="x:99b", mod=None), _combo("A0", mod=None)],
                [_sample()], machine="pc", gpu="", out_dir=tmp_path, http=http,
                llm_base_url="http://127.0.0.1:11434/v1",
                providers_factory=factory, vram_sampler=lambda: _StubVram(None),
            )

    rows = asyncio.run(go())

    assert [r.combo for r in rows] == ["BAD", "A0"]
    assert rows[0].error
    assert rows[1].error is None and rows[1].reply_pcm_bytes > 0


# ================================================ revisão final: falhas silenciosas


def test_tts_que_falha_vira_error():
    client = FakeClient()

    def boom(**kwargs):
        raise RuntimeError("Kokoro fora do ar")

    client.audio.speech.with_streaming_response.create = boom

    r = _measure(client)

    assert r.reply_pcm_bytes == 0
    assert r.error and "áudio" in r.error


def test_transcricao_vazia_vira_error():
    r = _measure(FakeClient(transcript=""))

    assert r.error and "vazia" in r.error


def test_modelo_ausente_no_ollama_vira_erro_sem_rodar(tmp_path):
    def ollama(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "qwen3.5:4b"}]})
        return httpx.Response(200, json={"done": True})

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(ollama)) as http:
            return await bl.run_bench(
                [_combo("A0")], [_sample()], machine="pc", gpu="", out_dir=tmp_path,
                http=http, llm_base_url="http://127.0.0.1:11434/v1",
                providers_factory=_fake_providers, vram_sampler=lambda: _StubVram(None),
            )

    rows = asyncio.run(go())

    assert len(rows) == 1
    assert "llama-guard3:1b" in rows[0].error
