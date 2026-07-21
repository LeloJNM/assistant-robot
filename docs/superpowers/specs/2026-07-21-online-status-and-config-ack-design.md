# Design — Tag "conectado" no app + confirmação "aplicado no robô"

Data: 2026-07-21

## Objetivo

Duas capacidades voltadas ao admin no painel web (PWA da Fase 1):

1. **Estado "conectado"** — o app mostra, por robô, se ele está com a conexão viva
   ao servidor naquele momento, atualizando sozinho.
2. **Confirmação "aplicado no robô"** — ao salvar uma mudança de config, o app espera
   o robô confirmar que **recebeu e aplicou** a nova config, e só então declara sucesso
   (ou avisa que o robô está offline / não confirmou).

Hoje o app já mostra "Configuração salva." quando o `PUT` volta 200, mas isso confirma
apenas que o **servidor gravou** — não que o robô aplicou. O push ao vivo
(`hub.push_config`) é dispara-e-esquece: se falhar, o erro é engolido em silêncio
(dívida já registrada no checklist 1.2 — servidor e device podem divergir sem ninguém
saber). Este design fecha essa lacuna.

## Contexto do código existente

- `server/app/ws/voice.py` — `ConnectionHub` (`device_id -> set[WebSocket]`) já rastreia
  quais devices estão conectados; `push_config` empurra a config nova. O `voice_endpoint`
  já lê frames de texto do device (hoje só `telemetry` de bateria).
- `server/app/router.py` — `GET /devices` já enriquece cada `DeviceSummary` com `battery`
  (efêmera, da memória) sobre a config (durável, do store). `PUT /devices/{id}/config`
  persiste e chama `hub.push_config`.
- `server/app/models.py` — `DeviceSummary`, `DeviceConfig`, `DeviceConfigUpdate`.
- `server/app/static/app.js` — painel vanilla; `renderDevices` monta os cards, `onSave`
  faz o `PUT` e mostra "Salvo".
- `robot_voice_assistant_v5/net.cpp` — o robô já **envia** frames de texto de volta
  (telemetria de bateria, `taskNetwork`) e já **recebe** o push de config
  (`handleTextMessage`, branch `config`, aplica + salva no NVS).

## Premissa / restrição

`ConnectionHub` e o novo `AckWaiter` são singletons **em processo**. Isto pressupõe
**servidor de processo único** (como o projeto roda hoje: `uvicorn server.app.main:app`).
Com múltiplos workers, o WebSocket do device e o `PUT` REST podem cair em processos
diferentes, quebrando tanto o estado "online" quanto a espera do ACK. Fora de escopo
resolver multi-worker; fica documentado como premissa.

---

## Bloco A — Tag "conectado"

### Servidor

- `ConnectionHub.is_online(device_id: str) -> bool` em `ws/voice.py` (True se há pelo
  menos um WebSocket registrado para o device).
- `DeviceSummary` (`models.py`) ganha `online: bool = False`.
- `GET /devices` (`router.py`) enriquece cada item com `online` a partir do hub, no mesmo
  ponto e no mesmo estilo do enriquecimento de `battery` (o store não sabe o que é conexão
  viva e não deve saber — o enriquecimento mora no router).

### App

- Cada card mostra um selo de estado: 🟢 **Conectado** / ⚪ **Offline**. **Não** é só cor —
  texto + ícone, para acessibilidade (mesma disciplina do símbolo de bateria baixa).
- Enquanto a **lista** está aberta, um timer re-consulta `GET /devices` a cada **5 s** e
  re-renderiza os cards. O timer é criado ao entrar na lista e **limpo** ao sair dela
  (login/editor), para não vazar requisições.
- Skeletons só no primeiro carregamento; nas re-consultas periódicas a lista é atualizada
  sem piscar. Requisições sobrepostas são evitadas (não dispara nova enquanto a anterior
  está em voo). 401 numa re-consulta cai no fluxo de logout já existente.

---

## Bloco B — Confirmação "aplicado no robô"

### Correlação por revisão (`rev`)

Cada push de config carrega um número `rev` (contador monotônico **por device**). O robô
devolve o mesmo `rev` no ACK. O servidor casa o ACK com o `PUT` que o originou — isso
resolve a corrida de dois saves em sequência (cada um tem seu `rev` e seu Future).

### Firmware (`net.cpp`, branch `config` de `handleTextMessage`)

- Depois de `applyConfigJson` + `saveConfig`, envia `{"type":"config_ack","rev":<rev>}`
  via `webSocket.sendTXT`.
