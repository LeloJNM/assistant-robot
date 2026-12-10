# Versão offline do robô (item 2.7): plano de execução e acompanhamento

> **Para agentes:** use superpowers:executing-plans. Execute **só a próxima PARTE pendente**
> (veja "Onde estamos"). Ao terminar cada task:
> 1. rode o check da task;
> 2. marque o checkbox;
> 3. atualize "Onde estamos";
> 4. faça o commit.
>
> No fim da parte, pare e mostre ao usuário o resultado dos checks.

**Spec:** `docs/superpowers/specs/2026-12-09-offline-voice-pipeline-design.md`

**Objetivo:** um engine de voz `local` em que nenhuma IA de terceiros é chamada. Os modelos rodam
no PC (RTX 2070, 8 GB) e a ESP fala com o servidor pela LAN, sem ngrok. `discrete` e `realtime`
continuam existindo.

**Arquitetura (decidida em 2026-12-10):** os modelos rodam como **serviços separados** no PC e
falam o formato HTTP "estilo OpenAI" (`/v1/...`) em `localhost`.

| Serviço | Porta | Usado para |
|---|---|---|
| Ollama | `:11434/v1` | LLM e moderação (Llama Guard) |
| Kokoro-FastAPI | `:8880/v1` | TTS (`/v1/audio/speech`) |
| Sidecar próprio `server/sidecars/stt/` | `:8001/v1` | STT com Cohere Transcribe 2.0 Nano (`/v1/audio/transcriptions`), venv próprio em Python 3.12 |

O servidor do robô (Python 3.14) continua leve e reaproveita `stt.py`, `llm.py` e `tts.py`
trocando só `base_url` e o nome do modelo. Isso substitui o "STT/TTS in-process" da §4 do spec.

---

## Onde estamos

| | |
|---|---|
| **Parte atual** | PARTE 1 (em andamento) |
| **Última task concluída** | T2 (etapas com modelo explícito) |
| **Último commit** | `9a27f69` (o commit da última task é o seguinte a este) |
| **Próximo passo** | T3 |
| **Bloqueios do usuário** | nenhum na PARTE 1 |

### Prompt para continuar numa sessão nova

```
Continue a implementação da versão offline (item 2.7).
Leia docs/superpowers/plans/2026-12-10-offline-voice-pipeline.md, veja o bloco
"Onde estamos" e execute SÓ a próxima PARTE pendente (use superpowers:executing-plans).
Ao terminar cada task: rode o check dela, marque o checkbox, atualize "Onde estamos"
e faça commit. No fim da parte, pare e me mostre o resultado dos checks.
```

Fluxo:
1. Abrir `claude` na pasta `assistant-robot`.
2. Colar o prompt acima.
3. Revisar o resumo e os commits.
4. Abrir uma sessão nova (`/clear`) para a parte seguinte.

---

## Restrições globais

- Os testes rodam de `server/`: `.venv/Scripts/python.exe -m pytest -q`. **Tudo verde em toda
  task.** A base antes do início era 149 passed.
- Os testes usam `asyncio.run(...)`, sem pytest-asyncio. Dublês ficam em
  `server/tests/pipeline/fakes.py`.
- TDD: escrever o teste que falha, implementar, ver passar.
- Um commit por task (Conventional Commits, PT-BR), com o trailer
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Firmware: `arduino-cli compile --clean --fqbn esp32:esp32:esp32s3:PSRAM=opi,PartitionScheme=huge_app,CDCOnBoot=cdc robot_voice_assistant_v5`.
- **Nunca** executar comandos de admin (firewall, instalação de serviços). Documentar o comando
  para o usuário rodar.

---

# PARTE 1: engine `local` com provedores injetáveis (só código, sem GPU)

**Check de saída da parte:** pytest verde, com testes novos para resampler, Llama Guard e
LocalEngine. `get_engine("local")` funciona, e o contrato de eventos do engine `local` é idêntico
ao do `discrete`.

- [x] **T1. `StreamingResampler` com taxas parametrizáveis**
  - **Arquivo:** `server/app/pipeline/transcode.py`.
  - `StreamingResampler(src_rate=None, dst_rate=None)`. Os padrões são `settings.tts_sample_rate`
    e `settings.output_sample_rate`.
  - O filtro é calculado por par de taxas, com cache.
  - Os testes atuais não mudam.
  - **Teste:** `tests/pipeline/test_transcode.py`, caso 22050 → 16000 (Piper): proporção de
    amostras e chunked igual ao single.
  - **Check:** pytest verde.

