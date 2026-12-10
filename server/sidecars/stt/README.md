# Sidecar de STT local (item 2.7)

Serviço HTTP em `localhost:8001` que imita a API de transcrição da OpenAI. O engine
`local` do servidor aponta `LOCAL_STT_BASE_URL=http://localhost:8001/v1` para ele.

| Rota | O que faz |
|---|---|
| `POST /v1/audio/transcriptions` | multipart `file` (WAV PCM 16-bit), `model` (ignorado), `language` (default `STT_LANGUAGE`). Devolve `{"text": "..."}`. |
| `GET /health` | `{"status": "ok", "backend": "<nome>"}` |

O modelo carrega **uma vez** no startup e é aquecido com 1 s de silêncio. Um WAV em outra
taxa ou estéreo é convertido para 16 kHz mono; algo que não seja WAV 16-bit volta `400`.

## Backends (`STT_BACKEND`)

| Nome | Modelo (Hugging Face) | Observação |
|---|---|---|
| `cohere-nano` (default) | `CohereLabs/cohere-transcribe-2.0-nano` | 450M, ~1 GB. Principal. |
| `cohere-2b` | `CohereLabs/cohere-transcribe-2.0` | Mais preciso, mais VRAM. |
| `faster-whisper` | `mobiuslabsgmbh/faster-whisper-large-v3-turbo` | Linha de base (já está no cache do HF). |

Outras variáveis: `STT_MODEL_ID` (troca o repo), `STT_LANGUAGE` (default `pt`),
`STT_DEVICE` (`cuda`/`cpu`), `STT_DTYPE` (`float16` por padrão na GPU, porque a RTX 2070 não
tem bf16 nativo; `float32` na CPU).

> **Transcrição vazia, repetida ou estranha com o Cohere?** Os pesos são bf16 e o fp16 pode dar
> overflow. Suba com `$env:STT_DTYPE = "float32"` (o nano cabe: ~1,8 GB).
>
> **faster-whisper reclamando de `cublas64_12.dll` ou `cudnn_ops64_9.dll`?** O CTranslate2 usa as
> DLLs CUDA que vêm com o torch: rode `$env:PATH = "$PWD\.venv-stt\Lib\site-packages\torch\lib;$env:PATH"`
> antes de subir.

> O GGUF `handy-computer/cohere-transcribe-2.0-nano-gguf` que está no cache **não** é usado:
> o backend `cohere-*` usa os pesos do transformers (baixados na primeira subida, ~1 GB).

## Instalação (Windows, PowerShell, de `server/sidecars/stt/`)

```powershell
py -3.12 -m venv .venv-stt
.venv-stt\Scripts\python.exe -m pip install -r requirements.txt
# torch com CUDA (RTX 2070 = sm_75, coberto pelos wheels cu126)
.venv-stt\Scripts\python.exe -m pip install torch --index-url https://download.pytorch.org/whl/cu126
.venv-stt\Scripts\python.exe -m pip install -r requirements-gpu.txt
```

## Subir

```powershell
$env:STT_BACKEND = "cohere-nano"
.venv-stt\Scripts\python.exe -m uvicorn app:app --host 127.0.0.1 --port 8001
```

## Conferir

Em outro terminal, de `server/sidecars/stt/`:

```powershell
curl.exe http://localhost:8001/health
curl.exe -F "file=@..\..\scripts\output\input.wav" -F "model=cohere-transcribe-2.0-nano" -F "language=pt" http://localhost:8001/v1/audio/transcriptions
```

## Testes (backend falso, sem GPU)

```powershell
.venv-stt\Scripts\python.exe -m pytest -q
```
