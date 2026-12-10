"""Testes do sidecar de STT com o backend falso (sem torch, sem GPU).

Rodar de server/sidecars/stt/: `.venv-stt/Scripts/python.exe -m pytest -q`.
"""
from __future__ import annotations

import io
import wave

import numpy as np
import pytest
from fastapi.testclient import TestClient

import app as sidecar


class FakeBackend:
    name = "fake"

    def __init__(self, reply: str = "  olá robô  ") -> None:
        self.reply = reply
        self.calls: list[tuple[np.ndarray, str | None]] = []

    def transcribe(self, audio: np.ndarray, language: str | None) -> str:
        self.calls.append((audio, language))
        return self.reply


def _wav(samples: np.ndarray, rate: int = 16000, channels: int = 1) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(samples.astype("<i2").tobytes())
    return buf.getvalue()


@pytest.fixture
def backend() -> FakeBackend:
    return FakeBackend()


@pytest.fixture
def client(backend: FakeBackend):
    with TestClient(sidecar.create_app(lambda: backend, default_language="pt")) as c:
        yield c


def _post(client: TestClient, data: bytes, **form):
    return client.post(
        "/v1/audio/transcriptions",
        files={"file": ("audio.wav", data, "audio/wav")},
        data={"model": "cohere-transcribe-2.0-nano", **form},
    )


def test_startup_aquece_com_1s_de_silencio(client, backend):
    assert len(backend.calls) == 1
    audio, language = backend.calls[0]
    assert audio.dtype == np.float32
    assert audio.shape == (16000,)
    assert not audio.any()
    assert language == "pt"


def test_health_informa_backend_carregado(client):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "backend": "fake"}


def test_transcreve_wav_16k_e_devolve_texto_sem_espacos(client, backend):
    pcm = (np.sin(np.arange(8000) / 10) * 16000).astype(np.int16)
    r = _post(client, _wav(pcm), language="pt")
    assert r.status_code == 200
    assert r.json() == {"text": "olá robô"}
    audio, language = backend.calls[-1]
    assert audio.dtype == np.float32
    assert audio.shape == (8000,)
    np.testing.assert_allclose(audio, pcm / 32768.0, atol=1e-6)
    assert language == "pt"


def test_sem_language_usa_o_default(client, backend):
    r = _post(client, _wav(np.zeros(1600, np.int16)))
    assert r.status_code == 200
    assert backend.calls[-1][1] == "pt"


def test_language_do_pedido_vence_o_default(client, backend):
    _post(client, _wav(np.zeros(1600, np.int16)), language="en")
    assert backend.calls[-1][1] == "en"


def test_estereo_vira_mono_pela_media(client, backend):
    left = np.full(1600, 1000, np.int16)
    right = np.full(1600, 3000, np.int16)
    interleaved = np.column_stack([left, right]).ravel()
    _post(client, _wav(interleaved, channels=2))
    audio = backend.calls[-1][0]
    assert audio.shape == (1600,)
    np.testing.assert_allclose(audio, 2000 / 32768.0, atol=1e-6)


def test_taxa_diferente_e_reamostrada_para_16k(client, backend):
    _post(client, _wav(np.zeros(8000, np.int16), rate=8000))  # 1 s a 8 kHz
    assert backend.calls[-1][0].shape == (16000,)


def test_arquivo_que_nao_e_wav_da_400(client, backend):
    n = len(backend.calls)
    r = _post(client, b"isto nao e um wav")
    assert r.status_code == 400
    assert len(backend.calls) == n


def test_wav_que_nao_e_16_bits_da_400(client):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(1)
        w.setframerate(16000)
        w.writeframes(b"\x80" * 1600)
    r = _post(client, buf.getvalue())
    assert r.status_code == 400


def test_load_backend_rejeita_nome_desconhecido():
    with pytest.raises(ValueError, match="STT_BACKEND"):
        sidecar.load_backend("nao-existe")


def test_load_backend_conhece_os_tres_backends():
    assert set(sidecar.BACKENDS) == {"cohere-nano", "cohere-2b", "faster-whisper"}


def test_audio_vazio_devolve_texto_vazio_sem_chamar_o_backend(client, backend):
    n = len(backend.calls)
    r = _post(client, _wav(np.zeros(800, np.int16)))  # 50 ms: curto demais
    assert r.status_code == 200
    assert r.json() == {"text": ""}
    assert len(backend.calls) == n


def test_dtype_padrao_float16_na_gpu_e_float32_na_cpu():
    assert sidecar.resolve_dtype_name("cuda", None) == "float16"
    assert sidecar.resolve_dtype_name("cpu", None) == "float32"
    assert sidecar.resolve_dtype_name("cuda", "float32") == "float32"


def test_dtype_invalido_da_erro_claro():
    with pytest.raises(ValueError, match="STT_DTYPE"):
        sidecar.resolve_dtype_name("cuda", "fp16")


def test_cohere_nao_baixa_kernels_do_hub(monkeypatch):
    """O transformers da `main` liga os "hub kernels" por padrão: no boot ele
    baixa código do Hub (liger-kernels), que exige `triton` (inexistente no
    Windows) e quebra a promessa offline. O backend precisa desligar isso."""
    import sys
    import types

    seen: dict = {}

    class _Model:
        device, dtype = "cuda", "float16"

        @classmethod
        def from_pretrained(cls, model_id, **kw):
            seen.update(kw)
            return cls()

        def eval(self):
            return self

    fake_tf = types.SimpleNamespace(
        AutoModelForSpeechSeq2Seq=_Model,
        AutoProcessor=types.SimpleNamespace(from_pretrained=lambda mid: object()),
    )
    fake_torch = types.SimpleNamespace(float16="float16", float32="float32", bfloat16="bfloat16")
    monkeypatch.setitem(sys.modules, "transformers", fake_tf)
    monkeypatch.setitem(sys.modules, "torch", fake_torch)

    sidecar.CohereBackend("cohere-nano", "CohereLabs/cohere-transcribe-2.0-nano", "cuda")
    assert seen.get("use_kernels") is False
