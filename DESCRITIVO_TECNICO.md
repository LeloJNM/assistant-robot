# Descritivo Técnico — Robô Assistente de Sala Maker

## 1. Visão Geral

O Robô Assistente de Sala Maker é um dispositivo educacional interativo projetado para transformar a experiência de aprendizagem em salas maker e espaços de criatividade. Com design compacto e aparência amigável, o robô atua como um companheiro inteligente que responde às dúvidas das crianças por meio de conversas naturais em voz — aproximando a tecnologia de inteligência artificial do cotidiano escolar de forma acessível e lúdica.

O funcionamento é intuitivo: a criança pressiona um botão, faz sua pergunta em voz alta, e em poucos segundos o robô responde com uma voz sintetizada clara e natural. Por trás dessa interação simples, opera um pipeline completo de IA que inclui reconhecimento automático de fala, processamento de linguagem natural com base de conhecimento contextualizada para o ambiente maker, e síntese de voz em tempo real com streaming por sentença — garantindo que a resposta comece a ser ouvida antes mesmo de ser totalmente gerada.

O dispositivo foi concebido como um **cliente leve de áudio**: toda a inteligência artificial é processada em um servidor local conectado à mesma rede Wi-Fi, enquanto o robô se dedica exclusivamente à captura e reprodução de áudio. A escolha do microcontrolador **ESP32-S3** como núcleo do projeto se deu por reunir em um único chip todas as capacidades necessárias: processador dual-core de 240 MHz, conectividade Wi-Fi nativa, suporte a dois barramentos I2S simultâneos (essencial para operar microfone e alto-falante ao mesmo tempo), 8 MB de PSRAM para buffers de áudio, e ampla compatibilidade com o ecossistema Arduino — combinando desempenho, custo acessível e facilidade de desenvolvimento. Essa arquitetura permite um hardware compacto e de baixo custo, ao mesmo tempo em que oferece respostas rápidas e contextualizadas, tornando o robô uma ferramenta pedagógica acessível para instituições de ensino.

**Dimensões aproximadas:** 15 × 12 cm

---

## 2. Componentes Eletrônicos

| Componente | Especificação | Função |
|---|---|---|
| **Microcontrolador** | ESP32-S3 DevKit N8R16 (16 MB Flash, 8 MB PSRAM) | Controle central, Wi-Fi, processamento de áudio |
| **Microfone** | INMP441 (MEMS, I2S, omnidirecional) | Captura de voz da criança |
| **Amplificador de áudio** | MAX98357A (I2S, classe D, 3W) | Amplificação do sinal de áudio para o alto-falante |
| **Alto-falante** | 4 Ω, 3 W | Reprodução da resposta em voz sintetizada |
| **LED indicador azul 1** | LED 5mm azul + resistor limitador | Feedback visual: escutando / processando |
| **LED indicador azul 2** | LED 5mm azul + resistor limitador | Feedback visual: escutando / processando |
| **LED indicador verde 1** | LED 5mm verde + resistor limitador | Feedback visual: pronto / respondendo |
| **LED indicador verde 2** | LED 5mm verde + resistor limitador | Feedback visual: pronto / respondendo |
| **Botão push-to-talk** | Push button normalmente aberto | Acionamento da gravação de voz |
| **Bateria** | Li-Po 3.7V recarregável (célula 18650 ou similar) | Alimentação portátil |
| **Módulo de carregamento** | TP4056 com conector USB-C | Carregamento da bateria via USB-C |

---

## 3. Pinagem e Conexões

### 3.1 Microfone INMP441

| Pino INMP441 | Pino ESP32-S3 | Função |
|---|---|---|
| VDD | 3.3V | Alimentação |
| GND | GND | Terra |
| SCK | GPIO 4 | Clock serial (I2S BCLK) |
| WS | GPIO 5 | Word Select (I2S LRCLK) |
| SD | GPIO 6 | Serial Data (I2S DIN) |
| L/R | GND | Canal esquerdo (mono) |

