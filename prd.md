# PRD — Robô Tutor de Estudos (ESP32-S3 + Servidor + Plano de Controle)

> **Documento vivo · versão 2 (2026-07-13).** Substitui o "Plano — Replanejamento" anterior,
> incorporando a análise de firmware/hardware daquele documento e cobrindo o **sistema inteiro**:
> hardware, pipeline de voz, servidor, firmware e o **plano de controle** (Wi-Fi provisioning +
> app web de configuração).
>
> **Regras de citação:** afirmações de hardware citam o datasheet **ou** são marcadas como
> *não reconferível (PDF ausente do repo)*; afirmações de código citam `arquivo:linha`.

---

## 1. Visão geral & objetivos

Robô assistente/tutor de estudos para uma "sala maker", baseado na **Waveshare
ESP32-S3-AUDIO-Board v1.1**. O robô é um **thin client de áudio**: grava a voz (push-to-talk /
VAD), envia ao servidor, e reproduz a resposta em voz. Toda a inteligência (STT, LLM, TTS),
moderação, RAG e configuração por dispositivo vivem no **servidor**.

**Objetivos deste PRD:**
1. Definir a arquitetura-alvo de ponta a ponta (device ↔ servidor ↔ OpenAI).
2. Especificar o **plano de controle** — hoje inexistente — que permite **conectar o robô à rede**
   e **mudar voz/persona/volume/moderação** sem reflashar: **Wi-Fi provisioning (SoftAP)** + um
   **app web/PWA** servido pelo próprio backend.
3. Consolidar a análise de HW/firmware e registrar dívidas, riscos e roadmap.

**Não-objetivos (nesta rodada):** escrever código. Este documento é **somente especificação**.
O firmware `v4` e o servidor greenfield já existem (escritos, **não rodados** — ver §2); o PRD
descreve o que falta para o plano de controle e como o todo se encaixa.

---

## 2. Estado atual / versões

| Versão | O que é | Backend |
|---|---|---|
| **v1** (`robot_voice_assistant/`) | Firmware original (INMP441 + MAX98357A) + docs do servidor | sim (não no repo) |
| **v2** (`robot_voice_assistant_v2/`) | Thin client WebSocket, placa Waveshare (Whisper + Kokoro local) | sim (não no repo) |
| **v3REST / v3Realtime** | MVPs serverless — ESP fala **direto** com a OpenAI (chave no binário) | não |
| **v4** (`robot_voice_assistant_v4/`) | Thin client do **servidor greenfield** (pipeline OpenAI discreto) | **sim** (`server/`) |
| **servidor** (`server/`) | Backend FastAPI que a v4 consome | — |

> **v2 é o modelo de referência de UX:** WebSocket persistente com tráfego completo e **baixo
> delay**, além de RAG. O servidor greenfield é a **evolução da v2** (mesmo transporte WS + hook de
> RAG + fatiamento por frase). Os MVPs v3 (REST/Realtime) foram experimentos para "ter algo
> funcional" e **não** são a arquitetura-alvo.

**Maturidade (de `robot_voice_assistant_v4/ESTADO_E_ROADMAP.md`):** firmware v4 e servidor
greenfield foram **escritos contra o mesmo contrato**, mas **nunca executados** (o ambiente não
tinha toolchain Arduino nem `pip`/`venv`). Servidor: `py_compile` em todos os módulos + teste do
fatiador de frases (`server/app/pipeline/sentences.py`). Firmware: revisão manual, **não
compilado**. É código pronto para a primeira subida, não validado ponta-a-ponta.

> ⚠️ **Inconsistência de doc a corrigir:** `robot_voice_assistant_v4/README.md:13` afirma que "o
> servidor greenfield ainda não existe" — desatualizado; o servidor **existe** em `server/`
> (escrito, não rodado).

---

## 3. Hardware — validação vs datasheet

**Placa:** Waveshare ESP32-S3-AUDIO-Board v1.1, módulo **N16R8** (16 MB Flash / 8 MB PSRAM OPI),
Arduino Core 3.x (`robot_voice_assistant_v2/robot_voice_assistant_v2.ino:10`).

> ⚠️ **Datasheet ausente do repo.** A validação da Fase 2 citava
> `AudioDevBoardDatasheet/ESP32-S3-AUDIO-Board_1.1.pdf`, que **não está mais presente** (nenhum PDF
> no repo). As confirmações abaixo vêm da rodada de análise anterior e **precisam ser
> reconferidas** quando o PDF for restaurado. Itens marcados 🔁 dependem do datasheet.

### Confirmado (código ↔ análise)
| Item | Valor | Citação |
|---|---|---|
| Codec DAC/speaker **ES8311** | I2C `0x18` | `..._v2.ino:65` |
| ADC mic **ES7210** | I2C `0x40` | `..._v2.ino:70` |
| Expansor GPIO **TCA9555** | I2C `0x20` | libs `TCA9555PWR` |
| I2C (SCL/SDA) | GPIO **10 / 11** | `..._v2.ino:52-53` |
| I2S (MCLK/SCLK/LCLK/DOUT/DIN) | **12/13/14/16/15** | `..._v2.ino:56-60` |
| PA enable (NS4150B) | TCA9555 **EXIO8** | `..._v2.ino:73` |
| LEDs WS2812B | GPIO **38**, count **5** | `..._v2.ino:83-84` |
| Buffer gravação PSRAM | 15 s / 480 000 B | `..._v2.ino:105-107` |

