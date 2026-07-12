# Plano — Replanejamento do Robô Tutor (análise + PRD, sem código)

## Context

O usuário quer replanejar do zero o firmware/servidor de um robô assistente/tutor de estudos
baseado na **Waveshare ESP32-S3-AUDIO-Board v1.1**. Hoje o robô é um *thin client* de áudio que
grava a voz (push-to-talk), envia ao servidor e reproduz a resposta em TTS. O servidor atual usa
**Whisper (STT) + LLM/RAG + Kokoro TTS (local)**. O objetivo do replanejamento é migrar para um
pipeline **100% OpenAI, discreto (3 chamadas: STT → LLM → TTS)** — Realtime API está **descartada
por custo** — e deixar a arquitetura preparada (sem reescrita futura) para 3 features: **RAG
especializado**, **guardrails/moderação** e **app mobile de configuração** (Wi-Fi provisioning,
troca de voz, edição de persona, upload de arquivos p/ contexto, chat de texto).

Entregável desta rodada: **análise (Fase 1 e 2) + `PRD.md` (Fase 3)**. **Nenhum código** deve ser
escrito. Regras: citar o datasheet para afirmações de hardware e citar arquivo/linha para
afirmações sobre o código/libs; listar dúvidas em vez de assumir.

> Mapeamento de nomes (o prompt usa nomes diferentes dos reais no disco):
> `assistantrobotv2/` → **`robot_voice_assistant_v2/`** (firmware atual + libs de HW);
> também existe **`robot_voice_assistant/`** (firmware v1 + docs do servidor);
> `audioboarddatasheet/` → **`AudioDevBoardDatasheet/`** (1 PDF de esquemático).

---

## Fase 1 — Análise da implementação atual (achados)

### Lado ESP32-S3 (`robot_voice_assistant_v2/robot_voice_assistant_v2.ino`, 1319 linhas)
- **Arquitetura**: thin client, FreeRTOS 4 tasks — `net` (core0, prio4), `mic` (core1, prio3),
  `spk` (core1, prio5), `btn` (core0, prio3) (`.ino:1272-1275`). Máquina de estados
  SETUP/IDLE/LISTENING/PROCESSING/RESPONDING (`.ino:134-140`).
- **Captura de áudio**: ES7210 ADC em **TDM estéreo 16-bit @ 16 kHz**, MCLK ratio 256, bias 2.87V,
  ganho 30 dB (`.ino:853-866`); barramento I2S **único compartilhado** com o ES8311, modo estéreo
  (`.ino:868-876`). Task mic lê estéreo e faz **downmix L+R → mono** para melhor SNR
  (`.ino:989-992`).
- **Botão / disparo**: PTT via BOOT/GPIO0 (ISR, short-press), KEY2 (TCA9555 EXIO10) e botão externo
  GPIO3; long-press 3s no GPIO0 ou GPIO4 → deep sleep (`.ino:429-500, 1088-1143`).
- **VAD local**: RMS, threshold 500, auto-stop após 1500 ms de silêncio, grace 800 ms
  (`.ino:127-130, 1010-1033`).
- **Envio ao servidor**: acumula **todo** o áudio em buffer PSRAM (até 15 s / 480 000 bytes,
  `.ino:105-107`), monta **WAV completo (header 44 bytes)** e envia como **uma única mensagem
  binária WebSocket** ao final da gravação — **não** é streaming de upload (`.ino:914-938`).
- **Recepção/reprodução**: WebSocket recebe JSON de controle + **chunks PCM raw (16 kHz, int16, LE)**;
  enfileira em fila FreeRTOS de 48 blocos (~96 KB) e a task spk expande **mono → estéreo** e escreve
  no I2S (`.ino:721-748, 1043-1086`). Streaming *por sentença* (`tts_start`→PCM→`tts_done`→`done`).
- **Rede/auth**: WiFi + `POST /auth/login` (**form-urlencoded** `username/password`) → JWT;
  WebSocket `ws(s)://host/esp32/voice?token=<JWT>` (`.ino:577-637, 791-806`). SSL usa
  `setInsecure()` (`.ino:593`). Credenciais/WiFi/URL **hardcoded** em `#define` (`.ino:38-49`).

### Lado servidor (⚠️ **código não está no repositório** — só docs)
- `robot_voice_assistant/openapi.json` está **vazio (0 bytes)**. A análise do servidor hoje só pode
  se basear em `ESP32_API_DOCS.md` e `DESCRITIVO_TECNICO.md`.
