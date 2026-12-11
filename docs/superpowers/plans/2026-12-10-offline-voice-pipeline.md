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
| **Parte atual** | PARTE 6 **concluída** (painel de serviços no navegador), branch `feat/2.7-parte-6`, aguardando merge do usuário. PARTES 1–5 mergeadas (até o PR #8). Depois: a PARTE 7 (verificação final, com a placa). Bench futuro com LLMs de até 16 GB: ver o fim da PARTE 4 |
| **Última task concluída** | T20 (documentação do painel) |
| **Branch / PR** | PARTE 6: branch `feat/2.7-parte-6`, PR #9 (https://github.com/LeloJNM/assistant-robot/pull/9), aguardando merge do usuário. PARTE 5: PR #8 (mergeado). PARTE 4: PR #4 (mergeado). PARTE 3: PR #3 (mergeado). PARTE 2: PR #2 (mergeado). PARTE 1: PR #1 (mergeado na `main`). **Cada parte seguinte tem uma branch e um PR próprios** (ver Restrições globais). |
| **Último commit** | ver `git log --oneline -6` (commits `feat/refactor(2.7)`) |
| **Próximo passo** | PARTE 7 (verificação final, com a placa) |
| **Bloqueios do usuário** | Nenhum. Ver "Já disponível no PC" logo abaixo. |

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
meta de 1,5 s da PARTE 7: o gargalo é o 1º token do LLM (1,1 a 1,7 s).

---

# PARTE 3: PWA e LAN

- [x] **T9. PWA**
  - Opção `local` no select `voice-engine`.
  - Vozes por engine: para `local`, `pf_dora`, `pm_alex` e `pm_santa`.
  - O hint de vozes muda conforme o engine.
  - Seguir ui-consistency (adjusting → implementing → verifying).
  - **Feito:** pytest 189 passed. Smoke no Edge headless (servidor numa porta de teste, store
    temporário): trocar o engine troca a lista, o hint e o placeholder; salvar com `local` +
    `pm_alex` grava e volta igual depois do reload; nenhum erro de JS. ui-consistency: o checker
    calibrado achou a diferença plantada, e o check da página real não achou diferenças.
- [x] **T10. `Iniciar Robot Server (LAN).bat`**
  - Sobe o sidecar de STT, confere se o Ollama e o Kokoro estão no ar e sobe o uvicorn em
    `0.0.0.0:8000`.
  - Imprime o IP da LAN.
  - O comando `netsh` do firewall vai documentado para o usuário rodar como admin.
  - **Feito:** rodado de verdade com os três serviços fora do ar, exceto o Ollama. Subiu o STT e o
    Kokoro, esperou os dois responderem e subiu o servidor. O boot listou o engine local, e
    `http://192.168.0.3:8000/health` e `/app` responderam 200 pelo IP da LAN (do próprio PC; de
    outro aparelho depende da regra de firewall). Seção "Rodar na LAN" em
    `docs/local-models-setup.md`. pytest 189 passed.

**Check-in com o usuário.** Resultado da PARTE 3: pytest do servidor com 189 passed. Não há teste
novo de servidor, porque a parte só mexe em PWA e `.bat`.
- **PWA:** smoke no Edge headless; check ui-consistency calibrado (plant detectado) e sem diferenças.
- **`.bat`:** rodado de verdade. Subiu STT e Kokoro, esperou os dois e subiu o servidor, que
  respondeu 200 em `http://192.168.0.3:8000/health` e `/app`.
- **Revisão final (subagente):** 0 Critical, 3 Important, todos corrigidos:
  - trocar entre discrete e realtime apagava uma voz custom da OpenAI;
  - o `.bat` era versionado com LF (agora há o `.gitattributes`);
  - faltava o aviso da regra de bloqueio do `python.exe` no firewall.
- **Firewall e LAN (usuário, 2026-12-11):**
  - a regra `netsh` foi criada como admin;
  - a Ethernet passou de Pública para **Privada** (sem isso a regra não valia);
  - o painel `http://192.168.0.3:8000/app` abriu **no celular** pela rede local.
- **Falta:** um turno real da ESP pela LAN, que fica para a PARTE 7.

---

# PARTE 4: benchmark PC × Kaggle

**Design:** `docs/superpowers/specs/2026-12-11-benchmark-pc-vs-kaggle-design.md` (aprovado em
2026-12-11, opção B). Ele **substitui** a antiga T11 e a seção §2.5 do spec onde os dois divergirem.

**Check de saída:** `bench_local.py` roda no PC com A0/A1/A2 sobre os WAVs reais e no Kaggle com
A0/A1/A2/K1/K2. O `bench_report.py` junta os dois CSVs numa tabela por combinação × máquina.

**Interfaces da parte** (todas em `server/scripts/bench_local.py`, a menos que dito o contrário):
- `Sample(name: str, wav: bytes, reference: str | None)`; `load_samples(folder: Path) -> list[Sample]`
  lê `*.wav` em ordem de nome; `NN.txt` ao lado vira `reference`, e sem ele fica `None`.
- `Combo(id, stt_backend, llm_model, llm_extra_body: dict, moderation_model: str | None,
  tts_voice, machines: list[str])`; `load_combos(path: Path) -> list[Combo]`.
- `TurnResult(combo, sample, machine, gpu, warmup: bool, transcript, wer: float | None,
  stt_s, first_token_s, first_audio_s, total_s, reply_pcm_bytes, error: str | None)`.
- `wer(reference: str, hypothesis: str) -> float`: minúsculas, sem pontuação, `jiwer`.
- `async measure_turn(providers, moderation, sample, config) -> TurnResult`: os tempos são
  segundos desde o envio do WAV até, respectivamente, o evento `transcription`, o 1º `token`, o
  1º `pcm` e o fim do `run_pipeline`.
- Colunas do CSV = campos de `TurnResult`, nessa ordem, mais `vram_peak_mib` por combinação.

- [x] **T11. Gravar os WAVs da ESP**
  - **Arquivo:** `server/app/ws/voice.py`, com a config nova `bench_record_dir: str = ""` em
    `config.py` e `.env.example` (`BENCH_RECORD_DIR`).
  - Com a pasta definida, cada WAV recebido é salvo como `<device_id>_<AAAAMMDD-HHMMSS>.wav` antes
    do turno. Vazio (o padrão) não grava nada.
  - **Teste:** `tests/test_ws_bench_record.py`, que confere que com a pasta definida o arquivo
    aparece com os bytes recebidos, e sem ela nada é gravado.
  - **Check:** pytest verde.
  - **Usuário:** gravar ~20 falas (crianças e adultos) e escrever o `.txt` de cada uma.
  - **Feito:** 3 testes novos (grava os bytes, não sobrescreve no mesmo segundo, vazio não grava).
    Dois turnos no mesmo segundo ganham o sufixo `-1`, `-2`...; uma falha de disco só vira log.

- [x] **T12. Núcleo do `bench_local.py`**
  - **Arquivos:** `server/scripts/bench_local.py`, `server/scripts/bench_combos.json` (as
    combinações A0, A1, A2, K1 e K2 do design) e `jiwer` no `requirements.txt`.
  - Implementa `load_samples`, `load_combos`, `wer` e `measure_turn` das Interfaces.
    `measure_turn` usa `run_pipeline` com a `DeviceConfig` padrão.
  - Com `moderation_model = None`, usa a `NoOpModerationPolicy`. Senão, usa
    `LlamaGuardModerationPolicy`.
  - **Teste:** `tests/test_bench_local.py`:
    - `wer("Olá, robô!", "olá robô") == 0.0`;
    - um WAV sem `.txt` dá `reference None` e `wer None`;
    - com `FakeClient(stt_delay=0.05, llm_first_delay=0.05)`: `stt_s >= 0.05` e
      `stt_s <= first_token_s <= first_audio_s <= total_s`;
    - um turno com o `FakeClient` cujo STT levanta vira `TurnResult` com `error` preenchido, sem
      exceção;
    - `load_combos` lê o `bench_combos.json` real e acha os 5 ids.
  - **Check:** pytest verde.
  - **Feito:** 8 testes novos. `measure_turn` recebe a `DeviceConfig` e, por keyword, `combo`,
    `machine`, `gpu`, `warmup` e `pcm_sink` (onde o PCM da resposta é acumulado para a T13). O
    script põe `server/` no `sys.path` e importa `app.*`, para rodar tanto da raiz quanto de
    `server/`. **K2 = `qwen3.5:27b`**: o Ollama tem as tags 4b, 9b, 27b e 35b (não há 14b); o
    27b em Q4 passa um pouco de 16 GB (ver T15).

- [x] **T13. CLI do benchmark: máquinas, troca de modelo e VRAM**
  - **Arquivo:** `server/scripts/bench_local.py` (`main()`). Uso:
    `python -m server.scripts.bench_local --wavs DIR --machine pc|kaggle --out DIR [--combos ARQ]`.
  - Roda só as combinações cuja `machines` contém `--machine` e cujo `stt_backend` é o que o
    sidecar serve agora (`GET /health` → `backend`). As outras são puladas com log. Para comparar
    Nano e 2B, o sidecar é reiniciado com outro `STT_BACKEND` e o script é rodado de novo.
  - Entre combinações, descarrega os modelos da anterior no Ollama (`POST /api/generate` com
    `{"model": m, "keep_alive": 0}` na raiz do `LOCAL_LLM_BASE_URL`).
  - O 1º WAV de cada combinação é rodado com `warmup=True`.
  - Grava `results.csv` (em modo append, para juntar as rodadas Nano e 2B) e
    `replies/<combo>/<sample>.wav`.
  - **VRAM:** `VramSampler` faz uma thread com `nvidia-smi --query-gpu=memory.used
    --format=csv,noheader,nounits` a cada 0,5 s e guarda o pico da **soma** das GPUs.
    `parse_nvidia_smi(text) -> int`.
  - **Teste** (mesmo arquivo de teste):
    - `parse_nvidia_smi("3180\n512\n") == 3692`;
    - o filtro de combinações por máquina e backend (`select_combos(combos, machine, backend)`);
    - o descarregamento manda `keep_alive: 0` para cada modelo da combinação anterior
      (`httpx.MockTransport`);
    - um modelo que não existe no Ollama (404) vira linhas com `error`, e a combinação seguinte
      roda.
  - **Check:** pytest verde. **Usuário + eu:** rodar no PC com A0 nos WAVs que existirem.
  - **Feito:** 6 testes novos (14 no arquivo). Os modelos de cada combinação são descarregados
    **depois** dela, o que cobre "entre combinações" e também o fim. A VRAM é o pico por combinação.
  - **Rodada real no PC (2026-12-11), A0, smoke:** 4 WAVs de `server/scripts/output/` (o
    `input.wav` e 3 respostas antigas do robô, sem `.txt`, portanto sem WER), RTX 2070, STT
    `cohere-nano`. Aquecimento: 1º áudio em 11,7 s. Depois: 1º áudio em 1,34 / 3,00 / 3,30 s e STT
    em 0,83 a 1,43 s. Pico de VRAM: 7792 MiB (de 8192). O CSV e os `replies/` saíram certos. A rodada
    para valer espera as ~20 falas gravadas com a T11.

- [x] **T14. `bench_report.py`**
  - **Arquivo:** `server/scripts/bench_report.py`.
    `python -m server.scripts.bench_report results-pc.csv results-kaggle.csv > report.md`.
  - Uma linha por (combinação, máquina), sem as linhas `warmup` nem as com `error`. Colunas:
    - n;
    - WER médio;
    - mediana e p90 de `stt_s`, `first_token_s`, `first_audio_s` e `total_s`;
    - pico de VRAM;
    - número de erros.
  - **Teste:** `tests/test_bench_report.py`, com dois CSVs sintéticos:
    - a mediana de `[1, 2, 3, 10]` dá `2.5`;
    - as linhas `warmup` e as com erro ficam fora das médias, mas os erros são contados.
  - **Check:** pytest verde.
  - **Feito:** 3 testes novos. O p90 usa interpolação linear (o mesmo do `numpy.percentile`). O pico
    de VRAM é o maior valor do grupo. O relatório sobre o CSV real da A0 saiu certo (n=3, 1º áudio
    mediano em 3,00 s).

- [x] **T15. Notebook do Kaggle**
  - **Arquivos:** `server/scripts/kaggle/setup.sh`, `server/scripts/kaggle/bench_kaggle.ipynb` e
    `server/scripts/kaggle/README.md` (passo a passo: telefone verificado, Dataset privado com os
    WAVs, acelerador "GPU T4 x2", internet ligada).
  - O `setup.sh` (Linux do Kaggle):
    - instala o Ollama (`install.sh` oficial) e o `espeak-ng` (apt);
    - instala o Kokoro-FastAPI (clone + `pip install -e ".[gpu]"`) e o sidecar
      (`requirements.txt` + `requirements-gpu.txt`);
    - sobe o Ollama na GPU 0 e o STT e o Kokoro na GPU 1 (`CUDA_VISIBLE_DEVICES`), todos em
      `127.0.0.1`;
    - faz `ollama pull` dos modelos do `bench_combos.json` para `kaggle`;
    - **falha alto** (`set -euo pipefail` e uma mensagem clara) sem GPU ou sem internet.
  - O notebook clona o repo, roda o `setup.sh`, roda o bench com `cohere-nano`, reinicia o
    sidecar com `cohere-2b`, roda de novo e deixa o `results.csv` e os `replies/` em
    `/kaggle/working`.
  - **Check:** `bash -n setup.sh` e o notebook carrega como JSON válido (`nbformat`).
    **Usuário:** rodar no Kaggle e baixar o CSV.
  - **Feito:** `bash -n setup.sh` OK; o notebook (12 células) passa no `nbformat.validate`
    (nbformat 5.11.1, num venv descartável, fora do projeto). O `setup.sh` usa o `uv` para criar um
    venv por serviço (servidor em 3.14, STT e Kokoro em 3.12) e `setsid nohup` para os serviços
    sobreviverem ao fim da célula. `restart-stt <backend>` troca o STT. O `.gitattributes` força
    LF nos `*.sh`. O notebook lê o `HF_TOKEN` dos Secrets, se existir. **Não rodado no Kaggle**
    (depende da conta do usuário).

**Review Focus da parte** (o que os testes não pegam):
1. Um WAV que não está em 16 kHz mono 16-bit (gravado fora da ESP): o sidecar converte, mas a taxa
   do WAV entra no tempo do STT. O README do bench pede WAVs da ESP.
2. No Kaggle, a primeira subida baixa vários GB: o tempo de setup não pode entrar nas medições.
3. O `qwen3.5` sem `reasoning_effort: "none"` mudaria os tempos de forma silenciosa: o JSON de
   combinações precisa levá-lo em todo Qwen3.5.
4. Um serviço que cai no meio da rodada: as linhas devem sair com `error` e a rodada não deve parar.
5. GPUs diferentes nos dois lados: a coluna `gpu` (nome do `nvidia-smi`) deixa isso visível no
   relatório.

**Check-in com o usuário.** Resultado da PARTE 4: `pytest` do servidor com 213 passed (base: 189; 24
testes novos: gravação dos WAVs, núcleo e CLI do bench, relatório e as falhas silenciosas da revisão).
- **T15:** `bash -n setup.sh` OK; o notebook passa no `nbformat.validate`.
- **Rodada real A0 no PC (smoke):** 4 WAVs; 1º áudio em 1,34 / 3,00 / 3,30 s depois do aquecimento;
  pico de VRAM de 7792 MiB.
- **Revisão final (subagente):** 0 Critical e 1 Important. Reclassifiquei 3 Minor como Important.
  Os 4 foram corrigidos:
  - uma falha do TTS, uma transcrição vazia ou um modelo ausente no Ollama (o Llama Guard é
    fail-open) entravam no relatório como linhas sem erro;
  - o `restart-stt` podia aceitar o `/health` do sidecar antigo;
  - o `!` do notebook não parava o *Run All* quando um comando falhava;
  - o `device_id` entrava sem sanitização no nome do WAV gravado.
- **Falta (usuário):**
  - gravar as ~20 falas com `.txt`;
  - rodar o bench no PC (A0/A1/A2) e no Kaggle (depois do merge, porque o notebook clona a
    `main`);
  - juntar os resultados com o `bench_report`.

**Rodada real (2026-12-11).** O usuário gravou 11 falas. O Kaggle rodou A0, A1, A2 e K1, e o PC
rodou só o A0. A pedido do usuário, o A1 e o A2 não rodaram no PC (RTX 2070 de 8 GB). Os
resultados estão em `resultados/2026-12-11-benchmark-2.7/` (PR #6). O Nano teve WER 0 e o 2B,
0,043. O 1º áudio do A0 saiu em 0,59 s no Kaggle e 4,29 s no PC, com a VRAM do PC no limite.
- **K2 removido** (`qwen3.5:27b`): não cabe numa T4 e o 1º token levou 123 s. O usuário o
  considerou grande demais para o robô.
- **Correções do `setup.sh` vistas no Kaggle:**
  - o `torchaudio` vinha do PyPI com CUDA 13 e derrubava o STT;
  - os serviços subiam com o redirecionamento só no último comando de `a && b &`, e o subshell
    segurava o stdout, travando o `sh()` do notebook;
  - o setup não podia rodar duas vezes na mesma sessão;
  - a espera de 30 min continuava mesmo com o STT morto.

**Bench futuro (pendente, sem data).**
- Procurar LLMs que caibam inteiros em 16 GB de VRAM (uma T4) e testá-los no Kaggle no lugar do
  antigo K2.
- Investigar por que o A0 é de 5 a 7× mais lento no PC: a VRAM está no limite, e há ~2,5 s entre
  o 1º token e o 1º áudio (Kokoro?).

---

# PARTE 5: mDNS (opcional, recomendado)

- [x] **T16. Descoberta do servidor por mDNS**
  - **Servidor:** anunciar `_robotvoice._tcp` com `zeroconf` (env `MDNS_ENABLED`).
  - **Firmware:**
    - com `serverUrl == "auto"` ou host `.local`, resolver com
      `MDNS.queryService("robotvoice","tcp")` antes de `parseServerUrl`
      (`robot_voice_assistant_v5.ino:98`);
    - guardar o último IP no NVS como fallback;
    - mostrar a dica no portal (`provisioning.cpp:117-121`).
  - **Check:** o firmware compila com `arduino-cli`.
  - **Risco registrado:** não existe timeout em PROCESSING no firmware (`net.cpp:295-321`).
  - **Feito:**
    - servidor: `server/app/mdns.py` (zeroconf 0.154.1) é ligado no lifespan com
      `MDNS_ENABLED=true` (o `.bat (LAN)` já liga) e é fail-open; `MDNS_ADVERTISE_IP` força o IP;
    - firmware: `discovery.{h,cpp}`. O `parseServerUrl` passou para depois do Wi-Fi, o fallback
      `lastSrv` fica atrelado à URL configurada (`lastSrcU`) e o portal mostra a dica `auto`.

**Check-in com o usuário (PARTE 5).**
- `pytest` com 240 passed (base: 229; 11 testes novos em `tests/test_mdns.py`).
- `arduino-cli compile` OK (51% da flash).
- Smoke real no PC: um `ServiceBrowser` achou `aurelio._robotvoice._tcp` em `192.168.0.3:8765`, o IP
  do Wi-Fi e não o do Radmin.
- Revisão final (subagente): 0 Critical e 4 Important, todos corrigidos:
  - um IP 0.0.0.0 ou de loopback podia ser salvo no NVS;
  - o servidor podia anunciar 127.0.0.1;
  - um `MDNS_ADVERTISE_IP` inválido derrubava o boot;
  - o truque da rota padrão usava um alvo 10.x.
- A revisão de segurança automática levantou 2 pontos:
  - o `lastSrv` podia ser envenenado: corrigido (ligado à URL; com várias respostas, o robô prefere o
    servidor salvo);
  - **qualquer host da LAN pode responder ao mDNS e receber o `device_secret`: não corrigido.** O
    segredo já trafega em HTTP puro com uma URL fixa, e a correção (TLS com pinning ou
    desafio-resposta) sai do escopo da T16. O `auto` é opt-in. **Decisão do usuário.**
- **Confirmado na placa (2026-12-11):** com `auto` no portal, a ESP logou
  `[MDNS] auto -> http://192.168.0.3:8000` e autenticou (200). Antes disso, faltava no PC a regra de
  firewall de UDP 5353: o `python.exe` só era liberado no perfil Público, e o cabo está como Privado.
  O `.bat (LAN)` agora confere essa regra e a da porta 8000. O turno completo fica para a PARTE 7.

---

# PARTE 6: painel de serviços no navegador

Pedido do usuário (2026-12-11): em vez de várias janelas de terminal, um pequeno frontend no navegador
que coordena os serviços e mostra o estado deles.

**Check de saída da parte:**
- pytest verde, com testes do supervisor;
- dois cliques no `.bat` novo sobem tudo sem janelas de terminal e abrem a página;
- os 4 serviços ficam verdes;
- fechar o Ollama deixa o card dele vermelho, e o botão "Reiniciar" o traz de volta;
- fechar o painel encerra só o que ele próprio abriu.

- [x] **T17. Supervisor de serviços** (`server/launcher/`, roda no venv do servidor)
  - Um serviço só é aberto pelo supervisor se não estiver no ar. Os comandos, os diretórios e as
    variáveis vêm do `Iniciar Robot Server (LAN).bat`:
    - STT: sidecar no `.venv-stt`, `:8001`;
    - Kokoro: nativo em `%USERPROFILE%\Kokoro-FastAPI`, com as variáveis do `:start_kokoro`, `:8880`;
    - Ollama: o `ollama app.exe`, `:11434`;
    - servidor: `uvicorn app.main:app`, `:8000`, com `MDNS_ENABLED=true`.
  - Os processos rodam sem janela (`CREATE_NO_WINDOW`). O stdout e o stderr vão para um buffer em
    memória (últimas N linhas) e para os arquivos `server/logs/<serviço>.log`.
  - Health check em loop, nas mesmas URLs do `.bat` (`/health`, `/api/version`).
  - Estados: `parado`, `subindo`, `no ar`, `caiu`, `externo` (já estava no ar e não foi aberto pelo painel).
  - Ordem de subida: STT, Kokoro e Ollama primeiro; o servidor só depois de eles responderem (o
    motivo da espera da T10 continua valendo).
  - Ao sair, encerra só os processos que o próprio supervisor abriu.
  - TDD com processos falsos (scripts Python mínimos), sem GPU.
  - **Feito:** `server/launcher/` (`services.py`, `supervisor.py` e `winjob.py`), com 13 testes em
    `tests/launcher/test_supervisor.py` (pytest 253 passed). Os filhos entram num Job Object do
    Windows com KILL_ON_JOB_CLOSE, então matar o painel mata a árvore. O Ollama (app de bandeja)
    fica fora do Job e continua aberto quando o painel fecha. Os health checks rodam em paralelo:
    no Windows, uma porta fechada leva 2 s para recusar a conexão.
- [x] **T18. API e página do painel**
  - Ouve só em `127.0.0.1:8090`: a página tem botões de reiniciar e não pode ficar exposta na LAN.
  - `GET /api/services` (estado, porta, PID, uptime), `POST /api/services/{nome}/restart|stop|start` e
    `GET /api/services/{nome}/logs` (atualização por polling a cada ~1 s).
  - A página tem:
    - um card por serviço: cor do estado, botões e um log que se expande;
    - o topo com o endereço na LAN (o mesmo IP que o mDNS anuncia), o modelo de cada etapa
      (`/health` do STT e `.env`) e um link para o painel `/app`.
  - Visual: seguir o `server/app/static/` (cores, tipografia e componentes da PWA). Rodar
    `ui-consistency:finding-patterns` antes de escrever a página e `ui-consistency:verifying` no fim.
  - **Feito:** `server/launcher/app.py` e `server/launcher/static/` (`index.html`, `panel.js` e
    `panel.css`). A página reusa o `styles.css` e os ícones da PWA, servidos pelo próprio painel,
    e tem 15 testes em `tests/launcher/test_panel_api.py`. Smoke no Edge headless com serviços
    falsos (subindo → no ar, não instalado, externo, caiu → Reiniciar). ui-consistency: a
    calibração achou a diferença plantada (cor literal no lugar do token), e o checker da página
    real apontou 12 diferenças, todas corrigidas. Na reconferência, não sobrou diferença.
- [x] **T19. Novo atalho de um clique**
  - `Iniciar Robot Server (painel).bat` sobe o supervisor com `pythonw`, sem janela, e abre o navegador
    em `http://127.0.0.1:8090`.
  - O `.bat (LAN)` atual fica como plano B.
  - **Feito:** o `.bat` só roda `pythonw -m launcher`. O `server/launcher/__main__.py` abre o
    navegador quando o painel está no ar e, se a 8090 já estiver ocupada, só abre o navegador.
    Sem console, o stdout vai para `server/logs/painel.log`. 5 testes em `tests/launcher/test_main.py`.
    **Rodado de verdade (2026-12-11):** nenhuma janela; STT, Kokoro e servidor "no ar" e Ollama
    "externo" em ~30 s. Matar o processo Python do STT → "caiu" → Reiniciar → "no ar" em ~16 s.
    "Encerrar painel" fechou os 3 e deixou o Ollama. Matar o painel à força (como o Gerenciador de
    Tarefas) derrubou os 3 pelo Job Object, sem órfãos.
- [x] **T20. Documentação**
  - Uma seção "Painel" em `docs/local-models-setup.md`.
  - Como achar os logs e o que fazer quando um card fica vermelho.
  - **Feito:** seção 6 de `docs/local-models-setup.md` (estados, botões, logs, card vermelho,
    encerramento e Job Object).

**Review Focus da parte** (o que os testes não pegam):
1. Um processo filho órfão quando o painel é morto pelo Gerenciador de Tarefas: usar um Job Object do
   Windows ou registrar os PIDs.
2. Duas instâncias do painel ao mesmo tempo: a porta 8090 ocupada deve levar a "já está aberto",
   abrindo o navegador.
3. Logs com acentos (UTF-8 no Windows: `PYTHONUTF8=1`).

**Check-in com o usuário (PARTE 6).**
- `pytest` com 281 passed (base: 240; 41 testes novos em `tests/launcher/`: supervisor, API, entrada).
- **Rodado de verdade com o `.bat (painel)`:** nenhuma janela; os 4 serviços verdes em ~30–40 s
  (Ollama "externo"). Matar o Python do STT deixou o card "caiu"; o Reiniciar o trouxe de volta.
  "Encerrar painel" fechou STT, Kokoro e servidor e deixou o Ollama. Matar o painel à força
  derrubou os 3 pelo Job Object, sem órfãos.
- ui-consistency: a calibração achou a diferença plantada; o checker real apontou 12 diferenças,
  todas corrigidas, e a reconferência não achou mais nenhuma.
- Revisão final (subagente): 0 Critical e 4 Important, todos corrigidos com teste:
  - um start() que terminava depois do shutdown abria um processo órfão;
  - dois "Iniciar" abriam duas cópias (VRAM);
  - um health check velho deixava o card vermelho depois de "Parar";
  - CSRF e DNS rebinding na API de 127.0.0.1 (também apontado pela revisão de segurança
    automática): agora só os Hosts locais, e os POSTs exigem `X-Panel` e a Origin do painel.
- **Falta (PARTE 7, usuário):** fechar o Ollama pela bandeja com o painel aberto e conferir o
  vermelho → Iniciar. Rodei a queda com o STT, para não fechar o app do usuário.

---

# PARTE 7: verificação final

- [ ] pytest verde.
- [ ] **Subir tudo pelo painel** (PARTE 6): os 4 serviços verdes.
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
- 2026-12-11 (T9): a voz segue o catálogo do engine (`VOICES_BY_ENGINE` em `app.js`). Quando o
  **usuário** troca o engine, uma voz fora do novo catálogo vira a 1ª dele (`marin` ↔ `pf_dora`).
  Ao carregar ou salvar, uma voz salva fora do catálogo fica em “Outra…” e não é trocada (o
  servidor já mapeia uma voz que não é do Kokoro para `LOCAL_TTS_VOICE`).
- 2026-12-11 (T10): o `.bat` também **sobe o Kokoro nativo** (de `%USERPROFILE%\Kokoro-FastAPI`),
  não só confere, como já faz com o STT. Desde 2026-12-11 o Kokoro é nativo no PC, e sem isso o
  usuário teria de subir à mão. O Ollama é só conferido (é um app de bandeja). As variáveis do
  Kokoro ficam num `setlocal`, para não vazarem para o servidor do robô.
- 2026-12-11 (T10): o `.bat` espera o STT e o Kokoro responderem antes de subir o servidor (até
  120 s). Sem isso, o health check do boot (T8) os via fora do ar e pulava o aquecimento. Cada
  janela usa `cmd /k`: na 1ª execução o Kokoro caiu e a janela fechou junto, sem mostrar o erro
  (nas execuções seguintes ele subiu normalmente). A espera usa `ping`, não `timeout`, que
  falha quando a entrada não é um console.
- 2026-12-11 (revisão da PARTE 3): só se troca a voz quando o **catálogo** muda (OpenAI ↔ Kokoro).
  Entre discrete e realtime, uma voz de "Outra…" (ex.: `cedar`) fica. `.gitattributes` com
  `*.bat text eol=crlf`: com LF, o cmd pode não achar os rótulos do `call`/`goto`.
- 2026-12-11 (T10): o IP é o das interfaces com gateway padrão. Neste PC aparecem dois: o do
  Wi-Fi (`192.168.0.3`) e o de uma VPN (`26.x`, Radmin). O doc diz para usar o do Wi-Fi.
- 2026-12-11 (T16): `MDNS_ENABLED` vem desligado por padrão, para a suíte não abrir multicast a
  cada `TestClient`; o `.bat (LAN)` liga. A resolução na ESP só roda no boot: se o IP do PC mudar com
  o robô ligado, ele só se acha no próximo boot, e o servidor também precisa reiniciar, porque
  calcula o IP do anúncio uma vez. O `queryService` bloqueia ~3 s no boot com `auto`.
- 2026-12-11 (pedido do usuário, PARTE 5): o `.bat (LAN)` agora **abre o Ollama** quando ele
  está fechado (`%LOCALAPPDATA%\Programs\Ollama\ollama app.exe`) e espera ele responder, como faz
  com o STT e o Kokoro. Revoga a decisão da T10 de só conferir: com o Ollama fechado, o aquecimento
  do boot era pulado.
- 2026-12-11: **nova PARTE 6, o painel de serviços no navegador** (pedido do usuário): substitui as
  várias janelas de terminal. O usuário escolheu uma página no navegador (e não uma tela no terminal
  nem um app de janela) e pôs a fase antes da verificação final, que virou a PARTE 7.
- 2026-12-11 (T17): o painel não mata o que não abriu. Parar/Reiniciar num serviço "externo"
  no ar é recusado (409); depois que ele cai, o "Iniciar" do painel o abre. O Ollama aberto pelo
  painel fica fora do Job e continua na bandeja quando o painel fecha. Sem arquivo de PIDs: o Job
  Object com KILL_ON_JOB_CLOSE cobre o painel morto à força.
- 2026-12-11 (T17): os health checks rodam em paralelo: no Windows, uma porta fechada leva ~2 s
  para recusar a conexão. As linhas de acesso dos health checks que deram certo ficam fora do log.
- 2026-12-11 (T18): a página reusa o `styles.css` e os ícones da PWA (servidos pelo painel).
  Novidades em relação à PWA: o bloco "Na rede local" num cartão, e um toast único depois de 3
  falhas seguidas de consulta (com o painel fechado, os cards ficariam verdes para sempre).
- 2026-12-11 (T19): quem abre o navegador é o `__main__`, não o `.bat`; numa 2ª instância, ele só
  abre o navegador. Com `pythonw`, o stdout vai para `server/logs/painel.log`.
- 2026-12-11: **PARTE 4 replanejada** como benchmark PC × Kaggle (opção B, aprovada pelo usuário):
  A0/A1/A2 nos dois lados e K1/K2 (Cohere 2B + LLM maior) só no Kaggle. O Kaggle **não** vira
  servidor do robô (túnel desaconselhado pelos termos e contra a versão offline). Tasks T11–T15.
  As antigas T11 e T12 (mDNS) foram renumeradas: o mDNS agora é a T16.