### 🔁 Divergências a resolver (dependem do datasheet)
1. **BAT_ADC**: ~~datasheet indica GPIO1; `MIGRATION_PLAN.md:667` afirma GPIO8~~ — **RESOLVIDO por
   medição (2.4, 2026-07-19): NENHUM dos dois.** O circuito de sense está **DNP** nesta placa
   (R1/R53/R78 = NC no esquemático). Célula a 4,11 V; varredura de todo o ADC1 (GPIO 1,2,5,6,7,8,9),
   com e sem USB, não achou o divisor (~1370 mV esperado) — todos saturam no rail (~3154 mV) ou
   flutuam. A doc do fabricante ainda se contradiz sobre o pino (refbat2=GPIO1, bloco de config=
   GPIO6, demo BAT_Driver=GPIO8); só medir resolve, e aqui o resultado é "não há sinal". Detalhe em
   `robot_voice_assistant_v5/pins.h` e no checklist 2.4.
2. **Nº de WS2812B**: esquemático mostrava **6–7**; firmware usa `WS2812_COUNT=5`
   (`..._v2.ino:84`). → conferir quantos estão populados.
3. **Nomenclatura do módulo**: `robot_voice_assistant/DESCRITIVO_TECNICO.md:19` diz "N8R16";
   correto é **N16R8**.
4. **Nº de mics do ES7210** (1–4): firmware lê 2 canais TDM e faz média L+R. → conferir populados.

---

## 4. Arquitetura do sistema

```
                          ┌──────────────────────── SERVIDOR (FastAPI, server/) ───────────────────────┐
                          │                                                                             │
 ESP32-S3 (v4)            │   WS /esp32/voice ──▶ orchestrator ──▶ STT ▶ moderação ▶ contexto/RAG ▶     │        ┌─────────┐
 ┌───────────┐   WAV 16k  │                                       LLM(stream) ▶ TTS ▶ transcode 24k→16k │──────▶│ OpenAI  │
 │ mic ▶ WS  │──────────▶ │                                                        │                    │        └─────────┘
 │ WS ▶ spk  │◀────────── │   PCM16 16k por frase  ◀───────────────────────────────┘                    │
 └───────────┘  eventos+  │                                                                             │
   ▲  config push (WS)    │   REST: /auth/device · GET/PUT /devices/{id}/config · /admin/login (NOVO)   │
   │                      │   DeviceStore (config por device) · ConnectionHub (push ao vivo)            │
   │                      │   Static: /app  ──────────────────────────────────────────────────┐        │
   └──────────────────────┼──────────────────────────────────────────────────────────────────┼────────┘
   SoftAP captive portal  │                                                                    ▼
   (1ª conexão Wi-Fi)     │                                              PWA de configuração (navegador)
                          └────────────────────────────────────────────────────────────────────────────
```

**Três planos:**
- **Plano de voz** (existente): device ↔ servidor por WebSocket; pipeline discreto OpenAI.
- **Plano de config** (existente no backend): `DeviceStore` + REST `GET/PUT /devices/{id}/config`
  + push ao vivo por WS (`ConnectionHub`).
- **Plano de controle** (NOVO — este PRD): **SoftAP provisioning** no device + **PWA de
  configuração** servida pelo backend, com **auth de admin** própria.

---

## 5. Pipeline de voz (alvo: discreto OpenAI)

Transporte: **WebSocket único persistente** (`server/app/ws/voice.py`). Sobe **uma mensagem BINARY
= WAV completo 16 kHz mono 16-bit**; desce **eventos TEXT + PCM16 16 kHz por frase**.

Pipeline (`server/app/pipeline/orchestrator.py`, como gerador de eventos):
```
WAV 16k ─▶ STT ─▶ moderação ─▶ contexto/RAG ─▶ LLM (stream) ─▶ TTS ─▶ transcode 24k→16k ─▶ PCM16 16k ─▶ ESP
          (OpenAI)  (OpenAI)      (no-op)        (OpenAI)      (OpenAI)   (scipy resample_poly)
```
**Fatiamento por frase** (`sentences.py`): o TTS da 1ª frase começa a tocar enquanto a LLM ainda
gera as próximas → menor time-to-first-audio. Modelos default (`server/app/config.py:29-32`):
`gpt-transcribe`, `gpt-6-luna`, `gpt-4o-mini-tts` (sai do ar em 06/01/2027; ver `TTS_BASE_URL` em
`server/.env.example`), `omni-moderation-latest` (conferir nomes/
preços vigentes ao rodar).

**Roadmap de latência** — reescrito em 2026-07-18 com medição em hardware real (9 turnos,
checklist 2.2). Antes disso a ordem das prioridades aqui era intuição; três delas estavam erradas.

Orçamento medido do time-to-first-audio (fim da fala → 1º `i2s.write` no alto-falante),
mediana pós-otimização ≈ **5,4 s**:

| Termo | Mediana | % | Escala com o WAV? |
|---|---:|---:|---|
| Espera de silêncio do VAD (`silence_ms`) | 1500 ms | 28% | não |
| `audioBuildWav` (cópia p/ 2º buffer PSRAM) | 5 ms | 0,1% | sim, irrelevante |
| `sendBIN` (upload do WAV inteiro) | 128 ms | 2,4% | **sim** |
| STT batch | 1100 ms | 20% | sim |
| Moderação | **0 ms** | 0% | não |
| Contexto/RAG (no-op) | 0 ms | 0% | — |
| LLM até a 1ª frase fechada | 730 ms | 14% | não |
| **TTS até o 1º byte de áudio** | **1720 ms** | **32%** | não |
| Rede (descida do 1º BINARY) | 120 ms | 2% | não |

