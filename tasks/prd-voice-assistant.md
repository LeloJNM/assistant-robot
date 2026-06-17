# PRD: Firmware do Robô Assistente de Voz (ESP32-S3)

## 1. Introdução / Visão Geral

O projeto consiste em um firmware para o **ESP32-S3 DevKit N8R16** (framework Arduino) que opera como assistente de voz. O dispositivo captura áudio do microfone INMP441, transmite-o em tempo real via **WebSocket bidirecional** para um servidor backend, e reproduz a resposta de áudio recebida pelo alto-falante MAX98357A.

A comunicação é inteiramente via **WebSocket** — o áudio sobe como pacotes PCM binários e desce como chunks PCM raw, eliminando o overhead de encode/decode HTTP e permitindo latência mínima. Mensagens JSON no mesmo canal controlam a máquina de estados.

> [!IMPORTANT]
> Este firmware NÃO faz chamadas REST para STT/TTS/LLM — toda a inteligência está no servidor. O ESP32 é um **thin client de áudio em tempo real**.

---

## 2. Objetivos

- Streaming de áudio bidirecional com latência < 200 ms (end-to-end no segmento ESP32 ↔ WS).
- Arquitetura FreeRTOS multi-task que elimine stuttering na reprodução.
- Máquina de estados clara com feedback visual (LEDs) e sonoro (beep).
- Auto-reconexão resiliente (WiFi + WebSocket) com backoff exponencial.
- Código modular, bem documentado, com logs `Serial.printf` para debug.

---

## 3. Hardware & Pinout

| Componente | Pino ESP32 | Observações |
|---|---|---|
| **INMP441** SD/Data | GPIO 6 | I2S RX — `I2S_NUM_1` |
| **INMP441** WS | GPIO 5 | |
| **INMP441** SCK | GPIO 4 | |
| **INMP441** L/R | GND | Canal esquerdo (mono) |
| **INMP441** VDD | 3.3V | |
| **MAX98357** DIN | GPIO 16 | I2S TX — `I2S_NUM_0` |
| **MAX98357** BCLK | GPIO 15 | |
| **MAX98357** LRC/WS | GPIO 14 | |
| **MAX98357** GAIN | GND | 9 dB |
| **MAX98357** VIN | 5V | |
| **LED Azul** | GPIO 7 | Escuta / Processamento |
| **LED Verde** | GPIO 8 | Setup / Resposta |
| **Botão PTT** | GPIO 13 | Push-to-talk (INPUT_PULLUP) |

---

## 4. User Stories

### US-001: Conexão e Autenticação ao Ligar

**Descrição:** Como dispositivo, ao ser ligado, quero conectar ao WiFi e autenticar no servidor para obter um token JWT e estabelecer o canal WebSocket.

**Critérios de Aceite:**
- [ ] Conecta ao WiFi; LED Verde pisca durante Setup.
- [ ] Faz POST HTTP em `/auth/login` (`application/x-www-form-urlencoded`) com credenciais.
- [ ] Extrai o token JWT da resposta.
- [ ] Abre WebSocket em `ws://<host>/esp32/voice?token=<jwt>`.
- [ ] Ao conectar com sucesso, transiciona para Idle (LEDs apagados).
- [ ] Se WiFi ou auth falhar, tenta reconexão com backoff exponencial.
- [ ] Log serial detalhado de cada etapa.

---

### US-002: Push-to-Talk e Captura de Áudio

**Descrição:** Como usuário, quero pressionar o botão para iniciar a gravação e clicar novamente para parar, com feedback visual e sonoro imediato.

**Critérios de Aceite:**
- [ ] Botão com debounce (≥ 50 ms) via interrupção ou polling não-bloqueante.
- [ ] Primeiro clique: emite beep sintético (~200 ms, 1 kHz) no MAX98357, acende LED Azul fixo, estado → **Listening**.
- [ ] Mic I2S lê em chunks de 512 samples (16 kHz, 16-bit, mono) = 1024 bytes/chunk.
- [ ] Cada chunk é enviado imediatamente como frame binário pelo WebSocket.
- [ ] Segundo clique: para a captura, notifica servidor (via mensagem texto/JSON ou simplesmente para de enviar), estado → **Processing**.
- [ ] LED Azul passa a piscar durante Processing.

---

### US-003: Recepção e Reprodução de Áudio do Servidor

**Descrição:** Como dispositivo, quero reproduzir os chunks de áudio recebidos do servidor com fluidez, sem stuttering.

