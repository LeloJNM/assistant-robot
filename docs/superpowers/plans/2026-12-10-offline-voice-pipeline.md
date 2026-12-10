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
| **Parte atual** | PARTE 2 **concluída**, check de saída feito (aguardando merge do PR #2). Próxima: PARTE 3 |
| **Última task concluída** | T8 (health check e aquecimento no startup) |
| **Branch / PR** | PARTE 2: branch `feat/2.7-parte-2`, PR #2 (https://github.com/LeloJNM/assistant-robot/pull/2), aguardando merge do usuário. PARTE 1: PR #1 (mergeado na `main`). **Cada parte seguinte tem uma branch e um PR próprios** (ver Restrições globais). |
| **Último commit** | ver `git log --oneline -6` (commits `feat/refactor(2.7)`) |
| **Próximo passo** | T9 (PWA) |
| **Bloqueios do usuário** | Nenhum para começar a PARTE 2. Ver "Já disponível no PC" logo abaixo. |

### Já disponível no PC (levantado em 2026-12-10)

- **Ollama 0.40.3** rodando em `:11434`, com 4 modelos baixados:
  - `gemma4:e2b` (4,6 GB);
  - `qwen3.5:4b` (3,3 GB);
  - `qwen3:4b` (2,5 GB);
  - `llama-guard3:1b` (1,6 GB). Testado pelo `/v1/chat/completions`, respondeu `safe`.
- O default `LOCAL_LLM_MODEL=gemma4:e4b` **não está baixado**. Use `qwen3.5:4b` ou
  `gemma4:e2b` no `.env`, ou rode `ollama pull gemma4:e4b`.
- **Cache do Hugging Face** (`~/.cache/huggingface/hub`), de uma tentativa anterior:
  - `handy-computer/cohere-transcribe-2.0-nano-gguf`: `cohere-transcribe-2.0-nano-Q8_0.gguf`
    (504 MB). É **GGUF**, não os pesos transformers, então a T6 precisa de um backend GGUF
    (CrispASR ou similar) ou baixar `CohereLabs/cohere-transcribe-2.0-nano`;
  - `hexgrad/Kokoro-82M`: `kokoro-v1_0.pth` mais as vozes `pf_dora`, `pm_alex` e `pm_santa`
    (314 MB). Isso permite rodar o Kokoro **nativo**, com o pacote `kokoro` num venv 3.12, sem a
    imagem Docker;
  - `mobiuslabsgmbh/faster-whisper-large-v3-turbo` (1,6 GB): a linha de base do STT.
- Python 3.12 (`py -3.12`) instalado, mas **sem pacotes** (nenhum torch, kokoro ou
  faster-whisper). Não foi achado nenhum venv da tentativa anterior.
- Docker Desktop instalado, ainda **sem a imagem do Kokoro**. A GPU dentro do Docker não foi
  testada.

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
- Git: **uma branch e um PR por PARTE**.
  - No início: `git switch main && git pull && git switch -c feat/2.7-parte-N`.
  - No fim: push e `gh pr create` com o título `feat(2.7): PARTE N — <resumo>`, a lista de tasks
    e o resultado dos checks.
  - Registrar o link do PR em "Onde estamos".
  - **Não fazer merge**: isso fica com o usuário.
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

- [x] **T3. Container `Providers` + orquestrador**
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

- [x] **T4. Moderação com Llama Guard**
  - **Arquivo:** `server/app/moderation/policy.py`.
  - `LlamaGuardModerationPolicy(client, model)`:
    - o nível `off` e o texto vazio pulam a checagem;
    - chama `chat.completions` com `[{"role":"user","content":text}]`;
    - a resposta `safe` libera; `unsafe\nS1,S10` bloqueia com reason `S1,S10`;
    - se der erro, libera (fail-open, como a da OpenAI).
  - **Teste:** `tests/test_moderation_llama_guard.py`, cobrindo safe, unsafe, off e erro.
  - **Check:** pytest verde.

- [x] **T5. `LocalEngine` + config**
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

**Check-in com o usuário.** Resultado da PARTE 1: `pytest` com 175 passed (base: 149). 26 testes novos: resampler, etapas, Llama Guard, LocalEngine e PUT `local`.

---

# PARTE 2: serviços locais no PC

**Check de saída:** com Ollama, Kokoro e o sidecar no ar, um turno com
`server/scripts/ws_voice_test_client.py` usando o engine `local` responde em áudio.

- [x] **T6. Sidecar de STT** em `server/sidecars/stt/`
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
  - **Feito:** 11 testes do sidecar passando no `.venv-stt` (backend falso). A instalação do
    torch/transformers e a transcrição real ficam com o usuário (comandos no README do sidecar).

- [x] **T7. `docs/local-models-setup.md`**
  - `ollama pull` dos modelos: gemma4:e4b, qwen3.5:9b, qwen3:4b/8b, llama-guard3:1b.
  - `OLLAMA_KEEP_ALIVE`, para manter os modelos carregados.
  - Kokoro-FastAPI na GPU no Windows.
  - `curl` de conferência para cada serviço.

- [x] **T8. Health check e aquecimento no startup** (`main.py`)
  - Se o engine `local` estiver em uso, pingar os 3 serviços e logar claramente o que estiver
    fora do ar, sem derrubar o servidor.
  - Aquecer em background: 1 token do LLM e 1 frase curta no TTS.

**Check-in com o usuário.** Resultado da PARTE 2 (código): `pytest` do servidor com 186 passed
(base: 175; 11 testes novos: health check, aquecimento e retry dos clientes locais) e 14 testes do
sidecar no `.venv-stt`.
Smoke real: com o Ollama no ar, o boot apontou `ollama pull gemma4:e4b` e, com `qwen3.5:4b`,
aqueceu o LLM em 7,5 s. **Check de saída (2026-12-10): passou.** Sidecar (Cohere Nano, fp16), Kokoro (Docker GPU) e
Ollama (`qwen3.5:4b` + `llama-guard3:1b`) no ar; turnos `local` com `ws_voice_test_client.py`
transcreveram certo ("Quanto é sete vezes oito?") e responderam em áudio. Primeiro áudio: 2,62 s
no 1º turno após o boot e 2,19 s com tudo quente (STT 0,25 s, TTS 0,2 s por frase). Ainda acima da
meta de 1,5 s da PARTE 6: o gargalo é o 1º token do LLM (1,1 a 1,7 s).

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
- 2026-12-10 (T2): os parâmetros novos são keyword-only (`model=`, `language=`, `extra_body=`,
  `src_rate=`). `None` mantém o default de `settings`, então o caminho da OpenAI não mudou.
- 2026-12-10 (T3): `_speak` recebe `Providers`. O `realtime.py` usa
  `Providers.openai(client)` para falar a recusa de moderação.
- 2026-12-10 (T4): o teste ficou em `tests/test_moderation_llama_guard.py`, porque não existe a
  pasta `tests/moderation/`. A resposta do Llama Guard é interpretada de forma tolerante:
  maiúsculas e espaços são aceitos, e uma resposta vazia ou estranha libera (fail-open com log).
- 2026-12-10 (T5): o `LocalEngine` constrói os clientes **na primeira vez que é usado**.
  Construir 3 `AsyncOpenAI` custa ~1 s por causa do contexto SSL do httpx, e isso deixava cada
  boot (e cada `TestClient`) 1 s mais lento: a suíte foi de 21 s para 58 s.
- 2026-12-10 (T5): uma voz é tratada como "do Kokoro" pelo padrão `^[a-z][fm]_nome$` (`pf_dora`,
  `pm_alex`...). Qualquer outra (ex.: `marin`) cai em `LOCAL_TTS_VOICE`.
- 2026-12-10 (T5): `LOCAL_LLM_EXTRA_BODY` (JSON) repassa opções ao Ollama, por exemplo para
  desligar o "thinking" do Qwen3. Vale confirmar na PARTE 2 qual campo o Ollama aceita.
- 2026-12-10 (T6): o sidecar tem **dois requirements**: `requirements.txt` (leve: FastAPI,
  numpy, pytest; é o que os testes usam) e `requirements-gpu.txt` (transformers da `main`,
  accelerate, faster-whisper). O torch CUDA vem do índice do PyTorch (`cu126`). Os testes rodam de
  `server/sidecars/stt/` com `.venv-stt/Scripts/python.exe -m pytest -q` e não entram na suíte
  do servidor.
- 2026-12-10 (T6): o backend `cohere-*` usa os pesos do **transformers** (model card), não o
  GGUF do cache: CrispASR não tem pacote Python e o transformers cobre nano e 2B com o mesmo
  código. Custo: ~1 GB de download na primeira subida.
- 2026-12-10 (T6): dtype padrão `float16` (env `STT_DTYPE`), não o bf16 dos pesos: a RTX 2070 é
  Turing e não tem bf16 nativo.
- 2026-12-10 (T6): o campo `model` do pedido é aceito e ignorado; o sidecar serve o backend
  carregado no boot. As inferências passam por um lock (uma por vez na GPU).
- 2026-12-10 (T7): **resolve a pendência da T5 sobre o thinking.** Testado no Ollama 0.40.3 pelo
  `/v1/chat/completions`: `qwen3.5:4b` com `LOCAL_LLM_EXTRA_BODY={"reasoning_effort":"none"}`
  responde direto; `gemma4:e2b` não pensa nem sem ele; no `qwen3:4b`, `reasoning_effort:"none"`
  joga o raciocínio no `content` (seria falado) e `think:false`/`/no_think` são ignorados. O doc
  recomenda `qwen3.5:*` para a família Qwen.
- 2026-12-10 (T7): Kokoro pela imagem Docker GPU como opção principal (já traz o espeak-ng), e o
  `start-gpu.ps1` nativo como alternativa.
- 2026-12-10 (T8): "engine local em uso" = `VOICE_ENGINE=local` no `.env` **ou** algum device com
  `voice_engine="local"` no store, lido no boot. Um device que troca para `local` depois do boot
  não dispara o check (o 1º turno dele paga o aquecimento).
- 2026-12-10 (T8): o check do Ollama vai além do ping: confere em `/v1/models` se o modelo do LLM
  e o da moderação estão baixados e loga o `ollama pull` que falta. STT e TTS: `GET /health` na
  raiz do `base_url`. Timeout de 2 s por serviço; tudo roda numa task cancelada no shutdown.
- 2026-12-10 (T8): o aquecimento usa `stream_reply`/`stream_pcm16k` (o mesmo caminho do turno,
  com `extra_body` e taxa do TTS) e só roda para o serviço que respondeu ao health check.
- 2026-12-10 (revisão da PARTE 2): os clientes `AsyncOpenAI` do engine local agora usam
  `max_retries=0`. Antes, um erro do sidecar (500) fazia o SDK repetir o pedido 2x, rodando 3
  inferências na GPU antes do `error`. O sidecar devolve `{"text": ""}` para áudio com menos de
  100 ms, o `STT_DTYPE` é validado (`float32` por padrão na CPU) e os comandos de conferência do
  doc passaram a usar `Invoke-RestMethod` (o `curl.exe -d "{\"...\"}"` quebra o JSON no
  PowerShell).
- 2026-12-10 (check de saída da PARTE 2): três correções saíram da execução real:
  - o transformers da `main` liga os "hub kernels" por padrão e baixa `liger-kernels` do Hub no
    boot, que exige `triton` (inexistente no Windows): o sidecar caía. O `CohereBackend` passa
    `use_kernels=False` (também mantém o boot offline);
  - no Windows, o `httpx` com `localhost` leva ~2 s para conectar (tenta `::1` antes do IPv4).
    Os defaults `LOCAL_*_BASE_URL` passaram a `127.0.0.1`. STT por turno: 1,35 s → 0,25 s;
  - o Llama Guard é aquecido no boot junto com o LLM. Sem isso, o 1º turno pagava +5 s
    (primeiro áudio: 7,2 s → 2,6 s).
- 2026-12-10 (check de saída): **RAM do sistema é o recurso apertado, não a VRAM.** A VM do WSL
  do Docker (Kokoro) ocupou 5,8 GB de 16 GB, e numa tentativa o Ollama falhou ao carregar o
  `qwen3.5:4b` por falta de RAM fixada (passou na 2ª). A VRAM ficou em ~6 GB de 8 GB. Opções:
  limitar o WSL no `.wslconfig` ou rodar o Kokoro nativo (`start-gpu.ps1`).
- 2026-12-10 (check de saída): o `qwen3.5:4b` responde com emojis e markdown (`**56**`), que vão
  para o TTS. Fica para a persona/sanitização do texto antes do TTS (fora da PARTE 2).
- 2026-12-11: **Kokoro saiu do Docker no PC** (decisão do usuário): Kokoro-FastAPI nativo, venv
  próprio em `~/Kokoro-FastAPI` (Python 3.12, torch 2.8.0+cu126), mesma API na `:8880`. Frase em
  ~0,2 s; a RAM livre foi de 0,4 para 3,5 GB. O Docker continua sendo o caminho para a nuvem (imagem
  baixada, container `kokoro` parado sem restart). Obs.: o Docker também roda containers de outro
  projeto, que seguem ocupando RAM na VM do WSL.
