"""Entrada do painel (`python -m launcher`, T19): segunda instância e pythonw."""
from __future__ import annotations

import io
import socket
import sys

import pytest

from launcher import __main__ as entry


def test_second_instance_only_opens_the_browser(monkeypatch):
    opened, served = [], []
    monkeypatch.setattr(entry, "port_in_use", lambda host, port: True)
    rc = entry.main(open_browser=opened.append, serve=served.append)
    assert rc == 0
    assert opened == ["http://127.0.0.1:8090"]
    assert served == []


def test_first_instance_serves_on_loopback_and_wires_exit(monkeypatch, tmp_path):
    served = []
    monkeypatch.setattr(entry, "port_in_use", lambda host, port: False)
    monkeypatch.setattr(entry, "_open_when_up", lambda url, open_browser: None)
    rc = entry.main(open_browser=lambda url: None, serve=served.append, root=tmp_path)
    assert rc == 0
    (server,) = served
    assert server.config.host == "127.0.0.1" and server.config.port == 8090
    # O botão "Encerrar painel" (POST /api/shutdown) para o uvicorn.
    from fastapi.testclient import TestClient
    app = server.config.app
    client = TestClient(app, base_url="http://127.0.0.1:8090", headers={"X-Panel": "1"})
    client.post("/api/shutdown")
    assert server.should_exit is True


def test_port_in_use_detects_a_listener():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        port = s.getsockname()[1]
        assert entry.port_in_use("127.0.0.1", port) is True
    assert entry.port_in_use("127.0.0.1", port) is False


def test_pythonw_without_console_logs_to_file(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    entry.ensure_streams(tmp_path / "logs")
    print("painel com acentuação")
    sys.stdout.flush()
    assert "acentuação" in (tmp_path / "logs" / "painel.log").read_text(encoding="utf-8")


def test_streams_left_alone_with_a_console(monkeypatch, tmp_path):
    out = io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)
    entry.ensure_streams(tmp_path / "logs")
    assert sys.stdout is out
