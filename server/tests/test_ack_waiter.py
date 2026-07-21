"""AckWaiter — correlação PUT↔ACK por (device_id, rev) (Bloco B, design
2026-07-21). Testado em unidade: resolve→'applied', timeout→'no_ack', resolve
de rev desconhecido é no-op, next_rev é monotônico por device. O timeout aqui é
sempre CURTO — nunca 5 s reais.

Segue o padrão do conftest (`asyncio.run` em função síncrona) em vez de puxar
pytest-asyncio: o repo ainda não tem plugin de async e não precisa de um aqui.
"""
from __future__ import annotations

import asyncio

from app.ws.voice import AckWaiter


def test_next_rev_e_monotonico_por_device():
    w = AckWaiter()
    assert w.next_rev("a") == 1
    assert w.next_rev("a") == 2
    assert w.next_rev("b") == 1  # contador independente por device
    assert w.next_rev("a") == 3


def test_wait_resolvido_a_tempo_retorna_applied():
    async def go():
        w = AckWaiter()
        rev = w.next_rev("a")

        async def resolver():
            await asyncio.sleep(0)  # cede o loop para o wait registrar o Future
            w.resolve("a", rev)

        result, _ = await asyncio.gather(w.wait("a", rev, timeout=1.0), resolver())
        return result

    assert asyncio.run(go()) == "applied"


def test_wait_sem_resposta_estoura_no_timeout_retorna_no_ack():
    async def go():
        w = AckWaiter()
        rev = w.next_rev("a")
        return await w.wait("a", rev, timeout=0.01)

    assert asyncio.run(go()) == "no_ack"


def test_resolve_de_rev_desconhecido_e_no_op():
    async def go():
        w = AckWaiter()
        w.resolve("a", 999)  # não deve levantar
        # e não deixa lixo que faça o próximo wait resolver sozinho
        return await w.wait("a", 1, timeout=0.01)

    assert asyncio.run(go()) == "no_ack"


def test_wait_limpa_o_registro_no_timeout():
    async def go():
        w = AckWaiter()
        rev = w.next_rev("a")
        await w.wait("a", rev, timeout=0.01)
        # resolve tardio (device respondeu depois do timeout) não explode
        w.resolve("a", rev)

    asyncio.run(go())  # não levanta = passou
