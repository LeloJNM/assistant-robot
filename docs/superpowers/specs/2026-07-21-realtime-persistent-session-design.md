# Sessão Realtime persistente por-conexão (gerenciada) — design

Data: 2026-07-21. Decisões fechadas com o usuário via `superpowers:brainstorming`.
Continuação do `RealtimeEngine` (commit `2fba783`, design `2026-07-20-realtime-engine-design.md`).

> **Este spec é autossuficiente.** Foi escrito para ser executado numa **sessão
> nova do Claude Code**, sem depender do histórico da conversa que o originou.
> Todas as âncoras de arquivo, medições e nomes de API estão abaixo. O prompt
> sugerido para a implementação está na última seção.

---

## 1. Contexto: a investigação que motivou este design

O modo `realtime` do servidor estava demorando a responder. Investigação sistemática
(`superpowers:systematic-debugging`) com instrumentação `[TIMING]` por-estágio dentro
do `run_turn` (essa instrumentação **já foi adicionada** ao `realtime.py` — ver §4).

### Medições reais (dois turnos consecutivos, `gpt-realtime-2.1-mini`)

**Turno 1 (cold — 1º turno após conectar):**
```
WS WAV recebido: 75820 bytes (2.37s de áudio)
RT 1.connect pronto: 2.27s          ← handshake WSS+TLS FRIO
RT 2.session.update: 2.28s          (+0.01)
RT 3.history re-injetado (0 itens): 2.28s
RT 4.áudio enviado (response.create): 2.28s
RT 5.gate liberado (transcrição+moderação): 3.59s   ← SEM "segurou X.XXs"
RT 5.1o delta de áudio da OpenAI: 3.59s
WS primeiro PCM enviado: 3.59s após o WAV
```

**Turno 2 (warm):**
```
WS WAV recebido: 180268 bytes (5.63s de áudio)
RT 1.connect pronto: 0.59s          ← handshake WSS+TLS morno, MAS ainda por-turno
RT 2.session.update: 0.59s
RT 3.history re-injetado (2 itens): 0.60s   ← re-injeção é ~grátis (0.01s)
RT 4.áudio enviado (response.create): 0.61s
RT 5.gate liberado (transcrição+moderação): 2.08s
RT 5.1o delta de áudio da OpenAI: 2.09s
WS primeiro PCM enviado: 2.09s após o WAV
```

### Duas conclusões objetivas (não hipóteses)

1. **O gate de moderação NÃO é o gargalo.** O gate liberou em 2.08s e o 1º delta de
   áudio da OpenAI só chegou em 2.09s — a nota `segurou X.XXs de áudio` nem imprimiu,
   ou seja, **quando o gate abriu ainda não havia áudio para segurar**.
   Transcrição+moderação terminaram *antes* do som chegar. → **Não mexer na moderação.**

2. **O único custo grande que controlamos é o `connect` por-turno:** 0.59s (warm) /
   2.27s (cold). `session.update` + re-injeção de history + upload juntos custam
   ~0.02s. O restante (~1.48s de `response.create` até o 1º áudio) é **latência da
   própria OpenAI** — piso inerente ao meia-duplex (1 WAV por turno), só reduzível com
   uplink streamado no firmware, que está **fora de escopo** (descartado no commit
   `7555370`, ver design 2026-07-20).

### Por que não fica instantâneo como o `archive/v3Realtime`

O `v3Realtime` é uma arquitetura **fundamentalmente diferente**: o ESP conecta
**direto** na OpenAI por **um WSS persistente** com `server_vad`, e o modelo processa
**enquanto a criança fala**. Quando ela para, o áudio já está quase pronto. O modo
atual grava o WAV inteiro e só então começa a processar. Este design **não** tenta
igualar o v3 — ele elimina o único desperdício que está na nossa mão (o `connect`
por-turno), levando o pior caso (1º turno) de 3.59s para ~1.5s.

**Ganho esperado:** warm 2.09s → ~1.5s; **1º turno 3.59s → ~1.5s** (o `connect` frio
sai do caminho crítico e vai para o momento da conexão, antes de a criança falar).

---

## 2. Objetivo e não-objetivos

**Objetivo:** manter **uma sessão Realtime da OpenAI viva por conexão de device**
(reusando o socket entre turnos), eliminando o `connect`+`session.update` por-turno do
caminho crítico — **sem aumentar o custo em conversas longas**.