**Critérios de Aceite:**
- [ ] Chunks binários (PCM 16 kHz, int16, little-endian) chegam pelo WebSocket e são enfileirados em um **Ring Buffer** (ou `xQueue`).
- [ ] Task I2S TX consome do buffer e escreve via `i2s_write` no `I2S_NUM_0`.
- [ ] Ao receber o primeiro chunk binário, estado → **Responding**, LED Verde aceso fixo.
- [ ] A reprodução é contínua e suave enquanto houver dados no buffer.
- [ ] Ao receber `{"type":"done"}`, aguarda esvaziar o buffer de reprodução, depois volta ao estado **Idle** (LEDs apagados).

---

### US-004: Interpretação de Mensagens JSON do Servidor

**Descrição:** Como dispositivo, quero reagir corretamente às mensagens de controle JSON enviadas pelo servidor.

**Critérios de Aceite:**
- [ ] `{"type":"status","text":"..."}` → loga no Serial e atualiza LEDs de Processing.
- [ ] `{"type":"transcription","text":"..."}` → loga a transcrição no Serial.
- [ ] `{"type":"response","text":"..."}` → loga a resposta textual no Serial.
- [ ] `{"type":"done"}` → drena buffer de áudio, estado → Idle.
- [ ] JSON malformado é logado como warning e descartado (não crasheia).

---

### US-005: Auto-Reconexão Resiliente

**Descrição:** Como dispositivo, quero reconectar automaticamente se o WiFi ou o WebSocket cair.

**Critérios de Aceite:**
- [ ] Detecta desconexão WiFi via evento (`WiFi.onEvent`).
- [ ] Detecta desconexão WS via callback de desconexão.
- [ ] Reconecta com backoff exponencial (1s, 2s, 4s, …, até 30s máx).
- [ ] Se estava no meio de uma sessão (Listening/Processing/Responding), aborta e volta ao Setup.
- [ ] Log serial de cada tentativa de reconexão.

---

### US-006: Máquina de Estados e LEDs

**Descrição:** Como dispositivo, quero que os LEDs reflitam claramente o estado atual.

**Critérios de Aceite:**
- [ ] **Setup:** LED Verde piscando (~500 ms). LED Azul apagado.
- [ ] **Idle:** Ambos LEDs apagados.
- [ ] **Listening:** LED Azul fixo. LED Verde apagado.
- [ ] **Processing:** LED Azul piscando (~250 ms). LED Verde apagado.
- [ ] **Responding:** LED Verde fixo. LED Azul apagado.
- [ ] **Done → Idle:** LEDs apagam após último sample de áudio ser tocado.
- [ ] Transições de estado são logadas com `Serial.printf`.

---

## 5. Requisitos Funcionais

| ID | Requisito |
|---|---|
| FR-01 | O sistema usa I2S_NUM_1 (RX) para o INMP441 a 16 kHz, 16-bit, mono, canal esquerdo. |
| FR-02 | O sistema usa I2S_NUM_0 (TX) para o MAX98357A a 16 kHz, 16-bit, mono. |
| FR-03 | A autenticação é feita via HTTP POST form-urlencoded, retornando JWT. |
| FR-04 | A comunicação de áudio bidirecional é via WebSocket único (`ws://host/esp32/voice?token=jwt`). |
| FR-05 | Áudio de upload (mic → servidor): pacotes binários PCM raw, 16 kHz, int16, little-endian. |
| FR-06 | Áudio de download (servidor → speaker): chunks binários PCM raw, mesmos parâmetros. |
| FR-07 | Mensagens de controle do servidor são JSON sobre o mesmo WebSocket (tipo texto). |
| FR-08 | Um Ring Buffer (ou fila FreeRTOS) desacopla a recepção WS da reprodução I2S TX. |
| FR-09 | FreeRTOS: mínimo 3 tasks — Rede/WS, I2S TX (Speaker), I2S RX (Mic). |
| FR-10 | Beep sintético gerado localmente (onda senoidal ou quadrada, 1 kHz, ~200 ms). |
| FR-11 | Debounce do botão ≥ 50 ms. |
| FR-12 | Logs `Serial.printf` em todas as transições de estado e operações de rede. |
| FR-13 | Nenhum uso de `String` da Arduino — apenas `char[]` fixos e `snprintf`. |
| FR-14 | Buffers grandes alocados estaticamente ou uma única vez no startup (não em loops). |

---

## 6. Não-Objetivos (Fora de Escopo)

- OTA (Over-The-Air updates).
- TLS/HTTPS/WSS (o servidor roda em rede local; pode ser acrescentado depois).
- VAD (Voice Activity Detection) local — o servidor é quem processa.
- Suporte a múltiplos idiomas ou configuração via portal web.
- NVS para credenciais (hardcoded para prototipação; migrar depois).
- Deep sleep / power management — dispositivo fica ligado permanentemente.

---

## 7. Considerações de Design

### Arquitetura FreeRTOS

