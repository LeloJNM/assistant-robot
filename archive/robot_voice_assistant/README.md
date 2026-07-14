# 🤖 Robot Voice Assistant — ESP32-S3

Firmware de assistente de voz em tempo real para **ESP32-S3 DevKit N8R16**. O dispositivo captura áudio do microfone, transmite via **WebSocket bidirecional** para um servidor backend, e reproduz a resposta no alto-falante — com streaming por sentença e latência mínima usando FreeRTOS.

> O ESP32 é um **thin client de áudio**. Toda a inteligência (STT, LLM, TTS) reside no servidor.

---

## ✨ Funcionalidades

- 🎙️ Captura de áudio via INMP441 (I2S, 16 kHz, 16-bit, mono)
- 🔊 Reprodução de áudio via MAX98357A (I2S, 16 kHz)
- 🌐 Streaming bidirecional via WebSocket (tokens LLM + PCM por sentença)
- 🔇 VAD (Voice Activity Detection) local — auto-stop após silêncio
- 🔄 Máquina de estados com feedback visual (LEDs) e sonoro (beep)
- ⚡ Arquitetura FreeRTOS multi-task (3 tasks em 2 cores)
- 🔁 Auto-reconexão WiFi + WebSocket
- 🔘 Push-to-talk com debounce via interrupção
- 📦 Backpressure de áudio (sem drops)
- 📶 **WiFiManager** — configuração de WiFi e API via portal web captivo (sem hardcoding)
- 💾 **LittleFS** — persistência de configurações na flash (sobrevive a reboots)
- 🔧 **Long-press 15s** — botão para reconfigurar WiFi/API a qualquer momento

---

## 🔧 Hardware

| Componente | Pinos ESP32-S3 |
|---|---|
| **INMP441** (Microfone) | SCK → GPIO 4, WS → GPIO 5, SD → GPIO 6, L/R → GND |
| **MAX98357A** (Speaker) | BCLK → GPIO 15, LRC → GPIO 14, DIN → GPIO 16, GAIN → GND |
| **LED Azul 1** | GPIO 39 |
| **LED Azul 2** | GPIO 40 |
| **LED Verde 1** | GPIO 41 |
| **LED Verde 2** | GPIO 42 |
| **Botão** | GPIO 38 (INPUT_PULLUP) |

### Esquema de Conexão

```
ESP32-S3                INMP441              MAX98357A
────────                ───────              ─────────
3.3V  ──────────────── VDD
GND   ──────────────── GND, L/R
GPIO 4 ─────────────── SCK
GPIO 5 ─────────────── WS
GPIO 6 ─────────────── SD
                                             VIN ──── 5V
                                             GND ──── GND
GPIO 15 ────────────────────────────────── BCLK
GPIO 14 ────────────────────────────────── LRC
GPIO 16 ────────────────────────────────── DIN
                                             GAIN ─── GND (9dB)

GPIO 39  ──── LED Azul 1  ──── Resistor ──── GND
GPIO 40  ──── LED Azul 2  ──── Resistor ──── GND
GPIO 41  ──── LED Verde 1 ──── Resistor ──── GND
GPIO 42  ──── LED Verde 2 ──── Resistor ──── GND
GPIO 38  ──── Botão ──── GND
```

---

## 🏗️ Arquitetura

```
┌──────────────────────────────────────────────────────────┐
│                      ESP32-S3                            │
│                                                          │
│  ┌─────────────┐     ┌─────────────────────────────┐    │
│  │ Task Mic    │     │   Task Rede / WebSocket     │    │
│  │ (I2S RX)   │────▶│   - webSocket.loop()        │    │
│  │ Core 1     │queue │   - sendBIN() WAV           │    │
│  │ Prio 3     │     │   - Recebe JSON + binário   │    │
│  └─────────────┘     │   Core 0 | Prio 4           │    │
│                      └──────────────┬───────────────┘    │
│                                     │ queue (48 slots)   │
│                      ┌──────────────▼───────────────┐    │
│                      │   Task Speaker (I2S TX)      │    │
│                      │   - Consome audio buffer     │    │
│                      │   - i2sTx.write()            │    │
│                      │   Core 1 | Prio 5            │    │
│                      └──────────────────────────────┘    │
└──────────────────────────────────────────────────────────┘
```

---

## 🚦 Máquina de Estados

| Estado | LED Azul | LED Verde | Descrição |
|---|---|---|---|
| **Setup** | Off | Piscando | Conectando WiFi, autenticando, abrindo WS |
| **Idle** | Off | Fixo | Pronto — aguardando clique do botão |
| **Listening** | Fixo | Off | Gravando áudio (VAD ativo) |
| **Processing** | Piscando | Off | Servidor processando (STT → LLM) |
| **Responding** | Off | Fixo | Reproduzindo áudio da resposta |
| **Config (long-press)** | Piscando rápido | Verde sólido (confirmação) | Segurando botão 15s → portal WiFiManager |

