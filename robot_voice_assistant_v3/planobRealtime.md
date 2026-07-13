# Plano: dois caminhos para reduzir latência de voz no firmware v3

## Contexto

O firmware `robot_voice_assistant_v3.ino` (robô-tutor "Tuti", ESP32-S3 N16R8) hoje é
**serverless**: chama a OpenAI direto por HTTPS em **3 etapas sequenciais e bloqueantes** —
STT (`/v1/audio/transcriptions`) → LLM (`/v1/chat/completions`, **não-streaming**) → TTS
(`/v1/audio/speech`). O `llmComplete()` espera a resposta **inteira** antes de qualquer
áudio sair, então o robô fica em silêncio "pensando" e o *time-to-first-audio* (TTFA) é
alto. O usuário quer respostas mais satisfatórias com menor latência e pediu para
**planejar as duas alternativas** discutidas:

- **Plano A** — continuar REST/serverless, mas **streamar a LLM (SSE)** e disparar o TTS
  frase-a-frase enquanto a LLM ainda gera. Ganho grande de latência, esforço médio.
- **Plano B** — trocar STT+LLM+TTS pela **Realtime API** (`gpt-realtime-mini`) sobre **um
  WebSocket** persistente (fala↔ouve). Latência mínima e voz natural, esforço grande.

Ambos os planos foram validados contra o código real. Este documento descreve os dois;
a escolha de qual implementar fica para o usuário (ver "Recomendação").

### Arquitetura atual reutilizada por ambos os planos
- **Cliente TLS único**: `WiFiClientSecure secureClient` (linha 211) + `setInsecure()`
  (linha 1216); todas as chamadas usam `http.begin(secureClient, URL)` — **uma conexão
  por vez**.
- **Cadeia de saída de áudio** (mantida): `enqueueSamples()` (698) → `g_fillBlock`
  (281) → `flushFillBlock()` (684) → `spkQueue` (48×2050B) → `taskSpeaker` (1040,
  mono→estéreo, `i2s.write` @16 kHz). `firstAudioChunk` (230) dispara STATE_RESPONDING;
  `taskSpeaker` volta a IDLE quando `responseComplete && fila vazia` (1070).
- **Resampler** `downsample24to16()` (655, decimador 3:2 polifásico) alimentado pelo loop
  LE-bytes→int16 dentro de `ttsSpeak` (770-785).
- **Split de frases**: `isSentenceEnd()` (794) + `speakResponse()` (800).
- **Estado**: `setState()` (192); tasks fixadas — `taskPipeline` core0, `taskMicrophone`
  /`taskSpeaker` core1, `taskButtons` core0 (1225-1228).
- **Nota histórica**: o v2 usou a lib `Links2004/arduinoWebSockets` e o v3 a removeu — logo
  re-adicioná-la (Plano B) é caminho já conhecido.

**Arquivo único de edição** para os dois planos:
`/home/lelo/assistant-robot/robot_voice_assistant_v3/robot_voice_assistant_v3.ino`.

---
## PLANO B — Realtime API sobre um WebSocket (WSS)

**Objetivo:** substituir STT+LLM+TTS por um único modelo fala↔fala (`gpt-realtime-mini`)
numa conexão WSS persistente. Menor latência e voz mais natural.

### B1. Biblioteca, headers, endpoint
- Re-adicionar **Links2004/arduinoWebSockets** (`WebSocketsClient`) — já usada no v2, lida
  com ping/pong e reassembly de frames.
- Conectar: `ws.beginSSL(OPENAI_HOST, 443, "/v1/realtime?model=gpt-realtime-mini");`
- Headers: `ws.setExtraHeaders("Authorization: Bearer " OPENAI_API_KEY
  "\r\nOpenAI-Beta: realtime=v1");`
- TLS sem fingerprint (mesma postura do `setInsecure()` atual). **Verificar** que a versão
  instalada aceita `beginSSL` sem fingerprint; se exigir, usar o overload sem CA.
- Ajustar `WEBSOCKETS_MAX_DATA_SIZE` para caber o maior delta de áudio (base64 multi-KB).

