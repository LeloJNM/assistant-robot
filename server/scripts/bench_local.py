"""Benchmark do engine `local` (item 2.7, PARTE 4): PC × Kaggle.

Roda cada WAV de uma pasta por cada combinação de modelos (`bench_combos.json`)
pelo MESMO caminho do turno do robô (`Providers` + `run_pipeline`, persona e
config padrão), e não por chamadas soltas: os tempos medidos são os do robô.

Entrada: `NN.wav` (16 kHz mono 16-bit, de preferência gravado pela ESP com
`BENCH_RECORD_DIR`) e, ao lado, `NN.txt` com a transcrição de referência.
Saída: `results.csv` (uma linha por WAV × combinação) e `replies/<combo>/<NN>.wav`.

Uso (da raiz do repo ou de `server/`):
    python -m server.scripts.bench_local --wavs DIR --machine pc --out DIR
    python -m scripts.bench_local --wavs DIR --machine kaggle --out DIR

As URLs dos serviços são as `LOCAL_*_BASE_URL` de sempre (`server/.env`).
Design: docs/superpowers/specs/2026-12-11-benchmark-pc-vs-kaggle-design.md
"""
from __future__ import annotations

import json
import re
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# O servidor importa como `app.*` (pytest roda de server/). Rodando como
# `python -m server.scripts.bench_local` da raiz, `server/` entra no path para
# existir UMA cópia só de `app` (e do `settings`).
_SERVER_DIR = Path(__file__).resolve().parents[1]
if str(_SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(_SERVER_DIR))

import jiwer  # noqa: E402

from app.config import settings  # noqa: E402
from app.context.provider import NoOpContextProvider  # noqa: E402
from app.models import DeviceConfig  # noqa: E402
from app.moderation.policy import (  # noqa: E402
    LlamaGuardModerationPolicy,
    ModerationPolicy,
    NoOpModerationPolicy,
)
from app.pipeline.engine import resolve_local_voice  # noqa: E402
from app.pipeline.orchestrator import run_pipeline  # noqa: E402
from app.pipeline.providers import Providers  # noqa: E402

DEFAULT_COMBOS = Path(__file__).with_name("bench_combos.json")


# ------------------------------------------------------------------ dados


@dataclass(frozen=True)
class Sample:
    name: str
    wav: bytes
    reference: str | None


@dataclass(frozen=True)
class Combo:
    id: str
    stt_backend: str
    llm_model: str
    llm_extra_body: dict = field(default_factory=dict)
    moderation_model: str | None = None
    tts_voice: str = "pf_dora"
    machines: list[str] = field(default_factory=list)


@dataclass
class TurnResult:
    """Uma linha do CSV. A ordem dos campos é a ordem das colunas."""

    combo: str
    sample: str
    machine: str
    gpu: str
    warmup: bool
    transcript: str
    wer: float | None
    stt_s: float | None
    first_token_s: float | None
    first_audio_s: float | None
    total_s: float
    reply_pcm_bytes: int
    error: str | None


def load_samples(folder: Path) -> list[Sample]:
    """`*.wav` em ordem de nome; `NN.txt` ao lado vira a referência."""
    samples = []
    for wav in sorted(Path(folder).glob("*.wav")):
        txt = wav.with_suffix(".txt")
        reference = txt.read_text(encoding="utf-8").strip() if txt.exists() else None
        samples.append(Sample(name=wav.stem, wav=wav.read_bytes(), reference=reference))
    return samples


def load_combos(path: Path = DEFAULT_COMBOS) -> list[Combo]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return [Combo(**c) for c in data["combos"]]


# -------------------------------------------------------------------- WER

_PUNCT = re.compile(r"[^\w\s]")


def _normalize(text: str) -> str:
    return " ".join(_PUNCT.sub(" ", text.lower()).split())


