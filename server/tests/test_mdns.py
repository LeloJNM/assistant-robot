"""Anúncio do servidor por mDNS (item 2.7, PARTE 5 / T16).

O zeroconf real abre sockets multicast; aqui ele é trocado por um dublê que só
registra o que recebeu. O contrato com o firmware é: tipo `_robotvoice._tcp`,
porta do servidor e o IP da LAN.
"""
from __future__ import annotations

import asyncio
import socket

from fastapi.testclient import TestClient

from app import mdns
from app.config import settings
from app.main import app
from app.mdns import SERVICE_TYPE, MdnsAnnouncer


class FakeZeroconf:
    """Dublê do AsyncZeroconf: guarda as chamadas, não toca na rede."""

    instances: list["FakeZeroconf"] = []

    def __init__(self, fail_register: bool = False) -> None:
        self.registered = []
        self.unregistered = []
        self.closed = False
        self.fail_register = fail_register
        FakeZeroconf.instances.append(self)

    async def async_register_service(self, info):
        if self.fail_register:
            raise OSError("multicast indisponível")
        self.registered.append(info)

    async def async_unregister_service(self, info):
        self.unregistered.append(info)

    async def async_close(self):
        self.closed = True


def test_service_info_has_contract_with_firmware():
    ann = MdnsAnnouncer(port=8000, ip="192.168.0.3", hostname="pc-lelo", zc_factory=FakeZeroconf)
    info = ann.service_info()

    assert SERVICE_TYPE == "_robotvoice._tcp.local."
    assert info.type == SERVICE_TYPE
    assert info.name == "pc-lelo." + SERVICE_TYPE
    assert info.port == 8000
    assert info.addresses == [socket.inet_aton("192.168.0.3")]
    assert info.properties[b"path"] == b"/esp32/voice"


def test_start_registers_and_stop_unregisters():
    zc = FakeZeroconf()
    ann = MdnsAnnouncer(port=8123, ip="10.0.0.5", hostname="pc", zc_factory=lambda: zc)

    async def run():
        assert await ann.start() is True
        await ann.stop()

    asyncio.run(run())
    assert len(zc.registered) == 1 and zc.registered[0].port == 8123
    assert zc.unregistered == zc.registered
    assert zc.closed


def test_register_failure_is_fail_open(capsys):
    zc = FakeZeroconf(fail_register=True)
    ann = MdnsAnnouncer(port=8000, ip="10.0.0.5", hostname="pc", zc_factory=lambda: zc)

    async def run():
        ok = await ann.start()
        await ann.stop()  # não pode levantar depois de um start que falhou
        return ok

    assert asyncio.run(run()) is False
    assert zc.closed
    assert "[MDNS]" in capsys.readouterr().out


def test_resolve_ip_prefers_configured_value(monkeypatch):
    monkeypatch.setattr(mdns, "_default_route_ip", lambda: "26.1.2.3")
    assert mdns.resolve_advertise_ip("192.168.0.3") == "192.168.0.3"
    assert mdns.resolve_advertise_ip("") == "26.1.2.3"


def test_hostname_is_dns_label_safe():
    assert mdns.service_hostname("PC do Lelo_01.lan") == "pc-do-lelo-01"
    assert mdns.service_hostname("") == "robot-server"


def test_lifespan_announces_when_enabled(monkeypatch):
    FakeZeroconf.instances.clear()
    monkeypatch.setattr(settings, "mdns_enabled", True)
    monkeypatch.setattr(settings, "mdns_advertise_ip", "192.168.0.3")
    monkeypatch.setattr(mdns, "AsyncZeroconf", FakeZeroconf)

    with TestClient(app) as c:
        assert c.get("/health").status_code == 200
        zc = FakeZeroconf.instances[-1]
        assert len(zc.registered) == 1
        assert zc.registered[0].port == settings.port

    assert zc.unregistered == zc.registered and zc.closed


def test_lifespan_does_not_announce_when_disabled(monkeypatch):
    FakeZeroconf.instances.clear()
    monkeypatch.setattr(settings, "mdns_enabled", False)
    monkeypatch.setattr(mdns, "AsyncZeroconf", FakeZeroconf)

    with TestClient(app) as c:
        assert c.get("/health").status_code == 200

    assert FakeZeroconf.instances == []
