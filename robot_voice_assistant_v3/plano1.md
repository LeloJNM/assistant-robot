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

## PLANO A — Streaming da LLM (SSE) + TTS incremental por frase

**Objetivo:** começar o TTS na 1ª frase enquanto a LLM ainda gera o resto. Mantém a
arquitetura REST/serverless. Nenhuma biblioteca nova.

### A1. Streamar `/v1/chat/completions`
- Numa variante nova de `llmComplete()`, adicionar `req["stream"] = true;`.
- Após `http.POST(body)==200`, ler `http.getStreamPtr()` **linha a linha** (frames SSE
  `data: {json}\n\n`, terminando em `data: [DONE]`), em vez de `http.getString()`.
- Para cada linha: remover prefixo `data: `, ignorar vazias/`[DONE]`, senão
  `deserializeJson` num `JsonDocument` **pequeno por frame** e ler
  `doc["choices"][0]["delta"]["content"] | ""`.
- Acumular cada fragmento em `pendingSentence` (para split) **e** em `fullAnswer` (para o
  histórico). Reutiliza o idioma de leitura incremental já provado em `ttsSpeak`
  (746-767: `stream->available()`/`readBytes` + guarda de stall).

### A2. Problema-chave: 2 clientes TLS
O socket SSE da LLM precisa ficar **aberto** durante os POSTs de TTS. Com o `secureClient`
único isso corromperia a conexão. **Adicionar** `WiFiClientSecure secureClient2;` (perto da
211) + `secureClient2.setInsecure();` (perto da 1216).
- **De-risco:** só **uma** conexão é lida por vez — a task alterna: lê LLM até fechar uma
  frase → TTS bloqueante dessa frase no client 2 → volta a ler a LLM no client 1. Ambos os
  sockets abertos, sem I/O paralelo real; enquanto o TTS bloqueia, os bytes da LLM ficam no
  TCP window (o servidor pausa via flow-control). **Não precisa de task nova.**
- **Risco de RAM (explicitar e medir):** ~2 sessões mbedTLS (~16 KB in + 16 KB out cada).
  Mitigações: (1) `setInsecure()` reduz o pico de handshake e os handshakes **não são
  simultâneos**; (2) no core 3.x buffers TLS grandes podem cair na PSRAM (8 MB) e não na
  SRAM interna; (3) se o heap livre despencar após conectar os dois, cair para o caminho
  não-streaming (A5). **Hook de verificação:** logar `ESP.getFreeHeap()` logo após os dois
  sockets estabelecidos.

### A3. Split de frase incremental
- Extrair o corpo (trim+guard+`ttsSpeak`) de `speakResponse()` para
  `static void speakSentence(const String& s)`.
- No loop SSE, após cada delta, varrer os chars novos com `isSentenceEnd()` (inalterado);
  ao achar terminador, cortar `pendingSentence` até ele, chamar `speakSentence(cut)` (que
  faz POST no `secureClient2` → downsample → `enqueueSamples`) e guardar o resto. Após
  `[DONE]`, dar flush da `pendingSentence` final e `flushFillBlock()`.
- **`ttsSpeak` (722) ganha parâmetro de cliente**: `ttsSpeak(const String& text,
  WiFiClientSecure& client)`, passar `secureClient2`. O bloco de leitura PCM/downsample/
  `enqueueSamples` (746-786) fica intacto.

### A4. Task e histórico
- Cabe no `taskPipeline` existente: trocar o bloco `llmComplete()` + `speakResponse(answer)`
  (936-947) por uma chamada `llmStreamAndSpeak()` inline.
- `firstAudioChunk=true; responseComplete=false` antes do stream; `responseComplete=true`
  após `[DONE]`+flush final (mantém a volta a IDLE no `taskSpeaker`).
- Histórico: `historyPush("assistant", fullAnswer)` após completar (substitui 942);
  `historyPush("user", transcript)` (935) inalterado.

### A5. Fallbacks (degradação graciosa)
- `#define LLM_STREAM_STALL_MS 5000` (espelha a guarda de 5 s do `ttsSpeak`, 759). Sem
  bytes SSE na janela → aborta; se nada foi falado, cai para `llmComplete()`+
  `speakResponse()` bufferizado.
- Manter as funções não-streaming **no arquivo** como fallback, atrás de
  `#define LLM_STREAMING 1`. Qualquer não-200 na POST streaming ou heap baixo → usa o
  caminho bufferizado (comportamento idêntico ao v3 de hoje).

### A — lista de edições
| Local | Mudança |
|---|---|
| 211 / 1216 | `secureClient2` + `setInsecure()` |
| config 58-79 | `#define LLM_STREAMING 1`, `#define LLM_STREAM_STALL_MS 5000` |
| `llmComplete` 603 | manter; adicionar `llmStreamAndSpeak()` (SSE + TTS por frase) |
| `ttsSpeak` 722 | novo parâmetro `WiFiClientSecure&`; atualizar chamadas |
| `speakResponse` 800 | extrair `speakSentence()`; manter função como fallback |
| `taskPipeline` 936-948 | trocar por chamada streaming atrás de `LLM_STREAMING` |

**Esforço:** Médio. **Riscos:** headroom de DRAM com 2 sessões (mitigado, medir);
reassembly de linhas SSE cruzando limites de chunk TCP; `.` em decimais/abreviações gerando
micro-frases (comportamento pré-existente do `isSentenceEnd`); TTS bloqueando a leitura da
LLM (benigno).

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