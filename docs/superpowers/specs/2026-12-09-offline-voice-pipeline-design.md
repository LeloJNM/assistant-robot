# Versão offline do robô (IA self-hosted, sem terceiros) — design

Data: 2026-12-09. Plano fechado com o usuário (modo de planejamento do Claude Code).
Item do checklist: **2.7**. Implementação fica para uma próxima rodada.

> **Este spec é autossuficiente.** Foi escrito para ser executado numa sessão nova do
> Claude Code. As âncoras de arquivo foram levantadas no commit `3787740`.

---

## 1. Contexto

Hoje o servidor (`server/`, FastAPI) chama a OpenAI em todas as etapas:

| Etapa | Onde |
|---|---|
| STT | `server/app/pipeline/stt.py:20` (`gpt-4o-transcribe`) |
| LLM | `server/app/pipeline/llm.py:49` (`gpt-4o-mini`) |
| TTS | `server/app/pipeline/tts.py:32,57` (`gpt-4o-mini-tts`, PCM 24 kHz → 16 kHz) |
| Moderação | `server/app/moderation/policy.py:50` (`omni-moderation-latest`) |
| Realtime | `server/app/pipeline/realtime.py:188` (`gpt-realtime-2.1-mini`) |

**Objetivo:** na próxima versão, **nenhuma IA de terceiros é chamada**. Os modelos rodam num
PC: agora o do usuário (RTX 2070, 8 GB) e, depois, possivelmente uma máquina na nuvem (ideia do
professor). O robô acessa o servidor **pela LAN/mesmo Wi-Fi, sem ngrok**. A URL continua
configurável, para usar ngrok ou nuvem no futuro caso as ESPs fiquem em redes diferentes.

**Decisões do usuário:**
- STT: **Cohere Transcribe 2.0 Nano** (testado pelo usuário: entende bem e é muito rápido).
- Testar modelos para 8 GB **e** para 16–24 GB (servidor/nuvem futura).
- Sem ngrok por enquanto; deixar o caminho aberto.

## 2. Lista de modelos para testar

**Nível A** = 8 GB de VRAM (desenvolvimento no PC). **Nível B** = 16–24 GB (nuvem futura).
Números de terceiros não foram verificados: medir tudo no benchmark da §5.

### 2.1 STT (fala → texto), entrada 16 kHz mono (formato que a ESP já envia)

| # | Modelo | Nível | Observação |
|---|---|---|---|
| 1 | **Cohere Transcribe 2.0 Nano** (450M, Apache 2.0) — **principal** | A | `pt` suportado (WER FLEURS pt 3,55%, número da Cohere); ~1 GB em BF16. Roda via transformers (branch main), vLLM (servidor compatível com OpenAI, repo `-nano-vllm`) ou GGUF/CrispASR. Sem streaming nativo, o que não importa: a ESP manda o WAV inteiro. Sem vocabulário customizado. |
| 2 | Cohere Transcribe 2.0 (2B) | B | Mesma família, mais precisão. |
| 3 | faster-whisper large-v3-turbo | A | Linha de base conhecida para comparar. |

### 2.2 LLM (resposta em PT-BR, persona infantil)

| # | Modelo | Nível | Observação |
|---|---|---|---|
| 1 | Qwen3.5-9B Q4_K_M | A | Citado como o melhor para 8 GB; ocupa quase toda a VRAM junto com STT+TTS. |
| 2 | Gemma 4 E4B | A | Menor e rápido; deve caber com folga. |
| 3 | Qwen3 4B / 8B | A | Multilíngue; desligar o "thinking" para não atrasar. |
| 4 | Granite 4.2 8B | A | Alternativa com boa aderência a instruções. |
| 5 | Tucano 2 / Sabiá-4 | A/B | Modelos brasileiros; verificar se há pesos abertos e GGUF. |
| 6 | Qwen3 14B, Gemma 3 12B / 27B | B | Qualidade maior para a nuvem. |

Servir via **Ollama** (roda no Windows e expõe API compatível com OpenAI em `/v1`).

### 2.3 TTS (texto → voz PT-BR)

| # | Modelo | Nível | Observação |
|---|---|---|---|
| 1 | **Kokoro-82M** (Apache 2.0) | A | Vozes pt-BR `pf_dora`, `pm_alex`, `pm_santa`; muito leve. Kokoro-FastAPI expõe `/v1/audio/speech` compatível com OpenAI. |
| 2 | Piper `pt_BR-faber-medium` (MIT, 63 MB) | A | Roda em CPU; plano B ultraleve. |
| 3 | Qwen3-TTS 0.6B / 1.7B (Apache 2.0) | A/B | Português suportado, streaming. |
| 4 | Chatterbox Multilingual pt-br (0.5B) | A/B | Finetune pt-BR, clonagem de voz; toda saída leva marca d'água PerTh. |
| 5 | NVIDIA Magpie TTS Multilingual (~360M) | B | pt-BR na última versão, latência muito baixa; licença NVIDIA Open Model. |
| 6 | Paradee-8M pt-BR | A | Experimental (destilado do Kokoro). |

### 2.4 Moderação (substitui `omni-moderation-latest`)

- **Llama Guard 3 1B** via Ollama (`llama-guard3:1b`), classificando a entrada como hoje faz
  o `_gate()` em `server/app/pipeline/orchestrator.py:146-160`.

### 2.5 Combinações iniciais (nível A)

- **A1:** Cohere Nano + Gemma 4 E4B + Kokoro + Llama Guard 1B (deve caber com folga).
- **A2:** Cohere Nano + Qwen3.5-9B Q4 + Kokoro (moderação na CPU ou desligada no teste);
  medir se estoura a VRAM.

## 3. Firmware da ESP