### 3.2 Amplificador MAX98357A

| Pino MAX98357A | Pino ESP32-S3 | Função |
|---|---|---|
| VIN | 5V (via regulador/bateria) | Alimentação |
| GND | GND | Terra |
| BCLK | GPIO 15 | Bit Clock (I2S) |
| LRC | GPIO 14 | Left/Right Clock (I2S) |
| DIN | GPIO 16 | Data In (I2S) |
| GAIN | GND | Ganho fixo em 9 dB |

### 3.3 LEDs e Botão

| Componente | Pino ESP32-S3 | Configuração |
|---|---|---|
| LED Azul 1 | GPIO 39 | Saída digital + resistor série |
| LED Azul 2 | GPIO 40 | Saída digital + resistor série |
| LED Verde 1 | GPIO 41 | Saída digital + resistor série |
| LED Verde 2 | GPIO 42 | Saída digital + resistor série |
| Botão | GPIO 38 | INPUT_PULLUP (botão conecta ao GND) |

### 3.4 Alimentação

| Componente | Conexão |
|---|---|
| Bateria Li-Po 3.7V | Conecta ao módulo TP4056 (B+ / B−) |
| TP4056 USB-C | Recarga via cabo USB-C |
| Saída TP4056 (OUT+/OUT−) | Alimenta o ESP32-S3 (pino VIN/5V ou 3V3 via regulador) |

---

## 4. Fabricação

### 4.1 Carcaça — Impressão 3D

A carcaça do robô é fabricada por **impressão 3D** em filamento adequado para este tipo de aplicação. Ela cumpre duas funções:

1. **Proteção:** oculta toda a eletrônica interna (PCB, bateria, fiação) das crianças.
2. **Estética:** dá ao dispositivo a aparência de um robô amigável e atrativo para o público infantil da sala maker.

O design é compacto (15 × 12 cm) e inclui aberturas para o microfone, alto-falante, LEDs, botão e conector USB-C de recarga.

### 4.2 Placa de Circuito Impresso (PCB) — KiCad

A PCB interna foi projetada utilizando o software livre **KiCad**, seguindo o fluxo:

1. **Esquemático:** diagramação do circuito elétrico completo, incluindo as conexões do ESP32-S3, módulos I2S (INMP441 e MAX98357A), LEDs, botão e circuito de alimentação (TP4056 + bateria).
2. **Layout da PCB:** posicionamento dos componentes e roteamento das trilhas, dimensionado para caber dentro da carcaça de 15 × 12 cm.
3. **Fabricação:** a PCB pode ser produzida por serviços de prototipagem ou corrosão caseira.

A PCB centraliza todas as conexões, elimina a necessidade de fios soltos e garante robustez mecânica para uso em ambiente escolar.

---

## 5. Arquitetura de Software

### 5.1 Firmware (ESP32-S3)

O firmware é escrito em **C++ (Arduino Framework)** em um único arquivo (`robot_voice_assistant.ino`) e utiliza a seguinte arquitetura:

- **FreeRTOS Multi-task:** três tarefas concorrentes rodando em dois núcleos do processador:
  - **Task Microfone** (Core 1, Prioridade 3): captura áudio via I2S a 16 kHz e armazena em buffer PSRAM.
  - **Task Rede** (Core 0, Prioridade 4): gerencia a conexão WebSocket, envia áudio WAV e recebe mensagens do servidor.
  - **Task Speaker** (Core 1, Prioridade 5): reproduz áudio PCM recebido via I2S no alto-falante.

- **Máquina de Estados:** controla o comportamento do dispositivo com feedback visual por LEDs:

| Estado | LED Azul | LED Verde | Comportamento |
|---|---|---|---|
| Setup | Apagado | Piscando | Conectando Wi-Fi, autenticando, abrindo WebSocket |
| Idle | Apagado | Fixo | Pronto — aguardando botão |
| Listening | Fixo | Apagado | Gravando voz (VAD ativo) |
| Processing | Piscando | Apagado | Servidor processando |
| Responding | Apagado | Fixo | Reproduzindo resposta em áudio |