- [x] **T2. Funções de etapa com modelo explícito**
  - **Arquivos:** `stt.py`, `llm.py`, `tts.py`.
  - `transcribe(..., model=None, language=None)`.
  - `stream_reply(..., model=None, extra_body=None)`.
  - `stream_pcm16k(..., model=None, src_rate=None)`.
  - Quando o parâmetro vem `None`, vale o valor de `settings`, como hoje.
  - **Teste:** os fakes registram os kwargs, e um teste confere que o modelo passado chega à
    chamada.
  - **Check:** pytest verde.

- [ ] **T3. Container `Providers` + orquestrador**
  - **Novo arquivo:** `server/app/pipeline/providers.py`, com a dataclass `Providers`:
    - `stt_client`, `stt_model`, `stt_language`;
    - `llm_client`, `llm_model`, `llm_extra_body`;
    - `tts_client`, `tts_model`, `tts_rate`;
    - `resolve_voice(voice) -> str`;
    - `log_costs: bool`.
  - `Providers.openai(client)` reproduz o comportamento atual.
  - `run_pipeline(providers, ...)`: `_speak` e `_log_costs` usam o container.
  - Com `log_costs=False`, o log registra "custo zero (engine local)".
  - `DiscretePipelineEngine` monta `Providers.openai(client)`.
  - **A assinatura de `VoiceEngine.run_turn` não muda.**
  - **Check:** os testes atuais de orquestrador e engine passam sem alteração.

- [ ] **T4. Moderação com Llama Guard**
  - **Arquivo:** `server/app/moderation/policy.py`.
  - `LlamaGuardModerationPolicy(client, model)`:
    - o nível `off` e o texto vazio pulam a checagem;
    - chama `chat.completions` com `[{"role":"user","content":text}]`;
    - a resposta `safe` libera; `unsafe\nS1,S10` bloqueia com reason `S1,S10`;
    - se der erro, libera (fail-open, como a da OpenAI).
  - **Teste:** `tests/moderation/test_llama_guard.py`, cobrindo safe, unsafe, off e erro.
  - **Check:** pytest verde.

- [ ] **T5. `LocalEngine` + config**
  - **Config:** novos campos `local_*` em `config.py` e `.env.example`:
    - STT: `local_stt_base_url`, `local_stt_model`, `local_stt_language`;
    - LLM: `local_llm_base_url`, `local_llm_model`;
    - TTS: `local_tts_base_url`, `local_tts_model`, `local_tts_voice`, `local_tts_sample_rate`;
    - moderação: `local_moderation_model`.
  - **`LocalEngine`** em `engine.py`:
    - recebe `providers` e `moderation` injetáveis; o padrão é montar a partir de `settings`
      com `AsyncOpenAI(base_url=..., api_key="local")`;
    - **ignora** o `client` e a `moderation` da OpenAI que chegam em `run_turn`;
    - mapeia uma voz que não seja Kokoro para `local_tts_voice`.
  - **Registro:** `get_engine("local")` e `VOICE_ENGINES` em `models.py`.
  - **Teste:** `tests/pipeline/test_engine_local.py`:
    - `get_engine("local")` é um `VoiceEngine`;
    - o turno completo com `FakeClient` injetado tem a mesma sequência de eventos do discreto;
    - o client OpenAI recebido **não é tocado**;
    - a voz `marin` vira `pf_dora`;
    - o PUT de config aceita `voice_engine="local"`.
  - **Check:** pytest verde.

**Check-in com o usuário.**

---

# PARTE 2: serviços locais no PC

**Check de saída:** com Ollama, Kokoro e o sidecar no ar, um turno com
`server/scripts/ws_voice_test_client.py` usando o engine `local` responde em áudio.

- [ ] **T6. Sidecar de STT** em `server/sidecars/stt/`
  - **Arquivos:** `app.py` (FastAPI), `requirements.txt`, `README.md`. O venv `.venv-stt` usa
    Python 3.12 com torch CUDA.
  - **Endpoint:** `POST /v1/audio/transcriptions` (multipart `file`, `model`, `language`), que
    devolve `{"text": ...}`. `GET /health` serve de checagem.
  - **Backends** (env `STT_BACKEND`):
    - `cohere-nano` (ler o model card `CohereLabs/cohere-transcribe-2.0-nano` antes de
      escrever);
    - `cohere-2b`;
    - `faster-whisper` (`large-v3-turbo`).
  - O modelo carrega uma vez no startup e é aquecido com 1 s de silêncio.
  - **Teste:** pytest do sidecar com o backend mockado.
  - **Check do usuário:** transcrever um WAV de `server/scripts/output/`.