- Pipeline documentado: **STT = OpenAI Whisper**, **LLM com RAG** (base "sala maker"),
  **TTS = Kokoro (local)**, servidor **FastAPI + Uvicorn**, streaming por sentença
  (`DESCRITIVO_TECNICO.md:124-146, 175-187`).
- Protocolo WS (servidor→ESP): `status`, `transcription`, `token`, `tts_start`, BINARY PCM,
  `tts_done`, `page_image`, `done`, `error` (`ESP32_API_DOCS.md:45-68`, `.ino:641-718`).

### Dívidas técnicas / gargalos de latência
1. **Upload não-streamado**: STT só começa após o fim da fala (buffer inteiro) → latência ≈ duração
   da gravação antes do 1º token. Migrar p/ upload em chunks reduziria o *time-to-first-token*.
2. **I2S half-duplex** (barramento único) → sem gravar+tocar simultâneo → **sem barge-in** (não dá
   para interromper o TTS falando).
3. **Sem persistência de config** (tudo em `#define`) — conflita diretamente com o futuro app.
4. **Segurança**: credenciais em texto plano no binário; `setInsecure()` aceita qualquer cert.
5. **Reconexão** re-autentica a cada queda de WiFi (`.ino:1308-1316`); heartbeat WS 60 s (`.ino:805`).
6. Inconsistência de auth entre docs (JSON `email/password`, `ESP32_API_DOCS.md:25-33`) e firmware
   (form `username/password`).

---

## Fase 2 — Libs e hardware (inventário + validação vs datasheet)

**Datasheet** = `AudioDevBoardDatasheet/ESP32-S3-AUDIO-Board_1.1.pdf` (esquemático; texto extraído,
sem poppler para render — validação por *net names*/ref-designators).

### Inventário das libs em `robot_voice_assistant_v2/`
| Lib | Arquivos | Função | Funções usadas no fluxo |
|---|---|---|---|
| **ES8311** | `es8311.cpp/.h`, `es8311_reg.h` | Codec DAC (speaker) I2C `0x18` | `es8311_create`, `es8311_init`, `es8311_voice_volume_set`, `es8311_microphone_config` |
| **ES7210** | `es7210.cpp/.h`, `es7210_reg.h` | ADC de mic TDM I2C `0x40` | `es7210_new_codec`, `es7210_config_codec` |
| **TCA9555** | `TCA9555.cpp/.h`, `TCA9555PWR.cpp/.h` | Expansor GPIO I2C `0x20` | `TCA9555PWR_Init`, `Set_EXIO`, `Read_EXIO`, `Mode_EXIO` |
| **I2C_Driver** | `I2C_Driver.cpp/.h` | Helpers I2C (SCL=10/SDA=11) | `I2C_Read`, `I2C_Write` |
| _terceiros_ | ESP_I2S, arduinoWebSockets, ArduinoJson v7, FastLED | I2S / WS / JSON / LEDs | — |

### Validação vs datasheet — **confirmações**
- **ES8311** (U6, "PA & SPEAKER & MIC Codec"), CE→GND ⇒ **0x18** (bate com `.ino:65` e `es8311.h:20`);
  I2S: `I2S_MCLK/SCLK/LRCK/DSDIN`; controle por `ESP32_SCL/SDA`.
- **ES7210** (U8), AD0/AD1→GND ⇒ **0x40** (bate com `.ino:70` e `es7210.h:35`); saída `I2S_ASDOUT`.
- **Amplificador do speaker = NS4150B** (U7), habilitado por **`PA_CTRL`** — que é o **TCA9555 EXIO8**
  (`.ino:73`, `EXIO_PA_EN=8`). (Não é MAX98357A — esse era o v1.)
- **TCA9555PWR** (A0/A1/A2→GND ⇒ **0x20**); **EXIO7 = mux USB/UART** (datasheet: `EXIO7 GPIO19/20 USB`
  e `EXIO7 GPIO43/44 UART`), por isso o firmware força `Set_EXIO(EXIO7,1)` (`.ino:817`). KEY1/2/3 =
  EXIO9/10/11.
- **I2S**: MCLK=12, SCLK=13, LCLK/WS=14, DOUT→ES8311=16, DIN←ES7210=15 (`.ino:56-60`) — consistente
  com os nets `I2S_*` e a pinagem do módulo no esquemático.
