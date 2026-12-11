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


# --- Rodada de correções da revisão final (PARTE 5) ---

def test_invalid_or_loopback_ip_is_rejected(monkeypatch):
    monkeypatch.setattr(mdns, "_default_route_ip", lambda: "192.168.0.3")
    assert mdns.resolve_advertise_ip("pc.lan") is None
    assert mdns.resolve_advertise_ip("::1") is None
    assert mdns.resolve_advertise_ip("127.0.0.1") is None
    monkeypatch.setattr(mdns, "_default_route_ip", lambda: "127.0.0.1")
    assert mdns.resolve_advertise_ip("") is None


def test_start_without_ip_skips_announcing(capsys):
    created = []
    ann = MdnsAnnouncer(port=8000, ip=None, hostname="pc", zc_factory=lambda: created.append(1))

    async def run():
        ok = await ann.start()
        await ann.stop()
        return ok

    assert asyncio.run(run()) is False
    assert created == []
    assert "[MDNS]" in capsys.readouterr().out


def test_start_never_raises_on_bad_service_info():
    zc = FakeZeroconf()
    ann = MdnsAnnouncer(port=8000, ip="999.1.1.1", hostname="pc", zc_factory=lambda: zc)
    assert asyncio.run(ann.start()) is False
    assert zc.registered == []


def test_lifespan_boots_with_invalid_advertise_ip(monkeypatch):
    FakeZeroconf.instances.clear()
    monkeypatch.setattr(settings, "mdns_enabled", True)
    monkeypatch.setattr(settings, "mdns_advertise_ip", "pc.lan")
    monkeypatch.setattr(mdns, "AsyncZeroconf", FakeZeroconf)

    with TestClient(app) as c:
        assert c.get("/health").status_code == 200

    assert all(zc.registered == [] for zc in FakeZeroconf.instances)
