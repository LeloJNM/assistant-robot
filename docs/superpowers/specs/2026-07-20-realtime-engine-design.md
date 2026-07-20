# RealtimeEngine (half-duplex) + seleção de modo no app — design

Data: 2026-07-20. Decisões fechadas com o usuário via `superpowers:brainstorming`.
Continuação do item 2.6 (seam `VoiceEngine`, já entregue no commit `d94d54b`).

## Problema

O 2.6 introduziu o seam `VoiceEngine.run_turn(...)` justamente para permitir
trocar o pipeline discreto (STT→LLM→TTS) pelo modo Realtime da OpenAI sem
reescrever o servidor, e deixou o `RealtimeEngine` explicitamente fora de escopo
com a justificativa de que "exige mudar o protocolo WS e o firmware". Este design
projeta esse `RealtimeEngine` — e mostra que a justificativa do 2.6 valia para o
modo **full-duplex com barge-in**, não para o que o usuário de fato quer.

## Renegociação de escopo (o que muda em relação à nota do 2.6)

O usuário definiu que a **motivação do realtime é latência e naturalidade da
fala, NÃO barge-in** (interromper o robô falando por cima). Essa única decisão
derruba a premissa cara do 2.6:

- Barge-in era o que exigia mic aberto durante a fala do alto-falante → **AEC**
  (cancelamento de eco) no ES7210/ES8311, o rabbit-hole de DSP descrito no design
  do 2.4 (`2026-07-19-monitor-bateria-design.md:42-50`).
- Sem barge-in, o robô mantém o ciclo **escuta → depois fala** (half-duplex) que
  o firmware já faz hoje. O device continua mandando **1 WAV por turno** e
  recebendo PCM+eventos de volta, **oblívio a qual engine rodou**.

**Consequência:** o `RealtimeEngine` é 100% servidor. **Firmware e protocolo WS
não mudam.** É exatamente o cenário para o qual o seam do 2.6 foi construído.

### Fora de escopo (registrado, não feito no v1)

- **Full-duplex / barge-in / AEC** — a razão inteira de o realtime ter parecido
  caro no 2.6. Fora por decisão explícita de motivação.
- **Uplink streamado** (firmware streamando o áudio enquanto grava, para cortar o
  tempo de `sendBIN`) — **já medido e descartado** no commit `7555370`
  ("descarta o upload streamado"). v1 mantém 1-WAV-por-turno.
- **Moderação de saída** — modera-se só a entrada, por paridade com o discreto
  (ver §4).
- **Sessão Realtime por-conexão** (memória nativa entre turnos, sem handshake
  repetido) — otimização futura de latência; v1 é por-turno stateless (ver §3).

## Arquitetura

### 1. O engine atrás do seam

Novo `server/app/pipeline/realtime.py` com `class RealtimeEngine`, implementando
o `VoiceEngine` (Protocol) do 2.6 — **mesma assinatura** de `run_turn(client,
device_id, wav_bytes, config, context_provider, moderation, history)` e **mesmo
contrato de eventos de saída** (`status` / `transcription` / `token` /
`tts_start` / PCM binário / `tts_done` / `done` / `error`).

A fábrica `get_engine` (em `pipeline/engine.py`) ganha `"realtime" →
RealtimeEngine()`. `DiscretePipelineEngine` continua intocado.

`context_provider` fica na assinatura mas o `RealtimeEngine` **não o usa** no v1
(a Realtime API tem contexto próprio; RAG externo é problema de outro dia) — é
exatamente a folga que o 2.6 documentou ao marcar `context_provider`/`moderation`
como opcionais na semântica.

### 2. Bridge por turno (o miolo do `run_turn`)

Stateless, um turno por chamada:

1. **Abre** uma sessão Realtime da OpenAI no modelo **`config.realtime_model`**
   (ver §5/§6 — escolhido por device) e faz `session.update`:
   `instructions = config.persona`, `voice = config.voice`, transcrição da
   entrada ligada, modalidades áudio+texto, formato de saída PCM16.
2. **Re-injeta o `history`** (turnos anteriores) como itens de conversa de
   **texto** — a mesma memória multi-turno que o discreto obtém injetando
   `history` no prompt (`orchestrator.py:_remember` / `build_messages`). Nada de
   re-enviar áudio antigo.
3. **Sobe o áudio do usuário:** tira o header do WAV (16 kHz mono 16-bit) →
   resample **16k→24k** → `input_audio_buffer.append` (PCM base64) →
   `input_audio_buffer.commit` → `response.create`.
