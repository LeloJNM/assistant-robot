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

import argparse
import asyncio
import csv
import dataclasses
import json
import re
import subprocess
import sys
import threading
import time
import wave
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# O servidor importa como `app.*` (pytest roda de server/). Rodando como
# `python -m server.scripts.bench_local` da raiz, `server/` entra no path para
# existir UMA cópia só de `app` (e do `settings`).
_SERVER_DIR = Path(__file__).resolve().parents[1]
if str(_SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(_SERVER_DIR))

import httpx  # noqa: E402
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
    # Falhas que o pipeline engole sem evento `error` (o `_speak` ignora a frase
    # que falha no TTS) ou que não são um turno de verdade: sem isso a linha
    # entraria no relatório com um `total_s` curto e "0 erros".
    if error is None and stt_s is not None:
        if not transcript.strip():
            error = "transcrição vazia"
        elif pcm_bytes == 0:
            error = "sem áudio na resposta (TTS falhou?)"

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


# -------------------------------------------------------------- seleção


def select_combos(combos: list[Combo], machine: str, backend: str | None) -> list[Combo]:
    """As combinações desta máquina cujo STT é o que o sidecar serve agora.

    O sidecar carrega um backend só (STT_BACKEND); para comparar Nano e 2B,
    reinicia-se o sidecar com o outro backend e roda-se o script de novo.
    """
    return [c for c in combos if machine in c.machines and c.stt_backend == backend]


def _service_root(base_url: str) -> str:
    """`http://host:porta/v1` → `http://host:porta` (health e API nativa do Ollama)."""
    root = base_url.rstrip("/")
    return root[: -len("/v1")] if root.endswith("/v1") else root


async def stt_backend(http: httpx.AsyncClient, stt_base_url: str) -> str | None:
    """O backend que o sidecar de STT carregou no boot (`GET /health`)."""
    try:
        resp = await http.get(f"{_service_root(stt_base_url)}/health", timeout=5)
        resp.raise_for_status()
        return resp.json().get("backend")
    except (httpx.HTTPError, ValueError) as exc:
        print(f"[BENCH] sidecar de STT fora do ar ({exc})")
        return None


def _combo_models(combo: Combo) -> list[str]:
    return [combo.llm_model] + ([combo.moderation_model] if combo.moderation_model else [])


async def missing_models(http: httpx.AsyncClient, llm_base_url: str, combo: Combo) -> list[str]:
    """Os modelos da combinação que o Ollama não tem (`GET /api/tags`).

    O Llama Guard é fail-open: sem o modelo, a combinação seria medida SEM
    moderação e nada apareceria no CSV. Se a lista não puder ser lida, não
    bloqueia (o erro aparece no turno).
    """
    try:
        resp = await http.get(f"{_service_root(llm_base_url)}/api/tags", timeout=10)
        resp.raise_for_status()
        listed = resp.json()["models"]
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        print(f"[BENCH] não consegui listar os modelos do Ollama ({exc})")
        return []
    names = {m.get("name") for m in listed} | {m.get("model") for m in listed}
    return [m for m in _combo_models(combo) if m not in names]


async def unload_models(http: httpx.AsyncClient, llm_base_url: str, combo: Combo) -> None:
    """Tira da VRAM os modelos da combinação (`keep_alive: 0` na API do Ollama),
    para a próxima combinação medir com a GPU livre."""
    for model in _combo_models(combo):
        try:
            await http.post(
                f"{_service_root(llm_base_url)}/api/generate",
                json={"model": model, "keep_alive": 0},
                timeout=30,
            )
        except httpx.HTTPError as exc:
            print(f"[BENCH] falha ao descarregar {model}: {exc}")


# ------------------------------------------------------------------- VRAM

_NVSMI_USED = ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"]


def parse_nvidia_smi(text: str) -> int:
    """MiB usados, somando todas as GPUs (uma linha por GPU)."""
    return sum(int(line.strip()) for line in text.splitlines() if line.strip())


def gpu_name() -> str:
    """O nome das GPUs (`nvidia-smi`), ex.: `Tesla T4 + Tesla T4`. Vazio sem GPU."""
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
            capture_output=True, text=True, timeout=10, check=True,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return ""
    return " + ".join(line.strip() for line in out.splitlines() if line.strip())


class VramSampler:
    """Thread que lê o `nvidia-smi` a cada `interval` s e guarda o pico da soma."""

    def __init__(self, interval: float = 0.5) -> None:
        self._interval = interval
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.peak: int | None = None

    def _sample(self) -> None:
        try:
            out = subprocess.run(
                _NVSMI_USED, capture_output=True, text=True, timeout=5, check=True
            ).stdout
            used = parse_nvidia_smi(out)
        except (OSError, subprocess.SubprocessError, ValueError):
            return
        self.peak = used if self.peak is None else max(self.peak, used)

    def _run(self) -> None:
        while not self._stop.is_set():
            self._sample()
            self._stop.wait(self._interval)

    def start(self) -> "VramSampler":
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        return self

    def stop(self) -> int | None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=10)
        return self.peak


# ---------------------------------------------------------------- rodada

CSV_COLUMNS = [f.name for f in dataclasses.fields(TurnResult)] + ["vram_peak_mib"]


