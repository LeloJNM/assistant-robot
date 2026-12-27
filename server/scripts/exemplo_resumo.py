"""Cria um banco separado com perguntas de exemplo, para ver a tela "Resumo da turma".

Uso (da raiz do repo):

    server\\.venv\\Scripts\\python.exe server/scripts/exemplo_resumo.py --servir

Abra http://127.0.0.1:8099/app/, entre com a senha "exemplo", escolha um robô e clique em
"Resumo da turma". O banco real não é tocado: o de exemplo fica em server/data/exemplo.db
e é refeito a cada vez.
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
import time
from pathlib import Path

SERVER = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SERVER))
BANCO = SERVER / "data" / "exemplo.db"
DIA = 86400

# (dias atrás, pergunta, tema, tipo, travou)
PERGUNTAS = [
    (0, "Quanto é 7 vezes 8?", "multiplicação", "exercicio", True),
    (1, "quanto é sete vezes oito", "multiplicação", "exercicio", True),
    (2, "Quanto é 7 x 8?", "Multiplicação", "exercicio", False),
    (1, "O que é uma fração?", "frações", "pergunta", False),
    (3, "O que são frações?", "frações", "pergunta", False),
    (2, "Prova oral de frações", "frações", "prova", True),
    (4, "Quanto é 84 dividido por 4?", "divisão", "exercicio", True),
    (0, "Por que o céu é azul?", "luz e cores", "pergunta", False),
    (5, "Como funciona a fotossíntese?", "plantas", "pergunta", False),
    (12, "Como a fotossíntese funciona?", "plantas", "pergunta", False),
    (15, "Prova oral sobre o sistema solar", "sistema solar", "prova", False),
    (20, "Por que Plutão não é planeta?", "sistema solar", "pergunta", False),
    (28, "Quanto é 3/4 mais 1/4?", "frações", "exercicio", True),
    (60, "Fora dos 30 dias: não aparece na tela", "exemplo", "pergunta", False),
]


async def criar(caminho: Path) -> None:
    from app.devices.store import SqliteDeviceStore
    from app.models import DeviceConfigUpdate
    from app.resumos.store import ResumoStore

    for arquivo in caminho.parent.glob(caminho.name + "*"):
        arquivo.unlink()
    devices = SqliteDeviceStore(str(caminho))
    for robo in ("robot-exemplo", "robot-sem-perguntas"):
        await devices.update_config(robo, DeviceConfigUpdate(volume=60))
    await devices.close()
    agora = time.time()
    for dias, pergunta, tema, tipo, travou in PERGUNTAS:
        store = ResumoStore(str(caminho), agora=lambda d=dias: agora - d * DIA)
        await store.guardar(
            "robot-exemplo", [{"pergunta": pergunta, "tema": tema, "tipo": tipo, "travou": travou}]
        )
        await store.close()


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--servir", action="store_true", help="sobe o servidor com o banco de exemplo")
    p.add_argument("--porta", type=int, default=8099)
    a = p.parse_args()
    # Antes de importar a app: o ambiente vale mais que o .env, e o banco real fica de fora.
    os.environ.update(DEVICE_STORE_PATH=str(BANCO), ADMIN_PASSWORD="exemplo", MDNS_ENABLED="false")
    asyncio.run(criar(BANCO))
    print(f"Banco de exemplo: {BANCO}")
    if a.servir:
        import uvicorn

        print(f'Abra http://127.0.0.1:{a.porta}/app/ e entre com a senha "exemplo".')
        uvicorn.run("app.main:app", host="127.0.0.1", port=a.porta, log_level="warning")