**Nenhuma mudança é obrigatória.** A ESP não tem nada da OpenAI: manda um WAV 16 kHz mono por
turno e recebe PCM16 16 kHz pelo WebSocket `/esp32/voice`. O fluxo `POST /auth/device` → JWT →
`GET /devices/{id}/config` → WS é o mesmo para qualquer servidor.

- **LAN sem ngrok já funciona:** `parseServerUrl` (`robot_voice_assistant_v5/net.cpp:36-69`)
  aceita `http://192.168.x.y:8000`, e `connectWebSocket` (`net.cpp:392-396`) usa `ws://` sem
  TLS. Basta configurar a URL no portal de provisionamento (`provisioning.cpp:165-173`) ou em
  `BOOT_SERVER_URL` (`secrets.h`).
- **Mudança recomendada (pequena): descoberta por mDNS**, porque o IP do PC muda com o DHCP.
  - Servidor anuncia `_robotvoice._tcp` com a biblioteca Python `zeroconf` no startup
    (`server/app/main.py`).
  - Firmware: se a `serverUrl` for `auto` (ou um host `.local`), resolve com
    `MDNS.queryService("robotvoice", "tcp")` (`ESPmDNS`, já no core Arduino 3.x) antes do
    `parseServerUrl` (`robot_voice_assistant_v5.ino:98`) e guarda o último IP como fallback.
  - URLs `http(s)://...` explícitas continuam valendo: ngrok ou nuvem seguem como opção.
- **Conferir na placa:** se existe timeout em PROCESSING. O primeiro turno com modelo "frio"
  pode demorar mais; aquecer os modelos no startup do servidor resolve.
- **Fora de escopo:** uplink em streaming e barge-in (decisão de
  `2026-07-20-realtime-engine-design.md` continua valendo).

## 4. Servidor — roteiro de implementação

1. **Novo engine `local`** atrás do seam `VoiceEngine` (`server/app/pipeline/engine.py:29-52`):
   registrar em `get_engine` (`engine.py:95-109`) e em `VOICE_ENGINES` (`server/app/models.py:13`).
   `discrete` e `realtime` continuam existindo (OpenAI desligável por config).
2. **Reusar o orquestrador discreto** (`orchestrator.py`), transformando STT, LLM, TTS e
   moderação em provedores injetáveis em vez de chamadas fixas ao `AsyncOpenAI`:
   - LLM: o próprio `AsyncOpenAI` com `base_url=http://localhost:11434/v1` (Ollama).
   - STT: provedor `CohereNanoSTT` in-process (transformers, GPU), carregado uma vez no
     startup. vLLM fica para a nuvem (Linux).
   - TTS: provedor Kokoro in-process (ou Kokoro-FastAPI via `base_url`); saída 24 kHz já tratada
     por `StreamingResampler` (`pipeline/transcode.py`); reusar `_speak`, `_PCM_CHUNK_BYTES` e
     `SentenceAccumulator` (`pipeline/sentences.py`).
   - Moderação: adaptador Llama Guard que devolve o mesmo veredito de `moderation/policy.py`.
   - A assinatura `run_turn(client: AsyncOpenAI, ...)` passa a receber um container de
     provedores; o engine `local` não usa a OpenAI.
3. **Config por env** (`server/app/config.py:51-67`): `LOCAL_STT_MODEL`, `LOCAL_LLM_BASE_URL`,
   `LOCAL_LLM_MODEL`, `LOCAL_TTS_MODEL`, `LOCAL_TTS_VOICE`, `LOCAL_MODERATION_MODEL`.
   Trocar modelo = trocar env.
4. **PWA:** lista de vozes por engine (`pf_dora`/`pm_alex` no lugar de `marin`); `cost.py`
   registra custo zero para o engine local.
5. **Rodar na LAN:** uvicorn em `0.0.0.0:8000`, regra no Firewall do Windows, script `.bat`
   local sem ngrok (o `Iniciar Robot Server (ngrok).bat` continua como opção).

## 5. Verificação

- **Benchmark** (`server/scripts/bench_local.py`): ~20 WAVs reais gravados pela ESP (PT-BR,
  crianças e adultos). Para cada combinação: WER do STT, tempo até o primeiro token, tempo até o
  primeiro áudio, VRAM de pico (`nvidia-smi`) e nota de qualidade da voz (escuta).
  Meta: primeiro áudio < 1,5 s (hoje o Realtime faz ~1,5–2,1 s).
- **Testes:** o contrato de eventos em `server/tests/pipeline/` (`fakes.py`, `test_engine.py`,
  `test_orchestrator_*.py`) deve passar com o engine `local` usando provedores fake.
- **Placa:** ESP e PC no mesmo Wi-Fi, URL `http://<ip>:8000` (depois `auto` via mDNS), internet
  do PC desconectada: um turno completo de conversa tem que funcionar.

## 6. Fontes

- Cohere Transcribe 2.0 Nano: https://huggingface.co/CohereLabs/cohere-transcribe-2.0-nano ·
  https://cohere.com/blog/transcribe-2
- LLMs: https://localllm.in/blog/best-local-llms-8gb-vram-2025 ·
  https://vdf.ai/blog/best-local-llm-by-vram/ ·
  https://www.promptquorum.com/local-llms/best-local-llms-portuguese-language-2026 ·
  https://huggingface.co/blog/Polygl0t/tucano2
- TTS: https://huggingface.co/hexgrad/Kokoro-82M · https://huggingface.co/rhasspy/piper-voices ·
  https://github.com/QwenLM/Qwen3-TTS · https://huggingface.co/ResembleAI/chatterbox ·
  https://huggingface.co/blog/nvidia/magpie-tts-multilingual-voice-agents ·
  https://artrealmai.com/article/paradee-8m-ptbr-edge-tts
