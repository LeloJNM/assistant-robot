"""Sidecar de STT local (item 2.7): fala o formato da OpenAI em localhost.

`POST /v1/audio/transcriptions` (multipart `file`, `model`, `language`) devolve
`{"text": ...}`, o mesmo que `server/app/pipeline/stt.py` já consome. Assim o
engine `local` só troca o `base_url` do `AsyncOpenAI`.

Roda num venv próprio (`.venv-stt`, Python 3.12) porque torch/transformers não
acompanham o Python 3.14 do servidor. Subir de `server/sidecars/stt/`:

    .venv-stt/Scripts/python.exe -m uvicorn app:app --host 127.0.0.1 --port 8001

Env:
- `STT_BACKEND`: `cohere-nano` (default), `cohere-2b` ou `faster-whisper`.
- `STT_MODEL_ID`: troca o repo do Hugging Face do backend escolhido.
- `STT_LANGUAGE`: idioma quando o pedido não manda um (default `pt`).
- `STT_DEVICE`: `cuda` (default) ou `cpu`.
- `STT_DTYPE`: dtype do Cohere: `float16` (default na GPU; a RTX 2070 é Turing e
  não tem bf16 nativo), `bfloat16` (Ampere ou mais nova) ou `float32` (default na CPU).
"""
from __future__ import annotations

import io
import os
import threading
import wave
from contextlib import asynccontextmanager
from typing import Callable, Protocol

import numpy as np
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool

SAMPLE_RATE = 16000
# Abaixo disso não há fala para transcrever: devolve "" sem ocupar a GPU (e sem
# arriscar um erro do modelo, que viraria 500).
MIN_SAMPLES = SAMPLE_RATE // 10  # 100 ms
_DTYPES = ("float16", "bfloat16", "float32")


def resolve_dtype_name(device: str, env_value: str | None) -> str:
    """dtype do Cohere: `STT_DTYPE` se vier; senão float16 na GPU (a RTX 2070 não
    tem bf16 nativo) e float32 na CPU (fp16 na CPU é lento ou sem suporte)."""
    if env_value:
        if env_value not in _DTYPES:
            raise ValueError(f"STT_DTYPE inválido: {env_value!r} (use um de {_DTYPES})")
        return env_value
    return "float32" if device == "cpu" else "float16"


class Backend(Protocol):
    name: str

    def transcribe(self, audio: np.ndarray, language: str | None) -> str:
        """`audio`: float32 mono 16 kHz em [-1, 1]. Devolve o texto."""


# ---------------------------------------------------------------- backends
# Os imports pesados (torch, transformers, faster_whisper) ficam dentro dos
# construtores: os testes e o /health não dependem deles.


class CohereBackend:
    """Cohere Transcribe 2.0 via transformers (model card, Quick Start)."""

    def __init__(self, name: str, model_id: str, device: str) -> None:
        import torch
        from transformers import AutoModelForSpeechSeq2Seq, AutoProcessor

        self.name = name
        self.model_id = model_id
        self.processor = AutoProcessor.from_pretrained(model_id)
        dtype = getattr(torch, resolve_dtype_name(device, os.environ.get("STT_DTYPE")))
        self.model = AutoModelForSpeechSeq2Seq.from_pretrained(
            model_id,
            device_map=device,
            dtype=dtype,
            # O transformers da `main` liga os "hub kernels" por padrão: baixa
            # código do Hub no boot (liger-kernels), que exige `triton`, que
            # não existe no Windows. Offline, o código fica no venv.
            use_kernels=False,
        )
        self.model.eval()
        self._torch = torch

    def transcribe(self, audio: np.ndarray, language: str | None) -> str:
        inputs = self.processor.apply_transcription_request(audio, language=language)
        inputs = inputs.to(self.model.device, dtype=self.model.dtype)
        with self._torch.inference_mode():
            outputs = self.model.generate(**inputs)
        return self.processor.decode(
            outputs, skip_special_tokens=True, audio_chunk_index=inputs.get("audio_chunk_index")
        )[0]


class FasterWhisperBackend:
    """Linha de base: faster-whisper large-v3-turbo (CTranslate2)."""

    def __init__(self, name: str, model_id: str, device: str) -> None:
        from faster_whisper import WhisperModel

        self.name = name
        self.model_id = model_id
        compute = "float16" if device == "cuda" else "int8"
        self.model = WhisperModel(model_id, device=device, compute_type=compute)

    def transcribe(self, audio: np.ndarray, language: str | None) -> str:
        segments, _info = self.model.transcribe(audio, language=language, beam_size=1)
        return "".join(s.text for s in segments)