- **Upload streamado — DESCARTADO** (era o 1º item desta lista). O upload roda a ~700 KB/s,
  inclinação de **1,7 ms/KB**: mediana de 128 ms, e mesmo um WAV no teto do buffer (480 KB)
  custaria ~800 ms. São **2,4% do orçamento** — não paga mexer em firmware + protocolo +
  servidor. O que o item original acertou foi o *bloco* VAD+upload+STT (38%), mas quem paga
  esse bloco é a **transcrição streamada**; o upload é só o carona barato dela.
- **TTS até o 1º byte é o maior termo isolado (32%)** e nunca esteve nesta lista. É o
  time-to-first-byte da própria API (`stream_pcm16k` já acumula só ~300 ms — a espera não é
  nossa). Qualquer trabalho sério de latência começa aqui.
- **Espera do VAD (28%) é o ganho mais barato que existe** — é um campo de config
  (`models.py:10`), não protocolo. Baixar para 800–1000 ms, ou endpointing por estabilidade do
  parcial, corta ~10% do orçamento sem tocar em arquitetura.
- **Moderação fora do caminho crítico — FEITO** (2026-07-18). Custava 230–950 ms em série entre
  STT e LLM; agora roda concorrente com um portão na saída de áudio, e a espera medida no
  portão foi **0,00 s em 3/3 turnos**.
- **TTS streamado por chunks — FEITO** (2026-07-15), com o resample de fronteira resolvido.
- **Realtime API** permanece como **modo futuro opcional** — descartado como default por custo e
  por dificultar a injeção de RAG/moderação; barge-in é limitado pelo I2S half-duplex desta placa.
  A medição, porém, muda o cálculo: VAD + STT = 48% do orçamento, e é exatamente o que uma
  sessão de transcrição streamada colapsa. Isso empurra o próximo passo de latência para o
  **2.6 (VoiceEngine + Realtime)**, não para um item de upload streamado.

Eventos WS descidos (contrato em `robot_voice_assistant_v4/README.md:84-94`):
`status`, `transcription`, `token`, `tts_start`, **BINARY PCM16**, `tts_done`, **`config`** (push
ao vivo), `done`, `error`.

---

## 6. Firmware v4

Evolução da v2; **hardware/áudio idênticos** (I2S 16 kHz estéreo compartilhado, downmix L+R, fila
mono→estéreo do speaker, botões, LEDs, deep sleep). O que a v4 acrescenta:

- **Config persistida em NVS** (`Preferences`, namespace `"robot"`;
  `robot_voice_assistant_v4/robot_voice_assistant_v4.ino:129-135`), carregada no boot
  (`loadConfig`, `:165`) e salva por push/boot (`saveConfig`, `:185`). Campos: `serverUrl`,
  `wifiSsid`, `wifiPass`, `volume`, `vadSil`, `vadThr`, e cache de `voice`/`persona`/`modLevel`
  (`:167-169`, tabela no `README.md:42-49`). Os `#define BOOT_*` de `secrets.h` são só o **fallback
  de 1ª inicialização** (`:44`, `:131`).
- **Identidade de device** `robot-XXXXXX` derivada do eFuse MAC (`:161`) — estável, não-secreta.
- **Auth por pareamento**: `POST /auth/device` JSON `{device_id, device_secret}` → JWT (`:607-621`).
- **Config-fetch no boot** (`GET /devices/{id}/config`) + **push ao vivo** por WS
  `{"type":"config",...}` → `applyConfigJson` (`:661`) → `saveConfig` (`:715-716`, `:772-773`).
- **VAD parametrizável** pela config remota (silêncio/limiar).
- Boot em **6 estágios** com feedback de LED (`README.md:109-113`).

### 6.1 NOVO — Estado de Provisioning (SoftAP captive portal)
**Lacuna atual:** o boot faz `while (!connectWiFi()) { ... }`
(`robot_voice_assistant_v4.ino:1268`, `connectWiFi` em `:580-582`) — se o Wi-Fi do NVS/secrets
falhar, **tenta para sempre**, sem caminho de provisionamento. Um device novo **não consegue
entrar na rede** sem reflashar `secrets.h`.

**Especificação do novo estado `PROVISIONING`** (acrescentar ao `enum SystemState`, `:209`):
- **Gatilhos:** (a) NVS sem `wifiSsid`; (b) N falhas consecutivas de `connectWiFi` no boot;
  (c) **long-press** de um botão dedicado (reset-to-provisioning) que limpa `wifiSsid`/`wifiPass`.
  > **Implementado em 2026-07-16 (1.1) com duas divergências:** (a) o fallback de `secrets.h`
  > ganha do gatilho — um device de NVS limpo mas com `BOOT_WIFI_SSID` preenchido entra direto na
  > rede, sem portal (o portal exige `BOOT_WIFI_SSID` vazio, que é a config de produção). (c) o
  > long-press **não** limpa `wifiSsid`/`wifiPass`: grava uma flag `provReq` no NVS e reinicia.
  > Como o AP não tem timeout, apagar a rede antes de entrar no portal tornaria um long-press
  > acidental irreversível sem um celular por perto; com a flag, o power-cycle é a saída e o
  > submit sobrescreve as credenciais de qualquer jeito.
