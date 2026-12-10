"""Gravação dos WAVs recebidos da ESP para o benchmark (item 2.7, T11).

Com `BENCH_RECORD_DIR` definido, cada WAV que chega pela WS é salvo como
`<device_id>_<AAAAMMDD-HHMMSS>.wav` antes do turno. Vazio (o padrão) não grava.
O engine é trocado por um dublê: o que importa aqui é o arquivo, não o turno.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.auth import create_device_token
from app.config import settings
from app.main import app

DEVICE = "robot-abc123"
WAV = b"RIFF" + bytes(range(256)) * 4


class _DoneEngine:
    """Engine mínimo: só devolve `done`, sem tocar em API nenhuma."""

    def __init__(self) -> None:
        self.turns = 0

    async def run_turn(self, client, device_id, wav, config, ctx, moderation, history):
        self.turns += 1
        yield {"kind": "text", "data": {"type": "done"}}


@pytest.fixture
def client(tmp_path, monkeypatch, seed_store):
    path = tmp_path / "devices.db"
    seed_store(path, {DEVICE: {"secret": "s", "config": {}}})
    monkeypatch.setattr(settings, "device_store_path", str(path))
    with TestClient(app) as c:
        engine = _DoneEngine()
        monkeypatch.setitem(app.state.engines, "discrete", engine)
        c.engine = engine
        yield c


def _turn(client, wav: bytes) -> None:
    token = create_device_token(DEVICE)
    with client.websocket_connect(f"/esp32/voice?token={token}") as ws:
        ws.send_bytes(wav)
        assert ws.receive_json() == {"type": "done"}


def test_com_pasta_definida_grava_o_wav_recebido(client, tmp_path, monkeypatch):
    rec = tmp_path / "rec"  # ainda não existe: o servidor cria
    monkeypatch.setattr(settings, "bench_record_dir", str(rec))

    _turn(client, WAV)

    files = list(rec.glob("*.wav"))
    assert len(files) == 1
    assert files[0].read_bytes() == WAV
    assert files[0].name.startswith(f"{DEVICE}_")
    stamp = files[0].stem.removeprefix(f"{DEVICE}_")
    assert len(stamp) == 15 and stamp[8] == "-"  # AAAAMMDD-HHMMSS
    assert client.engine.turns == 1


def test_dois_turnos_no_mesmo_segundo_nao_se_sobrescrevem(client, tmp_path, monkeypatch):
    rec = tmp_path / "rec"
    monkeypatch.setattr(settings, "bench_record_dir", str(rec))

    _turn(client, WAV)
    _turn(client, WAV[::-1])

    contents = sorted(f.read_bytes() for f in rec.glob("*.wav"))
    assert contents == sorted([WAV, WAV[::-1]])


def test_sem_pasta_nada_e_gravado(client, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "bench_record_dir", "")
    monkeypatch.chdir(tmp_path)

    _turn(client, WAV)

    assert list(tmp_path.rglob("*.wav")) == []
    assert client.engine.turns == 1


def test_device_id_nao_escapa_da_pasta(tmp_path):
    from app.ws.voice import _record_wav

    rec = tmp_path / "rec"
    path = _record_wav(rec, "../../fora\x00x", WAV)

    assert path is not None
    assert path.parent == rec
    assert path.read_bytes() == WAV
    assert list(tmp_path.glob("*.wav")) == []