BACKENDS: dict[str, tuple[type, str]] = {
    "cohere-nano": (CohereBackend, "CohereLabs/cohere-transcribe-2.0-nano"),
    "cohere-2b": (CohereBackend, "CohereLabs/cohere-transcribe-2.0"),
    "faster-whisper": (FasterWhisperBackend, "mobiuslabsgmbh/faster-whisper-large-v3-turbo"),
}


def load_backend(name: str | None = None) -> Backend:
    name = name or os.environ.get("STT_BACKEND", "cohere-nano")
    if name not in BACKENDS:
        raise ValueError(f"STT_BACKEND desconhecido: {name!r} (use um de {sorted(BACKENDS)})")
    cls, default_id = BACKENDS[name]
    model_id = os.environ.get("STT_MODEL_ID") or default_id
    device = os.environ.get("STT_DEVICE", "cuda")
    return cls(name, model_id, device)


# ---------------------------------------------------------------- áudio


def decode_wav(data: bytes) -> np.ndarray:
    """WAV PCM 16-bit (qualquer taxa, mono ou estéreo) → float32 mono 16 kHz."""
    try:
        with wave.open(io.BytesIO(data), "rb") as w:
            channels, width, rate = w.getnchannels(), w.getsampwidth(), w.getframerate()
            frames = w.readframes(w.getnframes())
    except (wave.Error, EOFError) as e:
        raise ValueError(f"arquivo não é um WAV válido: {e}") from e
    if width != 2:
        raise ValueError(f"só WAV PCM 16-bit é aceito (veio {8 * width}-bit)")
    audio = np.frombuffer(frames, dtype="<i2").astype(np.float32) / 32768.0
    if channels > 1:
        audio = audio.reshape(-1, channels).mean(axis=1)
    if rate != SAMPLE_RATE and audio.size:
        # Interpolação linear, sem filtro anti-aliasing: suficiente para um WAV
        # avulso de teste; a ESP já manda 16 kHz e não passa por aqui.
        n_out = round(audio.size * SAMPLE_RATE / rate)
        t_out = np.arange(n_out) * (rate / SAMPLE_RATE)
        audio = np.interp(t_out, np.arange(audio.size), audio).astype(np.float32)
    return np.ascontiguousarray(audio, dtype=np.float32)


# ---------------------------------------------------------------- app


def create_app(
    backend_factory: Callable[[], Backend] = load_backend,
    default_language: str | None = None,
) -> FastAPI:
    language_default = default_language or os.environ.get("STT_LANGUAGE", "pt")
    # A GPU atende um pedido por vez; o lock evita duas inferências simultâneas
    # disputando VRAM (a ESP manda um turno por vez de qualquer forma).
    lock = threading.Lock()
    state: dict = {}

    def _run(audio: np.ndarray, language: str | None) -> str:
        with lock:
            return state["backend"].transcribe(audio, language)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        backend = await run_in_threadpool(backend_factory)
        state["backend"] = backend
        # Aquecimento: a 1ª inferência compila kernels/aloca VRAM; paga no boot.
        await run_in_threadpool(_run, np.zeros(SAMPLE_RATE, np.float32), language_default)
        print(f"[STT] backend={backend.name} pronto (idioma padrão={language_default})")
        yield

    app = FastAPI(title="Robot STT sidecar", lifespan=lifespan)

    @app.get("/health")
    async def health() -> dict:
        return {"status": "ok", "backend": state["backend"].name}

    @app.post("/v1/audio/transcriptions")
    async def transcriptions(
        file: UploadFile = File(...),
        model: str | None = Form(None),
        language: str | None = Form(None),
    ) -> dict:
        # `model` é aceito por compatibilidade com o cliente OpenAI e ignorado:
        # o sidecar serve o backend carregado no boot (STT_BACKEND).
        try:
            audio = decode_wav(await file.read())
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        if audio.size < MIN_SAMPLES:
            return {"text": ""}
        text = await run_in_threadpool(_run, audio, language or language_default)
        return {"text": (text or "").strip()}

    return app


# `uvicorn app:app` usa este objeto. Criá-lo não carrega o modelo: isso só
# acontece no lifespan, quando o servidor sobe (os testes montam o próprio app).
app = create_app()
