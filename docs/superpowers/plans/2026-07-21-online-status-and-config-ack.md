# Tag "conectado" + confirmação "aplicado no robô" — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Expor por device o estado "conectado" no `GET /devices` (app auto-atualizando a cada 5 s) e fazer o `PUT` de config esperar um ACK do robô pela WS antes de declarar sucesso (`applied` / `offline` / `no_ack`).

**Architecture:** Dois singletons **em processo** em `ws/voice.py`: o `ConnectionHub` já existente ganha `is_online`; um `AckWaiter` novo (responsabilidade única) casa cada push com o ACK do device por `(device_id, rev)` via `asyncio.Future`. O router enriquece `online` no mesmo ponto do `battery` e transforma a resposta do PUT num envelope `{config, apply_status}`. O firmware devolve `config_ack` com o mesmo `rev` no handler do push.

**Tech Stack:** Python 3.14 / FastAPI 0.139 / Pydantic 2 / pytest (servidor); JS vanilla sem build (app); ESP32-S3 / Arduino / ArduinoJson (firmware).

## Global Constraints

- **Premissa de processo único** — `hub` e `waiter` são singletons **em processo**. Multi-worker está **fora de escopo**; apenas documentar no código, não resolver.
- **Servidor:** pytest verde a partir de `server/` (`cd server && pytest`).
- **Timeout do ACK injetável** — `settings.config_ack_timeout_secs: float = 5.0`, lido em **runtime** no handler (nunca esperar 5 s reais nos testes; injetar valor curto via `monkeypatch`).
- **Resposta do PUT** deixa de ser `DeviceConfig` e passa a ser o envelope `ConfigUpdateResult` `{config: DeviceConfig, apply_status: "applied" | "offline" | "no_ack"}`. O app passa a ler `resp.config`. Atualizar os testes existentes que dependem do shape antigo.
- **Selo de estado no app** — texto + ícone (🟢 Conectado / ⚪ Offline), **não** só cor (acessibilidade, mesma disciplina do símbolo de bateria baixa).
- **Firmware** compila com:
  `arduino-cli compile --clean --fqbn esp32:esp32:esp32s3:PSRAM=opi,PartitionScheme=huge_app,CDCOnBoot=cdc`
  **NÃO** afirmar que passou no hardware — flash/placa dependem do usuário.
- **Commits:** primeiro commit = SÓ o spec. Depois `git add` apenas dos arquivos tocados nesta tarefa (a árvore tem outros arquivos modificados/untracked de rodadas anteriores — não incluir). Não commitar/pushar sem o usuário pedir, além do commit inicial do spec.
- **Check-in** com o usuário entre servidor → app → firmware.
- Ao final, registrar a rodada como item novo no `IMPLEMENTATION_CHECKLIST.md`, no estilo dos itens existentes.

## File Structure

- `server/app/ws/voice.py` — `ConnectionHub.is_online` (novo método); `push_config(…, rev)`; nova classe `AckWaiter` + singleton `waiter`; dispatch de frames de texto por `type` no `voice_endpoint`.
- `server/app/models.py` — `DeviceSummary.online: bool`; novo `ConfigUpdateResult`.
- `server/app/config.py` — novo setting `config_ack_timeout_secs`.
- `server/.env.example` — espelha o setting novo.
- `server/app/router.py` — `GET /devices` enriquece `online`; `PUT` vira envelope + espera do ACK.
- `server/app/static/app.js` — selo online + timer de 5 s na lista; `onSave` lê `resp.config` e mostra os 3 estados.
- `server/app/static/styles.css` — estilo do selo online.
- `robot_voice_assistant_v5/net.cpp` — envia `config_ack` no branch `config`.
- Testes: `server/tests/test_devices_online.py` (novo), `server/tests/test_ack_waiter.py` (novo), `server/tests/test_config_ack.py` (novo); atualizar `test_device_config_authz.py` e `test_device_config_realtime.py`.

---

# PARTE 1 — SERVIDOR

## Task 1: Estado "conectado" no GET /devices (Bloco A)

**Files:**
- Modify: `server/app/ws/voice.py` (classe `ConnectionHub`, ~L26-47)
- Modify: `server/app/models.py` (`DeviceSummary`, ~L101-110)
- Modify: `server/app/router.py` (`list_devices`, ~L99-118)
- Test: `server/tests/test_devices_online.py` (create)

**Interfaces:**
- Produces: `ConnectionHub.is_online(device_id: str) -> bool`; `DeviceSummary.online: bool = False`.

- [ ] **Step 1: Write the failing test**

Create `server/tests/test_devices_online.py`:

```python
"""GET /devices reflete o estado 'conectado' por device (Bloco A do design
2026-07-21). O hub é a fonte da verdade — presença de ao menos um WebSocket
registrado = online. Uma conexão WS real (TestClient) alimenta o hub; a rota
REST enriquece `online` no mesmo ponto do `battery`.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.auth import create_device_token
from app.config import settings
from app.main import app

ADMIN_PW = "s3cret-admin"
DEVICE = "robot-abc123"


@pytest.fixture
def client(tmp_path, monkeypatch, seed_store):
    path = tmp_path / "devices.db"
    seed_store(path, {DEVICE: {"secret": "s", "config": {"volume": 55}}})
    monkeypatch.setattr(settings, "device_store_path", str(path))
    monkeypatch.setattr(settings, "admin_password", ADMIN_PW)
    with TestClient(app) as c:
        yield c


def _auth(client) -> dict[str, str]:
    token = client.post("/admin/login", json={"password": ADMIN_PW}).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _device(client):
    resp = client.get("/devices", headers=_auth(client))
    assert resp.status_code == 200
    return resp.json()[0]


def test_device_sem_conexao_esta_offline(client):
    assert _device(client)["online"] is False


def test_device_com_ws_aberta_esta_online(client):
    token = create_device_token(DEVICE)
    with client.websocket_connect(f"/esp32/voice?token={token}"):
        assert _device(client)["online"] is True


def test_device_volta_a_offline_ao_fechar_a_ws(client):
    token = create_device_token(DEVICE)
    with client.websocket_connect(f"/esp32/voice?token={token}"):
        pass
    assert _device(client)["online"] is False
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd server && pytest tests/test_devices_online.py -v`
Expected: FAIL — `KeyError: 'online'` (o campo ainda não existe no response).