### B2. Protocolo de eventos Realtime
- Em `WStype_CONNECTED`, enviar `session.update`: `{instructions: SYSTEM_PROMPT,
  voice:"coral", input_audio_format:"pcm16", output_audio_format:"pcm16",
  turn_detection:{type:"server_vad"}, modalities:["audio","text"]}` (ArduinoJson +
  `ws.sendTXT`).
- Mic → `input_audio_buffer.append` com `audio:<base64 PCM16>`. Com `server_vad`, **sem**
  `commit`/`response.create` manuais — o servidor segmenta o turno e responde sozinho.
- Receber `response.audio.delta` (`delta:<base64 PCM16 24 kHz>`) → base64-decode → int16 →
  `enqueueSamples()`. Tratar `response.audio.done`/`response.done` e
  `input_audio_buffer.speech_started`/`speech_stopped`.
- **Base64**: usar **mbedTLS** (`#include "mbedtls/base64.h"`,
  `mbedtls_base64_encode/decode`) — já no core, sem lib nova.

### B3. Taxa de amostragem — RECOMENDAÇÃO
Realtime usa 24 kHz pcm16; o barramento hoje é 16 kHz.
- **Recomendado: reconfigurar I2S + codecs para 24 kHz.** `#define I2S_SAMPLE_RATE 24000`
  (102); `ES8311_MCLK_HZ` (110) vira `24000*256 = 6.144 MHz` (razão MCLK padrão suportada);
  ES7210 `sample_rate_hz` (863) acompanha. Assim mic e playback são pcm16 cru **sem
  resampling** — elimina os dois passes de resampler, poupa CPU e melhora qualidade.
  `taskSpeaker` (mono→estéreo) é agnóstico de taxa.
- Alternativa (não recomendada): manter 16 kHz e adicionar upsampler 2:3 no mic +
  `downsample24to16` na resposta (mais CPU, mais código, perda de qualidade).
- Sob a opção recomendada, `downsample24to16` fica **sem uso** (remover ou deixar dormente).

### B4. Full-duplex, tasks, barge-in, estado
- **Risco de concorrência:** arduinoWebSockets **não é thread-safe** — `ws.loop()` (RX) e
  `ws.sendTXT()` (TX do mic) não podem rodar de tasks diferentes ao mesmo tempo.
  **Recomendação:** uma task dona `taskRealtime` (core 0) que a cada iteração (1) chama
  `ws.loop()` (RX/ping) e (2) drena um chunk de mic e faz `sendTXT` do append base64. O mic
  continua capturando no core 1, mas **escreve PCM numa fila** que `taskRealtime` consome —
  só `taskRealtime` toca no WS. (Alternativa: mutex em todas as chamadas WS.)
- `taskMicrophone` (971) repropósito: sem `recordBuffer`, sem VAD/`computeRMS` (server_vad
  cuida) — só lê I2S, faz mono-mix (loop 989-992) e empurra chunks de ~100-200 ms para a
  fila mic→WS.
- `taskSpeaker` + `spkQueue` **inalterados**. `taskPipeline` (895) **removido**.
- **Barge-in:** em `speech_started` durante RESPONDING, `xQueueReset(spkQueue)` para cortar
  o áudio na hora (opcional `response.cancel`); voltar a LISTENING.
- **Estado:** SETUP/IDLE/LISTENING/RESPONDING (PROCESSING some — server_vad é dono das
  bordas de turno). `firstAudioChunk`→RESPONDING (687) dispara no 1º delta decodificado;
  IDLE volta em `response.done`.

### B5. Removido vs mantido
- **Removido/substituído:** `sttTranscribe` (542), `llmComplete` (603), `ttsSpeak` (722),
  `speakResponse` (800), `writeWavHeader` (286) + bloco WAV do `taskPipeline` (912-922),
  `computeRMS`/VAD (345, 1009-1030), alloc `recordBuffer` (1164), `taskPipeline`, e a metade
  de buffering do `taskMicrophone`.
- **Mantido:** `spkQueue`/`taskSpeaker`/`enqueueSamples`/`flushFillBlock`, LEDs+estado,
  botões (`taskButtons` 1084, `handleButton` 494), volume (`adjustVolume` 412), deep sleep
  (428), `initAudio` (822, com a mudança de 24 kHz). `downsample24to16` só se a opção não
  recomendada de B3 for escolhida.