def append_csv(path: Path, rows: list[TurnResult], vram_peak_mib: int | None) -> None:
    """Acrescenta as linhas (cabeçalho só se o arquivo é novo): as rodadas com
    Nano e com 2B vão para o mesmo `results.csv`."""
    new = not path.exists() or path.stat().st_size == 0
    with open(path, "a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_COLUMNS)
        if new:
            writer.writeheader()
        for row in rows:
            data = dataclasses.asdict(row)
            data["vram_peak_mib"] = "" if vram_peak_mib is None else vram_peak_mib
            writer.writerow({k: "" if v is None else v for k, v in data.items()})


def write_reply(path: Path, pcm: bytes) -> None:
    """PCM16 16 kHz mono (o que sai para a ESP) como WAV, para ouvir a voz."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(settings.output_sample_rate)
        w.writeframes(pcm)


async def run_bench(
    combos: list[Combo],
    samples: list[Sample],
    *,
    machine: str,
    gpu: str,
    out_dir: Path,
    http: httpx.AsyncClient,
    llm_base_url: str,
    providers_factory: Callable[[Combo], Providers] = providers_for,
    vram_sampler: Callable[[], Any] = VramSampler,
) -> list[TurnResult]:
    """Cada combinação × cada WAV. O 1º WAV de cada combinação é o aquecimento
    (`warmup=True`, fica fora do relatório). Depois de cada combinação, os
    modelos dela saem da VRAM. Uma falha vira linha com `error`, e a rodada segue.
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    all_rows: list[TurnResult] = []
    for combo in combos:
        print(f"[BENCH] {combo.id}: {combo.llm_model} | STT {combo.stt_backend} | "
              f"moderação {combo.moderation_model or 'desligada'}")
        missing = await missing_models(http, llm_base_url, combo)
        if missing:
            error = f"modelo ausente no Ollama: {', '.join(missing)} (ollama pull)"
            print(f"[BENCH] {combo.id} pulada: {error}")
            rows = [
                TurnResult(combo=combo.id, sample=s.name, machine=machine, gpu=gpu,
                           warmup=(i == 0), transcript="", wer=None, stt_s=None,
                           first_token_s=None, first_audio_s=None, total_s=0.0,
                           reply_pcm_bytes=0, error=error)
                for i, s in enumerate(samples)
            ]
            append_csv(out_dir / "results.csv", rows, None)
            all_rows.extend(rows)
            continue
        providers = providers_factory(combo)
        moderation = moderation_for(combo, providers.llm_client)
        config = config_for(combo)
        sampler = vram_sampler().start()
        rows: list[TurnResult] = []
        try:
            for i, sample in enumerate(samples):
                pcm = bytearray()
                row = await measure_turn(
                    providers, moderation, sample, config,
                    combo=combo.id, machine=machine, gpu=gpu, warmup=(i == 0), pcm_sink=pcm,
                )
                rows.append(row)
                if pcm:
                    write_reply(out_dir / "replies" / combo.id / f"{sample.name}.wav", bytes(pcm))
                print(f"[BENCH]   {sample.name}{' (aquecimento)' if row.warmup else ''}: "
                      f"1º áudio {'-' if row.first_audio_s is None else f'{row.first_audio_s:.2f}'} s"
                      f"{' ERRO ' + row.error if row.error else ''}")
        finally:
            peak = sampler.stop()
            append_csv(out_dir / "results.csv", rows, peak)
            await unload_models(http, llm_base_url, combo)
        all_rows.extend(rows)
    return all_rows


# -------------------------------------------------------------------- CLI


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="bench_local",
        description="Benchmark do engine local (item 2.7): WAVs × combinações de modelos.",
    )
    p.add_argument("--wavs", type=Path, required=True, help="pasta com NN.wav e NN.txt")
    p.add_argument("--machine", choices=["pc", "kaggle"], required=True)
    p.add_argument("--out", type=Path, required=True, help="pasta de saída (results.csv, replies/)")
    p.add_argument("--combos", type=Path, default=DEFAULT_COMBOS, help="JSON das combinações")
    return p.parse_args(argv)


async def _amain(args: argparse.Namespace) -> int:
    samples = load_samples(args.wavs)
    if not samples:
        print(f"[BENCH] nenhum .wav em {args.wavs}")
        return 2
    gpu = gpu_name()
    async with httpx.AsyncClient() as http:
        backend = await stt_backend(http, settings.local_stt_base_url)
        combos = load_combos(args.combos)
        chosen = select_combos(combos, args.machine, backend)
        for c in combos:
            if c not in chosen:
                why = (f"não roda em {args.machine}" if args.machine not in c.machines
                       else f"STT {c.stt_backend} ≠ sidecar {backend}")
                print(f"[BENCH] {c.id} pulada: {why}")
        if not chosen:
            print("[BENCH] nenhuma combinação para rodar")
            return 2
        print(f"[BENCH] {len(samples)} WAVs × {len(chosen)} combinações | máquina {args.machine}"
              f" | GPU {gpu or '?'} | STT {backend}")
        await run_bench(
            chosen, samples, machine=args.machine, gpu=gpu, out_dir=args.out, http=http,
            llm_base_url=settings.local_llm_base_url,
        )
    print(f"[BENCH] resultados em {args.out / 'results.csv'}")
    return 0


def main(argv: list[str] | None = None) -> int:
    return asyncio.run(_amain(_parse_args(argv)))


if __name__ == "__main__":
    raise SystemExit(main())