- [ ] **Step 3: Add `is_online` to the hub**

In `server/app/ws/voice.py`, add to `ConnectionHub` (after `unregister`, before `push_config`):

```python
    def is_online(self, device_id: str) -> bool:
        """True se há ao menos um WebSocket vivo para o device.

        Fonte da verdade do estado 'conectado' (design 2026-07-21). Singleton
        EM PROCESSO: com multi-worker o WS e o REST caem em processos diferentes
        e isto passa a mentir — premissa documentada, fora de escopo resolver.
        """
        return bool(self._conns.get(device_id))
```

- [ ] **Step 4: Add `online` to `DeviceSummary`**

In `server/app/models.py`, in `DeviceSummary` add the field after `battery`:

```python
    battery: BatteryTelemetry | None = None
    # Estado 'conectado' (design 2026-07-21) — enriquecido no router a partir do
    # ConnectionHub, como o `battery` vem do TelemetryStore. Default False: o
    # store (durável) não sabe o que é conexão viva e não deve saber.
    online: bool = False
```

- [ ] **Step 5: Enrich `online` in `GET /devices`**

In `server/app/router.py`, update `list_devices` to also set `online` from the hub (the `hub` is already imported at L32):

```python
    summaries = await request.app.state.store.list_devices()
    telemetry = request.app.state.telemetry
    now = time.monotonic()
    return [
        summary.model_copy(
            update={
                "battery": telemetry.get_battery(summary.device_id, now=now),
                "online": hub.is_online(summary.device_id),
            }
        )
        for summary in summaries
    ]
```

- [ ] **Step 6: Run tests to verify they pass**

Run: `cd server && pytest tests/test_devices_online.py -v`
Expected: PASS (3 passed).

- [ ] **Step 7: Full suite still green**

Run: `cd server && pytest -q`
Expected: all pass (no regressions).

- [ ] **Step 8: Commit**

```bash
git add server/app/ws/voice.py server/app/models.py server/app/router.py server/tests/test_devices_online.py
git commit -m "feat(server): estado 'conectado' por device no GET /devices"
```

---

## Task 2: `AckWaiter` (correlação por rev) — unidade

**Files:**
- Modify: `server/app/ws/voice.py` (nova classe `AckWaiter` + singleton `waiter`)
- Test: `server/tests/test_ack_waiter.py` (create)

**Interfaces:**
- Produces:
  - `AckWaiter.next_rev(device_id: str) -> int` — contador monotônico por device (começa em 1).
  - `AckWaiter.wait(device_id: str, rev: int, timeout: float) -> str` — `"applied"` se resolvido a tempo, `"no_ack"` no timeout; sempre limpa o registro.
  - `AckWaiter.resolve(device_id: str, rev: int) -> None` — resolve o Future de `(device_id, rev)` se existir; no-op caso contrário.
  - Module singleton `waiter = AckWaiter()`.

- [ ] **Step 1: Write the failing test**

Create `server/tests/test_ack_waiter.py`:

```python
"""AckWaiter — correlação PUT↔ACK por (device_id, rev) (Bloco B, design
2026-07-21). Testado em unidade (asyncio puro, sem WS): resolve→'applied',
timeout→'no_ack', resolve de rev desconhecido é no-op, next_rev é monotônico
por device. O timeout aqui é sempre CURTO — nunca 5 s reais.
"""
from __future__ import annotations

import asyncio

import pytest

from app.ws.voice import AckWaiter


def test_next_rev_e_monotonico_por_device():
    w = AckWaiter()
    assert w.next_rev("a") == 1
    assert w.next_rev("a") == 2
    assert w.next_rev("b") == 1  # contador independente por device
    assert w.next_rev("a") == 3


@pytest.mark.asyncio
async def test_wait_resolvido_a_tempo_retorna_applied():
    w = AckWaiter()
    rev = w.next_rev("a")

    async def resolver():
        await asyncio.sleep(0)  # cede o loop para o wait registrar o Future
        w.resolve("a", rev)

    result, _ = await asyncio.gather(w.wait("a", rev, timeout=1.0), resolver())
    assert result == "applied"


@pytest.mark.asyncio
async def test_wait_sem_resposta_estoura_no_timeout_retorna_no_ack():
    w = AckWaiter()
    rev = w.next_rev("a")
    assert await w.wait("a", rev, timeout=0.01) == "no_ack"


@pytest.mark.asyncio
async def test_resolve_de_rev_desconhecido_e_no_op():
    w = AckWaiter()
    w.resolve("a", 999)  # não deve levantar
    # e não deixa lixo que faça o próximo wait resolver sozinho
    assert await w.wait("a", 1, timeout=0.01) == "no_ack"


@pytest.mark.asyncio
async def test_wait_limpa_o_registro_no_timeout():
    w = AckWaiter()
    rev = w.next_rev("a")
    await w.wait("a", rev, timeout=0.01)
    # resolve tardio (device respondeu depois do timeout) não explode
    w.resolve("a", rev)
```

- [ ] **Step 2: Confirm async test support**