**Não-objetivos (registrados, fora de escopo):**
- **Uplink streamado / full-duplex / `server_vad` / barge-in / AEC** — o que faria
  igualar o v3. Descartado por decisão de escopo (design 2026-07-20).
- **Mudar o firmware ou o protocolo WS ESP↔servidor.** 100% servidor.
- **Mudar a moderação** — provado que não é o gargalo (§1).
- **Mudar o `DiscretePipelineEngine`** — regressão comportamental zero no discreto.

**Approach de memória escolhido pelo usuário: A) Native trimada** (ver §5).

---

## 3. Arquitetura atual — âncoras exatas de arquivo

Todos os caminhos relativos a `C:\Users\lelo\assistant-robot\server\`.

- **`app/pipeline/realtime.py`** — `class RealtimeEngine` com `async def run_turn(...)`.
  Hoje **por-turno stateless**: `async with client.realtime.connect(model=...) as conn:`
  abre e fecha o socket a cada turno (linha ~184). A instrumentação `[TIMING]` de §4 já
  está aqui. As funções auxiliares `_pcm_from_wav`, `_history_item`, `_error_text` e o
  helper `_log_costs` estão neste arquivo.
- **`app/pipeline/engine.py`** — o seam:
  - `VoiceEngine` (Protocol, `@runtime_checkable`) com a assinatura de `run_turn(client,
    device_id, wav_bytes, config, context_provider, moderation, history) -> AsyncIterator[dict]`.
  - `DiscretePipelineEngine` (embrulha `run_pipeline`, **não tocar**).
  - `get_engine(name)`: `"discrete"` / `"realtime"`.
- **`app/main.py:41`** — `app.state.engines = {name: get_engine(name) for name in VOICE_ENGINES}`.
  **Importante:** há **UM** `RealtimeEngine` singleton por servidor. É nele que o
  `dict[device_id → sessão]` vai morar. `app.state.client` (`AsyncOpenAI`) é criado no
  lifespan e fechado no shutdown (`main.py:28,48`).
- **`app/ws/voice.py`** — o handler `voice_endpoint`:
  - Loop por turno em ~`while True` (linha 81); escolhe o engine por turno
    (`app.state.engines.get(config.voice_engine, ...engines["discrete"]]`, linha 116) e
    chama `engine.run_turn(...)` (linha 120). `history` é uma lista **por-conexão**
    criada na linha 78 e passada a cada turno.
  - **`finally` nas linhas 147-149** (`hub.unregister(...)` + log de desconexão) — é
    **aqui** que entra o teardown da sessão persistente (§Ciclo de vida).
  - A instrumentação `[TIMING] WS ...` (linhas 105-144) permanece.
- **`app/pipeline/orchestrator.py`** — helpers reusados pelo realtime:
  - `_text(msg_type, **fields)` (l.30), `_pcm(data)` (l.34), `_speak(client, text, voice)`
    (l.46, usado na recusa de moderação), `_remember(history, user_text, reply)` (l.38).
  - `_remember` usa janela `max_msgs = settings.max_history_turns * 2` (l.41).
  - `_PCM_CHUNK_BYTES = 8192` (l.27).
- **`app/config.py`** — `max_history_turns: int = 6` (l.78); `realtime_model` default
  (l.67); `stt_model`; `tts_sample_rate` (usado em `_PCM24K`).
- **`app/pipeline/transcode.py`** — `resample_pcm16_to_24k(pcm)` (entrada 16k→24k) e
  `class StreamingResampler` com `.push(bytes)` / `.flush()` (saída 24k→16k).
- **`tests/pipeline/fakes.py`** — dublês. Realtime: `FakeRealtimeClient` (com
  `client.realtime.connect(model=...)` → `FakeRealtimeConnection`), `FakeRealtimeConnection`
  (context manager + async-iterável, com `session_updates`, `items_created`,
  `audio_appended`, `committed`, `response_created`, `closed`, `model`), `RTEvent`,
  `rt_script(...)`, `collect(gen)`, `event_types(events)`.
- **`tests/pipeline/test_realtime.py`** — a suíte do RealtimeEngine. Também relevantes:
  `test_orchestrator_events.py`, `test_orchestrator_moderation.py`, `test_engine.py`.
  Baseline atual: **48 passed** em `tests/pipeline/`.

---

## 4. Instrumentação `[TIMING]` — JÁ ADICIONADA

Estes `print`s **já existem** no `realtime.py` (foram adicionados durante a
investigação; são só logs, comportamento inalterado). **Mantê-los** — depois da
mudança eles provam o ganho (vão mostrar `1.connect pronto ~0.00s` nos turnos
reusados). São eles: `RT 1.connect pronto`, `RT 2.session.update`,
`RT 3.history re-injetado (N itens)`, `RT 4.áudio enviado (response.create)`,
`RT 5.1o delta de áudio da OpenAI`, `RT 5.gate liberado (... segurou X.XXs de áudio)`.

Na versão persistente, os marcos 1-4 só disparam **quando a sessão é (re)aberta**;
nos turnos reusados, adicionar um marco `RT 0.sessão reusada` no lugar.

---

## 5. Design

### 5.1 Onde a sessão vive

O seam `VoiceEngine.run_turn(...)` **continua por-turno e com a mesma assinatura**
(não toca o discreto nem o handler do WS). O `RealtimeEngine` (singleton, §3) ganha
estado interno:

```python
self._sessions: dict[str, _Session]   # device_id → sessão viva
```

`_Session` é uma pequena classe que embrulha:
- `mgr: AsyncRealtimeConnectionManager` e `conn: AsyncRealtimeConnection` (a conexão
  viva — ver §8 sobre abrir/fechar manualmente);
- `applied: tuple[str, str, str]` = (`realtime_model`, `persona`, `voice`) aplicados,
  para detectar mudança de config;
- `ctx_item_ids: collections.deque[str]` = ids dos **itens de texto** atualmente no
  contexto da sessão (para a poda da janela);
- `lock: asyncio.Lock` — serializa turnos do mesmo device (defesa; o handler já é
  sequencial por conexão, mas o `conn` do SDK não é seguro para uso concorrente).

`run_turn` faz `get-or-create` da `_Session` para `device_id`, adquire o `lock`, e usa
o `conn` guardado. **Não fecha** o `conn` no `finally` (só a moderação é cancelada, como
hoje). O fechamento acontece no teardown (§5.2) ou na reconexão (§5.5).

### 5.2 Ciclo de vida / teardown

- **Abrir:** preguiçoso, no 1º turno do device (ou após reconexão). Idealmente a sessão
  pode ser pré-aquecida no `hub.register`/`accept` do WS para tirar o `connect` frio do
  1º turno também — **opcional**, mas é o que zera o pior caso. Se implementar o
  pré-aquecimento, fazê-lo de forma que uma falha ao pré-aquecer não derrube a conexão
  (cai no caminho preguiçoso).
- **Fechar:** `RealtimeEngine.close_device(device_id)` fecha o `conn` (via
  `mgr.__aexit__`) e remove a entrada do dict. Chamado no **`finally` do
  `voice_endpoint`** (voice.py:147-149). Como só o engine realtime tem estado, o handler
  faz duck-typing sobre os engines conhecidos:
  ```python
  for eng in app.state.engines.values():
      closer = getattr(eng, "close_device", None)
      if closer is not None:
          await closer(device_id)
  ```
  (Alternativa: chamar direto em `app.state.engines["realtime"]`. O duck-typing é mais
  robusto a engines stateful futuros.)
- **Shutdown do servidor:** o `main.py` fecha `app.state.client` no lifespan; adicionar
  o fechamento de todas as sessões vivas do engine realtime antes disso é desejável
  (evita sockets pendurados). Opcional se o teardown por-conexão já cobre o caso comum.

### 5.3 Ciclo do turno (dentro do `run_turn`, sessão reusada)

1. **Reconciliar config** contra `session.applied`:
   - `realtime_model` mudou → **reconectar** (o modelo é fixado no `connect`; ver §5.5).
     Reconexão re-aplica `session.update` e re-injeta `history` como texto.
   - só `persona`/`voice` mudou → `await conn.session.update(...)` (barato).
   - nada mudou → pular (sem round-trip).
   Atualizar `session.applied`.
2. **Subir áudio do usuário** (idêntico ao de hoje): `_pcm_from_wav(wav)` →
   `resample_pcm16_to_24k` → `conn.input_audio_buffer.append(audio=b64)` →
   `conn.input_audio_buffer.commit()` → `conn.response.create()`.
3. **Consumir eventos até o fim da resposta.** Hoje o código usa `async for event in
   conn`. Na versão persistente, **confirmar** se re-iterar `async for` no mesmo `conn`
   em turnos seguintes funciona; se houver dúvida, usar o **loop explícito
   `await conn.recv()`** (o SDK expõe `AsyncRealtimeConnection.recv()`), quebrando em
   `response.done`. A tradução de eventos → contrato do seam e o **gate de moderação
   ficam EXATAMENTE como hoje** (são estado local do turno).
4. **Gerência de memória (§5.4)** ao fim do turno.
5. `_remember(history, input_transcript, reply)` — mantém a lista externa (§5.4).

### 5.4 Memória gerenciada — Approach A (native trimada)

**Objetivo:** o contexto da sessão nunca acumula **áudio** (caro); só texto janelado.

Durante o turno, capturar dois ids de item:
- **id do item de áudio do usuário:** do evento `input_audio_buffer.committed` →
  `event.item_id` (confirmado: `types/realtime/input_audio_buffer_committed_event.py`,
  campo `item_id: str`). Fallback: primeiro `conversation.item.added`/`.created`.
- **id do item de resposta do assistente:** do evento `response.output_item.done` →
  `event.item.id` (arquivo `response_output_item_done_event.py`). Fallback: a lista
  `response.output[*].id` no `response.done`.

Ao fim do turno (após `response.done`, no ramo **não-bloqueado**):
1. `await conn.conversation.item.delete(item_id=<user_audio_item_id>)`
2. `await conn.conversation.item.delete(item_id=<assistant_audio_item_id>)`
   (método confirmado: `conn.conversation.item.delete(item_id=...)`.)
3. Inserir 2 itens de **texto** via `conn.conversation.item.create(item=...)`, reusando
   o shape do helper `_history_item` já existente (user → `input_text`, assistant →
   `output_text`). Guardar os ids retornados/observados em `session.ctx_item_ids`.
4. **Podar a janela:** enquanto `len(session.ctx_item_ids) > settings.max_history_turns
   * 2`, `popleft()` o id mais antigo e `conn.conversation.item.delete(item_id=...)`.

A lista externa `history` continua sendo mantida por `_remember` (fonte-de-verdade
durável, usada para log e para **reconstruir** o contexto na reconexão, §5.5). A janela
de `ctx_item_ids` espelha a de `_remember` (`max_history_turns * 2`), então as duas
ficam alinhadas.

**No ramo bloqueado (moderação):** o comportamento de recusa fica **idêntico ao de
hoje** (descarta o áudio, fala a recusa via `_speak`, `_remember(history,
input_transcript, refusal)`). Como o turno bloqueado não deve deixar o áudio do usuário
poluir o contexto, **também apagar o item de áudio do usuário** desse turno e inserir só
o texto (a pergunta + a recusa), mantendo a paridade de memória com o discreto.

### 5.5 Falha e reconexão

O SDK **já tem reconexão de transporte embutida** no `connect(...)`
(`on_reconnecting`, `max_retries=5`, `initial_delay=0.5`, `max_delay=8.0`). **Porém**,
uma reconexão abre uma **sessão nova na OpenAI — o contexto server-side é perdido**.
Logo, a reconexão de socket não basta; precisamos re-hidratar a sessão.

Política:
- Ao (re)abrir um `conn` (1ª vez ou após queda): `session.update` + re-injetar o
  `history` externo como itens de texto (reusando `_history_item`), repovoando
  `session.ctx_item_ids`. Isso é o mesmo trabalho barato do `connect` de hoje, só que
  agora **amortizado** (só quando o socket cai, não todo turno).
- Se uma operação de WS estourar no meio do turno (socket caiu): fechar/descartar a
  `_Session`, **reabrir uma vez**, re-hidratar do `history` e **refazer o turno**. Se a
  reabertura falhar → emitir `error` + `done` (mesma degradação graciosa de hoje). **Um
  único retry**, sem loop.
- Usar o hook `on_reconnecting` do SDK para re-aplicar `session.update` é uma
  alternativa mais limpa que o retry manual — **avaliar na implementação**; o retry
  manual é o fallback garantido.

---

## 6. Mudanças concretas por arquivo

- **`app/pipeline/realtime.py`** (grosso da mudança):
  - Adicionar `class _Session` (ou dataclass) + `self._sessions` no `RealtimeEngine`.
  - Extrair a lógica de "abrir e configurar sessão" (connect + `session.update` +
    re-injeção de history) para um método reusável (usado na 1ª abertura e na
    reconexão).
  - `run_turn`: get-or-create sessão, `lock`, reconciliar config, subir áudio, consumir
    eventos (mantendo tradução + gate), gerência de memória A, `_remember`.
  - `close_device(device_id)` para o teardown.
  - Ajustar os marcos `[TIMING]` (marco de "sessão reusada" nos turnos que não abrem).
- **`app/ws/voice.py`**: no `finally` (l.147-149), chamar `close_device` nos engines que
  o expõem (duck-typing, §5.2). Nada mais muda (o seam é o mesmo).
- **`app/main.py`** (opcional): fechar sessões realtime vivas no shutdown do lifespan.
- **`tests/pipeline/fakes.py`**: estender os dublês (§7).
- **`tests/pipeline/test_realtime.py`**: casos novos (§7). Não alterar os testes do
  discreto.

Nenhuma mudança em `engine.py` (Protocol/`get_engine`), `orchestrator.py`, `models.py`,
`config.py`, firmware ou PWA.

---

## 7. Testes (TDD) e extensão dos dublês

Escrever os testes **antes** (usar `superpowers:test-driven-development`). O contrato
observável por-turno **não muda**, então os testes de sequência de eventos e de
moderação existentes em `test_realtime.py` **devem continuar passando** sem edição.

### Extensões necessárias em `fakes.py`
O `FakeRealtimeConnection`/`FakeRealtimeClient` hoje assumem **um turno** (script fixo,
uma conexão). Estender para:
- **Reuso entre turnos:** o `conn` precisa ser re-iterável / responder a `recv()` por
  turno com um **script por-turno** (ex.: aceitar uma lista de scripts, um por turno);
  `FakeRealtimeClient._connect` deve contar **quantas vezes** foi chamado (asserção de
  "abriu 1× só" vs "reconectou").
- **`item.delete`:** o `_RTConversationItemResource` precisa de `async def delete(*,
  item_id, event_id=None)` registrando os ids apagados (`conn.items_deleted`).
- **ids nos eventos:** `rt_script` deve emitir `input_audio_buffer.committed`
  (com `item_id`) e `response.output_item.done` (com `item.id`), além do que já emite,
  para a gerência de memória ter ids para apagar.
- **Reconexão:** um modo do dublê que faz a 1ª operação de WS de um turno levantar (ex.:
  `append` estoura) para exercitar o caminho de reabrir+re-hidratar+refazer.

### Casos de teste novos
1. **Reuso:** dois `run_turn` no mesmo `device_id` → `connect` chamado **1× só**;
   `session.update` **não** re-enviado no 2º turno (config igual).
2. **Trim de áudio (custo):** após cada turno, os ids do áudio do usuário e da resposta
   foram **apagados** (`items_deleted`); o contexto guardado é só texto; ao longo de N >
   `max_history_turns` turnos, `len(ctx_item_ids)` fica **≤ `max_history_turns*2`** e os
   itens de texto mais antigos foram apagados.
3. **Config muda:** mudar `persona`/`voice` entre turnos → `session.update` re-enviado,
   `connect` **não** re-chamado; mudar `realtime_model` → `connect` re-chamado
   (reconecta) e history re-injetado.
4. **Reconexão:** operação de WS estoura no meio do turno → dublê reabre, re-injeta o
   `history`, e o turno **completa** com a mesma sequência observável; um único retry.
5. **Teardown:** `close_device(device_id)` fecha o `conn` (`closed == True`) e remove a
   sessão do dict; um `run_turn` seguinte reabre.
6. **Paridade preservada:** os testes existentes de sequência (`tts_start`→PCM→
   `tts_done`→`done` exatamente uma vez) e do **gate de moderação** (lento bloqueando →
   nada vaza + recusa; lento liberando → mesma sequência) continuam verdes.
7. **`aclose`:** abandonar o gerador no meio **não** fecha a sessão persistente (ela
   sobrevive ao turno; só a task de moderação é cancelada) — cuidado: isto **inverte** a
   expectativa do teste `aclose` atual, que assume sessão por-turno. Ajustar esse teste
   para a nova semântica (a sessão fecha no `close_device`, não no fim do turno).

**Baseline a preservar:** `pytest tests/pipeline/` (hoje **48 passed**) não pode cair
(fora o ajuste consciente do caso 7). Rodar a suíte inteira do server ao final.

---

## 8. Detalhes de API do SDK (confirmados em `openai==2.45.0`)

- `client.realtime.connect(model=...)` retorna um **`AsyncRealtimeConnectionManager`**
  (não uma corrotina). Hoje o código usa `async with ... as conn`. Para manter aberto
  entre turnos, guardar o manager e entrar/sair na mão:
  ```python
  mgr = client.realtime.connect(model=model)
  conn = await mgr.__aenter__()      # AsyncRealtimeConnection
  # ... usar conn por vários turnos ...
  await mgr.__aexit__(None, None, None)   # no close_device
  ```
  (`__aenter__` em `resources/realtime/realtime.py:648`, `__aexit__` em `:733`.)
- `AsyncRealtimeConnection.recv()` (`:325`) devolve o próximo evento — alternativa ao
  `async for` para o loop por-turno numa conexão persistente.
- `conn.conversation.item.delete(item_id=...)` — `async def delete` em `:1575`.
- Evento `input_audio_buffer.committed` → `.item_id`
  (`types/realtime/input_audio_buffer_committed_event.py`).
- Evento `response.output_item.done` → `.item.id`
  (`types/realtime/response_output_item_done_event.py`).
- Eventos já tratados e funcionando hoje (não mudar):
  `conversation.item.input_audio_transcription.completed` (`.transcript`),
  `response.output_audio_transcript.delta` (`.delta`),
  `response.output_audio.delta` (`.delta` base64),
  `response.done` (`.response.usage`), `error`.
- `session.update` GA (já em uso, manter): `session={"type":"realtime",
  "instructions": persona, "output_modalities":["audio"], "audio":{"input":{"format":
  _PCM24K,"transcription":{"model": stt_model},"turn_detection": None},
  "output":{"format": _PCM24K,"voice": voice}}}` com `_PCM24K = {"type":"audio/pcm",
  "rate": settings.tts_sample_rate}`.

**A confirmar na implementação** (não bloqueia o design): (a) re-iterar `async for` no
mesmo `conn` entre turnos vs. usar `recv()`; (b) nomes GA exatos de
`response.output_item.done` / `conversation.item.added` no `async for` (o dublê fixa o
que o código consome); (c) usar `on_reconnecting` do SDK vs. retry manual (§5.5).

---

## 9. Sequência de implementação sugerida

1. Estender os dublês em `fakes.py` (reuso multi-turno, `item.delete`, ids nos eventos,
   modo de falha p/ reconexão).
2. Escrever os testes novos (§7) — **falhando** (TDD).
3. `_Session` + `self._sessions` + método de abertura/configuração reusável no
   `RealtimeEngine`.
4. `run_turn` persistente: get-or-create, `lock`, reconciliação de config, gerência de
   memória A. Fazer os testes de reuso/trim/config passarem.
5. Reconexão + `close_device` + o `finally` do `voice.py`. Fazer reconexão/teardown
   passarem.
6. Ajustar o teste `aclose` (caso 7) para a nova semântica de sessão persistente.
7. Ajustar os marcos `[TIMING]` (marco "sessão reusada").
8. Rodar a suíte inteira do server; confirmar baseline preservado.
9. (Opcional) pré-aquecer a sessão no accept do WS p/ tirar o `connect` frio do 1º turno.
10. Marcar o sub-item no `IMPLEMENTATION_CHECKLIST.md` no padrão dos itens concluídos.

**Verificação end-to-end (na máquina do usuário, com device real):** rodar 2+ turnos no
modo realtime e conferir nos logs que `RT 1.connect pronto` só aparece no 1º turno (ou
no pré-aquecimento) e que `WS primeiro PCM enviado` caiu de ~2.1s (warm) / ~3.6s (cold)
para ~1.5s. Confirmar no resumo de custo que os tokens de **áudio In** por turno **não
crescem** ao longo de uma conversa longa (prova do trim).

