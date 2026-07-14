# 🤖 Robot Voice Assistant — ESP32-S3 (v3 · Realtime serverless)

Firmware de assistente de voz para a **Waveshare ESP32-S3-AUDIO-Board v1.1** (N16R8 — 16 MB Flash, 8 MB PSRAM) que fala **direto com a nuvem da OpenAI, sem servidor intermediário** — mas por um **único WebSocket persistente** com a **OpenAI Realtime API** (`gpt-realtime-mini`), fala↔fala, em vez do pipeline REST STT→LLM→TTS.

> Esta é a variante **Realtime** do v3 (o Plano B do `planobRealtime.md`). O pipeline REST em 3 etapas do v3 original vira **um modelo fala↔fala** sobre WSS: menor latência (*time-to-first-audio*) e voz mais natural. O áudio é **PCM16 24 kHz** nos dois sentidos, então o barramento I2S e os codecs rodam a 24 kHz **sem resampling**.
>
> **Meia-duplex (sem AEC):** o mic→WS é silenciado enquanto o robô fala (`RESPONDING`) para o próprio TTS não re-disparar o `server_vad` (auto-eco). O botão PTT vira: **mute/unmute** do mic (em IDLE) ou **interromper** o robô / barge-in (em RESPONDING). Não há histórico em RAM — o contexto do turno vive na sessão do servidor.

**⚠️ MVP / dívida aceita:** a `OPENAI_API_KEY` é compilada no binário (extraível do flash). É um protótipo. RAG, guardrails e app de configuração ficam de fora (dependem de backend — ver o `prd.md` na raiz).

---

## 🧭 Onde a v3 se encaixa

Existem 4 versões de firmware neste repo (ver `../prd.md` e `../IMPLEMENTATION_CHECKLIST.md`):

| Versão | O que é | Backend? |
|---|---|---|
| **v2** (`../robot_voice_assistant_v2/`) | Thin client WebSocket (STT/LLM/TTS no servidor) | sim |
| **v3** (esta pasta) | **MVP serverless** — ESP fala direto com a OpenAI | **não** |
| **v4** (`../robot_voice_assistant_v4/`) | Thin client do **servidor greenfield** (pipeline 100% OpenAI + config por device, RAG, guardrails, app) | sim (`../server/`) |

A **v3 é o protótipo mais simples de rodar** (sem hospedar nada), ótimo para validar hardware e
o fluxo de voz. Para RAG, moderação centralizada e o app de configuração, o caminho é a **v4 +
servidor** — a v3 não substitui esse trajeto, é o atalho de MVP.

---

## 🔀 O que muda em relação à v2

| | v2 (thin client) | v3 (serverless MVP) |
|---|---|---|
| Inteligência (STT/LLM/TTS) | no **servidor** | **no firmware**, direto na OpenAI |
| Transporte | WebSocket + JWT | 3× **HTTPS** para `api.openai.com` |
| Backend necessário | sim | **não** |
| Áudio de resposta | PCM16 16 kHz (servidor transcodifica) | PCM 24 kHz da OpenAI, **downsample 24k→16k no device** |
| Config de credenciais | `#define` no `.ino` | **`secrets.h`** (gitignored) |
| Persona / voz / modelos | no servidor | **`#define` no firmware** |

**Inalterado da v2:** todo o hardware/áudio (ES8311, ES7210, I2S @ 16 kHz), captura por VAD, fila do alto-falante, botões, LEDs, controle de volume e deep sleep.

---

## ✨ Funcionalidades