Run: `cd server && pytest tests/test_ack_waiter.py::test_next_rev_e_monotonico_por_device -v`
Expected: the sync test PASSES already only after `AckWaiter` exists — so first this fails at import (`ImportError: cannot import name 'AckWaiter'`). If the `@pytest.mark.asyncio` tests report "async def functions are not natively supported / skipped", add pytest-asyncio: append `pytest-asyncio==1.2.0` to `server/requirements.txt`, `pip install pytest-asyncio` in the venv, and add to `server/pyproject.toml` under `[tool.pytest.ini_options]`: `asyncio_mode = "auto"`. Re-run.

> Note: verify the resolved `pytest-asyncio` version with `pip show pytest-asyncio` after install and pin the real number, per repo convention (não chutar versão).

- [ ] **Step 3: Run test to verify it fails**

Run: `cd server && pytest tests/test_ack_waiter.py -v`
Expected: FAIL — `ImportError: cannot import name 'AckWaiter' from 'app.ws.voice'`.

- [ ] **Step 4: Implement `AckWaiter`**

In `server/app/ws/voice.py`, add `import asyncio` at the top (after `import time`), and add the class + singleton right after the `hub = ConnectionHub()` line:

```python
class AckWaiter:
    """Casa cada push de config com o ACK do device por (device_id, rev).

    Responsabilidade única, separada do ConnectionHub (que só empurra). Cada PUT
    online gera um `rev` monotônico por device, faz o push com esse rev e espera
    o Future correspondente; o device devolve o mesmo rev e o voice_endpoint o
    resolve. Dois saves em sequência têm revs distintos e Futures distintos, sem
    corrida. Singleton EM PROCESSO (premissa de processo único do design).
    """

    def __init__(self) -> None:
        self._revs: dict[str, int] = {}
        self._pending: dict[tuple[str, int], asyncio.Future[str]] = {}

    def next_rev(self, device_id: str) -> int:
        rev = self._revs.get(device_id, 0) + 1
        self._revs[device_id] = rev
        return rev

    async def wait(self, device_id: str, rev: int, timeout: float) -> str:
        """Registra um Future sob (device_id, rev) e espera com timeout.

        'applied' se o ACK chegar a tempo; 'no_ack' no estouro. O registro é
        SEMPRE limpo no finally — inclusive no timeout, para um ACK atrasado
        (device respondendo tarde) não resolver um Future de outro save.
        """
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[str] = loop.create_future()
        self._pending[(device_id, rev)] = fut
        try:
            return await asyncio.wait_for(fut, timeout)
        except asyncio.TimeoutError:
            return "no_ack"
        finally:
            self._pending.pop((device_id, rev), None)

    def resolve(self, device_id: str, rev: int) -> None:
        fut = self._pending.get((device_id, rev))
        if fut is not None and not fut.done():
            fut.set_result("applied")


# Singletons compartilhados com o router REST (premissa de processo único).
waiter = AckWaiter()
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `cd server && pytest tests/test_ack_waiter.py -v`
Expected: PASS (5 passed).

- [ ] **Step 6: Commit**

```bash
git add server/app/ws/voice.py server/tests/test_ack_waiter.py server/requirements.txt server/pyproject.toml
git commit -m "feat(server): AckWaiter — correlação PUT<->ACK por (device_id, rev)"
```

(Only add `requirements.txt`/`pyproject.toml` if Step 2 changed them.)

---

## Task 3: `ConfigUpdateResult` + setting `config_ack_timeout_secs`

**Files:**
- Modify: `server/app/models.py` (novo modelo `ConfigUpdateResult`)
- Modify: `server/app/config.py` (novo setting)
- Modify: `server/.env.example` (espelho)

**Interfaces:**
- Produces:
  - `ConfigUpdateResult(config: DeviceConfig, apply_status: Literal["applied","offline","no_ack"])`
  - `settings.config_ack_timeout_secs: float = 5.0`

- [ ] **Step 1: Add the model**

In `server/app/models.py`, add `from typing import Literal` to the imports and append the model (after `DeviceSummary`, before `TokenResponse`):

```python
class ConfigUpdateResult(BaseModel):
    """Resposta do PUT /devices/{id}/config (design 2026-07-21).

    Antes o corpo era o próprio DeviceConfig; agora é um envelope que carrega,
    além da config mesclada, se o robô CONFIRMOU a aplicação ao vivo:
      applied — o device respondeu config_ack dentro do timeout;
      offline — o device não estava conectado (aplica no próximo boot via fetch);
      no_ack  — estava online mas não confirmou a tempo.
    O firmware não lê esta resposta (só o app); o device consome o push WS.
    """
    config: DeviceConfig
    apply_status: Literal["applied", "offline", "no_ack"]
```

- [ ] **Step 2: Add the setting**

In `server/app/config.py`, add to `Settings` (after the `realtime_model` block, near the audio section):

```python
    # Timeout (s) da espera pelo config_ack do device no PUT de config (design
    # 2026-07-21). Injetável nos testes: lido em RUNTIME no router, então um
    # monkeypatch.setattr(settings, "config_ack_timeout_secs", 0.05) evita
    # esperar 5 s reais. Fora do timeout o PUT devolve apply_status="no_ack".
    config_ack_timeout_secs: float = 5.0