- **Comportamento:** sobe **SoftAP** `Robot-XXXXXX` (SSID derivado do `deviceId`) + **DNSServer**
  (captive portal, resolve tudo para o IP do AP) + **WebServer** mínimo servindo uma página HTML.
- **Página de setup:** lista de redes (scan `WiFi.scanNetworks`), campo de senha e **URL do
  servidor** (default do build). Submit → `saveConfig()` → reboot → fluxo normal.
- **Libs:** `WiFi` (AP), `WebServer`, `DNSServer` — **nativas do core**, sem BLE, sem libs novas.
- **Feedback de LED:** cor dedicada de "modo setup" — **magenta pulsante** no que foi implementado,
  não o ciano sugerido aqui: o ciano já é o Stage 3 do boot (Wi-Fi), e o modo setup precisa de uma
  cor que não se confunda com "tentando conectar".
- **Segurança de rollback (dívida do roadmap §4):** validar config antes de persistir; manter
  **última config boa**; após N boots falhos com config nova, **cair para provisioning** em vez de
  travar. Um push WS com URL/Wi-Fi inválido não pode "brickar" o device.
  > **Implementado em 2026-07-17 (1.2) com duas divergências deliberadas:**
  >
  > 1. **Não existe uma segunda cópia de "última config boa".** A validação roda antes de qualquer
  >    escrita, campo a campo (`applyConfigJson`, `robot_voice_assistant_v5/config.cpp`), então um
  >    valor inválido nunca chega ao `cfg` e nunca chega ao NVS — **o NVS *é* a última config boa,
  >    por construção**. Uma cópia espelhada só poderia restaurar de um estado que a validação
  >    torna inalcançável, e custaria a reescrita de NVS que o 0.5 removeu de propósito.
  > 2. **O contador de N boots falhos não foi implementado** (fora de escopo, justificado). O que
  >    o push de config alcança hoje — `volume`, `voice`, `persona`, `moderation_level`, `vad` —
  >    **não participa do boot**: os três primeiros são cache que o device não lê, `volume` só vai
  >    ao ES8311, e `vad` só orienta a `taskMic`, cujas duas pontas de falha (threshold 0 = tudo é
  >    voz; threshold alto = nada é voz) já caem no mesmo teto local de `MAX_RECORD_SECS` (15 s) e
  >    `LISTEN_TIMEOUT_MS` (30 s). O caminho que de fato brickava era `server_url`/`wifi_ssid`/
  >    `wifi_pass` em `applyConfigJson`, e o **0.5 já o removeu** (o servidor nunca enviou esses
  >    campos — era código morto). Um contador contaria uma falha sem como acontecer. **Volta ao
  >    escopo se algum campo futuro do `DeviceConfig` passar a afetar o boot.**
  >
  > Política de validação: **tipo errado → campo ignorado** (não há intenção a inferir de `"abc"`);
  > **fora da faixa → clampado** para o limite mais próximo. Por campo, não o push inteiro,
  > espelhando o PUT parcial do `DeviceConfigUpdate` — um `threshold` ruim não descarta um `volume`
  > bom no mesmo payload. Faixas em `pins.h` (`VAD_*_MIN/MAX`) e `config.h` (`CFG_*_MAX_CHARS`).

---

## 7. Servidor greenfield

Estrutura (`server/app/`): `main.py` (FastAPI + lifespan), `config.py` (12-factor), `models.py`
(schemas), `auth.py` (JWT + pareamento), `router.py` (REST), `ws/voice.py` (WS + `ConnectionHub`),
`pipeline/*` (STT/LLM/TTS/transcode/sentences/orchestrator), `devices/store.py`
(`DeviceStore` + `JSONDeviceStore` dev), `context/provider.py` (RAG, no-op),
`moderation/policy.py` (guardrails).

**Contrato REST existente** (`server/app/router.py`):
- `POST /auth/device` → JWT (`:26-31`).
- `GET /devices/{id}/config` → `DeviceConfig` (`:34-40`).
- `PUT /devices/{id}/config` → merge + persiste + **push ao vivo** via `hub.push_config`
  (`:43-57`, `ws/voice.py:34-40`).

**Pontos de extensão** (interfaces cabeadas, sem implementar): **RAG** (`ContextProvider`,
no-op), **Guardrails** (`ModerationPolicy`, nível por device `kids/teen/off`, antes da LLM),
**config** (`DeviceStore` + `JSONDeviceStore`).

### 7.1 NOVO — Adições para o plano de controle
A lacuna está explícita em `server/app/router.py:50-51`: *"MVP: só o próprio device (auto-config).
TODO: auth do app de configuração (identidade separada do device)"*. Hoje `GET/PUT config` exigem
`auth_id == device_id` (`:38-39`, `:52-53`) — **só o próprio device** pode se configurar; um app
não consegue.

Adições (pequenas, sem tocar no pipeline):
| Adição | Onde | Descrição |
|---|---|---|
| `ADMIN_PASSWORD` | `config.py` + `.env` | credencial única de admin (12-factor) |
| `POST /admin/login` | `router.py` (novo) | senha → **JWT de admin** (claim distinto do device) |
| `GET /devices` | `router.py` (novo) | lista devices do `DeviceStore` (só admin) |
| Aceitar JWT admin | `require_device` → `require_admin_or_device` | admin pode `GET/PUT` qualquer device |
| Servir estáticos | `main.py` `StaticFiles` em `/app` | entrega a PWA |