def wer(reference: str, hypothesis: str) -> float:
    """WER com minúsculas e sem pontuação (acentos contam: `robo` ≠ `robô`)."""
    ref, hyp = _normalize(reference), _normalize(hypothesis)
    if not ref:
        return 0.0 if not hyp else 1.0
    return float(jiwer.wer(ref, hyp or ""))


# ------------------------------------------------------- serviços da combo


def _client(base_url: str) -> Any:
    from openai import AsyncOpenAI

    # Igual ao engine local: api_key ignorada e sem retry (um retry repetiria a
    # inferência e distorceria o tempo medido).
    return AsyncOpenAI(base_url=base_url, api_key="local", max_retries=0)


def providers_for(combo: Combo) -> Providers:
    """Os `Providers` do engine local, com o LLM e a voz da combinação."""
    return Providers(
        stt_client=_client(settings.local_stt_base_url),
        llm_client=_client(settings.local_llm_base_url),
        tts_client=_client(settings.local_tts_base_url),
        stt_model=combo.stt_backend,  # o sidecar ignora: serve o backend do boot
        stt_language=settings.local_stt_language or None,
        llm_model=combo.llm_model,
        llm_extra_body=combo.llm_extra_body or None,
        tts_model=settings.local_tts_model,
        tts_rate=settings.local_tts_sample_rate,
        resolve_voice=resolve_local_voice,
        log_costs=False,
    )


def moderation_for(combo: Combo, llm_client: Any) -> ModerationPolicy:
    if combo.moderation_model is None:
        return NoOpModerationPolicy()
    return LlamaGuardModerationPolicy(llm_client, combo.moderation_model)


def config_for(combo: Combo) -> DeviceConfig:
    """A config padrão do device (persona, moderação), com a voz da combinação."""
    return DeviceConfig(voice=combo.tts_voice, voice_engine="local")


# ---------------------------------------------------------------- medição


async def measure_turn(
    providers: Providers,
    moderation: ModerationPolicy,
    sample: Sample,
    config: DeviceConfig,
    *,
    combo: str = "",
    machine: str = "",
    gpu: str = "",
    warmup: bool = False,
    pcm_sink: bytearray | None = None,
) -> TurnResult:
    """Um turno medido. Os tempos são segundos desde o envio do WAV até o
    evento `transcription`, o 1º `token`, o 1º `pcm` e o fim do pipeline.

    Nunca levanta: uma falha (evento `error` ou exceção) vira `error` na linha,
    para a rodada seguir com o próximo WAV.
    """
    stt_s = first_token_s = first_audio_s = None
    transcript = ""
    error: str | None = None
    pcm_bytes = 0
    t0 = time.perf_counter()
    try:
        async for ev in run_pipeline(
            providers, "bench", sample.wav, config, NoOpContextProvider(), moderation, []
        ):
            now = time.perf_counter() - t0
            if ev["kind"] == "pcm":
                if first_audio_s is None:
                    first_audio_s = now
                pcm_bytes += len(ev["data"])
                if pcm_sink is not None:
                    pcm_sink.extend(ev["data"])
                continue
            data = ev["data"]
            kind = data.get("type")
            if kind == "transcription":
                stt_s = now
                transcript = data.get("text", "")
            elif kind == "token" and first_token_s is None:
                first_token_s = now
            elif kind == "error" and error is None:
                error = data.get("text") or "error"
    except Exception as exc:  # a rodada não para por causa de um turno
        error = f"{type(exc).__name__}: {exc}"
    total_s = time.perf_counter() - t0

    has_wer = sample.reference is not None and stt_s is not None
    return TurnResult(
        combo=combo,
        sample=sample.name,
        machine=machine,
        gpu=gpu,
        warmup=warmup,
        transcript=transcript,
        wer=wer(sample.reference, transcript) if has_wer else None,
        stt_s=stt_s,
        first_token_s=first_token_s,
        first_audio_s=first_audio_s,
        total_s=total_s,
        reply_pcm_bytes=pcm_bytes,
        error=error,
    )
