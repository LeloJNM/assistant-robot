# DeviceStore de produção em SQLite — design (checklist 2.3)

Data: 2026-07-18. Decisões fechadas com o usuário via `superpowers:brainstorming`.

## Problema

`JSONDeviceStore` reescreve o arquivo inteiro a cada `register`/`update_config`,
mantém todo o estado num `dict` de processo e não é seguro entre processos. É
adequado para dev/LAN (foi assim que os itens 1.3–1.7 rodaram), mas é a
implementação que o item 2.3 existe para aposentar.

## Contexto que restringe as escolhas

- Admin único, LAN, ~5 devices, **um** processo uvicorn.
- O repo tem **zero ORM e zero dependência de banco** hoje.
- `server/.venv` é Python 3.14.0 com SQLite **3.50.4** embutido.
- `data/devices.json` real tem 5 devices, todos com `secret`; só `robot-382685`
  tem config não-vazia. Três deles (`robot-f61b44`, `timing-test-1`,
  `timing-test-2`) carregam o `DEVICE_SHARED_SECRET` **antigo** (`2da859d6…`),
  que não bate mais com o `.env` atual.

## Decisões

### 1. `sqlite3` da stdlib + `asyncio.to_thread`, SQL cru, WAL

**Zero dependência nova.** Alternativas descartadas:

- **Postgres** — servidor separado + `asyncpg` para 5 devices numa LAN. É a
  resposta certa para o 2.5 (multi-tenant), não para hoje.
- **SQLModel/SQLAlchemy** — ORM + `greenlet` + driver, e um idioma que não
  existe em nenhum outro lugar do repo, para uma tabela de 3 colunas.
- **aiosqlite** — uma dependência cujo trabalho inteiro é embrulhar `sqlite3`
  num thread. A stdlib já dá isso com `asyncio.to_thread`; pagar uma
  dependência por açúcar sintático não se justifica no padrão do 0.2.

Forma concreta: **uma** conexão com `check_same_thread=False`, `PRAGMA
journal_mode=WAL`, `PRAGMA foreign_keys=ON`, e **um `asyncio.Lock` serializando
todo acesso — leituras inclusive**, não só escritas. Serializar leituras custa
nada nesta escala e troca corretude sutil por corretude óbvia.

### 2. Schema: `config` como blob JSON, não colunas explodidas

```sql
PRAGMA user_version = 1;          -- seam para migração de schema futura
CREATE TABLE IF NOT EXISTS devices (
  device_id TEXT PRIMARY KEY,
  secret    TEXT,                 -- NULL = device conhecido sem pareamento
  config    TEXT NOT NULL DEFAULT '{}'
);
```

`DeviceConfig` (Pydantic) continua sendo a **fonte única da verdade** da forma
da config, então acrescentar um campo lá não exige `ALTER TABLE`. Colunas
explodidas seriam consultáveis, mas nada consulta: o único padrão de acesso é
por `device_id`. O blob também torna o port uma tradução quase mecânica do
`entry["config"]` de hoje, o que mantém o diff revisável.

`secret` continua **anulável** para preservar a semântica atual
(`{"secret": None, "config": {}}` é um device conhecido e não pareado).

### 3. `secret` em texto puro — `auth.py` não muda

Hashear reescreveria `authenticate_device` e transformaria o 2.3 em
"persistência + modelo de auth" num diff só. E compraria pouco: o mesmo segredo
já vive em claro no `secrets.h` da placa e no `DEVICE_SHARED_SECRET` do `.env` —
hashear 1 de 3 cópias não é uma fronteira de segurança. Fica como dívida
registrada junto de prd.md §14 itens 8/13, a resolver no 2.5.

### 4. `JSONDeviceStore` é removido; sem dispatch

Sem duas implementações vivas: `main.py` constrói `SqliteDeviceStore`
diretamente. Sem campo novo em `Settings`, sem detecção por extensão de arquivo.
Manter as duas custaria dobrado a cada mudança na ABC, e testes que passam
contra JSON deixam de provar o caminho de produção. Isolamento em teste continua
trivial via `tmp_path/devices.db`.

**A ABC `DeviceStore` não muda** — os 5 métodos (`get_secret`, `register`,
`get_config`, `update_config`, `list_devices`) são o contrato, como manda o
briefing do item.

