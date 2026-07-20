"""TelemetryStore + parse da mensagem de telemetria (checklist 2.4).

O tempo entra por parâmetro (`now=`) em vez de ser lido de time.monotonic()
dentro do store. Sem isso, testar obsolescência exigiria mockear o relógio ou
dormir de verdade; com isso, a fronteira dos 180 s é exercitável de forma
determinística.
"""
from __future__ import annotations

import pytest

from app.devices.telemetry import (
    BATTERY_LOW_VOLTS,
    TELEMETRY_STALE_SECONDS,
    TelemetryStore,
    parse_battery_message,
)


# ── TelemetryStore ───────────────────────────────────────────────────────────

def test_device_desconhecido_devolve_none():
    store = TelemetryStore()
    assert store.get_battery("robot-nunca-visto", now=0.0) is None


def test_grava_e_le_de_volta():
    store = TelemetryStore()
    store.record_battery("robot-1", 3.92, now=100.0)

    reading = store.get_battery("robot-1", now=100.0)

    assert reading is not None
    assert reading.volts == pytest.approx(3.92)


def test_leitura_nova_sobrescreve_a_anterior():
    store = TelemetryStore()
    store.record_battery("robot-1", 4.10, now=100.0)
    store.record_battery("robot-1", 3.80, now=160.0)

    reading = store.get_battery("robot-1", now=160.0)

    assert reading is not None
    assert reading.volts == pytest.approx(3.80)


def test_devices_nao_se_misturam():
    store = TelemetryStore()
    store.record_battery("robot-1", 4.10, now=100.0)
    store.record_battery("robot-2", 3.40, now=100.0)

    assert store.get_battery("robot-1", now=100.0).volts == pytest.approx(4.10)
    assert store.get_battery("robot-2", now=100.0).volts == pytest.approx(3.40)


# ── Obsolescência ────────────────────────────────────────────────────────────

def test_leitura_dentro_da_janela_continua_valida():
    store = TelemetryStore()
    store.record_battery("robot-1", 3.92, now=100.0)

    reading = store.get_battery("robot-1", now=100.0 + TELEMETRY_STALE_SECONDS - 1)

    assert reading is not None


def test_na_fronteira_exata_ainda_e_valida():
    """Obsoleto é age > stale_after, não >=. Fronteira fixada por teste para a
    implementação não poder escolher sozinha."""
    store = TelemetryStore()
    store.record_battery("robot-1", 3.92, now=100.0)

    reading = store.get_battery("robot-1", now=100.0 + TELEMETRY_STALE_SECONDS)

    assert reading is not None


def test_passada_a_janela_devolve_none():
    store = TelemetryStore()
    store.record_battery("robot-1", 3.92, now=100.0)

    reading = store.get_battery("robot-1", now=100.0 + TELEMETRY_STALE_SECONDS + 0.1)

    assert reading is None


def test_janela_de_obsolescencia_e_configuravel():
    store = TelemetryStore(stale_after=10.0)
    store.record_battery("robot-1", 3.92, now=0.0)

    assert store.get_battery("robot-1", now=9.0) is not None
    assert store.get_battery("robot-1", now=11.0) is None


# ── is_low ───────────────────────────────────────────────────────────────────

def test_abaixo_do_limiar_marca_is_low():
    store = TelemetryStore()
    store.record_battery("robot-1", BATTERY_LOW_VOLTS - 0.1, now=0.0)

    assert store.get_battery("robot-1", now=0.0).is_low is True


def test_acima_do_limiar_nao_marca_is_low():
    store = TelemetryStore()
    store.record_battery("robot-1", BATTERY_LOW_VOLTS + 0.1, now=0.0)

    assert store.get_battery("robot-1", now=0.0).is_low is False


def test_exatamente_no_limiar_nao_e_baixo():
    """is_low é volts < limiar, não <=. Fixado para não virar surpresa."""
    store = TelemetryStore()
    store.record_battery("robot-1", BATTERY_LOW_VOLTS, now=0.0)

    assert store.get_battery("robot-1", now=0.0).is_low is False


# ── parse_battery_message ────────────────────────────────────────────────────

def test_parse_mensagem_valida():
    assert parse_battery_message('{"type":"telemetry","battery_volts":3.92}') == pytest.approx(3.92)


def test_parse_aceita_inteiro():
    assert parse_battery_message('{"type":"telemetry","battery_volts":4}') == pytest.approx(4.0)


def test_parse_json_malformado_devolve_none():
    """A WS não pode cair porque o device mandou lixo."""
    assert parse_battery_message('{"type":"telemetry",,,') is None


def test_parse_tipo_desconhecido_devolve_none():
    assert parse_battery_message('{"type":"outra-coisa","battery_volts":3.92}') is None


def test_parse_sem_campo_type_devolve_none():
    assert parse_battery_message('{"battery_volts":3.92}') is None


def test_parse_campo_ausente_devolve_none():
    assert parse_battery_message('{"type":"telemetry"}') is None


def test_parse_json_que_nao_e_objeto_devolve_none():
    assert parse_battery_message("[1,2,3]") is None
    assert parse_battery_message("3.92") is None
    assert parse_battery_message("null") is None


def test_parse_string_no_lugar_do_numero_devolve_none():
    assert parse_battery_message('{"type":"telemetry","battery_volts":"3.92"}') is None


def test_parse_bool_nao_e_numero():
    """bool é subclasse de int em Python: um isinstance(x, (int, float)) ingênuo
    aceitaria True e gravaria 1.0 V como leitura de bateria."""
    assert parse_battery_message('{"type":"telemetry","battery_volts":true}') is None


def test_parse_acima_da_faixa_devolve_none():
    assert parse_battery_message('{"type":"telemetry","battery_volts":99.0}') is None


def test_parse_negativo_devolve_none():
    assert parse_battery_message('{"type":"telemetry","battery_volts":-1.0}') is None


def test_parse_frame_vazio_devolve_none():
    assert parse_battery_message("") is None
