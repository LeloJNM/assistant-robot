"""Anúncio do servidor na LAN por mDNS (item 2.7, PARTE 5 / T16).

A ESP com `serverUrl = "auto"` procura o serviço `_robotvoice._tcp` e monta
`http://<ip>:<porta>` com a resposta, então o IP do PC pode mudar (DHCP) sem
reprovisionar o robô.

Liga com `MDNS_ENABLED=true` (o `Iniciar Robot Server (LAN).bat` já liga). Como
o `local_health.py`, é fail-open: sem multicast (firewall, sem rede) o servidor
sobe igual e o log mostra uma linha `[MDNS]`; o robô cai no último IP salvo ou
numa URL fixa.
"""
from __future__ import annotations

import ipaddress
import re
import socket
from collections.abc import Callable

from zeroconf import ServiceInfo
from zeroconf.asyncio import AsyncZeroconf

SERVICE_TYPE = "_robotvoice._tcp.local."
WS_PATH = "/esp32/voice"


def _default_route_ip() -> str:
    """IP da interface da rota padrão. O `connect` de UDP não envia pacote nenhum:
    só faz o SO escolher a interface. O alvo é público de propósito: um alvo
    privado (10.x) escolheria a interface de uma rota 10/8 (VPN, hotspot), não a
    rota padrão. Sem rota, cai no loopback (rejeitado em resolve_advertise_ip)."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
        except OSError:
            return "127.0.0.1"


def resolve_advertise_ip(configured: str) -> str | None:
    """`MDNS_ADVERTISE_IP` ganha. Serve quando uma VPN (ex.: Radmin, 26.x) fica com
    a rota padrão e o IP certo é o do Wi-Fi.

    Devolve None (não anunciar) para um IP que não é IPv4 válido ou é loopback:
    anunciar 127.0.0.1 (PC sem rede no boot) faria o robô salvar um IP inútil."""
    raw = configured.strip() or _default_route_ip()
    try:
        ip = ipaddress.IPv4Address(raw)
    except ValueError:
        print(f"[MDNS] IP inválido para anunciar: {raw!r} (MDNS_ADVERTISE_IP aceita só IPv4)")
        return None
    if ip.is_loopback or ip.is_unspecified:
        print(f"[MDNS] Sem IP de rede para anunciar ({raw}); o PC está sem rede?")
        return None
    return str(ip)


def service_hostname(raw: str) -> str:
    """Rótulo DNS seguro a partir do nome do PC (minúsculas, letras, dígitos e `-`)."""
    label = raw.split(".")[0].lower()
    label = re.sub(r"[^a-z0-9-]+", "-", label).strip("-")
    return label[:63] or "robot-server"


class MdnsAnnouncer:
    def __init__(
        self,
        port: int,
        ip: str | None,
        hostname: str,
        zc_factory: Callable[[], AsyncZeroconf] | None = None,
    ) -> None:
        self.port = port
        self.ip = ip
        self.hostname = hostname
        self._zc_factory = zc_factory
        self._zc = None
        self._info: ServiceInfo | None = None

    def service_info(self) -> ServiceInfo:
        return ServiceInfo(
            SERVICE_TYPE,
            f"{self.hostname}.{SERVICE_TYPE}",
            addresses=[socket.inet_aton(self.ip)],
            port=self.port,
            properties={"path": WS_PATH, "v": "1"},
            server=f"{self.hostname}.local.",
        )

    async def start(self) -> bool:
        """Registra o serviço. Devolve False (e loga) se falhar; nunca levanta."""
        if self.ip is None:
            print(f"[MDNS] Anúncio de {SERVICE_TYPE} desligado: sem IP válido.")
            return False
        factory = self._zc_factory or AsyncZeroconf
        try:
            info = self.service_info()
            self._zc = factory()
            await self._zc.async_register_service(info)
        except Exception as e:  # noqa: BLE001 — fail-open de propósito
            print(f"[MDNS] Falha ao anunciar {SERVICE_TYPE} ({type(e).__name__}: {e}). "
                  "O robô precisa de uma URL fixa ou do último IP salvo.")
            await self._close()
            return False
        self._info = info
        print(f"[MDNS] Anunciando {info.name} em {self.ip}:{self.port}")
        return True

    async def stop(self) -> None:
        if self._zc is not None and self._info is not None:
            try:
                await self._zc.async_unregister_service(self._info)
            except Exception as e:  # noqa: BLE001
                print(f"[MDNS] Falha ao desregistrar: {type(e).__name__}: {e}")
        self._info = None
        await self._close()

    async def _close(self) -> None:
        if self._zc is not None:
            try:
                await self._zc.async_close()
            except Exception:  # noqa: BLE001
                pass
            self._zc = None


def announcer_from_settings(settings) -> MdnsAnnouncer:
    # `AsyncZeroconf` lido em tempo de chamada (não no default do parâmetro), para
    # os testes poderem trocá-lo por um dublê com monkeypatch.
    return MdnsAnnouncer(
        port=settings.port,
        ip=resolve_advertise_ip(settings.mdns_advertise_ip),
        hostname=service_hostname(socket.gethostname()),
        zc_factory=lambda: AsyncZeroconf(),
    )
