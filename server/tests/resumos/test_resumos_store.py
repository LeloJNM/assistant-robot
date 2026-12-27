"""Resumos no mesmo SQLite dos devices, sem quebrar bancos que já existem."""
import asyncio
import sqlite3

import pytest

from app.devices.store import SqliteDeviceStore
from app.resumos.store import RETENCAO_DIAS, ResumoStore

DIA = 86400
AGORA = 1_800_000_000


def pergunta(texto="Quanto é 7 vezes 8?", tema="multiplicação", tipo="exercicio", travou=False):
    return {"pergunta": texto, "tema": tema, "tipo": tipo, "travou": travou}


@pytest.fixture
def relogio():
    return {"agora": AGORA}


@pytest.fixture
def store(tmp_path, relogio):
    s = ResumoStore(str(tmp_path / "d.db"), agora=lambda: relogio["agora"])
    yield s
    asyncio.run(s.close())


def test_banco_antigo_continua_funcionando(tmp_path):
    caminho = tmp_path / "antigo.db"
    # O esquema exato da versão anterior, com um robô pareado.
    con = sqlite3.connect(caminho)
    con.execute("CREATE TABLE devices (device_id TEXT PRIMARY KEY, secret TEXT, config TEXT NOT NULL DEFAULT '{}')")
    con.execute("INSERT INTO devices VALUES ('robot-1', 's3', '{\"volume\": 55}')")
    con.execute("PRAGMA user_version = 1")
    con.commit()
    con.close()

    async def ir():
        devices, resumos = SqliteDeviceStore(str(caminho)), ResumoStore(str(caminho))
        await resumos.guardar("robot-1", [pergunta()])
        assert await devices.get_secret("robot-1") == "s3"
        assert (await devices.get_config("robot-1")).volume == 55
        assert (await resumos.resumo("robot-1", 7))["total"] == 1
        await resumos.close()
        await devices.close()
        # e a versão antiga do servidor ainda abre o banco novo
        de_novo = SqliteDeviceStore(str(caminho))
        assert await de_novo.get_secret("robot-1") == "s3"
        await de_novo.close()

    asyncio.run(ir())


def test_resumo_junta_parecidas_conta_temas_e_onde_travou(store):
    async def ir():
        await store.guardar("robot-1", [
            pergunta("Quanto é 7 vezes 8?", travou=True), pergunta("quanto é sete vezes oito"),
            pergunta("Por que o céu é azul?", "Céu", "pergunta"),
        ])
        await store.guardar("robot-1", [pergunta("Quanto é 7 x 8?", "Multiplicação", travou=True)])
        await store.guardar("robot-2", [pergunta("De outro robô")])
        return await store.resumo("robot-1", 7)

    r = asyncio.run(ir())
    assert r["total"] == 4
    assert [(p["vezes"], p["travou"]) for p in r["perguntas"]] == [(3, 2), (1, 0)]
    assert [(t["tema"].lower(), t["vezes"]) for t in r["temas"]] == [("multiplicação", 3), ("céu", 1)]
    assert [(t["tema"].lower(), t["vezes"]) for t in r["travaram"]] == [("multiplicação", 2)]


def test_periodo_de_7_ou_30_dias(store, relogio):
    async def ir():
        await store.guardar("robot-1", [pergunta()])
        relogio["agora"] += 10 * DIA
        return (await store.resumo("robot-1", 7))["total"], (await store.resumo("robot-1", 30))["total"]

    assert asyncio.run(ir()) == (0, 1)


def test_depois_de_90_dias_a_linha_some_do_banco(store, relogio, tmp_path):
    async def ir():
        await store.guardar("robot-1", [pergunta()])
        relogio["agora"] += RETENCAO_DIAS * DIA - 1
        await store.apagar_antigos()
        antes = linhas(tmp_path)
        relogio["agora"] += 2
        await store.apagar_antigos()
        return antes, linhas(tmp_path)

    assert RETENCAO_DIAS == 90
    assert asyncio.run(ir()) == (1, 0)


def test_apagar_tudo_so_mexe_no_robo_escolhido_e_nao_deixa_texto_no_arquivo(store, tmp_path):
    async def ir():
        await store.guardar("robot-1", [pergunta("Pergunta que precisa sumir de vez")])
        await store.guardar("robot-2", [pergunta()])
        assert await store.apagar_tudo("robot-1") == 1
        return (await store.resumo("robot-1", 30))["total"], (await store.resumo("robot-2", 30))["total"]

    assert asyncio.run(ir()) == (0, 1)
    for arquivo in tmp_path.glob("d.db*"):
        assert b"precisa sumir" not in arquivo.read_bytes()


def linhas(pasta):
    con = sqlite3.connect(pasta / "d.db")
    try:
        return con.execute("SELECT count(*) FROM resumos").fetchone()[0]
    finally:
        con.close()