```

- [ ] **Step 3: Mirror in `.env.example`**

In `server/.env.example`, add near the audio block:

```
# Timeout (segundos) da espera pelo config_ack do robô no PUT de config
# (design 2026-07-21). Se o robô não confirmar nesse tempo, o painel mostra
# "Salvo, mas o robô não confirmou".
CONFIG_ACK_TIMEOUT_SECS=5.0
```

- [ ] **Step 4: Verify compile**

Run: `cd server && python -m py_compile app/models.py app/config.py`
Expected: no output (success).

- [ ] **Step 5: Commit**

```bash
git add server/app/models.py server/app/config.py server/.env.example
git commit -m "feat(server): envelope ConfigUpdateResult + setting config_ack_timeout_secs"
```

---

## Task 4: `push_config(rev)` + dispatch de `config_ack` na WS

**Files:**
- Modify: `server/app/ws/voice.py` (`push_config`, dispatch de texto no `voice_endpoint`)
- Test: `server/tests/test_config_ack.py` (create — parte 1: dispatch)

**Interfaces:**
- Consumes: `AckWaiter.resolve` (Task 2); `parse_battery_message` (já importado).
- Produces: `ConnectionHub.push_config(device_id: str, config: DeviceConfig, rev: int) -> None` (frame `config` passa a incluir `"rev"`); `voice_endpoint` despacha frames de texto do device por `type` (`telemetry` → bateria; `config_ack` → `waiter.resolve`).

- [ ] **Step 1: Write the failing test (dispatch resolves the waiter)**

Create `server/tests/test_config_ack.py`:

```python
"""ACK 'aplicado no robô' ponta-a-ponta no servidor (Bloco B, design 2026-07-21).

Cobre o dispatch do frame config_ack na WS (resolve o Future) e o novo
comportamento do PUT (applied / offline / no_ack). Para o caso 'applied' o
device precisa LER o push e responder o ACK ENQUANTO o PUT está bloqueado no
await — isso exige uma thread de fundo dirigindo o lado-device da WS, já que o
PUT do TestClient bloqueia a thread do teste. O timeout é sempre CURTO e
injetado; nunca 5 s reais.
"""
from __future__ import annotations

import json
import threading

import pytest
from fastapi.testclient import TestClient

from app.auth import create_device_token, create_token
from app.config import settings
from app.main import app

ADMIN_PW = "s3cret-admin"
DEVICE = "robot-abc123"


@pytest.fixture
def client(tmp_path, monkeypatch, seed_store):
    path = tmp_path / "devices.db"
    seed_store(path, {DEVICE: {"secret": "s", "config": {"volume": 55}}})
    monkeypatch.setattr(settings, "device_store_path", str(path))
    monkeypatch.setattr(settings, "admin_password", ADMIN_PW)
    monkeypatch.setattr(settings, "config_ack_timeout_secs", 0.3)
    with TestClient(app) as c:
        yield c


def _admin_auth() -> dict[str, str]:
    return {"Authorization": f"Bearer {create_token('admin', scope='admin')}"}


def test_config_ack_resolve_o_waiter(client):
    """Um frame config_ack com o rev certo resolve o Future registrado."""
    from app.ws.voice import waiter

    token = create_device_token(DEVICE)
    with client.websocket_connect(f"/esp32/voice?token={token}") as ws:
        rev = waiter.next_rev(DEVICE)
        import anyio  # o TestClient já traz anyio; roda a corrotina no portal
        # registra o wait no loop do app e envia o ACK do lado-device:
        result_box: dict = {}

        def do_wait():
            result_box["r"] = client.portal.call(
                waiter.wait, DEVICE, rev, 1.0
            )

        t = threading.Thread(target=do_wait)
        t.start()
        # dá tempo do wait registrar o Future, então envia o ACK
        import time as _t; _t.sleep(0.05)
        ws.send_text(json.dumps({"type": "config_ack", "rev": rev}))
        t.join(timeout=2.0)

    assert result_box.get("r") == "applied"
```

> Implementation note for the executor: `TestClient` exposes the running app's portal via `client.portal` (Starlette ≥0.28 / the version pinned here). If `client.portal` is not available in the installed version, replace `do_wait` with a call through `anyio.from_thread` using the portal captured by the websocket session, or fall back to asserting the dispatch by observing `waiter._pending` emptied after `resolve`. Verify against the installed Starlette before writing — do not assume.

- [ ] **Step 2: Run test to verify it fails**

Run: `cd server && pytest tests/test_config_ack.py::test_config_ack_resolve_o_waiter -v`
Expected: FAIL — the endpoint ignores `config_ack` today, so the wait times out and `result` is `"no_ack"` (assert `== "applied"` fails), or the push rev path doesn't exist yet.

- [ ] **Step 3: Update `push_config` to carry `rev`**

In `server/app/ws/voice.py`, change `push_config`:

```python
    async def push_config(self, device_id: str, config: DeviceConfig, rev: int) -> None:
        """Empurra a config nova para o device, carregando o `rev` que o ACK
        devolve para casar com o PUT que originou o push (design 2026-07-21)."""
        payload = {"type": "config", "rev": rev, **config.model_dump()}
        for ws in list(self._conns.get(device_id, set())):
            try:
                await ws.send_json(payload)
            except Exception:
                pass
```

- [ ] **Step 4: Dispatch device text frames by `type`**

In `server/app/ws/voice.py`, add a module-level helper (after the `waiter = AckWaiter()` line) and rewire the text branch of `voice_endpoint`.

Add `import json` at the top (after `import asyncio`). Add the helper:

```python
def _dispatch_device_text(app, device_id: str, text: str) -> None:
    """Roteia um frame de texto do device por `type` (design 2026-07-21).

    `telemetry` → bateria (como antes, 2.4); `config_ack` → resolve a espera do
    PUT. Qualquer outra coisa (ou lixo não-JSON) é ignorada em silêncio: um frame
    ruim não pode derrubar a conexão de voz. O ACK sem `rev` (compat de firmware
    antigo) é tratado como não-correlacionável e apenas ignorado.
    """
    try:
        data = json.loads(text)
    except (ValueError, TypeError):
        return
    if not isinstance(data, dict):
        return
    mtype = data.get("type")
    if mtype == "telemetry":
        volts = parse_battery_message(text)
        if volts is not None:
            app.state.telemetry.record_battery(device_id, volts, now=time.monotonic())
    elif mtype == "config_ack":
        rev = data.get("rev")
        if isinstance(rev, int):
            waiter.resolve(device_id, rev)