- [ ] **T7. `docs/local-models-setup.md`**
  - `ollama pull` dos modelos: gemma4:e4b, qwen3.5:9b, qwen3:4b/8b, llama-guard3:1b.
  - `OLLAMA_KEEP_ALIVE`, para manter os modelos carregados.
  - Kokoro-FastAPI na GPU no Windows.
  - `curl` de conferência para cada serviço.

- [ ] **T8. Health check e aquecimento no startup** (`main.py`)
  - Se o engine `local` estiver em uso, pingar os 3 serviços e logar claramente o que estiver
    fora do ar, sem derrubar o servidor.
  - Aquecer em background: 1 token do LLM e 1 frase curta no TTS.

**Check-in com o usuário.**

---

# PARTE 3: PWA e LAN

- [ ] **T9. PWA**
  - Opção `local` no select `voice-engine`.
  - Vozes por engine: para `local`, `pf_dora`, `pm_alex` e `pm_santa`.
  - O hint de vozes muda conforme o engine.
  - Seguir ui-consistency (adjusting → implementing → verifying).
- [ ] **T10. `Iniciar Robot Server (LAN).bat`**
  - Sobe o sidecar de STT, confere se o Ollama e o Kokoro estão no ar e sobe o uvicorn em
    `0.0.0.0:8000`.
  - Imprime o IP da LAN.
  - O comando `netsh` do firewall vai documentado para o usuário rodar como admin.

**Check-in com o usuário.**

---

# PARTE 4: benchmark

- [ ] **T11. `server/scripts/bench_local.py`**
  - **Entrada:** pasta com WAVs e um `.txt` de referência por WAV.
  - **Métricas:**
    - WER (`jiwer`);
    - tempo do STT;
    - tempo até o primeiro token;
    - tempo até o primeiro áudio;
    - pico de VRAM (`nvidia-smi`).
  - **Saída:** CSV, mais os WAVs de resposta para a nota de qualidade da voz.
  - **Depende do usuário:** ~20 WAVs reais gravados pela ESP e a rodada das combinações A1/A2
    (spec §2.5).

---

# PARTE 5: mDNS (opcional, recomendado)

- [ ] **T12. Descoberta do servidor por mDNS**
  - **Servidor:** anunciar `_robotvoice._tcp` com `zeroconf` (env `MDNS_ENABLED`).
  - **Firmware:**
    - com `serverUrl == "auto"` ou host `.local`, resolver com
      `MDNS.queryService("robotvoice","tcp")` antes de `parseServerUrl`
      (`robot_voice_assistant_v5.ino:98`);
    - guardar o último IP no NVS como fallback;
    - mostrar a dica no portal (`provisioning.cpp:117-121`).
  - **Check:** o firmware compila com `arduino-cli`.
  - **Risco registrado:** não existe timeout em PROCESSING no firmware (`net.cpp:295-321`).

---

# PARTE 6: verificação final

- [ ] pytest verde.
- [ ] **Placa (usuário):** ESP e PC no mesmo Wi-Fi, URL `http://<ip>:8000` (depois `auto`),
  internet do PC desligada: um turno completo funciona. Meta: primeiro áudio em menos de 1,5 s.
- [ ] Atualizar o item 2.7 do `IMPLEMENTATION_CHECKLIST.md` no estilo do 1.8 e marcar este doc
  como concluído.

---

## Decisões tomadas na execução

- 2026-12-10: serviços separados em vez de in-process. O torch e o kokoro podem não ter suporte ao
  Python 3.14 do venv, os serviços separados reaproveitam `stt.py`, `llm.py` e `tts.py`, e cada
  modelo pode ir sozinho para a nuvem.
- 2026-12-10: a assinatura de `VoiceEngine.run_turn` foi mantida. O `LocalEngine` ignora o client
  e a moderação da OpenAI recebidos. Assim `ws/voice.py` e `realtime.py` não mudam.
- 2026-12-10 (T1): o `StreamingResampler` virou **polifásico direto**: só calcula as amostras que
  sobrevivem à decimação, com o mesmo filtro Kaiser. O caminho antigo (`lfilter` sobre o sinal
  sobreamostrado) não serve para 22.05k→16k (up=320/down=441). A saída 24k→16k ficou
  **idêntica byte a byte** à anterior (conferido com chunks de 14400 e 1000). Velocidade: 5 s de
  áudio a 22.05k em ~26 ms.