### B6. Memória/CPU e o risco do eco
- Uma sessão TLS+WS ≈ ~32 KB DRAM (folga vs as 2 sessões do Plano A). Buffer RX do WS deve
  caber o maior delta reassemblado (`WEBSOCKETS_MAX_DATA_SIZE`; PSRAM para a fila). Base64
  infla 4/3 e adiciona CPU contínua (modesto a 24 kHz mono).
- **Risco principal a sinalizar: sem cancelamento de eco (AEC).** Com server_vad e mic
  aberto durante o playback, o próprio TTS do robô pode re-disparar `speech_started`
  (auto-barge-in). **Mitigação:** meia-duplex — silenciar o append mic→WS enquanto
  `state==RESPONDING`, ou usar o botão PTT existente (`taskButtons`).

### B — novos `#define`s
`REALTIME_MODEL "gpt-realtime-mini"`, `REALTIME_VOICE "coral"`,
`REALTIME_PATH "/v1/realtime?model=gpt-realtime-mini"`, `RT_MIC_CHUNK_MS`,
`WEBSOCKETS_MAX_DATA_SIZE`, e mudar `I2S_SAMPLE_RATE` 16000→24000 (102) com
`TTS_PCM_RATE`/downsample (106) removidos.

**Esforço:** Grande (lib nova, protocolo novo, reestruturação de tasks, re-clock do codec).
**Riscos:** estabilidade da lib WS+TLS em streaming contínuo e seu SSL sem fingerprint;
disciplina de task-dona-única (thread safety); throughput de base64; e sobretudo **sem AEC /
auto-barge-in** no full-duplex com mic aberto.

Arquivos extras tocados no Plano B: `es8311.h` / `es7210.h` (re-clock 24 kHz), `README.md`
(re-adicionar `arduinoWebSockets` às dependências). `secrets.h` (`OPENAI_API_KEY`) usado por
ambos.

---

## Recomendação

| Critério | Plano A (SSE) | Plano B (Realtime) |
|---|---|---|
| Ganho de latência | Alto (~80% do possível) | Máximo |
| Voz natural / interrupção | Não | Sim (barge-in) |
| Esforço | Médio | Grande |
| Lib nova | Nenhuma | arduinoWebSockets |
| Serverless mantido | Sim | Sim |
| Custo/interação | Plano (mais barato) | Maior, cresce com a conversa |
| Risco alto | RAM de 2 sessões TLS | Sem AEC (auto-eco) |

**Sugestão:** começar pelo **Plano A** — entrega o maior ganho de latência com o menor
risco e sem sair do REST. Deixar o **Plano B** como evolução ("v5") quando se quiser a
experiência conversacional plena. Os dois são independentes; A não bloqueia B.

---

## Verificação (para o plano escolhido)

Não é possível compilar/rodar aqui (toolchain Arduino/ESP32 é do usuário). Passos de
validação end-to-end na IDE do usuário:

**Plano A**
1. Compilar na Arduino IDE (core ESP32 3.x). Confirmar que sobe sem erro de RAM.
2. No boot, checar o log `ESP.getFreeHeap()` após os dois sockets — garantir folga (>40 KB).
3. Falar uma pergunta; medir no Serial o tempo entre fim da fala e 1º bloco de áudio
   (`[SPK]`/`firstAudioChunk`) — deve cair vs o baseline (esperar 1ª frase da LLM, não a
   resposta inteira).
4. Forçar stall (rede ruim) e confirmar fallback para o caminho não-streaming.

**Plano B**
1. Instalar `arduinoWebSockets`, compilar com I2S a 24 kHz; confirmar áudio limpo (sem
   pitch errado) tocando um beep de teste.
2. Verificar handshake WSS (log `WStype_CONNECTED`) e o `session.update` aceito.
3. Conversa completa: falar → ouvir resposta; medir TTFA.
4. Testar auto-eco: com mic aberto durante a resposta, confirmar se re-dispara
   `speech_started`; validar a mitigação meia-duplex/PTT.
5. Testar barge-in: falar por cima e confirmar corte do playback (`xQueueReset`).