```

Replace the text branch inside the `while True` loop (currently L86-98):

```python
            wav = msg.get("bytes")
            if wav is None:
                # Frames de texto do device despachados por `type` (design
                # 2026-07-21): telemetria de bateria (2.4) e config_ack. Lixo é
                # ignorado em silêncio — não derruba a conexão de voz.
                _dispatch_device_text(app, device_id, msg.get("text") or "")
                continue
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `cd server && pytest tests/test_config_ack.py::test_config_ack_resolve_o_waiter tests/test_ws_telemetry.py -v`
Expected: PASS — new dispatch test green AND all telemetry tests still green (regression guard: `_dispatch_device_text` preserves telemetry behavior exactly).

- [ ] **Step 6: Commit**

```bash
git add server/app/ws/voice.py server/tests/test_config_ack.py
git commit -m "feat(server): push_config carrega rev + dispatch de config_ack na WS"
```

---

## Task 5: PUT espera o ACK e devolve o envelope

**Files:**
- Modify: `server/app/router.py` (`put_device_config`, ~L138-148; imports)
- Modify: `server/tests/test_config_ack.py` (add applied/offline/no_ack cases)
- Modify: `server/tests/test_device_config_authz.py` (shape antigo → `["config"]`)
- Modify: `server/tests/test_device_config_realtime.py` (shape antigo → `["config"]`)

**Interfaces:**
- Consumes: `hub.is_online` (Task 1), `hub.push_config(…, rev)` (Task 4), `waiter.next_rev`/`waiter.wait` (Task 2), `ConfigUpdateResult` (Task 3), `settings.config_ack_timeout_secs` (Task 3).

- [ ] **Step 1: Write the failing tests (applied / offline / no_ack)**

Append to `server/tests/test_config_ack.py`:

```python
def test_put_offline_retorna_offline_imediato(client):
    """Device não conectado → 'offline' na hora, sem esperar nem gerar rev."""
    r = client.put(f"/devices/{DEVICE}/config", json={"volume": 42}, headers=_admin_auth())
    assert r.status_code == 200
    body = r.json()
    assert body["apply_status"] == "offline"
    assert body["config"]["volume"] == 42


def test_put_online_sem_resposta_retorna_no_ack(client):
    """Device conectado que não responde config_ack → 'no_ack' após o timeout
    curto injetado (0.3 s na fixture), não 5 s reais."""
    token = create_device_token(DEVICE)
    with client.websocket_connect(f"/esp32/voice?token={token}"):
        r = client.put(
            f"/devices/{DEVICE}/config", json={"volume": 43}, headers=_admin_auth()
        )
    assert r.status_code == 200
    body = r.json()
    assert body["apply_status"] == "no_ack"
    assert body["config"]["volume"] == 43


def test_put_online_com_ack_retorna_applied(client):
    """Device que responde config_ack com o rev do push → 'applied'.

    Uma thread de fundo faz o lado-device: recebe o push (lê o rev) e devolve o
    config_ack ENQUANTO o PUT (thread do teste) está bloqueado no await.
    """
    token = create_device_token(DEVICE)
    with client.websocket_connect(f"/esp32/voice?token={token}") as ws:
        def device_side():
            push = ws.receive_json()          # {"type":"config","rev":N,...}
            assert push["type"] == "config"
            ws.send_text(json.dumps({"type": "config_ack", "rev": push["rev"]}))

        t = threading.Thread(target=device_side)
        t.start()
        r = client.put(
            f"/devices/{DEVICE}/config", json={"volume": 44}, headers=_admin_auth()
        )
        t.join(timeout=2.0)

    assert r.status_code == 200
    body = r.json()
    assert body["apply_status"] == "applied"
    assert body["config"]["volume"] == 44
```

- [ ] **Step 2: Run to verify they fail**

Run: `cd server && pytest tests/test_config_ack.py -v`
Expected: FAIL — response has no `apply_status`/`config` keys yet (still the bare `DeviceConfig`), so all three new asserts fail with `KeyError`.

- [ ] **Step 3: Rewrite the PUT handler**

In `server/app/router.py`:

1. Add imports — `ConfigUpdateResult` to the `.models` import block, and `waiter` to the `.ws.voice` import (`from .ws.voice import hub, waiter`), and `from .config import settings` at the top.
2. Replace `put_device_config` (L138-148):

```python
@router.put("/devices/{device_id}/config", response_model=ConfigUpdateResult)
async def put_device_config(
    device_id: str,
    update: DeviceConfigUpdate,
    request: Request,
    _auth: TokenPayload = Depends(require_admin_or_device),
) -> ConfigUpdateResult:
    """Persiste a config e, se o device estiver online, espera ele confirmar a
    aplicação ao vivo antes de declarar sucesso (design 2026-07-21).

    offline → responde na hora, sem gerar rev nem esperar (no boot o device pega
    a config persistida via config-fetch). online → push com um rev novo e espera
    o config_ack: dentro do timeout = applied; estouro = no_ack.
    """
    merged = await request.app.state.store.update_config(device_id, update)

    if not hub.is_online(device_id):
        return ConfigUpdateResult(config=merged, apply_status="offline")

    rev = waiter.next_rev(device_id)
    await hub.push_config(device_id, merged, rev)
    status = await waiter.wait(device_id, rev, settings.config_ack_timeout_secs)
    return ConfigUpdateResult(config=merged, apply_status=status)
```

Note: `settings` is read at call time (runtime), so the test's `monkeypatch.setattr(settings, "config_ack_timeout_secs", 0.3)` takes effect.

- [ ] **Step 4: Run the ACK tests**

Run: `cd server && pytest tests/test_config_ack.py -v`
Expected: PASS (dispatch + applied + offline + no_ack).

- [ ] **Step 5: Fix the existing PUT-shape tests**