Nada no pipeline de voz muda. O `PUT` já faz push ao vivo; o app só precisa de auth para chamá-lo.

---

## 8. Plano de controle (NOVO — coração deste PRD)

### 8.1 Wi-Fi provisioning (SoftAP)
Ver §6.1 (lado firmware). Fluxo do usuário: liga o robô novo → robô sobe `Robot-XXXXXX` → usuário
conecta o celular a esse Wi-Fi → captive portal abre a página → escolhe a rede de casa/escola,
digita a senha (e opcionalmente a URL do servidor) → robô reinicia e conecta. **Sem app nativo,
sem BLE.**

### 8.2 App web / PWA de configuração
- **Servido pelo backend** como estáticos (`/app`) — HTML/CSS/JS simples, **sem build pesado**;
  instalável (manifest + service worker), **theme-aware** (claro/escuro).
- **Auth:** tela de senha → `POST /admin/login` → JWT de admin guardado no navegador.
- **Telas MVP:**
  1. **Lista de devices** (`GET /devices`) — id, online/offline, voz/persona atuais.
  2. **Editor de config** (`GET/PUT /devices/{id}/config`) — controles para
     **voz**, **persona** (texto), **volume** (slider) e **nível de moderação**
     (`kids`/`teen`/`off`). Salvar → `PUT` → **push ao vivo** ao device conectado.
- **Fora do MVP (fase futura):** upload de arquivos p/ RAG, chat de texto de teste, VAD avançado.

### 8.3 Auth do app — modelo (MVP → futuro)
- **MVP:** **senha admin única** em `.env`; um admin controla **todos** os devices do servidor.
  Adequado a uma casa/sala rodando o próprio servidor.
- **Projetado para crescer:** o JWT de admin já separa "usuário" de "device"; a evolução para
  **contas de usuário** (email+senha, cada usuário dono de seus devices) troca o
  `POST /admin/login` por um serviço de contas **sem** mexer nas rotas de config.

---

## 9. Modelo de config por device

`DeviceConfig` (`server/app/models.py:15-25`), servido em `GET /config` e no push WS:

| Campo | Default | Aplicado no device |
|---|---|---|
| `volume` (0–100) | 70 | ES8311, imediato |
| `voice` | `alloy` | cache (fonte da verdade = servidor) |
| `persona` | prompt tutor sala maker (`config.py:8-13`) | cache |
| `moderation_level` (`kids`/`teen`/`off`) | `kids` | cache |
| `vad` (`silence_ms`, `threshold`) | 1500 / 500 | task do microfone |

`DeviceConfigUpdate` (`models.py:28-34`): **PUT parcial** — o app envia só o que muda. O firmware
mantém cache dos campos ausentes. **Fonte da verdade = servidor**; o device é cache + aplicação.

---

## 10. Segurança

- **TLS:** firmware usa `setInsecure()` (aceita qualquer cert). Produção: pinning/validação.
- **Segredos:** `OPENAI_API_KEY` **só no servidor** (`.env`); nunca no firmware. Bootstrap Wi-Fi/
  URL/`BOOT_DEVICE_SECRET` em `secrets.h` (gitignored) — mitigar o segredo no binário com
  pareamento por-device no servidor.
- **Pareamento de device:** `(device_id, device_secret)` cadastrado no servidor; auto-pair só em
  dev (`auth_allow_auto_pair`, `config.py:26`).
- **Admin:** `ADMIN_PASSWORD` forte; JWT admin com TTL; rate-limit em `/admin/login` e
  `/auth/device`.

---

## 11. Hospedagem local → nuvem

**12-factor** (`server/app/config.py`): toda config em env; única credencial secreta =
`OPENAI_API_KEY`; sem estado no disco além do `DeviceStore` (trocável por DB). **URL do servidor
não é hardcoded no firmware** — vive em NVS e é configurável pelo provisioning/app. Logo migrar
**local → nuvem** é essencialmente **trocar uma URL** — sem reflashar, sem mover estado.

- **Local (agora):** FastAPI+Uvicorn na LAN; `ngrok http 8000` p/ WSS em dev.
- **Nuvem (quando escalar):** host com HTTPS/WSS estável; trocar `JSONDeviceStore` (dev-only, não
  concorrente) por `DeviceStore` sobre **SQLite/Postgres**.

---

## 12. Custos OpenAI

Dois baldes independentes; migrar local↔nuvem **não** muda o custo OpenAI.
- **Hospedagem:** local ~R$0; nuvem **US$5–12/mês** (instância pequena, I/O-bound) + extras
  opcionais (DB, storage RAG em centavos, domínio).
- **Uso OpenAI** (dominado por áudio): STT ~**$0,006/min**; Moderation **grátis**; LLM "mini"
  centavos; TTS ~**$0,015/min**. **Por interação ≈ $0,007–0,012 (~R$0,04–0,07)**. Mensal: uso leve
  (30/dia) ~**$9**; sala movimentada (200/dia) ~**$60**. RAG futuro adiciona embeddings + vector
  store (centavos). **Conferir sempre o preço vigente** em developers.openai.com/api/docs/pricing.

---

## 13. Roadmap / fases