- **I2C** GPIO10/GPIO11 (`.ino:52-53`, `I2C_Driver.h:6-7`) = barramento compartilhado codecs +
  expansor + RTC (nets `ESP32_SCL/SDA` ≡ `EXIO_SCL/SDA` ≡ `RTC_SCL/SDA`); funciona pois os endereços
  são distintos (0x18/0x20/0x40/0x51).
- **WS2812B** data em **GPIO38** (`.ino:83`); **BOOT** em GPIO0 (`.ino:87`).
- **Extras confirmados no datasheet** (para as features futuras): RTC **PCF85063** (U5, `0x51`),
  **cartão SD** (SDIO), **câmera DVP** (CAM_*, XCLK/PCLK GPIO43/44, mux `Camera_SEL`=EXIO6),
  **carregador ETA6098** + buck **MP1605** + power-path (bateria Li-Po), flash **W25Q128** (16 MB).

### Validação vs datasheet — **divergências / pontos a corrigir**
1. **BAT_ADC = GPIO1** no datasheet (`GPIO1(BAT_ADC)`), mas `MIGRATION_PLAN.md:667` afirma **GPIO8**.
   → futuro monitor de bateria deve usar **GPIO1**.
2. **Contagem de LEDs**: esquemático mostra **6–7 WS2812B** (U9–U14 + U19), firmware usa
   `WS2812_COUNT=5` (`.ino:84`). → conferir nº realmente populado.
3. **Nomenclatura do módulo**: `DESCRITIVO_TECNICO.md:19` diz "N8R16"; correto é **N16R8**
   (16 MB flash / 8 MB PSRAM), como no `README.md:3`.
4. **ES7210 tem 4 entradas de mic** (MIC1–4); firmware lê 2 canais (TDM estéreo) e faz média. Conferir
   quantos mics estão populados (aparentam ser 2 → média L+R válida).

### Framework / memória
- Libs são **ESP-IDF-style** (usam `driver/i2c.h`, `esp_err.h`) compiladas sob **Arduino Core 3.x** —
  coerente manter Arduino. Sem necessidade de trocar de framework para o pipeline-alvo.
- **PSRAM 8 MB (OPI)** folgada: buffer de gravação 480 KB + fila speaker 96 KB. Sample rate 16 kHz
  (STT). OpenAI TTS entrega **24 kHz** nativo → decisão de reamostragem (ver questões).

---

## Fase 3 — Arquitetura proposta para o PRD (a detalhar no `PRD.md`)

**Decisões travadas (respostas do usuário):**
- **Servidor projetado do zero (greenfield)** — 100% OpenAI, pipeline discreto. As docs da v1
  (`ESP32_API_DOCS.md`, `DESCRITIVO_TECNICO.md`) são **referência do protocolo**, não base a copiar;
  o PRD pode limpar inconsistências (ex.: auth) e propor o protocolo WS final.
- **Transporte = WebSocket único persistente** (WAV up / PCM streamado por sentença down + eventos).
- **Áudio servidor→ESP = PCM16 16 kHz ponta-a-ponta** — o servidor **transcodifica** o TTS OpenAI
  (24 kHz) → PCM16 16 kHz; ESP toca raw, sem decoder (mínima mudança de firmware).

- **ESP praticamente inalterado como thin client**; o grosso da mudança é o **servidor novo**
  (pipeline 100% OpenAI discreto):
  STT (`whisper-1`/`gpt-4o-transcribe`) → **camada de moderação/guardrails** → **camada de
  contexto/RAG (plugável)** → LLM (Chat/Responses API) → TTS (`gpt-4o-mini-tts`/`tts-1`) →
  **transcode 24k→16k** → PCM16 para o ESP.
- **Extensibilidade** (pontos de extensão explícitos, sem implementar agora):
  - **RAG**: interface `ContextProvider` (retrieval opcional que injeta trechos no prompt);
    no-op por padrão.
  - **Guardrails**: `ModerationPolicy` aplicada **antes** do LLM (OpenAI Moderation + policy no
    system prompt) + fallback de recusa → TTS; nível **configurável por dispositivo**.
  - **App de config**: **config por dispositivo persistida no servidor** (persona, voz, nível de
    moderação, arquivos de contexto), **identidade/pareamento** do device, e **API REST de
    configuração** consumível pelo app; **Wi-Fi provisioning** via BLE (padrão "AI Robot"/Tuya) com
    SoftAP/captive-portal como alternativa.