---

## 📦 Dependências

| Biblioteca | Versão | Uso |
|---|---|---|
| [ESP32 Arduino Core](https://github.com/espressif/arduino-esp32) | 3.x | Board support + `ESP_I2S.h` + LittleFS |
| [arduinoWebSockets](https://github.com/Links2004/arduinoWebSockets) | 2.x | Cliente WebSocket |
| [ArduinoJson](https://arduinojson.org/) | 7.x | Parsing de mensagens JSON do servidor |
| [WiFiManager](https://github.com/tzapu/WiFiManager) | 2.x | Provisioning WiFi via portal web captivo |

---

## 🚀 Instalação

### 1. Configuração (WiFiManager)

**Não é necessário editar credenciais no código.** O firmware usa WiFiManager para configuração dinâmica:

1. **Primeiro boot:** O ESP32 cria automaticamente um AP chamado `WiFiDoTeco`
2. Conecte ao AP pelo celular/PC e abra `192.168.4.1` no navegador
3. Selecione sua rede WiFi, insira a senha, e preencha o campo **API URL** (ex: `192.168.0.3:8000` ou `api.exemplo.com`)
4. Salve → o ESP32 reinicia e conecta automaticamente

> **Para reconfigurar:** Segure o botão (GPIO 38) por **15 segundos**. Os LEDs azuis piscam durante a contagem. Quando os LEDs verdes acendem sólido (confirmação), o portal de config abre novamente.

> **Nota:** Se a API não usa porta personalizada (ex: deploy em produção), basta informar apenas o host (ex: `api.exemplo.com`) — a porta 80 será usada como padrão.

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
   - **WiFiManager** por tzapu (versão 2.x)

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

1. Abra `robot_voice_assistant/robot_voice_assistant.ino` na Arduino IDE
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
arduino-cli lib install "WiFiManager"

# Compilar
arduino-cli compile \
  --fqbn esp32:esp32:esp32s3:CDCOnBoot=cdc,FlashSize=16M,PSRAM=opi \
  robot_voice_assistant/

# Upload (ajuste a porta)
arduino-cli upload \
  --fqbn esp32:esp32:esp32s3:CDCOnBoot=cdc,FlashSize=16M,PSRAM=opi \
  --port /dev/ttyUSB0 \
  robot_voice_assistant/

# Monitorar
arduino-cli monitor --port /dev/ttyUSB0 --config baudrate=115200
```

---

## 📡 Protocolo WebSocket

### ESP32 → Servidor
- **Binário:** áudio WAV completo (16 kHz, int16, mono, com header de 44 bytes)

### Servidor → ESP32

| Tipo | Conteúdo |
|---|---|
| TEXT | `{"type":"status","text":"transcrevendo..."}` |
| TEXT | `{"type":"transcription","text":"<texto falado>"}` |
| TEXT | `{"type":"status","text":"processando..."}` |
| TEXT | `{"type":"token","token":"<token LLM>"}` — streaming token a token |
| TEXT | `{"type":"tts_start","text":"<frase>"}` — início do áudio de uma frase |
| BINARY | Chunks PCM raw (16 kHz, int16, LE) ≤ 8 KB |
| TEXT | `{"type":"tts_done"}` — fim do áudio da frase atual |
| TEXT | `{"type":"page_image","volume":N,"page":N,"image_base64":"..."}` |
| TEXT | `{"type":"done"}` — ciclo completo, pode gravar novamente |
| TEXT | `{"type":"error","text":"<mensagem>"}` — erro |

### Fluxo de uma interação

```
ESP32 → envia WAV ────────────────────────────── servidor
     ← status: "transcrevendo..."
     ← transcription: "Olá, como vai?"
     ← status: "processando..."
     ← token: "Ol"
     ← token: "á!"
     ← token: " Tu"
     ← token: "do"  ...
     ← tts_start: "Olá! Tudo bem?"          ← 1ª frase pronta
     ← BINARY PCM chunks (≤ 8KB cada)
     ← tts_done
     ← token: " Co" ...
     ← tts_start: "Como posso ajudar?"      ← 2ª frase
     ← BINARY PCM chunks
     ← tts_done
     ← done                                 ← ciclo encerrado
```

---

## 📁 Estrutura do Projeto

```
robot_WS/
├── README.md
├── ESP32_API_DOCS.md                      # Documentação detalhada da API
├── openapi.json                           # OpenAPI spec do servidor
├── robot_voice_assistant/
│   └── robot_voice_assistant.ino          # Firmware principal
└── tasks/
    └── prd-voice-assistant.md             # PRD do projeto
```

---

## 📄 Licença

Este projeto é de uso privado.