- 🎙️ Captura via **ES7210** ADC (I2S TDM estéreo, 16 kHz, 16-bit) — downmix L+R → mono
- ☁️ Pipeline **100% na OpenAI, direto do ESP32**: transcrição → resposta → fala
- 🗣️ **Streaming por frase** — a resposta é fatiada em frases; a 1ª começa a tocar enquanto as próximas ainda estão em TTS
- 🧠 **Contexto multi-turn** — mantém as últimas trocas em RAM (limpo no reboot/deep-sleep)
- 🔉 **Reamostragem 24 kHz → 16 kHz** on-device (polifase 3:2) para o pipeline de áudio existente
- 🔇 VAD local — auto-stop após silêncio
- 🔄 Máquina de estados com feedback visual (**5× WS2812B** via FastLED) e sonoro (beep)
- ⚡ FreeRTOS multi-task (pipeline, microfone, alto-falante, botões)
- 🔘 Push-to-talk via **BOOT (GPIO0)**, **KEY2** (TCA9555) e **botão externo** (GPIO3)
- 🔊 Volume por software (**KEY1**/**KEY3**) com barra de LEDs
- 😴 **Deep sleep** — long-press (3s) no BOOT ou botão externo (GPIO4)
- 🔐 Credenciais em **`secrets.h`** fora do git

---

## 🏗️ Arquitetura

Um único barramento I2S (`I2SClass i2s`) em modo estéreo é compartilhado entre o ES7210 (mic) e o ES8311 (speaker) — nunca usados ao mesmo tempo (sem barge-in).

```
┌─────────────────────────────────────────────────────────────────────────┐
│                            ESP32-S3 (Waveshare)                           │
│                                                                           │
│  ┌──────────────┐  downmix   ┌──────────────────────────────────────┐    │
│  │ Task Mic     │ L+R→mono   │           Task Pipeline               │    │
│  │ (ES7210 TDM) │──PSRAM────▶│  recordingReady →                     │    │
│  │ Core 1 P3    │  buffer    │   1) monta WAV (PSRAM)                │    │
│  └──────────────┘            │   2) POST /v1/audio/transcriptions ───┼──▶ │
│                              │   3) POST /v1/chat/completions ───────┼──▶ OpenAI
│                              │   4) por frase: POST /v1/audio/speech ┼──▶ │
│                              │      (pcm 24k) → downsample 24k→16k   │    │
│                              │   Core 0 · Prio 4                      │    │
│                              └───────────────┬──────────────────────┘    │
│                                              │ fila (48 blocos ~96 KB)    │
│                              ┌───────────────▼──────────────────────┐    │
│                              │        Task Speaker (ES8311)          │    │
│                              │  mono → estéreo → i2s.write()         │    │
│                              │  Core 1 · Prio 5                      │    │
│                              └──────────────────────────────────────┘    │
│                                                                           │
│  ┌─────────────────────────────────────────────────────────────────┐    │
│  │ Task Botões (Core 0, P3) — TCA9555 KEY1/2/3 + GPIO3 + GPIO4      │    │
│  └─────────────────────────────────────────────────────────────────┘    │
└───────────────────────────────────────────────────────────────────────────┘
```

**Fluxo de uma interação:**

```
[PTT] → beep → grava (VAD) → WAV em PSRAM
  │
  ├─ 1) STT   POST /v1/audio/transcriptions  (multipart WAV)  → texto
  ├─ 2) LLM   POST /v1/chat/completions       (persona+histórico) → resposta
  └─ 3) TTS   POST /v1/audio/speech (response_format: pcm)     → áudio 24 kHz
              ↳ fatiado por frase: a 1ª toca enquanto a 2ª ainda baixa
              ↳ downsample 24k→16k → fila → alto-falante
  → volta a IDLE quando a fila drena
```

> **Uma conexão TLS por vez** (STT, LLM e cada frase de TTS abrem/fecham em série). O overlap com a reprodução vem da **fila do alto-falante**, não de sockets concorrentes.

---

## 🚦 Máquina de Estados

| Estado | LEDs (5× WS2812B) | Descrição |
|---|---|---|
| **Setup** | Verde escuro piscando | Alocação, áudio, WiFi |
| **Idle** | Verde sólido | Pronto — aguardando PTT |
| **Listening** | Azul sólido | Gravando (VAD ativo) |
| **Processing** | Laranja piscando | STT → LLM na OpenAI |
| **Responding** | Verde-ciano sólido | Tocando a resposta (TTS) |
| **Erro** | Vermelho piscando | Falha de WiFi/áudio |
| **Erro fatal** | Vermelho sólido | PSRAM/fila não alocada (reset) |

Boot em **4 estágios** (LEDs 1→4): memória → áudio → WiFi → tasks, terminando com flash verde de "pronto". (A v2 tinha um 5º estágio de autenticação — removido, pois não há servidor.)

---

## ⚙️ Configuração

### 1. Credenciais — `secrets.h` (gitignored)

Copie o modelo e preencha:

```bash
cp robot_voice_assistant_v3/secrets.h.example robot_voice_assistant_v3/secrets.h
```

```cpp
// secrets.h — NÃO commitar (está no .gitignore)
#define WIFI_SSID       "SEU_WIFI"
#define WIFI_PASSWORD   "SUA_SENHA"
#define OPENAI_API_KEY  "sk-proj-..."
```

> 🔐 **Segurança:** `secrets.h` mantém a chave **fora do git**, mas ela ainda é **compilada no binário** (extraível do flash). Para um `.env` de verdade — chave fora até do binário — veja [Chave em runtime](#-chave-em-runtime-opcional). Se a chave já vazou por algum canal, **rotacione-a** em platform.openai.com.

### 2. Persona, voz e modelos (`#define` no `.ino`)

No topo de `robot_voice_assistant_v3.ino`:

```cpp
#define STT_MODEL   "gpt-4o-transcribe"   // transcrição
#define LLM_MODEL   "gpt-4o-mini"         // resposta
#define TTS_MODEL   "gpt-4o-mini-tts"     // fala
#define TTS_VOICE   "coral"               // alloy | echo | fable | nova | shimmer | coral | ...
#define STT_LANGUAGE "pt"                 // ISO-639-1 (melhora a precisão)

#define SYSTEM_PROMPT "Você é o Tuti, um robô-tutor amigável..."   // persona
#define HISTORY_MAX_TURNS 6               // trocas guardadas em RAM
```

Configuração atual (padrão do MVP): **voz Coral**, **STT `gpt-4o-transcribe` + LLM `gpt-4o-mini` + TTS `gpt-4o-mini-tts`** (perfil "misto"), persona **Tuti** (tutor maker infantil).

---

## 📦 Dependências

| Biblioteca | Versão | Uso |
|---|---|---|
| [ESP32 Arduino Core](https://github.com/espressif/arduino-esp32) | 3.x | Board support + `ESP_I2S.h` + `WiFi` + mbedTLS base64 |
| [arduinoWebSockets](https://github.com/Links2004/arduinoWebSockets) | — | Cliente WSS da Realtime API (`WebSocketsClient`) |
| [ArduinoJson](https://arduinojson.org/) | 7.x | Monta o `session.update` / `input_audio_buffer.append` |
| [FastLED](https://github.com/FastLED/FastLED) | — | LEDs WS2812B |

> A variante Realtime **re-adiciona `arduinoWebSockets`** (a mesma lib usada no v2). O base64 do áudio usa **mbedTLS** (`mbedtls/base64.h`), que já vem no core — sem lib nova para isso.

Drivers próprios inclusos no diretório do sketch (idênticos à v2): `es8311.*`, `es7210.*`, `TCA9555.*`, `TCA9555PWR.*`, `I2C_Driver.*`.

---

## 🚀 Instalação

### Configuração da Board (Arduino IDE — Tools)

| Opção | Valor |
|---|---|
| Board | `ESP32S3 Dev Module` |
| USB CDC On Boot | `Enabled` |
| Flash Size | `16MB (128Mb)` |
| PSRAM | `OPI PSRAM` |
| Partition Scheme | `8M with spiffs` |
| Upload Speed | `921600` |

### Via Arduino CLI

```bash
arduino-cli core install esp32:esp32
arduino-cli lib install "ArduinoJson"
arduino-cli lib install "FastLED"
arduino-cli lib install "WebSockets"   # Links2004/arduinoWebSockets

# Compilar (garanta que secrets.h existe)
arduino-cli compile \
  --fqbn esp32:esp32:esp32s3:CDCOnBoot=cdc,FlashSize=16M,PSRAM=opi \
  robot_voice_assistant_v3/

# Upload
arduino-cli upload \
  --fqbn esp32:esp32:esp32s3:CDCOnBoot=cdc,FlashSize=16M,PSRAM=opi \
  --port /dev/ttyUSB0 robot_voice_assistant_v3/

arduino-cli monitor --port /dev/ttyUSB0 --config baudrate=115200
```

### ⚠️ Patch obrigatório na lib WebSockets (para PCM 24 kHz)

O firmware usa **PCM16 24 kHz cru** por padrão (toggle `AUDIO_FORMAT_PCM24` no
`.ino`). Os deltas de áudio da Realtime API chegam em frames base64 **grandes**
(dezenas de KB), mas a `arduinoWebSockets` limita o frame de RX a **15 KB** e
derruba a conexão (`clientDisconnect(1009)`) acima disso.

O sketch tenta subir esse teto com um `#define` antes do include, mas isso **não
funciona**: a checagem (`payloadLen > WEBSOCKETS_MAX_DATA_SIZE`) fica em
`WebSockets.cpp`, uma *translation unit separada* que não enxerga o `#define` do
`.ino`. Só o valor compilado na própria lib vale para essa checagem. É preciso
editar o arquivo da lib **uma vez** (não está no git, não sobrevive a reinstalar):

Em `libraries/WebSockets/src/WebSockets.h`, no bloco `#if defined(ESP8266) ||
defined(ESP32)` (~linha 71), suba o valor de `15 * 1024` para `256 * 1024`:

```c
#ifndef WEBSOCKETS_MAX_DATA_SIZE
#define WEBSOCKETS_MAX_DATA_SIZE (256 * 1024)
#endif
```

Sem esse patch, use o modo mu-law 8 kHz (comente `#define AUDIO_FORMAT_PCM24` no
`.ino`) — funciona sem editar a lib, porém com áudio "de telefone".

---

## ✅ Verificação

**1. Contratos da OpenAI (antes de flashar)** — valida os 3 endpoints via `curl`, reproduzindo as mesmas requisições do firmware:

```bash
export OPENAI_API_KEY=sk-proj-...
./scripts/openai_smoke.sh            # gera um WAV de teste
./scripts/openai_smoke.sh fala.wav   # ou use seu próprio WAV 16 kHz mono
```
(o script está no scratchpad da sessão; copie para o repo se quiser versioná-lo)

**2. End-to-end no hardware** — flashe, abra o serial a 115200, aperte PTT, faça uma pergunta e confira:
- os logs de estágio `[STT] → [LLM] → [TTS]` e o texto transcrito;
- a **1ª frase começa a tocar antes** de a última terminar o TTS;
- uma **pergunta de follow-up** usa o contexto (multi-turn);
- o áudio sai **sem alteração de pitch** (downsample correto).

---

## 💰 Custo estimado (OpenAI)

Por interação ≈ **US$ 0,007–0,012** (dominado por STT + TTS). Uso leve (~30/dia) ≈ US$ 9/mês; sala movimentada (~200/dia) ≈ US$ 60/mês. O uso da OpenAI **não muda** entre "com servidor" e "sem servidor" — a v3 só elimina o custo/gestão de hospedagem. Confira sempre o preço vigente em developers.openai.com.

---

## 🔑 Chave em runtime (opcional)

Para tirar a chave também do binário (um `.env` real), duas opções — **não implementadas no MVP**:

- **LittleFS**: grave um `/env` no sistema de arquivos e leia no boot. A chave vive numa partição de dados, separada do código.
- **NVS / `Preferences`**: provisione a chave uma vez (via comando serial) e leia da NVS. Trocar a chave não exige recompilar.

Ambas exigem um passo de provisionamento. Para o MVP, o `secrets.h` gitignored é o suficiente.

---

## 📁 Estrutura

```
robot_voice_assistant_v3/
├── README.md
├── robot_voice_assistant_v3.ino     # Sketch principal (pipeline OpenAI direto)
├── secrets.h.example                # Modelo de credenciais (commitado)
├── secrets.h                        # Credenciais reais (gitignored)
├── es8311.cpp/h, es8311_reg.h       # Codec DAC (speaker)
├── es7210.cpp/h, es7210_reg.h       # ADC de microfone
├── TCA9555.cpp/h, TCA9555PWR.cpp/h  # Expansor de GPIO
└── I2C_Driver.cpp/h                 # Helpers de I2C
```

---

## 📄 Licença

Uso privado.