**Fase 0 — Subir o que existe (bloqueadores).** Rodar o servidor (deps, `.env`, `/health`,
`/auth/device`, WS com WAV de teste — validar a API OpenAI de verdade); compilar/flashar a v4;
ciclo de voz completo na placa.

**Fase 1 — Plano de controle (este PRD, MVP):**
1. Firmware: estado `PROVISIONING` (SoftAP + captive portal) + rollback de config.
2. Servidor: `ADMIN_PASSWORD`, `POST /admin/login`, `GET /devices`, aceitar JWT admin, `StaticFiles`.
3. PWA: login, lista de devices, editor (voz/persona/volume/moderação).

**Fase 2 — Futuro:** RAG real (storage de arquivos + vector store + `ContextProvider` concreto);
chat de texto de teste no app; upload streamado + TTS streamado (latência); store de produção
(SQLite/Postgres); ~~app nativo + BLE provisioning~~ (**derrubado no 2.4** — contradiz §6.1/§15;
portal+PWA já fecham a ponta-a-ponta); ~~barge-in~~ (**movido pro 2.6** — depende do full-duplex do
VoiceEngine/Realtime, não só do half-duplex do I2S); ~~monitor de bateria~~ (**feito no 2.4**;
software provado ponta-a-ponta, mas o sense de HW está DNP nesta placa — ver checklist 2.4);
contas de usuário.

---

## 14. Riscos & questões em aberto

1. **Datasheet ausente** — a validação de HW da Fase 2 não é reconferível até o PDF voltar (§3).
2. **Nada rodou ainda** — v4 e servidor escritos, não executados; nomes de modelos/preços OpenAI a
   confirmar ao rodar.
3. ~~**Config rollback**~~ — **resolvido em 2026-07-17 (item 1.2):** `applyConfigJson` valida
   campo a campo antes de persistir (tipo errado ignora, fora da faixa clampa), então o NVS nunca
   recebe valor inválido e é, por construção, a última config boa (§6.1). O contador de N boots
   falhos ficou **fora de escopo, justificado** — nenhum campo alcançável por push participa do
   boot desde que o 0.5 removeu `server_url`/`wifi_ssid`/`wifi_pass`. Verificado na placa com push
   de faixa inválida (`threshold:0`, `silence_ms:99999999`) e, via servidor de mentira, com tipos
   inválidos (`volume:"abc"`): o device clampou/ignorou, seguiu para `IDLE` e manteve o valor bom
   do NVS. Ver item 11 para o buraco que sobrou, do lado servidor.
4. **Divergências de HW** (BAT_ADC, nº de LEDs/mics, N16R8) a resolver antes de features de HW.
5. **Evolução de auth do app** — senha admin única → contas de usuário quando houver multi-tenant.
6. **Segurança TLS** — `setInsecure()` e `BOOT_DEVICE_SECRET` no binário são dívidas de produção.
7. ~~**URL do servidor no provisioning**~~ — **resolvido em 2026-07-16 (item 1.1):** o portal
   **expõe** o campo, pré-preenchido com `cfg.serverUrl` (o default do build no 1º boot), como o
   PRD recomendava — a migração local→nuvem fica sendo só editar um campo no celular (§11). Campo
   apagado no submit = mantém o valor atual, não vira string vazia.
8. **Achados de segurança da revisão automática pós-push do 0.2** (decisões conscientes de MVP,
   revisitar antes de expor o servidor fora da rede local):
   - **Fail-open na moderação** (`server/app/moderation/policy.py`, `OpenAIModerationPolicy.check`):
     se a chamada à OpenAI Moderation falhar, o texto passa sem bloqueio ("allowing"). Para
     `moderation_level="kids"` isso desliga o guardrail numa falha de rede em vez de recusar por
     segurança — considerar fail-closed nesse nível específico.
   - **Impersonation via segredo compartilhado** (`server/app/auth.py:authenticate_device`): com
     `AUTH_ALLOW_AUTO_PAIR=true` (default), quem souber o `DEVICE_SHARED_SECRET` único pode se
     autopairar como **qualquer** `device_id` ainda não registrado. Aceitável no fluxo de
     bootstrap/dev descrito no código; resolver (segredo por-device, ou desligar auto-pair) antes
     de produção.
   - **Default fraco de `JWT_SECRET`** (`server/app/config.py`): `"change-me"` sem enforcement —
     nada impede subir em produção sem trocar. `.env.example` já avisa; falta uma checagem em
     runtime (ex.: recusar subir/logar warning alto se `JWT_SECRET` continuar no default).
     **Ampliado no 1.3 (2026-07-17):** o token de admin é assinado com o **mesmo** `jwt_secret`
     dos devices, então este default fraco agora vale também para o token que dá acesso a `GET
     /devices` (e, no 1.4, a `GET/PUT` de config de qualquer device). Um `jwt_secret` adivinhável
     deixa forjar um token `scope="admin"`. O `pytest` do 1.3 já expõe o sintoma: PyJWT emite
     `InsecureKeyLengthWarning` porque o `JWT_SECRET` de dev tem 23 bytes (< 32). Reforça a
     prioridade do enforcement de `JWT_SECRET` antes de expor o servidor.