In `server/tests/test_device_config_authz.py`, the two admin/device PUT assertions now read the envelope. Change:

- L69: `assert r.json()["volume"] == 70` → `assert r.json()["config"]["volume"] == 70`
- L90: `assert r.json()["volume"] == 33` → `assert r.json()["config"]["volume"] == 33`

(GET assertions at L60/L80 stay as-is — GET still returns bare `DeviceConfig`.)

In `server/tests/test_device_config_realtime.py`:

- L62: `assert r.json()["voice_engine"] == "realtime"` → `assert r.json()["config"]["voice_engine"] == "realtime"`
- L72: `assert r.json()["realtime_model"] == "gpt-realtime-2.1"` → `assert r.json()["config"]["realtime_model"] == "gpt-realtime-2.1"`

(GET at L49-50 and the 422 cases stay as-is.)

- [ ] **Step 6: Full suite green**

Run: `cd server && pytest -q`
Expected: all pass — the shape-dependent tests now read `["config"][...]` and the ACK/online tests are green.

- [ ] **Step 7: Commit**

```bash
git add server/app/router.py server/tests/test_config_ack.py server/tests/test_device_config_authz.py server/tests/test_device_config_realtime.py
git commit -m "feat(server): PUT espera config_ack e devolve envelope {config, apply_status}"
```

**⏸ CHECK-IN com o usuário antes de seguir para o app.**

---

# PARTE 2 — APP (verificação manual no navegador, padrão do 1.6)

## Task 6: Selo "conectado" + auto-refresh de 5 s na lista

**Files:**
- Modify: `server/app/static/app.js` (`renderDevices`, `openList`, timer; `showView`/navegação)
- Modify: `server/app/static/styles.css` (estilo do selo)

**Interfaces:**
- Consumes: `GET /devices` agora traz `online: bool` por item (Task 1).

- [ ] **Step 1: Add online-badge helpers**

In `server/app/static/app.js`, near `batteryLabel`/`batteryAria` (~L129), add:

```javascript
// ── Estado de conexão ────────────────────────────────────────────────────────
// Selo com TEXTO + ÍCONE (não só cor) — mesma disciplina do símbolo de bateria
// baixa: quem não distingue verde/cinza ainda lê "Conectado"/"Offline".
function onlineLabel(online) {
  return online ? "🟢 Conectado" : "⚪ Offline";
}
function onlineAria(online) {
  return online ? "Robô conectado." : "Robô offline.";
}
```

- [ ] **Step 2: Render the badge in each card**

In `renderDevices` (~L237-250), add an online chip into the meta row. After the `bat` span is built and before `meta.append(...)`, insert:

```javascript
    const conn = document.createElement("span");
    conn.className = "card-conn" + (d.online ? " on" : "");
    conn.textContent = onlineLabel(d.online);
```

Change the append line to include it and update the card aria-label to mention connection:

```javascript
    meta.append(voice, sep, bat);
    // linha própria para o selo de conexão (não disputa espaço com voz/bateria)
    const connRow = document.createElement("div");
    connRow.className = "card-conn-row";
    connRow.append(conn);
```

And update the card aria-label (L224) to include `onlineAria(d.online)`:

```javascript
    card.setAttribute("aria-label", `Configurar ${d.device_id}. ${onlineAria(d.online)} ${batteryAria(d.battery)}`);
```

Then append `connRow` to the card (after `bottom`):

```javascript
    card.append(top, meta, connRow, bottom);
```

(Replace the existing `card.append(top, meta, bottom);` line.)

- [ ] **Step 3: Add the 5 s auto-refresh timer with overlap guard**

In `server/app/static/app.js`, add near the list section (~L175) a module-level timer state and a refresh function:

```javascript
// ── Auto-refresh da lista (design 2026-07-21) ────────────────────────────────
// Enquanto a lista está aberta, re-consulta GET /devices a cada 5 s e
// re-renderiza SEM skeleton (só o primeiro load pisca). Requisição em voo bloqueia
// a próxima (sem sobreposição). Timer criado ao entrar na lista, limpo ao sair.
const REFRESH_MS = 5000;
let listTimer = null;
let listInFlight = false;

function startListTimer() {
  stopListTimer();
  listTimer = setInterval(refreshDevices, REFRESH_MS);
}
function stopListTimer() {
  if (listTimer) { clearInterval(listTimer); listTimer = null; }
}

async function refreshDevices() {
  if (listInFlight) return;              // evita requisições sobrepostas
  listInFlight = true;
  try {
    const devices = await api.listDevices();
    renderDevices(devices);              // sem skeleton: atualização silenciosa
  } catch (ex) {
    // 401 numa re-consulta cai no logout já existente (tratado no api.request).
    // Outros erros: mantém a lista atual em vez de piscar um erro transitório.
  } finally {
    listInFlight = false;
  }
}
```

- [ ] **Step 4: Wire the timer into list enter/exit**

Change `openList` (~L186) to start the timer after the first successful render, and ensure every navigation away clears it. Update `openList`:

```javascript
async function openList() {
  showView("list");
  startListTimer();          // (re)arma o timer periódico ao entrar na lista
  const grid = $("device-grid");
  skeletons(grid);           // skeleton SÓ no primeiro load / refresh manual
  try {
    const devices = await api.listDevices();
    renderDevices(devices);
  } catch (ex) {
    if (ex.status === 401) return; // logout já tratou
    grid.setAttribute("aria-busy", "false");
    grid.textContent = "";
    const msg = document.createElement("p");
    msg.className = "list-msg";
    msg.textContent = ex.message || "Não foi possível carregar os robôs.";
    grid.appendChild(msg);
  }
}
```

Stop the timer whenever we leave the list. In `showView` (~L108), stop the timer when switching to a non-list view:

```javascript
function showView(name) {
  if (name !== "list") stopListTimer();  // não vaza requisições fora da lista
  for (const v of ["login", "list", "editor"]) $("view-" + v).hidden = v !== name;
}
```

(`openEditor` and `logout` both call `showView(...)`, so this single guard covers login/editor transitions. `openList` calls `startListTimer()` after `showView("list")`, so the order is correct.)

- [ ] **Step 5: Style the badge (light + dark)**

In `server/app/static/styles.css`, add (match the existing `.card-bat` / `.bat-low` idiom — find those rules and place near them):

```css
.card-conn-row { margin-top: 6px; }
.card-conn {
  font-size: 0.8rem;
  color: var(--muted, #888);
  display: inline-flex;
  align-items: center;
  gap: 4px;
}
.card-conn.on { color: var(--accent, #7c5cff); font-weight: 600; }
```

(Use the same CSS variables the file already defines for muted text and accent — grep the file for `--accent`/`--muted` and reuse whatever names exist; do not invent new ones.)

- [ ] **Step 6: Static syntax check**

Run: `node --check server/app/static/app.js`
Expected: OK (no parse error). (Same guard used in 1.6.)

- [ ] **Step 7: Manual browser verification (official gate)**

Run the server (`uvicorn server.app.main:app` from repo root, with `ADMIN_PASSWORD` set). Ask the user to confirm in the browser:
- Login → lista mostra os cards com selo ⚪ **Offline** quando o robô está desligado.
- Com o robô conectado (ou o cliente de teste WS aberto), o selo vira 🟢 **Conectado** **sozinho** em até 5 s, sem recarregar a página e sem piscar skeleton.
- Ao entrar no editor e voltar, e ao deslogar, as requisições periódicas param (verificável na aba Network do DevTools — sem novos `GET /devices` a cada 5 s fora da lista).

**Do not claim this works until the user confirms.** State plainly that this step needs manual confirmation.

- [ ] **Step 8: Commit (after user confirms)**

```bash
git add server/app/static/app.js server/app/static/styles.css
git commit -m "feat(app): selo 'conectado' por card + auto-refresh de 5s na lista"
```

---

## Task 7: `onSave` lê `resp.config` + 3 estados de aplicação

**Files:**
- Modify: `server/app/static/app.js` (`onSave`, ~L420-454)

**Interfaces:**
- Consumes: PUT agora devolve `{config, apply_status}` (Task 5).

- [ ] **Step 1: Rewrite `onSave` to read the envelope and reflect the status**

In `server/app/static/app.js`, update `onSave`. Two changes: the button/status intermediate text becomes "Enviando ao robô…", and the response is `{config, apply_status}` (read `resp.config` for the merged config, and branch on `resp.apply_status`):

```javascript
async function onSave(e) {
  e.preventDefault();
  if (!validateEditor()) return;
  const status = $("editor-status");
  const diff = buildDiff();
  if (Object.keys(diff).length === 0) {
    status.textContent = "Nenhuma alteração."; status.className = "editor-status";
    return;
  }
  const btn = $("config-save");
  btn.disabled = true; btn.textContent = "Enviando ao robô…";
  status.textContent = ""; status.className = "editor-status";
  try {
    const resp = await api.putConfig(currentDeviceId, diff);
    const merged = resp.config;           // envelope {config, apply_status}
    loadedConfig = merged;                // reidrata o snapshot com o mesclado
    // reflete o estado salvo (ex.: voz normalizada) de volta no form
    $("volume").value = merged.volume; onVolumeInput();
    setVoiceFields(merged.voice);
    ensureModerationOption(merged.moderation_level);
    $("moderation").value = merged.moderation_level;
    $("voice-engine").value = merged.voice_engine || "discrete";
    ensureRealtimeModelOption(merged.realtime_model);
    $("realtime-model").value = merged.realtime_model || REALTIME_MODELS[0].value;
    updateVoiceEngineFields();
    $("persona").value = merged.persona || ""; updatePersonaCount();
    // Estado de aplicação no robô (design 2026-07-21).
    if (resp.apply_status === "applied") {
      status.textContent = "✓ Aplicado no robô"; status.className = "editor-status ok";
      toast("Aplicado no robô.");
    } else if (resp.apply_status === "offline") {
      status.textContent = "Salvo. Robô offline — aplica quando reconectar";
      status.className = "editor-status";
      toast("Salvo. O robô está offline.");
    } else { // no_ack
      status.textContent = "⚠ Salvo, mas o robô não confirmou";
      status.className = "editor-status err";
      toast("Salvo, mas o robô não confirmou.", true);
    }
  } catch (ex) {
    if (ex.status === 401) return;
    status.textContent = ex.message || "Falha ao salvar."; status.className = "editor-status err";
    toast(ex.message || "Falha ao salvar.", true);
  } finally {
    btn.disabled = false; btn.textContent = "Salvar";
  }
}
```

- [ ] **Step 2: Static syntax check**

Run: `node --check server/app/static/app.js`
Expected: OK.

- [ ] **Step 3: Manual browser verification (official gate)**

Ask the user to confirm the three states:
- **offline** — salvar com o robô desligado → "Salvo. Robô offline — aplica quando reconectar".
- **applied** — salvar com o robô conectado e respondendo → "✓ Aplicado no robô".
- **no_ack** — salvar com o robô conectado mas sem ACK (ex.: firmware antigo / rev ausente) → "⚠ Salvo, mas o robô não confirmou" (após o timeout).

**Do not claim this works until the user confirms.**

- [ ] **Step 4: Commit (after user confirms)**

```bash
git add server/app/static/app.js
git commit -m "feat(app): onSave lê resp.config e mostra applied/offline/no_ack"
```

**⏸ CHECK-IN com o usuário antes de seguir para o firmware.**

---