```
┌─────────────────────────────────────────────────────┐
│                    ESP32-S3                          │
│                                                     │
│  ┌──────────────┐    ┌───────────────────────────┐  │
│  │ Task I2S RX  │    │   Task Rede / WebSocket   │  │
│  │  (Mic)       │───▶│  - Mantém conexão         │  │
│  │  Core 1      │    │  - Envia áudio (binário)  │  │
│  │  Prioridade 3│    │  - Recebe texto+binário   │  │
│  └──────────────┘    │  - JSON → máquina estados │  │
│                      │  Core 0                    │  │
│                      │  Prioridade 4              │  │
│                      └───────────┬────────────────┘  │
│                                  │ Ring Buffer       │
│                      ┌───────────▼────────────────┐  │
│                      │   Task I2S TX (Speaker)    │  │
│                      │  - Consome do buffer       │  │
│                      │  - i2s_write no I2S_NUM_0  │  │
│                      │  Core 1                    │  │
│                      │  Prioridade 5              │  │
│                      └────────────────────────────┘  │
│                                                     │
│  ┌──────────────────────────────────────────────┐   │
│  │  Task LEDs (dentro do loop() ou timer)       │   │
│  │  - Atualiza LEDs conforme estado             │   │
│  └──────────────────────────────────────────────┘   │
└─────────────────────────────────────────────────────┘
```

### Fluxo de Dados

```
MIC ──I2S_RX──▶ Task RX ──WS_send──▶ SERVIDOR
                                        │
SERVIDOR ──WS_recv──▶ Task Rede ──Ring Buffer──▶ Task TX ──I2S_TX──▶ SPEAKER
```

### Dimensionamento de Buffers

| Buffer | Tamanho | Justificativa |
|---|---|---|
| I2S RX DMA (mic) | 4 buffers × 512 samples | 128 ms de headroom a 16 kHz |
| I2S TX DMA (speaker) | 8 buffers × 512 samples | 256 ms de headroom |
| Ring Buffer (WS → Speaker) | ~16 KB (8 × 2048 bytes) | ~500 ms de buffering pré-reprodução |
| Chunk de envio WS | 1024 bytes (512 samples) | Equilíbrio latência vs overhead |

---

## 8. Considerações Técnicas

- **Biblioteca WebSocket:** `arduinoWebSockets` de Markus Sattler (testada, leve, suporta binário).
- **Biblioteca JSON:** `ArduinoJson` v7 com `JsonDocument` estático (sem heap dinâmico para parsing).
- **I2S Driver:** Nova classe `ESP_I2S.h` (`I2SClass`) do Arduino Core 3.x — mesma API usada pelo DAZI-AI (comprovadamente funcional com INMP441 + MAX98357A).
- **Memória:** O ESP32-S3 N8R16 tem 8 MB PSRAM + 512 KB SRAM. Ring buffer pode residir em PSRAM se necessário (`heap_caps_malloc(size, MALLOC_CAP_SPIRAM)`).
- **Thread Safety:** O WebSocket client NÃO é thread-safe. Todas as operações WS (send/recv/loop) devem ocorrer na mesma task. A task I2S RX enfileira chunks para envio pela task de rede (via fila FreeRTOS dedicada).

> [!WARNING]
> O `arduinoWebSockets` exige que `webSocket.loop()` seja chamado frequentemente na mesma thread. Não chamar `sendBIN()` de threads diferentes sem mutex — idealmente centralizar envio/recepção na task de rede.

---

## 9. Métricas de Sucesso

- Compila sem erros/warnings para target `esp32s3` no Arduino CLI / PlatformIO.
- Conecta ao WiFi, autentica, e abre WebSocket em < 5 segundos.
- Áudio de microfone flui sem gaps perceptíveis ao servidor.
- Áudio do servidor reproduz sem stuttering com ≤ 300 ms de latência de buffering.
- Reconecta automaticamente após queda de WiFi ou WS, em < 10 segundos.
- Transições de estado corretas e refletidas nos LEDs.
- Heap livre nunca cai abaixo de 50 KB durante operação contínua (sem memory leak).

---

## 10. Decisões Resolvidas

1. **Modo do botão:** Clique para iniciar a escuta. O servidor detecta o fim da voz (futuramente: wake word via Edge Impulse).
2. **Taxa de amostragem:** 16 kHz confirmado (servidor espera 16 kHz).
3. **Credenciais:** Hardcoded com `#define` nesta versão inicial.
4. **Endpoint do servidor:** `192.168.0.6:8000`.
5. **TLS:** Não. Usa `ws://` em rede local confiável.
6. **Driver I2S:** Nova classe `ESP_I2S.h` (`I2SClass`) do Arduino Core 3.x — mesma API do DAZI-AI.
