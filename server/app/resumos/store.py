"""Perguntas da turma, já sem dados pessoais, no mesmo arquivo SQLite dos devices.

A tabela é nova e a dos devices não muda, então um banco antigo abre como está e uma
versão antiga do servidor continua abrindo o banco novo. A conexão é própria: o WAL já
permite as duas ao mesmo tempo.
"""
from __future__ import annotations

import asyncio
import sqlite3
import time
from collections import Counter
from collections.abc import Callable
from pathlib import Path

from .agrupar import agrupar

RETENCAO_DIAS = 90
_DIA = 86400
_MAIS_FEITAS = 20

_ESQUEMA = """
CREATE TABLE IF NOT EXISTS resumos (
    id        INTEGER PRIMARY KEY,
    device_id TEXT NOT NULL,
    quando    INTEGER NOT NULL,
    pergunta  TEXT NOT NULL,
    tema      TEXT NOT NULL,
    tipo      TEXT NOT NULL,
    travou    INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS resumos_por_device ON resumos (device_id, quando);
"""


class ResumoStore:
    def __init__(self, caminho: str, agora: Callable[[], float] = time.time) -> None:
        Path(caminho).parent.mkdir(parents=True, exist_ok=True)
        self._agora = agora
        self._lock = asyncio.Lock()
        self._con = sqlite3.connect(caminho, check_same_thread=False, isolation_level=None)
        self._con.execute("PRAGMA journal_mode=WAL")
        # Apagar tem de apagar: sem isto o texto fica no arquivo até o espaço ser reusado.
        self._con.execute("PRAGMA secure_delete=ON")
        self._con.executescript(_ESQUEMA)

    async def _rodar(self, fn):
        async with self._lock:
            return await asyncio.to_thread(fn)

    async def close(self) -> None:
        await self._rodar(self._con.close)

    async def guardar(self, device_id: str, perguntas: list[dict]) -> int:
        quando = int(self._agora())
        linhas = [
            (device_id, quando, p["pergunta"], p["tema"], p["tipo"], int(p["travou"])) for p in perguntas
        ]

        def fn():
            self._con.execute("BEGIN IMMEDIATE")
            try:
                self._con.executemany(
                    "INSERT INTO resumos (device_id, quando, pergunta, tema, tipo, travou) "
                    "VALUES (?, ?, ?, ?, ?, ?)", linhas,
                )
                self._con.execute("COMMIT")
            except BaseException:
                self._con.execute("ROLLBACK")
                raise

        await self._rodar(fn)
        return len(linhas)

    async def resumo(self, device_id: str, dias: int) -> dict:
        desde = int(self._agora()) - dias * _DIA

        def fn():
            return self._con.execute(
                "SELECT pergunta, tema, travou FROM resumos WHERE device_id = ? AND quando >= ? "
                "ORDER BY quando DESC, id DESC", (device_id, desde),
            ).fetchall()

        return await asyncio.to_thread(_resumir, await self._rodar(fn))

    async def apagar_tudo(self, device_id: str) -> int:
        return await self._apagar("device_id = ?", device_id)

    async def apagar_antigos(self) -> int:
        return await self._apagar("quando < ?", int(self._agora()) - RETENCAO_DIAS * _DIA)

    async def _apagar(self, condicao: str, valor) -> int:
        def fn():
            apagadas = self._con.execute(f"DELETE FROM resumos WHERE {condicao}", (valor,)).rowcount
            if apagadas:
                self._con.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
            return apagadas

        return await self._rodar(fn)


def _contar_temas(temas: list[str]) -> list[dict]:
    return sorted(
        ({"tema": temas[g[0]], "vezes": len(g)} for g in agrupar(temas)), key=lambda t: -t["vezes"]
    )


def _resumir(linhas: list[tuple]) -> dict:
    perguntas = []
    for grupo in agrupar([p for p, _, _ in linhas]):
        # Mostra a forma mais usada; no empate, a mais recente.
        texto = Counter(linhas[i][0] for i in grupo).most_common(1)[0][0]
        perguntas.append({
            "pergunta": texto, "tema": linhas[grupo[0]][1],
            "vezes": len(grupo), "travou": sum(linhas[i][2] for i in grupo),
        })
    perguntas.sort(key=lambda p: -p["vezes"])
    return {
        "total": len(linhas),
        "perguntas": perguntas[:_MAIS_FEITAS],
        "temas": _contar_temas([t for _, t, _ in linhas]),
        "travaram": _contar_temas([t for _, t, travou in linhas if travou]),
    }
