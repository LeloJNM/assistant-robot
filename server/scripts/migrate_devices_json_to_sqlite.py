"""Migração one-shot do devices.json legado para o SqliteDeviceStore (checklist 2.3).

Script one-shot em vez de import automático no boot: um caminho que lê JSON
dentro do store viveria para sempre, muito além da utilidade.

O JSON de origem é entrada SOMENTE-LEITURA — nada é escrito nele.

Uso (cwd = raiz do repo, como o comando documentado do uvicorn):

    server\\.venv\\Scripts\\python.exe server/scripts/migrate_devices_json_to_sqlite.py \\
        data/devices.json server/data/devices.db

Os dois caminhos são explícitos de propósito: o JSON legado cai em <raiz>/data/
(porque `device_store_path` era relativo ao cwd — prd.md §14 item 9) e o banco
novo em server/data/, ancorado no pacote. Adivinhar qualquer um dos dois a
partir do cwd é exatamente o bug que o item 9 registra.
"""
from __future__ import annotations

import asyncio
import json
import sqlite3
import sys
from pathlib import Path

# Permite rodar como script solto (`python server/scripts/...`), quando server/
# não está no sys.path — sob o pytest o pythonpath do pyproject.toml já resolve.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.devices.store import SqliteDeviceStore  # noqa: E402


def migrate(json_path: Path | str, db_path: Path | str) -> int:
    """Copia todo device do JSON legado para o store SQLite. Devolve quantos.

    Idempotente: `device_id` é PRIMARY KEY e a escrita é um upsert, então rodar
    duas vezes não duplica nem falha.
    """
    data = json.loads(Path(json_path).read_text(encoding="utf-8"))

    # O store é o dono do schema: instanciá-lo cria/abre o arquivo já com a
    # tabela, os PRAGMAs (WAL) e o user_version certos. __init__ é síncrono;
    # só o close() é async.
    store = SqliteDeviceStore(str(db_path))
    asyncio.run(store.close())

    # INSERT direto, em vez de passar por update_config, para preservar o
    # `config` VERBATIM. update_config faz merge sobre um DeviceConfig completo,
    # então um `"config": {}` do JSON (= "nada configurado, sirva os defaults do
    # servidor NA LEITURA") viraria os defaults de HOJE gravados na linha —
    # congelando esses devices no valor vigente no dia da migração, onde um
    # DEFAULT_VOLUME novo no .env deixaria de alcançá-los em silêncio.
    # Migração tem que ser fiel: o que estava vazio continua vazio.
    # O acoplamento ao schema (3 colunas) é aceitável num script one-shot que
    # vive ao lado do store.
    conn = sqlite3.connect(str(db_path), isolation_level=None)
    try:
        conn.execute("BEGIN IMMEDIATE")
        for device_id, entry in data.items():
            conn.execute(
                "INSERT INTO devices (device_id, secret, config) VALUES (?, ?, ?) "
                "ON CONFLICT(device_id) DO UPDATE SET "
                "  secret = excluded.secret, config = excluded.config",
                (
                    device_id,
                    entry.get("secret"),
                    json.dumps(entry.get("config") or {}, ensure_ascii=False),
                ),
            )
        conn.execute("COMMIT")
    finally:
        conn.close()

    return len(data)


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print(__doc__)
        return 2
    json_path, db_path = Path(argv[1]), Path(argv[2])
    if not json_path.exists():
        print(f"ERRO: JSON de origem não encontrado: {json_path.resolve()}")
        return 1
    count = migrate(json_path, db_path)
    print(f"OK: {count} device(s) migrado(s)")
    print(f"  origem (intocada): {json_path.resolve()}")
    print(f"  destino:           {db_path.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