### 5. Migração: script one-shot, não import no boot

`server/scripts/migrate_devices_json_to_sqlite.py`, seguindo a convenção que já
existe (`ws_voice_test_client.py`, `gen_pwa_icons.py`), exportando uma função
`migrate(json_path, db_path) -> int` **importável**, para que o teste de
migração a exercite com um arquivo de fixture em vez de testar um subprocesso.

Descartado: **import automático no boot se a tabela estiver vazia** — deixa um
caminho que lê JSON vivo no store para sempre, muito além da utilidade.
Descartado: **nada + recadastro por auto-pareamento** — perderia a config do
`robot-382685` e deixaria três devices órfãos, já que o secret deles é o
compartilhado antigo e não re-pareia.

O `data/devices.json` de origem é **entrada somente-leitura**; permanece
byte-idêntico (conferido por checksum antes/depois).

### 6. §14 item 9 (`device_store_path` relativo ao cwd) resolvido aqui

A própria dívida diz "resolver antes de depender de persistência real" — que é
exatamente este item. Um caminho de **banco** relativo ao cwd é pior que um JSON
relativo: um cwd errado cria um banco vazio em silêncio e todo device re-pareia.
O default passa a ser ancorado em `Path(__file__)` (mesmo remédio do `_ENV_FILE`
no 0.3 e do `static_dir` no 1.5), resolvendo para `server/data/devices.db`.

Consequência aceita: o JSON legado vive na raiz (`data/devices.json`) e o banco
novo em `server/data/` — diretórios deliberadamente diferentes. O script de
migração recebe **os dois caminhos explicitamente**, então nada é adivinhado a
partir do cwd. Ambos já estão cobertos pelo `.gitignore` (padrão `data/`,
que casa em qualquer nível), confirmado com `git check-ignore -v`.

## O invariante que é o conteúdo real do item

Hoje `update_config` faz read-modify-write na memória do processo sob um
`asyncio.Lock`. Portado ingenuamente (SELECT, merge e UPDATE como três
statements soltos), um `asyncio.gather` de dois updates parciais **perde um**.

Então `update_config` roda `BEGIN IMMEDIATE` → SELECT → merge no Pydantic →
UPDATE → COMMIT como **uma única função passada ao `to_thread`**, sob o lock do
store. É exatamente isso que o teste de `asyncio.gather` exercita, e é a razão
de serializar leituras também.

## Arquivos

| Arquivo | Mudança |
|---|---|
| `server/app/devices/store.py` | ABC intacta; `JSONDeviceStore` removido; `SqliteDeviceStore` novo |
| `server/app/main.py` | uma linha: `SqliteDeviceStore(settings.device_store_path)` |
| `server/app/config.py` | `device_store_path` → `server/data/devices.db` ancorado em `Path(__file__)` |
| `server/.env.example` | novo default documentado |
| `server/scripts/migrate_devices_json_to_sqlite.py` | novo, com `migrate()` importável |
| `server/tests/devices/test_sqlite_store.py` | novo |
| `server/tests/test_admin.py`, `test_device_config_authz.py` | fixtures semeadas pela API do store, não escrevendo JSON |

## Cobertura de teste (TDD, RED antes de GREEN)

1. Os 5 métodos da ABC contra a implementação nova.
2. Update parcial **não apaga campos ausentes** (`persona`/`vad` preservados) —
   o invariante que 1.6/1.7 validaram ao vivo.
3. `get_config` de device inexistente devolve defaults.
4. `list_devices` não vaza `secret` (por construção: `DeviceSummary` não tem o
   campo — o teste confere o payload serializado mesmo assim).
5. Escritas concorrentes via `asyncio.gather` não corrompem nem perdem update.
6. Migração exercitada com um JSON de fixture.
7. Persistência real: fechar o store, reabrir no mesmo arquivo, dado continua lá.

## Fora de escopo

- Itens 2.1, 2.4, 2.5, 2.6 e firmware.
- prd.md §14 item 11 (`models.py` valida menos que o contrato sugere) — segue
  aberto; é validação de modelo, não de persistência.
- Hash do `secret` (decisão 3) e Postgres (decisão 1) — ambos endereçados no 2.5.