9. ~~**`device_store_path` relativo ao cwd, não a `server/`**~~ — **resolvido em 2026-07-18
   (item 2.3)**, que é exatamente o "antes de depender de persistência real" que esta dívida
   pedia. O default de `device_store_path` passou a ser **absoluto, ancorado em
   `Path(__file__)`** (`server/data/devices.db`), mesmo remédio do `_ENV_FILE` no 0.3 e do
   `static_dir` no 1.5; o `.env.example` passou a recomendar deixar a variável **comentada** e
   explica o risco de um valor relativo. Com o store em SQLite o problema era **pior** que com
   JSON: um cwd errado faz o SQLite criar um banco **vazio em silêncio**, e todo device
   re-pareia, em vez de só não achar o arquivo. Contexto histórico: o default antigo
   (`./data/devices.json`) resolvia contra o cwd do processo e, como o comando documentado
   (`uvicorn server.app.main:app`) roda com cwd=raiz do repo, gerava `<raiz>/data/devices.json`
   — é por isso que o JSON legado com os 5 devices reais vive na raiz e o banco novo em
   `server/data/`, e por que o script de migração recebe **os dois caminhos explicitamente** em
   vez de adivinhar qualquer um a partir do cwd.
10. **JWT viaja na query string do WebSocket** (achado da revisão automática pós-push do 0.5;
    `robot_voice_assistant_v5/net.cpp:343` monta `/esp32/voice?token=...`, e
    `server/app/ws/voice.py:51` lê de `query_params`). Query strings vazam para logs de servidor,
    de proxy e de CDN mesmo sob `wss://`, onde só o transporte é cifrado — e sob `ws://` na LAN
    (o fluxo de dev de hoje) vão em claro no fio. Com `jwt_ttl_seconds` em 7 dias, um token que
    caia num log é reutilizável por uma semana. **Não é dívida só do firmware:** o `?token=` é o
    contrato do servidor, então corrigir exige mudar os dois lados juntos — mandar o JWT num header
    (`arduinoWebSockets` suporta via `setAuthorization`/headers extras) ou trocar por um ticket
    curto de uso único emitido no REST e validado no handshake. Fora do escopo do 0.5 (que proibia
    tocar em `server/`) e não corrigido; resolver junto com a Fase 1, ou antes de expor o servidor
    fora da rede local — o que vier primeiro. Reduzir o TTL do JWT limita a janela, mas não fecha
    o vazamento.

    Os outros dois achados do mesmo push (`setInsecure()` e transporte em texto puro) são o item 6
    e o fluxo de dev em LAN documentado — conhecidos, sem ação nova.

11. **`models.py` valida bem menos do que o contrato sugere** (achado do 1.2, ao escrever a
    validação do firmware). `DeviceConfig`/`DeviceConfigUpdate` só limitam `volume`
    (`ge=0, le=100`). `VadConfig.silence_ms`/`threshold` são `int` puro, e `voice`/`persona`/
    `moderation_level` são `str` puro — sem `Literal`, sem `max_length`. Confirmado ao vivo: um
    `PUT {"vad":{"threshold":0,"silence_ms":99999999}}` e uma `persona` de 3000 chars retornam
    **200** e são persistidos e propagados por `hub.push_config`. Consequências:
    - Para esses campos o device **não é defesa em profundidade, é a única defesa** — ao contrário
      de `volume`, cujo abuso o Pydantic barra com 422 (verificado). O 1.2 fechou o lado do device;
      o lado servidor continua aceitando lixo e servindo lixo para qualquer outro cliente (a PWA
      do 1.6, por exemplo).
    - **Risco de heap não coberto pelo 1.2:** uma `persona` de megabytes é alocada em
      `http.getString()` (`net.cpp`, `fetchDeviceConfig`) **antes** de a validação rodar. O teto de
      `CFG_PERSONA_MAX_CHARS` protege o NVS, não essa alocação. O caminho do push WS já tem teto
      (4096 bytes em `handleTextMessage`); o do config-fetch REST não tem.
    - **Divergência silenciosa servidor↔device:** o servidor persiste o valor inválido e o
      `push_config` reenvia o `DeviceConfig` inteiro a cada push, então o device re-clampa toda vez
      e os dois passam a discordar sem ninguém saber (servidor acha `silence_ms=1`, device faz
      200). O device loga, mas não há canal de report-back. Sai de graça quando o servidor validar
      na origem — é consequência deste item, não um item separado.
    Corrigir na origem (`max_length` em `persona`/`voice`/`moderation_level`, `Literal` em
    `moderation_level`, `ge`/`le` em `VadConfig` batendo com `VAD_*_MIN/MAX` de `pins.h`) —
    idealmente junto do 1.4/1.6, que é quando a PWA passa a escrever esses campos de verdade.
    **Atualizado no 1.6 (2026-07-17):** a PWA já é o cliente que escreve esses campos, e ela
    valida os tetos no browser (voz ≤ 32, moderação ≤ 16, persona ≤ 2000, espelhando `pins.h`/
    `config.h` do firmware) e bloqueia o submit fora da faixa. Mas isso é **defesa de UX**, não
    de servidor: um cliente que fale direto com o `PUT` (curl, outro app) continua passando lixo.
    O buraco de origem em `models.py` **segue aberto** — o 1.6 conscientemente não o fechou (o
    item era só a PWA, sem tocar em Python). Resolver na próxima rodada que mexer no servidor.

