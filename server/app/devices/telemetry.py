"""Telemetria de device — em memória, efêmera (checklist 2.4).

Deliberadamente NÃO persistido no SQLite. Tensão de bateria é um dado que expira
em segundos: o valor anterior a um restart do servidor não vale nada. A tabela
`devices` guarda config, que é durável; misturar as duas categorias na mesma
linha envelhece mal. Como efeito colateral, evita escrever a primeira migração
do projeto (`_SCHEMA` em store.py é `CREATE TABLE IF NOT EXISTS` puro e
`_SCHEMA_VERSION` é escrito e nunca lido).
"""
from __future__ import annotations

import json

from ..models import BatteryTelemetry

# 3x o BAT_REPORT_MS do device (60 s). Acima disso a leitura não é confiável
# como "estado atual" e o servidor prefere não responder nada.
TELEMETRY_STALE_SECONDS = 180.0

# Espelha BAT_LOW_VOLTS do firmware (pins.h).
BATTERY_LOW_VOLTS = 3.5

# Faixa aceita numa mensagem de telemetria. Bate com o ge/le de BatteryTelemetry.
BATTERY_VOLTS_MIN = 0.0
BATTERY_VOLTS_MAX = 6.0


def parse_battery_message(raw: str) -> float | None:
    """Extrai battery_volts de um frame de texto do device.

    Devolve None para qualquer coisa que não seja uma telemetria de bateria
    válida — o servidor nunca deve derrubar a WS por lixo vindo do device.
    """
    try:
        payload = json.loads(raw)
    except (ValueError, TypeError):
        return None

    if not isinstance(payload, dict):
        return None
    if payload.get("type") != "telemetry":
        return None

    volts = payload.get("battery_volts")
    # bool ANTES de (int, float): bool é subclasse de int em Python, então um
    # isinstance ingênuo aceitaria `true` e gravaria 1.0 V como leitura.
    if isinstance(volts, bool) or not isinstance(volts, (int, float)):
        return None
    # Comparação encadeada também descarta NaN (todo <= com NaN é False), que o
    # json da stdlib aceita por padrão.
    if not BATTERY_VOLTS_MIN <= volts <= BATTERY_VOLTS_MAX:
        return None

    return float(volts)


class TelemetryStore:
    """Última leitura por device, em memória do processo.

    Sem lock, ao contrário do SqliteDeviceStore: aqui não há I/O nem await entre
    ler e escrever o dict, então não existe janela de interleaving no event loop
    de um único processo uvicorn. O lock do store existe por causa do SQLite e de
    um segundo processo tocando o mesmo arquivo — nada disso se aplica a estado
    que morre com o processo.

    `now` entra por parâmetro em vez de o store chamar time.monotonic(): é o que
    torna a fronteira de obsolescência testável sem mock nem sleep.
    """

    def __init__(self, stale_after: float = TELEMETRY_STALE_SECONDS) -> None:
        self._stale_after = stale_after
        self._battery: dict[str, tuple[float, float]] = {}

    def record_battery(self, device_id: str, volts: float, *, now: float) -> None:
        self._battery[device_id] = (volts, now)

    def get_battery(self, device_id: str, *, now: float) -> BatteryTelemetry | None:
        entry = self._battery.get(device_id)
        if entry is None:
            return None

        volts, recorded_at = entry
        if now - recorded_at > self._stale_after:
            return None

        return BatteryTelemetry(volts=volts, is_low=volts < BATTERY_LOW_VOLTS)