- **Modelo de config por dispositivo** + como o firmware a consome (fetch no boot / push via WS).
- **Contratos de API**: ESP↔servidor (WS/HTTP), servidor↔OpenAI, esboço da API de config do app.
- **Plano de migração em etapas** a partir de `robot_voice_assistant_v2/`.
- **Riscos e questões em aberto** (incluindo as divergências acima).

### Nova seção do PRD — "Hospedagem e migração local→nuvem" (pedida pelo usuário)
Registrar no PRD que **um servidor é necessário** por 3 razões: (1) a `OPENAI_API_KEY` não pode
morar no firmware extraível; (2) as 3 features de futuro (RAG com storage de arquivos, guardrails
centralizados, config por dispositivo persistida + API para o app) **exigem** backend por natureza;
(3) orquestração/transcode de áudio é trivial no servidor e inviável/frágil no ESP. O pipeline de
voz *puro* poderia rodar sem servidor num protótipo, mas os requisitos do projeto descartam isso.

**Estratégia:** projetar o servidor **agnóstico de host** (12-factor: config por env vars, chave
OpenAI no `.env`, **sem estado no disco local**, **URL do servidor não-hardcoded no firmware** —
persistida/configurável). Assim: **rodar local agora** (FastAPI+Uvicorn na LAN, como hoje em
`192.168.0.6:8000`, ngrok p/ SSL em dev) e **migrar para nuvem quando o app chegar** (host com
HTTPS/WSS estável) vira essencialmente *trocar uma URL* — sem reflashar firmware nem mover estado.
As 3 coisas que tornam a migração indolor (URL configurável, storage de arquivos, TLS/segurança) já
são exigidas pelos requisitos de RAG/app/guardrails.

**Modelo de custos** (dois baldes independentes; migrar local→nuvem **não** muda o custo OpenAI):
- **Hospedagem** — Local: ~R$0 (energia + máquina ligada; ngrok grátis em dev). Nuvem: **US$5-12/mês**
  (instância pequena, app é I/O-bound) + extras opcionais (DB gerenciado ~US$7/mês ou free tier;
  storage p/ RAG em centavos; domínio ~US$12/ano). Banda de áudio desprezível (~32 KB/s).
- **Uso OpenAI** (igual local ou nuvem) — STT gpt-4o-transcribe/whisper **$0,006/min**; Moderation
  **grátis**; LLM "mini" ~centavos irrelevantes p/ respostas curtas; TTS gpt-4o-mini-tts
  **~$0,015/min**. **Por interação ≈ $0,007-0,012 (~R$0,04-0,07)**, dominado por áudio (STT+TTS).
  Mensal: uso leve (30/dia) ~**$9/mês**; sala movimentada (200/dia) ~**$60/mês**. RAG futuro adiciona
  embeddings ($0,02-0,13/1M tok, 1x por doc) + storage do vector store (centavos). Verificar sempre
  o preço vigente em developers.openai.com/api/docs/pricing.

---

## Entregáveis (após aprovação)
- **`PRD.md`** (na raiz do repo, em português) contendo as 3 fases: (1) análise do atual, (2)
  hardware/libs validados vs datasheet com citações, (3) PRD completo com diagramas de fluxo,
  formatos de áudio, design de extensibilidade, config por dispositivo, contratos de API, plano de
  migração e riscos.
- Durante a execução, ler os `.cpp` das libs (es8311/es7210/TCA9555) para citações arquivo:linha
  exatas exigidas pelas regras.
- **Nenhum código** de firmware/servidor será escrito nesta rodada.

## Questões em aberto (para a seção "Riscos e questões em aberto" do PRD)
Já decididas: servidor greenfield, WebSocket, PCM16 16 kHz. Ficam para documentar/decidir no PRD:
identidade/pareamento do device, formato da política de moderação por perfil, detalhe do Wi-Fi
provisioning (BLE vs SoftAP), como/onde persistir arquivos de contexto do RAG, e chave/segredo
da OpenAI (só no servidor). Além das 4 divergências de hardware/doc da Fase 2.

## Verificação
Como esta rodada produz **documentação** (não código), a verificação é editorial:
- Conferir que toda afirmação de hardware cita o datasheet e toda afirmação de código cita
  arquivo:linha real (rechecar as linhas citadas).
- Conferir que os 3 requisitos de futuro têm ponto de extensão explícito no PRD.
- Revisar o `PRD.md` renderizado (Markdown) para consistência dos diagramas/tabelas.