4. **Consome os eventos da Realtime e traduz para o contrato do seam:**
   - transcrição da entrada → evento `transcription` (e alimenta o portão de
     moderação, §4);
   - transcrição da resposta (deltas) → eventos `token` (paridade com o discreto
     e log do texto);
   - deltas de áudio da resposta → resample **24k→16k**, fatia em
     `_PCM_CHUNK_BYTES` e emite PCM — **reusando o caminho de saída do `_speak`**
     do orquestrador (o mesmo `tts_start`/PCM/`tts_done` que o firmware já
     espera; ver `net.cpp:263-273`).
   - fim da resposta → `done`.
5. **Atualiza o `history`** com o texto do usuário + a transcrição da resposta,
   pela mesma política de janela do `_remember` (`max_history_turns`).

**Áudio:** o resample 24k→16k já existe no caminho do TTS (`pipeline/tts.py`,
`stream_pcm16k`); o v1 reusa/estende esse módulo e adiciona o caminho inverso
16k→24k para a entrada. Sem dependência nova.

### 3. Ciclo de vida da sessão: por-turno, stateless

Abre/fecha a sessão Realtime a cada `run_turn`. Encaixa limpo no seam (que é
por-turno por contrato), não guarda estado entre turnos e é reversível. A memória
multi-turno vem da re-injeção de `history` como texto (§2, passo 2), como no
discreto.

**Trade-off aceito e a medir:** paga-se o handshake de sessão a cada turno
(~centenas de ms), atrito contra o objetivo de latência. É consciente — no
espírito do orçamento de latência do 2.2, o número real deve ser **medido** antes
de considerar a alternativa por-conexão (fora de escopo). O `finally` do
`run_turn` **fecha a sessão Realtime** mesmo quando o consumidor abandona o
gerador, preservando a propagação de `aclose` que o 2.6 fixou.

### 4. Moderação: paridade com o discreto (só entrada)

`moderation.check` dispara sobre a **transcrição da entrada** (o que a criança
disse) assim que ela chega, e o **portão segura os deltas de áudio** da resposta
até o veredito — o mesmo invariante do `_gate()` do orquestrador
(`orchestrator.py:146-160`): conteúdo bloqueado nunca vira som.

Bloqueado → descarta o áudio da resposta e **fala a mesma mensagem de recusa** do
discreto, reusando o TTS existente (`stream_pcm16k` via `_speak`), para a recusa
ser idêntica entre modos. Comportamento observável idêntico ao discreto — é o que
os testes de paridade vão fixar.

Confia-se na **saída** do modelo áudio-nativo como se confia hoje na saída do
LLM+persona. Moderação de saída fica fora de escopo (custaria esperar a
transcrição da resposta inteira, matando o ganho de latência e divergindo do
discreto).

### 5. Seleção de modo por-device

Hoje (2.6) o engine é **global do servidor**: `settings.voice_engine` →
`app.state.engine`, singleton no boot. O usuário quer escolher **por device, no
app**. Mudança:

São **dois eixos** de escolha por device, ambos no `DeviceConfig` e editáveis no
app: o **engine** (discreto vs realtime) e, quando realtime, **qual dos dois
modelos** rodar. O usuário quer os dois modelos disponíveis "por enquanto" para
testar e trocar fácil pelo app.

- **`DeviceConfig`** (`models.py`) ganha:
  - `voice_engine: str`, default de fábrica = `settings.voice_engine` (o campo
    global do 2.6 vira o **default**, o device sobrescreve). Validado no PUT
    contra `discrete` / `realtime`.
  - `realtime_model: str`, default de fábrica = `settings.realtime_model`.
    Só tem efeito quando `voice_engine == "realtime"` (ignorado no discreto).
    Validado no PUT contra a **allowlist** de modelos realtime (§6) — hoje
    `gpt-realtime-2.1-mini` e `gpt-realtime-2.1`.
  - `DeviceConfigUpdate` ganha os dois campos opcionais. Nome/modelo inválido →
    422, no mesmo espírito do `get_engine` que derruba a subida em vez de cair em
    default silencioso.
- **`ws/voice.py`** escolhe o engine **por turno** a partir de
  `config.voice_engine`, via um pequeno registro `app.state.engines` (dict
  `nome → instância`, montado no boot a partir dos engines conhecidos),
  substituindo o singleton `app.state.engine`. O `RealtimeEngine` lê
  `config.realtime_model` dentro do `run_turn` (§2), então trocar de modelo é só
  editar a config — nenhum engine novo por modelo.
- **PWA** (`static/app.js` + `index.html`): um `<select>` "Modo de voz"
  (Discreto / Realtime) e, quando Realtime está escolhido, um segundo `<select>`
  "Modelo realtime" aparece (mini / full) — mesmo padrão condicional do
  `voice-custom` que já mostra/esconde conforme a voz (`app.js:415-419`). Os dois
  modelos são listados no app espelhando a allowlist do servidor, como
  `COMMON_VOICES` já espelha as vozes da OpenAI. Tudo no mesmo padrão diff-only
  (só envia o campo que mudou). O firmware **ignora** os campos no push de config
  (campos desconhecidos, como `net.cpp:handleTextMessage` já faz).