- **VAD (Voice Activity Detection):** detecção local de silêncio por energia RMS. A gravação para automaticamente após 1.5 segundos de silêncio.
- **Controle de fluxo de áudio:** fila de 48 blocos (~96 KB) com bloqueio de 500 ms, garantindo que nenhum trecho de áudio seja descartado.

### 5.2 Servidor Backend

O servidor roda na rede local e executa o pipeline completo de IA:

1. **STT (Speech-to-Text):** transcrição do áudio enviado pelo robô usando OpenAI Whisper.
2. **LLM (Large Language Model):** processamento da pergunta com RAG (Retrieval-Augmented Generation), utilizando uma base de conhecimento contextualizada para a sala maker.
3. **TTS (Text-to-Speech):** síntese de voz com Kokoro TTS, gerando áudio PCM 16 kHz que é transmitido de volta ao robô em tempo real.

O servidor faz **streaming por sentença**: conforme a IA gera cada frase da resposta, o TTS é acionado imediatamente e o áudio é transmitido ao robô, reduzindo significativamente a latência percebida pela criança.

### 5.3 Protocolo de Comunicação

A comunicação entre o robô e o servidor utiliza **WebSocket bidirecional** com autenticação JWT:

**Robô → Servidor:**
- Áudio WAV binário (16 kHz, mono, 16-bit PCM)

**Servidor → Robô:**
- Tokens LLM em tempo real (para possível exibição em display)
- Áudio PCM em chunks de até 8 KB por sentença
- Mensagens de controle JSON (status, transcrição, início/fim de frase, erros)

---

## 6. Fluxo de Interação

```
Criança pressiona o botão
        │
        ▼
[LED Azul acende] — Gravando voz
        │
        ▼
VAD detecta 1.5s de silêncio → envia áudio WAV ao servidor
        │
        ▼
[LED Azul pisca] — Servidor processando
        │
        ├─ STT: transcreve a fala
        ├─ LLM: gera resposta com base no contexto da sala maker
        └─ TTS: sintetiza voz por sentença
                │
                ▼
[LED Verde acende] — Reproduzindo resposta no alto-falante
        │
        ▼
[LED Verde fixo] — Pronto para nova pergunta
```

---

## 7. Bibliotecas e Ferramentas

| Ferramenta / Biblioteca | Versão | Uso |
|---|---|---|
| Arduino Framework (ESP32 Core) | 3.x | Compilação do firmware |
| arduinoWebSockets | 2.x | Cliente WebSocket bidirecional |
| ArduinoJson | 7.x | Parsing de mensagens JSON |
| ESP_I2S.h | (incluso no core) | Driver I2S para microfone e speaker |
| KiCad | 8.x | Projeto do esquemático e PCB |
| FastAPI + Uvicorn | — | Servidor backend (Python) |
| Kokoro TTS | — | Síntese de voz local |
| OpenAI Whisper | — | Reconhecimento de fala |

---

## 8. Especificações Técnicas Resumidas

| Parâmetro | Valor |
|---|---|
| Microcontrolador | ESP32-S3 (Dual-core Xtensa LX7, 240 MHz) |
| Memória Flash | 16 MB |
| PSRAM | 8 MB (OPI) |
| Conectividade | Wi-Fi 802.11 b/g/n (2.4 GHz) |
| Taxa de amostragem de áudio | 16 kHz, 16-bit, mono |
| Alto-falante | 4 Ω, 3 W |
| Bateria | Li-Po 3.7 V recarregável |
| Carregamento | USB-C (módulo TP4056) |
| Dimensões | ~15 × 12 cm |
| Protocolo de comunicação | WebSocket (WS) sobre TCP/IP |
| Autenticação | JWT (JSON Web Token) |
