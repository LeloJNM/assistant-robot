# Modelos locais do engine `local` (item 2.7)

Como deixar no ar, no PC (Windows, RTX 2070 8 GB), os três serviços que o engine `local`
usa. Nenhum deles chama IA de terceiros.

| Serviço | Endereço | Usado para | Variáveis no `server/.env` |
|---|---|---|---|
| Ollama | `http://127.0.0.1:11434/v1` | LLM e moderação (Llama Guard) | `LOCAL_LLM_BASE_URL`, `LOCAL_LLM_MODEL`, `LOCAL_LLM_EXTRA_BODY`, `LOCAL_MODERATION_MODEL` |
| Kokoro-FastAPI | `http://127.0.0.1:8880/v1` | TTS (`/v1/audio/speech`, PCM 24 kHz) | `LOCAL_TTS_BASE_URL`, `LOCAL_TTS_MODEL=kokoro`, `LOCAL_TTS_VOICE`, `LOCAL_TTS_SAMPLE_RATE=24000` |
| Sidecar de STT | `http://127.0.0.1:8001/v1` | STT (`/v1/audio/transcriptions`) | `LOCAL_STT_BASE_URL`, `LOCAL_STT_MODEL`, `LOCAL_STT_LANGUAGE=pt` |

Nada aqui precisa de terminal de administrador.

> Use `127.0.0.1`, não `localhost`, nas URLs do `.env`. No Windows, o cliente HTTP do servidor tenta
> o IPv6 (`::1`) primeiro e leva ~2 s para cair no IPv4 (medido no check de saída da PARTE 2).

---

## 1. Ollama (LLM + moderação)

### Modelos

```powershell
ollama pull gemma4:e4b       # default de LOCAL_LLM_MODEL (combinação A1 do spec)
ollama pull qwen3.5:9b       # combinação A2 (ocupa quase toda a VRAM junto com STT+TTS)
ollama pull qwen3:4b         # alternativas menores, para o benchmark
ollama pull qwen3:8b
ollama pull llama-guard3:1b  # moderação (LOCAL_MODERATION_MODEL)
```

Já baixados neste PC em 2026-12-10: `gemma4:e2b`, `qwen3.5:4b`, `qwen3:4b` e
`llama-guard3:1b`. Para usar um deles sem baixar mais nada, ponha no `server/.env`:

```env
LOCAL_LLM_MODEL=qwen3.5:4b
LOCAL_LLM_EXTRA_BODY={"reasoning_effort":"none"}
```

### "Thinking" dos modelos Qwen (testado no Ollama 0.40.3)

O robô fala o `content` da resposta. Um modelo que "pensa" antes de responder atrasa o primeiro
áudio, e um raciocínio que vaza para o `content` seria **falado**. Resultado do teste pelo
`/v1/chat/completions`:

| Modelo | Sem `extra_body` | `{"reasoning_effort":"none"}` |
|---|---|---|
| `qwen3.5:4b` | pensa (campo `reasoning`), depois responde | **responde direto. Use este.** |
| `gemma4:e2b` | responde direto | responde direto |
| `qwen3:4b` | pensa e esgota os tokens antes de responder | **o raciocínio vai para o `content`. Não use.** |

`{"think": false}` e `/no_think` no prompt de sistema **não** desligaram o thinking do `qwen3:4b`
pela API compatível com a OpenAI. Para o benchmark com a família Qwen3, prefira `qwen3.5:*`.

### Manter os modelos carregados

Por padrão o Ollama descarrega um modelo depois de 5 min parado, e o próximo turno paga o
carregamento de novo (segundos). Para manter carregado sem prazo, defina a variável **do usuário**
(não precisa de admin) e reinicie o Ollama (ícone na bandeja → Quit, depois abra de novo):

```powershell
[Environment]::SetEnvironmentVariable('OLLAMA_KEEP_ALIVE', '-1', 'User')
```

O LLM e o Llama Guard ficam carregados ao mesmo tempo; o padrão do Ollama já permite isso.

### Conferir

```powershell
curl.exe http://localhost:11434/api/tags
$body = @{ model = 'llama-guard3:1b'; messages = @(@{ role = 'user'; content = 'oi' }) } | ConvertTo-Json -Depth 5
(Invoke-RestMethod http://localhost:11434/v1/chat/completions -Method Post -ContentType 'application/json' -Body $body).choices[0].message.content
```