### 6. Config e custo

- **Modelos (confirmados na doc da OpenAI, 2026-07-20):** dois modelos realtime
  áudio↔áudio, ambos via WebSocket em `v1/realtime`, janela de 128k, cutoff
  2024-09-30:
  - `gpt-realtime-2.1-mini` — "distilled", mais rápido/barato. **Default.**
  - `gpt-realtime-2.1` — completo, com esforço de raciocínio configurável.
- **`Settings`** (`config.py`) ganha `realtime_model: str = "gpt-realtime-2.1-mini"`
  (default de fábrica para device novo), espelhando `stt_model`/`llm_model`/
  `tts_model` e refletido no `.env.example`. A **allowlist** dos modelos aceitos
  é uma constante do módulo (ex.: `REALTIME_MODELS = ("gpt-realtime-2.1-mini",
  "gpt-realtime-2.1")`), usada tanto na validação do PUT (§5) quanto como fonte
  da lista que a PWA oferece. Extensível: adicionar um modelo novo é só um item
  na tupla.
- **Custo:** a Realtime fatura por **token de áudio** (entrada/saída), não por
  caracteres de TTS nem por segundos de STT — e os **dois modelos têm preços bem
  diferentes** (mini: $10 / $20 por 1M tokens in/out; full: $32 / $64). Então o
  resumo de custo do realtime precisa de **tarifas por modelo**, não uma taxa
  única. O `RealtimeEngine` emite um resumo próprio — um branch ou função
  separada no `pipeline/cost.py`, sem tentar encaixar o modelo de custo do
  realtime na contabilidade do discreto.

## Testes (TDD)

Espelham a suíte do discreto (`tests/pipeline/test_orchestrator_events.py` e
`test_orchestrator_moderation.py`), que o 2.6 já provou serem o contrato:

- Um **dublê de sessão Realtime** nos moldes do `tests/pipeline/fakes.py`
  (`FakeClient`), com eventos roteirizados (transcrição de entrada, deltas de
  áudio, deltas de texto, fim) e **latência controlável** por etapa — sem isso a
  corrida da moderação não é exercitável, mesma lição do 2.2.
- **Sequência de eventos:** cada resposta emite `tts_start` → PCM → `tts_done` e
  o turno fecha em `done` exatamente uma vez (paridade com
  `test_orchestrator_events.py`).
- **Portão de moderação:** moderação lenta e bloqueando → nenhum áudio da
  resposta vaza, só a recusa é falada; moderação lenta e liberando → mesma
  sequência observável (paridade com `test_orchestrator_moderation.py`).
- **Propagação de `aclose`:** abandonar o gerador no meio fecha a sessão Realtime
  (o análogo ao cancelamento do `mod_task` testado no
  `tests/pipeline/test_engine.py`).
- **Seam:** `get_engine("realtime")` devolve `RealtimeEngine`.

**Regressão comportamental zero no discreto:** nenhuma das mudanças acima toca o
comportamento do `DiscretePipelineEngine`; a suíte inteira (106 passed hoje) não
pode cair.

## A confirmar na implementação (não-bloqueante para o design)

Os **ids dos modelos já estão confirmados** (§6). Falta confirmar contra a doc
oficial, antes/durante a implementação (o design não depende desses nomes, mas o
código depende):

- método do SDK para abrir a sessão (ex.: `client.beta.realtime.connect(...)`) e
  o formato dos eventos (nomes de `input_audio_buffer.*`, `response.*`, etc.);
- formatos e sample rates de áudio de entrada/saída aceitos (o design assume
  PCM16 24 kHz — as páginas de modelo não detalham o codec; confirmar na doc da
  Realtime API);
- nomes das vozes suportadas e como `config.voice` mapeia para elas.

Quando formos escrever o prompt de execução, vale **buscar a doc da Realtime API**
e pinar esses nomes, para o prompt não chutar.

## Sequência de implementação sugerida

1. `Settings.realtime_model` + `REALTIME_MODELS` (allowlist) + `.env.example`.
2. `RealtimeEngine` em `pipeline/realtime.py` (lendo `config.realtime_model`) +
   dublê de sessão + testes de evento/moderação/`aclose` (TDD).
3. `get_engine("realtime")` + registro `app.state.engines` + seleção por turno em
   `ws/voice.py`.
4. `DeviceConfig.voice_engine` + `DeviceConfig.realtime_model` + validação dos
   dois no PUT + testes de config.
5. `<select>` de modo + `<select>` condicional de modelo realtime na PWA.
6. Resumo de custo do realtime no `cost.py`, com tarifas por modelo.
7. Marcar o sub-item no `IMPLEMENTATION_CHECKLIST.md` com nota no padrão dos
   itens concluídos.