12. **Reconexão sem reuso de JWT — o device só re-autentica no boot.** Dívida herdada do v4
    (listada no `archive/robot_voice_assistant_v4/ESTADO_E_ROADMAP.md` e comentada em
    `robot_voice_assistant_v5/robot_voice_assistant_v5.ino`), mas **nunca registrada aqui** e
    **observada ao vivo pela primeira vez no 1.2**: o `webSocket.setReconnectInterval(3000)` refaz
    o handshake indefinidamente com o **mesmo token na URL**. Se o token não valer mais, o servidor
    recusa e o device entra em loop fechado — reproduzido nesta sessão com um token inválido:
    `[WS] Disconnected` a cada 3 s contra `WebSocket /esp32/voice?token=… 403`, sem sair sozinho
    até um reset físico. O `loop()` do `.ino` só re-autentica quando o **Wi-Fi** cai
    (`WiFi.status() != WL_CONNECTED`); um token vencido com Wi-Fi saudável não dispara nada.
    Com `jwt_ttl_seconds` em 7 dias o gatilho natural é raro, o que torna isto uma bomba-relógio de
    "o robô parou depois de uma semana ligado" em vez de um bug visível no dia. Correção: tratar
    fechamento por auth (403/1008) como gatilho de `authenticate()` + `connectWebSocket()`, em vez
    de deixar o reconnect automático repetir o token morto. Relacionado ao item 10 (o `?token=` é o
    mesmo contrato); resolver os dois juntos.

13. **Senha de admin em texto puro** (achado/decisão do 1.3, 2026-07-17). `ADMIN_PASSWORD`
    (`server/app/config.py`) é comparada em claro por `verify_admin_password` (`server/app/auth.py`)
    via `hmac.compare_digest` — constante no tempo, mas **sem hash**. Decisão consciente de MVP
    tomada com o usuário: espelha o padrão já existente do repo (`DEVICE_SHARED_SECRET` também em
    texto), evita adicionar dependência de hashing (bcrypt/argon2) para um único admin, e o login é
    **fail-closed** (senha vazia desabilita o admin inteiro, em vez de aceitar senha vazia). A
    dívida: a senha vive em claro no `.env` e em memória do processo; um vazamento de env/heap a
    entrega direto. Some sozinha no **2.5** (contas de usuário multi-tenant substituem a senha
    única) — quando isso chegar, guardar credenciais com hash+salt em vez de texto puro. Enquanto
    for senha única, não expor o servidor fora da rede local sem antes ao menos endurecer isto
    junto do `JWT_SECRET` (item 8).
    **Ampliado no 2.3 (2026-07-18):** a mesma decisão foi reconfirmada com o usuário para o
    `secret` de pareamento dos devices no `DeviceStore` novo — o schema SQLite guarda o segredo
    em **texto puro**, como o `devices.json` fazia. Motivos: hashear reescreveria
    `authenticate_device` (`server/app/auth.py`) e transformaria o 2.3, que é uma troca de
    persistência, em uma mudança do modelo de auth no mesmo diff; e compraria pouco, já que o
    mesmo segredo vive em claro no `secrets.h` da placa (item 6) e no `DEVICE_SHARED_SECRET` do
    `.env` — hashear 1 de 3 cópias não é uma fronteira de segurança. A dívida concreta: um
    `server/data/devices.db` vazado entrega os segredos de pareamento de todos os devices, e com
    `AUTH_ALLOW_AUTO_PAIR` isso é impersonation direta (item 8). Resolver junto do 2.5, quando o
    modelo de credenciais mudar de qualquer forma: hash+salt para senhas de usuário e segredo
    por-device em vez do compartilhado.

14. **Token de admin em `localStorage`** (decisão consciente do 1.6, 2026-07-17). A PWA de
    config (`server/app/static/app.js`) guarda o JWT de admin em `localStorage` (chave
    `robot_admin_token`), não em cookie `HttpOnly`. Escolha tomada com o usuário: persistência
    entre refresh/reinício do navegador é a melhor UX para o admin único na LAN, e mantém o
    login puramente client-side (sem sessão no servidor, coerente com o JWT stateless já usado).
    A dívida: `localStorage` é legível por qualquer JavaScript na origem, então um **XSS** na PWA
    entregaria o token — reutilizável pelo `jwt_ttl_seconds` (7 dias, item 8). Mitigações já no
    lugar: a PWA é mesma-origem sem dependências/CDN externas (superfície de script mínima) e todo
    dado dinâmico vindo da API entra por `textContent`, nunca `innerHTML` (sem vetor de injeção
    conhecido hoje). Endurecer junto do 2.5 (contas de usuário): cookie `HttpOnly`+`SameSite` com
    sessão de servidor, ou reduzir o TTL do token de admin. Mesma classe do item 8 (o TTL de 7
    dias amplifica qualquer vazamento de token).

---

## 15. Métricas de sucesso / critérios de aceite

**Voz:** conecta/autentica/abre WS em < 5 s; áudio do mic sem gaps; resposta sem stuttering;
reconecta em < 10 s; heap livre nunca < 50 KB.

**Provisioning:** device novo (sem NVS) sobe SoftAP; usuário conecta e configura Wi-Fi pelo
navegador; device reinicia e conecta à rede escolhida — **sem reflashar, sem app nativo**. Reset-
to-provisioning (long-press) volta ao SoftAP. Config inválida **não** trava o device (rollback).

**App/config:** admin loga com a senha; vê a lista de devices; altera voz/persona/volume/moderação
e a mudança **chega ao device conectado ao vivo** (push WS) e **persiste** entre reboots
(config-fetch no boot).