# PARTE 3 — FIRMWARE (compila localmente; placa é do usuário)

## Task 8: `net.cpp` envia `config_ack` no branch `config`

**Files:**
- Modify: `robot_voice_assistant_v5/net.cpp` (`handleTextMessage`, branch `config`, ~L269-275)

- [ ] **Step 1: Send the ACK after applying/saving config**

In `robot_voice_assistant_v5/net.cpp`, replace the `config` branch of `handleTextMessage`:

```cpp
  // --- Push de config ao vivo (PUT /devices/{id}/config -> hub.push_config) ---
  else if (strcmp(type, "config") == 0) {
    Serial.println("[WS] Config push received");
    if (applyConfigJson(doc.as<JsonObjectConst>())) {
      saveConfig();
      Serial.println("[WS] Config push applied & saved");
    }
    // ACK de recepção/aplicação (design 2026-07-21). Enviado SEMPRE, mesmo quando
    // applyConfigJson devolve false (nada mudou): o admin quer confirmação de que
    // o push chegou e foi aplicado, não de "houve diferença". O `rev` é devolvido
    // ao servidor para casar com o PUT que originou o push. Ausente (firmware
    // antigo / servidor sem rev) → ACK sem rev, tratado como não-correlacionável.
    long rev = doc["rev"] | -1;
    char ack[48];
    if (rev >= 0) {
      snprintf(ack, sizeof(ack), "{\"type\":\"config_ack\",\"rev\":%ld}", rev);
    } else {
      snprintf(ack, sizeof(ack), "{\"type\":\"config_ack\"}");
    }
    webSocket.sendTXT(ack);
    Serial.printf("[WS] config_ack enviado: %s\n", ack);
  }
```

- [ ] **Step 2: Compile (clean) with the documented FQBN**

Run:
```
arduino-cli compile --clean --fqbn esp32:esp32:esp32s3:PSRAM=opi,PartitionScheme=huge_app,CDCOnBoot=cdc robot_voice_assistant_v5
```
Expected: **0 errors**. Record errors/warnings and flash/RAM usage in the checklist entry.
Note: `robot_voice_assistant_v5/secrets.h` must exist (copy from `secrets.h.example`) or the build fails on `#include "secrets.h"` — do not commit `secrets.h`.

- [ ] **Step 3: STOP — hand off to the user for board verification**

**Do NOT claim the firmware works on hardware.** Ask the user to flash and verify on the real board:
- Round-trip: um `PUT` de config pelo painel → serial mostra `[WS] Config push received` e `[WS] config_ack enviado: {...}`, e o painel vira "✓ Aplicado no robô".
- Um `config_ack` no meio de um turno de áudio não quebra o ciclo de voz (o ACK é enviado de dentro do handler do evento WS, não durante o `sendBIN` do WAV).

- [ ] **Step 4: Commit (after user confirms compile; board test is separate)**

```bash
git add robot_voice_assistant_v5/net.cpp
git commit -m "feat(firmware): responde config_ack com rev ao push de config"
```

---

# FECHAMENTO

## Task 9: Registrar a rodada no IMPLEMENTATION_CHECKLIST.md

- [ ] **Step 1:** Add a new item at the end of `IMPLEMENTATION_CHECKLIST.md`, no estilo dos itens existentes (o que foi feito, decisões tomadas, comandos rodados e **resultado observado**, incluindo o que foi verificado por leitura/teste vs. o que depende de placa/navegador do usuário). Reference the spec and this plan.

- [ ] **Step 2:** Commit (after user confirms):

```bash
git add IMPLEMENTATION_CHECKLIST.md
git commit -m "docs: registra a rodada online-status + config-ack no checklist"
```

---

## Self-Review vs. Spec

- **Bloco A / servidor:** `is_online` (Task 1), `DeviceSummary.online` (Task 1), enriquecimento no router no mesmo estilo do `battery` (Task 1). ✓
- **Bloco A / app:** selo texto+ícone (Task 6), timer de 5 s criado ao entrar / limpo ao sair (Task 6 steps 3-4), skeleton só no 1º load + guard de sobreposição + 401→logout (Task 6). ✓
- **Bloco B / correlação por rev:** `next_rev` monotônico por device, ACK devolve o mesmo rev, casamento por `(device_id, rev)` Future (Task 2). ✓
- **Bloco B / firmware:** ACK após apply+save, sempre (mesmo sem mudança), rev de `doc["rev"]`, ACK sem rev quando ausente (Task 8). ✓
- **Bloco B / servidor:** `AckWaiter` responsabilidade única com `next_rev`/`wait`/`resolve`, sempre limpa registro (Task 2); dispatch por type telemetry/config_ack, resto ignorado (Task 4); PUT persist→offline sem rev / online→push+wait→applied|no_ack (Task 5); `push_config(rev)` no payload (Task 4); envelope `ConfigUpdateResult` (Task 3+5); setting `config_ack_timeout_secs` espelhado no `.env.example`, injetável (Task 3). ✓
- **Bloco B / app:** estados Salvar→Enviando ao robô→applied/offline/no_ack; lê `resp.config` (Task 7). ✓
- **Testes servidor (spec §Testes):** online true/false (Task 1); applied via WS+thread (Task 5); offline imediato sem esperar (Task 5); no_ack com timeout curto injetado (Task 5). ✓
- **Premissa de processo único:** documentada em `is_online`/`AckWaiter`, não resolvida. ✓
- **Casos de borda:** dois saves rápidos (revs distintos — coberto pelo design do waiter); robô cai durante espera → timeout → no_ack (não cancelamos na desconexão — YAGNI, respeitado: nenhum cancel na `unregister`). ✓
- **Fora de escopo** (multi-worker, cancelar espera na desconexão, canal SSE, report-back de boot): nenhuma task os implementa. ✓
