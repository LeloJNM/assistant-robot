# 🤖 Robot Voice Assistant — ESP32-S3 (v2)

Firmware de assistente de voz em tempo real para a **Waveshare ESP32-S3-AUDIO-Board v1.1** (N16R8 — 16 MB Flash, 8 MB PSRAM). O dispositivo captura áudio do microfone via codec **ES7210**, transmite via **WebSocket bidirecional** para um servidor backend, e reproduz a resposta no alto-falante via codec **ES8311** — com streaming por sentença e latência mínima usando FreeRTOS.

> O ESP32 é um **thin client de áudio**. Toda a inteligência (STT, LLM, TTS) reside no servidor.

---

## ✨ Funcionalidades

- 🎙️ Captura de áudio via **ES7210** ADC (I2S TDM estéreo, 16 kHz, 16-bit) — downmix L+R → mono para melhor SNR
- 🔊 Reprodução de áudio via **ES8311** DAC (I2S, 16 kHz) — expansão mono → estéreo no barramento compartilhado
- 🌐 Streaming bidirecional via WebSocket (tokens LLM + PCM por sentença)
- 🔇 VAD (Voice Activity Detection) local — auto-stop após silêncio
- 🔄 Máquina de estados com feedback visual (**5x LED RGB WS2812B** via FastLED) e sonoro (beep)
- ⚡ Arquitetura FreeRTOS multi-task (4 tasks: rede, microfone, alto-falante, botões)
- 🔁 Auto-reconexão WiFi + WebSocket
- 🔘 Push-to-talk via **botão BOOT (GPIO0)**, **KEY2** (expansor TCA9555) e **botão externo** (GPIO3)
- 🔊 Controle de volume por software via ES8311 (**KEY1**/**KEY3** = volume +/-), com feedback visual em barra de LEDs
- 😴 **Deep sleep** — long-press (3s) no BOOT ou botão externo (GPIO4) desliga o rádio e entra em sono profundo; acorda com qualquer um dos dois botões
- 📦 Backpressure de áudio (fila de 48 blocos, sem drops)
- 🌡️ Suporte a `ws://` (local) e `wss://` (SSL, ex: ngrok ou produção) — detectado automaticamente pela URL

---

## 🔧 Hardware

Placa: **Waveshare ESP32-S3-AUDIO-Board v1.1** — codecs de áudio, expansor de I/O e LEDs integrados na placa (sem fiação externa de microfone/amplificador como na v1).

| Barramento / Função | Pinos ESP32-S3 |
|---|---|
| **I2C** (ES8311, ES7210, TCA9555) | SCL → GPIO 10, SDA → GPIO 11 |
| **I2S compartilhado** | MCLK → GPIO 12, SCLK → GPIO 13, LCLK/WS → GPIO 14, DOUT (→ES8311) → GPIO 16, DIN (←ES7210) → GPIO 15 |
| **LEDs WS2812B** (5x, RGB, cadeia única) | GPIO 38 |
| **Botão BOOT** (PTT curto / deep sleep 3s) | GPIO 0 |
| **Botão PTT externo** | GPIO 3 |
| **Botão Deep Sleep externo** | GPIO 4 |
| **KEY1 / KEY2 / KEY3** (via expansor TCA9555) | EXIO9 (Vol+) / EXIO10 (Listen) / EXIO11 (Vol−) |
| **PA Enable** (amplificador do alto-falante) | TCA9555 EXIO8 |

### Endereços I2C

| Chip | Endereço | Função |
|---|---|---|
| **ES8311** | `0x18` | Codec DAC — saída de áudio (alto-falante) |
| **ES7210** | `0x40` | ADC de microfone — TDM estéreo, mic bias 2.87V, ganho 30 dB |
| **TCA9555** | `0x20` | Expansor de GPIO — botões KEY1-3, PA enable |

> ⚠️ **EXIO7 do TCA9555 deve permanecer em `HIGH`** — controla a habilitação do USB. É forçado no boot (`initAudio()`).

---

## 🏗️ Arquitetura

Um único barramento I2S (`I2SClass i2s`), configurado em modo **estéreo**, é compartilhado entre o ES7210 (mic, entrada) e o ES8311 (speaker, saída) — nunca usados simultaneamente, pois a máquina de estados nunca grava e reproduz ao mesmo tempo.

```
┌────────────────────────────────────────────────────────────────────┐
│                          ESP32-S3 (Waveshare)                      │
│                                                                    │
│  ┌──────────────┐   downmix   ┌───────────────────────────────┐   │
│  │ Task Mic     │  L+R→mono   │   Task Rede / WebSocket        │   │
│  │ (ES7210 TDM) │────────────▶│   - webSocket.loop()           │   │
│  │ Core 1       │  PSRAM      │   - Monta WAV e sendBIN()      │   │
│  │ Prio 3       │  buffer     │   - Recebe JSON + binário      │   │
│  └──────────────┘             │   Core 0 | Prio 4               │   │
│                                └──────────────┬──────────────────┘   │
│                                               │ queue (48 slots,     │
│                                               │ ~96 KB)              │
│                                ┌──────────────▼──────────────────┐   │
│                                │   Task Speaker (ES8311)         │   │
│                                │   - Consome fila de áudio       │   │
│                                │   - mono → estéreo → i2s.write()│   │
│                                │   Core 1 | Prio 5                │   │
│                                └──────────────────────────────────┘   │
│                                                                    │
│  ┌──────────────────────────────────────────────────────────────┐  │
│  │  Task Botões (Core 0, Prio 3) — polling TCA9555 (KEY1/2/3)   │  │
│  │  + GPIO3 (PTT externo) + GPIO4 (sleep externo) a cada 50ms   │  │
│  └──────────────────────────────────────────────────────────────┘  │
└────────────────────────────────────────────────────────────────────┘
```

**Captura → envio:** o áudio é acumulado inteiro em um buffer na **PSRAM** (até 15s) enquanto o VAD monitora silêncio; ao detectar silêncio (ou o buffer encher), o firmware monta um **WAV completo** (header de 44 bytes) e envia como **uma única mensagem binária** pelo WebSocket — não é streaming contínuo de upload.

**Recepção → reprodução:** os chunks PCM do servidor são recebidos, enfileirados (fila FreeRTOS de 48 blocos) e tocados continuamente pela task do alto-falante, com *streaming por sentença* (`tts_start` → PCM → `tts_done`).

---

## 🚦 Máquina de Estados

| Estado | Cor dos LEDs (5x WS2812B) | Descrição |
|---|---|---|
| **Setup** | Verde escuro piscando (500ms) | Conectando WiFi, autenticando, abrindo WS |
| **Idle** | Verde sólido | Pronto — aguardando botão |
| **Listening** | Azul sólido | Gravando áudio (VAD ativo) |
| **Processing** | Laranja piscando (250ms) | Servidor processando (STT → LLM) |
| **Responding** | Verde-ciano sólido | Reproduzindo áudio da resposta |
| **Erro** | Vermelho piscando (5x) | Falha de WiFi/auth/áudio — tenta novamente |
| **Erro fatal** | Vermelho sólido | PSRAM ou fila não alocada — trava (requer reset) |
| **Ajuste de volume** | Barra branca (LEDs acesos = % do volume) | Feedback ao apertar KEY1/KEY3 |
| **Entrando em deep sleep** | Roxo com fade-out | Confirma antes de dormir |

Durante o boot, os 5 LEDs acendem progressivamente (1 a 5, cores diferentes) indicando o estágio: alocação de memória → hardware de áudio → WiFi → autenticação → WebSocket/tasks, terminando com um flash verde de "pronto".

---

## 📦 Dependências

| Biblioteca | Versão | Uso |
|---|---|---|
| [ESP32 Arduino Core](https://github.com/espressif/arduino-esp32) | 3.x | Board support + `ESP_I2S.h` |
| [arduinoWebSockets](https://github.com/Links2004/arduinoWebSockets) | 2.x | Cliente WebSocket |
| [ArduinoJson](https://arduinojson.org/) | 7.x | Parsing de mensagens JSON do servidor |
| [FastLED](https://github.com/FastLED/FastLED) | — | Controle dos 5 LEDs WS2812B |

Além das bibliotecas de terceiros, o projeto inclui drivers próprios (no diretório do sketch):

| Driver | Arquivos | Função |
|---|---|---|
| **ES8311** | `es8311.cpp/h`, `es8311_reg.h` | Codec DAC (alto-falante) via I2C |
| **ES7210** | `es7210.cpp/h`, `es7210_reg.h` | ADC de microfone (TDM estéreo) via I2C |
| **TCA9555** | `TCA9555.cpp/h`, `TCA9555PWR.cpp/h` | Expansor de GPIO (botões, PA enable) |
| **I2C_Driver** | `I2C_Driver.cpp/h` | Helpers de leitura/escrita I2C usados pelos drivers acima |

> A v2 **não usa mais WiFiManager nem LittleFS** — essas dependências foram removidas; a configuração agora é feita via `#define` no código (veja abaixo).

---

## 🚀 Instalação

### 1. Configuração (editar `#define` antes de compilar)

Diferente da v1, a v2 **não tem portal de configuração via WiFiManager** — WiFi, servidor e credenciais são definidos diretamente no topo do arquivo `robot_voice_assistant_v2.ino`:

```cpp
// --- WiFi ---
#define WIFI_SSID          "SEU_WIFI"
#define WIFI_PASSWORD      "SUA_SENHA"

// --- Server (local IP, ngrok, ou produção) ---
//   "http://192.168.0.3:8000"          -> local, sem SSL
//   "https://abc123.ngrok-free.app"     -> ngrok/produção, SSL
#define SERVER_URL         "http://192.168.0.6:8000"

// --- Auth (fixo por dispositivo) ---
#define AUTH_USERNAME      "usuario@email.com"
#define AUTH_PASSWORD      "senha"
```

> ⚠️ **Nota de segurança:** essas credenciais ficam em texto plano no binário compilado. Quando `SERVER_URL` usa `https://`, o firmware aceita qualquer certificado (`setInsecure()`) — adequado para desenvolvimento/ngrok, não recomendado tal como está para produção sem revisão.

---

### 2a. Via Arduino IDE

#### Instalar o Board ESP32-S3

1. Abra **File → Preferences**
2. Em **Additional Board Manager URLs**, adicione:
   ```
   https://espressif.github.io/arduino-esp32/package_esp32_index.json
   ```
3. Vá em **Tools → Board → Boards Manager**
4. Pesquise `esp32` e instale **esp32 by Espressif Systems** (versão 3.x)

#### Instalar Bibliotecas

1. Vá em **Sketch → Include Library → Manage Libraries**
2. Pesquise e instale:
   - **WebSockets** por Markus Sattler (versão 2.x)
   - **ArduinoJson** por Benoît Blanchon (versão 7.x)
   - **FastLED**

#### Configurar a Board

Em **Tools**, configure:

| Opção | Valor |
|---|---|
| Board | `ESP32S3 Dev Module` |
| USB CDC On Boot | `Enabled` |
| Flash Size | `16MB (128Mb)` |
| PSRAM | `OPI PSRAM` |
| Partition Scheme | `8M with spiffs` |
| Upload Speed | `921600` |
| Port | Selecione a porta COM do seu ESP32 |

#### Compilar e Upload

1. Abra `archive/robot_voice_assistant_v2/robot_voice_assistant_v2.ino` na Arduino IDE (⚠️ arquivado — veja `archive/README.md` para os firmwares ativos)
2. Clique em **✓ Verify** para compilar
3. Clique em **→ Upload** para flashar
4. Abra **Tools → Serial Monitor** a **115200 baud**

---

### 2b. Via Arduino CLI

```bash
# Instalar o core ESP32
arduino-cli core install esp32:esp32

# Instalar bibliotecas
arduino-cli lib install "WebSockets"
arduino-cli lib install "ArduinoJson"
arduino-cli lib install "FastLED"

# Compilar
arduino-cli compile \
  --fqbn esp32:esp32:esp32s3:CDCOnBoot=cdc,FlashSize=16M,PSRAM=opi \
  archive/robot_voice_assistant_v2/

# Upload (ajuste a porta)
arduino-cli upload \
  --fqbn esp32:esp32:esp32s3:CDCOnBoot=cdc,FlashSize=16M,PSRAM=opi \
  --port /dev/ttyUSB0 \
  archive/robot_voice_assistant_v2/

# Monitorar
arduino-cli monitor --port /dev/ttyUSB0 --config baudrate=115200
```

---

## 📡 Protocolo WebSocket

Endpoint: **`ws://<host>:<porta>/esp32/voice?token=<JWT>`** (ou `wss://` — detectado automaticamente pelo esquema em `SERVER_URL`). O JWT é obtido antes via `POST /auth/login` (form-urlencoded).

### ESP32 → Servidor
- **Binário:** áudio WAV completo (16 kHz, mono, 16-bit PCM, header de 44 bytes) — enviado de uma vez ao final da gravação (não é streaming contínuo).

### Servidor → ESP32

| Tipo | Conteúdo |
|---|---|
| TEXT | `{"type":"status","text":"transcrevendo..."}` |
| TEXT | `{"type":"transcription","text":"<texto falado>"}` |
| TEXT | `{"type":"token","token":"<token LLM>"}` — streaming token a token |
| TEXT | `{"type":"response","text":"<resposta completa>"}` — compatibilidade legada |
| TEXT | `{"type":"tts_start","text":"<frase>"}` — início do áudio de uma frase |
| BINARY | Chunks PCM raw (16 kHz, int16, LE) — reenfileirados em blocos de até 2 KB |
| TEXT | `{"type":"tts_done"}` — fim do áudio da frase atual |
| TEXT | `{"type":"page_image","volume":N,"page":N,"image_base64":"..."}` |
| TEXT | `{"type":"done"}` — ciclo completo, pode gravar novamente |
| TEXT | `{"type":"error","text":"<mensagem>"}` — erro |

### Fluxo de uma interação

```
ESP32 → envia WAV completo ───────────────────── servidor
     ← status: "transcrevendo..."
     ← transcription: "Olá, como vai?"
     ← token: "Ol" / "á!" / " Tu" / "do" ...
     ← tts_start: "Olá! Tudo bem?"          ← 1ª frase pronta
     ← BINARY PCM chunks (reenfileirados em blocos ≤ 2KB)
     ← tts_done
     ← token: " Co" ...
     ← tts_start: "Como posso ajudar?"      ← 2ª frase
     ← BINARY PCM chunks
     ← tts_done
     ← done                                 ← ciclo encerrado, LEDs voltam a Idle
```

---

## 😴 Deep Sleep

- **Entrar em sono:** segure o botão **BOOT (GPIO0)** por 3 segundos, ou pressione o **botão externo de sleep (GPIO4)**. Os LEDs fazem um fade roxo antes de desligar.
- **Acordar:** pressione **GPIO0** ou **GPIO4** — o chip reinicia por completo e `setup()` roda novamente.
- Usa `esp_sleep_enable_ext1_wakeup` (ext1, já que o ESP32-S3 não tem ext0), com pull-ups habilitados via RTC nos pinos de wake — necessário porque o `INPUT_PULLUP` normal é perdido durante o deep sleep.

---

## 📁 Estrutura do Projeto

```
assistant-robot/
├── README.md
├── ESP32_API_DOCS.md                       # Documentação detalhada da API
├── openapi.json                            # OpenAPI spec do servidor
├── DESCRITIVO_TECNICO.md / .html           # Descritivo técnico do produto
├── v3REST/                                 # Firmware ativo — Plano A (REST + SSE)
├── v3Realtime/                             # Firmware ativo — Plano B (OpenAI Realtime API)
├── server/                                 # Backend (greenfield, pipeline OpenAI)
├── archive/                                # Versões antigas, mantidas só como referência (ver archive/README.md)
│   ├── robot_voice_assistant/              # Firmware v1 (DevKit + INMP441/MAX98357A)
│   ├── robot_voice_assistant_v2/           # Firmware v2 (Waveshare, Whisper + Kokoro local)
│   ├── robot_voice_assistant_v3/           # Cópia de trabalho anterior ao v3REST/
│   └── robot_voice_assistant_v4/           # Cópia de trabalho anterior ao v3Realtime/
└── tasks/
    └── prd-voice-assistant.md              # PRD do projeto
```

---

## 📄 Licença

Este projeto é de uso privado.