- Envia **sempre que recebe o push**, mesmo quando nada mudou (`applyConfigJson` retorna
  false): o admin quer confirmação de recebimento/aplicação, não de "houve diferença".
- O `rev` é lido do payload do push (`doc["rev"]`). Se ausente (compat), envia ACK sem
  `rev` — o servidor trata como não-correlacionável (ver abaixo).

### Servidor

- Novo `AckWaiter` (responsabilidade única, separado do hub que só empurra), em
  `ws/voice.py` ou módulo irmão:
  - `next_rev(device_id: str) -> int` — contador por device.
  - `wait(device_id: str, rev: int, timeout: float) -> "applied" | "no_ack"` — registra um
    `asyncio.Future` sob `(device_id, rev)` e aguarda com timeout; sempre limpa o registro.
  - `resolve(device_id: str, rev: int) -> None` — resolve o Future correspondente, se houver.
- `voice_endpoint` (`ws/voice.py`) passa a despachar os frames de texto do device por
  `type`: `telemetry` → bateria (como hoje); `config_ack` → `waiter.resolve(device_id, rev)`.
  Qualquer outra coisa continua ignorada em silêncio (lixo do device não derruba a conexão).
- `PUT /devices/{id}/config` (`router.py`):
  1. Persiste a config mesclada (como hoje).
  2. Se o device **não** está online (`hub.is_online` False) → responde
     `apply_status: "offline"` na hora, **sem** esperar nem gerar `rev`.
  3. Se online → `rev = waiter.next_rev(id)`, `hub.push_config(id, merged, rev)`, e
     `status = await waiter.wait(id, rev, settings.config_ack_timeout_secs)`. ACK dentro do
     tempo → `"applied"`; timeout → `"no_ack"`.
- `hub.push_config` passa a aceitar `rev` e incluí-lo no payload do frame `config`.
- **Resposta do PUT** vira um envelope novo `ConfigUpdateResult`:
  `{ config: DeviceConfig, apply_status: "applied" | "offline" | "no_ack" }`
  (hoje retorna só o `DeviceConfig`; o firmware não lê essa resposta, só o app).
- Novo setting `config_ack_timeout_secs: float = 5.0` em `config.py` (espelhado em
  `.env.example`), injetável nos testes.

### App (`onSave` em `app.js`)

- Estados do botão/status ao salvar: `Salvar` → `Enviando ao robô…` → conforme
  `apply_status` da resposta:
  - `applied` → ✓ **Aplicado no robô**
  - `offline` → **Salvo. Robô offline — aplica quando reconectar** (verdadeiro: no boot o
    robô faz config-fetch e pega a config persistida)
  - `no_ack` → ⚠ **Salvo, mas o robô não confirmou**
- O app passa a ler a config mesclada de `resp.config` (antes o corpo era o próprio
  `DeviceConfig`).

---

## Casos de borda

- **Robô cai durante a espera** → o Future estoura no timeout → `no_ack`. Não cancelamos
  na desconexão (YAGNI).
- **Dois saves rápidos** → cada um com seu `rev`/Future; o robô responde os dois. Sem
  confusão.
- **Múltiplas abas/admins** → cada `PUT` é independente.
- **ACK no meio de um turno de áudio** → o push de config e o ACK são frames pequenos; o
  ACK é enviado de dentro do handler do evento WS (não durante o `sendBIN` do WAV).
  Verificar na placa que não atrapalha o ciclo de voz.

## Testes

- **Servidor (pytest, TestClient + WebSocket de teste / fake):**
  - `GET /devices` reflete `online: true/false` conforme a presença no hub.
  - `PUT` com device conectado que responde `config_ack` → `apply_status == "applied"`.
  - `PUT` com device offline → `"offline"`, **sem** esperar (retorno imediato).
  - `PUT` com device conectado que **não** responde → `"no_ack"` após timeout **curto
    injetado** (não esperar 5 s reais nos testes).
- **App:** verificação manual no navegador (padrão do 1.6): selo online acende/apaga
  sozinho; os três estados do botão Salvar aparecem conforme o cenário.
- **Firmware:** verificação manual na placa real — round-trip do ACK e que um ACK no meio
  de um turno de áudio não quebra o ciclo.

## Fora de escopo

- Multi-worker (premissa de processo único acima).
- Cancelar a espera do ACK na desconexão do device.
- Canal ao vivo servidor→navegador (SSE/WebSocket): descartado em favor do `PUT` que
  espera o ACK de forma síncrona.
- Report-back de config-fetch no boot (o ACK cobre só o push ao vivo; o boot é REST e não
  tem admin esperando).
