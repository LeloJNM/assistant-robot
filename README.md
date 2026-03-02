# 🤖 Robot Voice Assistant — ESP32-S3

Firmware de assistente de voz em tempo real para **ESP32-S3 DevKit N8R16**. O dispositivo captura áudio do microfone, transmite via **WebSocket bidirecional** para um servidor backend, e reproduz a resposta no alto-falante — tudo com latência mínima usando FreeRTOS.

> O ESP32 é um **thin client de áudio**. Toda a inteligência (STT, LLM, TTS) reside no servidor.

---

## ✨ Funcionalidades

- 🎙️ Captura de áudio via INMP441 (I2S, 16 kHz, 16-bit, mono)
- 🔊 Reprodução de áudio via MAX98357A (I2S, 16 kHz)
- 🌐 Streaming bidirecional via WebSocket (PCM raw binário)
- 🔄 Máquina de estados com feedback visual (LEDs) e sonoro (beep)
- ⚡ Arquitetura FreeRTOS multi-task (3 tasks em 2 cores)
- 🔁 Auto-reconexão WiFi + WebSocket
- 🔘 Push-to-talk com debounce via interrupção

---

## 🔧 Hardware

| Componente | Pinos ESP32-S3 |
|---|---|
| **INMP441** (Microfone) | SCK → GPIO 4, WS → GPIO 5, SD → GPIO 6, L/R → GND |
| **MAX98357A** (Speaker) | BCLK → GPIO 15, LRC → GPIO 14, DIN → GPIO 16, GAIN → GND |
| **LED Azul** | GPIO 7 |
| **LED Verde** | GPIO 8 |
| **Botão** | GPIO 13 (INPUT_PULLUP) |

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

GPIO 7  ──── LED Azul  ──── Resistor ──── GND
GPIO 8  ──── LED Verde ──── Resistor ──── GND
GPIO 13 ──── Botão ──── GND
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
│  │ Core 1     │queue │   - sendBIN() mic chunks    │    │
│  │ Prio 3     │     │   - Recebe JSON + binário   │    │
│  └─────────────┘     │   Core 0 | Prio 4           │    │
│                      └──────────────┬───────────────┘    │
│                                     │ queue              │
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
| **Idle** | Off | Off | Aguardando clique do botão |
| **Listening** | Fixo | Off | Gravando e streaming de áudio para o servidor |
| **Processing** | Piscando | Off | Servidor processando (STT → LLM → TTS) |
| **Responding** | Off | Fixo | Reproduzindo áudio da resposta |

---

## 📦 Dependências

| Biblioteca | Versão | Uso |
|---|---|---|
| [ESP32 Arduino Core](https://github.com/espressif/arduino-esp32) | 3.x | Board support + `ESP_I2S.h` |
| [arduinoWebSockets](https://github.com/Links2004/arduinoWebSockets) | 2.x | Cliente WebSocket |
| [ArduinoJson](https://arduinojson.org/) | 7.x | Parsing de mensagens JSON do servidor |

---

## 🚀 Instalação

### 1. Configurar Credenciais

Edite as constantes no topo de `robot_voice_assistant.ino`:

```cpp
#define WIFI_SSID      "sua-rede-wifi"
#define WIFI_PASSWORD   "sua-senha-wifi"
#define AUTH_USERNAME   "seu-email@example.com"
#define AUTH_PASSWORD   "sua-senha"
#define SERVER_HOST    "192.168.0.6"
#define SERVER_PORT     8000
```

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
- **Binário:** chunks PCM raw (16 kHz, int16, little-endian, mono)

### Servidor → ESP32

| Tipo | Conteúdo |
|---|---|
| TEXT | `{"type":"status","text":"transcrevendo..."}` |
| TEXT | `{"type":"transcription","text":"<texto falado>"}` |
| TEXT | `{"type":"status","text":"processando..."}` |
| TEXT | `{"type":"response","text":"<resposta do agente>"}` |
| TEXT | `{"type":"status","text":"gerando audio..."}` |
| BINARY | Chunks PCM raw (16 kHz, int16, little-endian) |
| TEXT | `{"type":"done"}` — fim do áudio |
| TEXT | `{"type":"error","text":"<mensagem>"}` — erro |

---

## 📁 Estrutura do Projeto

```
robot_WS/
├── README.md
├── openapi.json                        # Documentação da API do servidor
├── robot_voice_assistant/
│   └── robot_voice_assistant.ino       # Firmware principal
└── tasks/
    └── prd-voice-assistant.md          # PRD do projeto
```

---

## 📄 Licença

Este projeto é de uso privado.