A segunda chamada deve imprimir `safe`. `ollama ps` mostra o que está carregado na GPU.

---

## 2. Kokoro-FastAPI (TTS)

As vozes em português são `pf_dora` (feminina, default de `LOCAL_TTS_VOICE`), `pm_alex` e
`pm_santa`. Uma voz que não seja do Kokoro (ex.: `marin`, da OpenAI) cai em `LOCAL_TTS_VOICE`.

### Opção A (recomendada): Docker com GPU

Precisa do Docker Desktop com o backend WSL 2 (o suporte a GPU vem com o driver NVIDIA do
Windows).

```powershell
docker run -d --name kokoro --restart unless-stopped --gpus all -p 8880:8880 ghcr.io/remsky/kokoro-fastapi-gpu:latest
```

A imagem já traz o espeak-ng, usado como fallback de pronúncia. Na primeira subida ela baixa o
modelo. Se a GPU não aparecer no container, teste `docker run --rm --gpus all ubuntu nvidia-smi`
e, em último caso, use a imagem `ghcr.io/remsky/kokoro-fastapi-cpu:latest` (mais lenta).

### Opção B: nativo, sem Docker

Precisa do [uv](https://docs.astral.sh/uv/) e, para palavras desconhecidas, do
[espeak-ng](https://github.com/espeak-ng/espeak-ng) (instalador `.msi`).

```powershell
git clone https://github.com/remsky/Kokoro-FastAPI.git
cd Kokoro-FastAPI
.\start-gpu.ps1
```

O cache do Hugging Face deste PC já tem `hexgrad/Kokoro-82M` com `pf_dora`, `pm_alex` e
`pm_santa`.

### Conferir

```powershell
curl.exe http://localhost:8880/health
curl.exe http://localhost:8880/v1/audio/voices
$body = @{ model = 'kokoro'; input = 'Olá! Eu sou o seu robô.'; voice = 'pf_dora'; response_format = 'wav' } | ConvertTo-Json
Invoke-WebRequest http://localhost:8880/v1/audio/speech -Method Post -ContentType 'application/json; charset=utf-8' -Body ([Text.Encoding]::UTF8.GetBytes($body)) -OutFile kokoro-teste.wav
```

A lista de vozes deve ter `pf_dora`, e o `kokoro-teste.wav` deve tocar a frase. O servidor do robô
pede `response_format="pcm"` (16-bit mono 24 kHz) e reamostra para 16 kHz.

---

## 3. Sidecar de STT (Cohere Transcribe 2.0 Nano)

Instalação, backends e comandos estão em [`server/sidecars/stt/README.md`](../server/sidecars/stt/README.md).
Resumo, de `server/sidecars/stt/`:

```powershell
py -3.12 -m venv .venv-stt
.venv-stt\Scripts\python.exe -m pip install -r requirements.txt
.venv-stt\Scripts\python.exe -m pip install torch --index-url https://download.pytorch.org/whl/cu126
.venv-stt\Scripts\python.exe -m pip install -r requirements-gpu.txt
.venv-stt\Scripts\python.exe -m uvicorn app:app --host 127.0.0.1 --port 8001
```

### Conferir

Em **outro terminal**, na raiz do repo (o anterior fica ocupado pelo uvicorn):

```powershell
curl.exe http://localhost:8001/health
curl.exe -F "file=@server\scripts\output\input.wav" -F "model=cohere-transcribe-2.0-nano" -F "language=pt" http://localhost:8001/v1/audio/transcriptions
```

---

## 4. Ligar o engine `local`

Com os três serviços no ar, escolha o engine `local` para o device na PWA (ou pelo
`PUT /devices/{id}/config` com `voice_engine="local"`). No boot, o servidor imprime a linha
`[BOOT] Engine local: ...` com os endereços e modelos em uso.

Teste de ponta a ponta sem a placa, da raiz do repo, com o servidor rodando:

```powershell
server\.venv\Scripts\python.exe -m server.scripts.ws_voice_test_client
```

O cliente usa o device `test-ws-client-0-3`: troque o engine **dele** para `local` antes. A fala de
entrada ainda é gerada pelo TTS da OpenAI (precisa de `OPENAI_API_KEY`); o turno em si (STT, LLM,
moderação e TTS) roda só nos serviços locais. As respostas ficam em `server/scripts/output/`.
