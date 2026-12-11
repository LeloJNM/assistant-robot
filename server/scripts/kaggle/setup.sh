#!/usr/bin/env bash
# Benchmark do engine local no Kaggle (item 2.7, PARTE 4).
#
# Sobe Ollama, Kokoro-FastAPI e o sidecar de STT no Linux do Kaggle (GPU T4 x2),
# todos em 127.0.0.1, com as mesmas portas do PC. Assim o bench_local.py roda
# igual nos dois lados (design: docs/superpowers/specs/2026-12-11-benchmark-pc-vs-kaggle-design.md).
#
#   bash setup.sh                       instala e sobe tudo (STT com $STT_BACKEND)
#   bash setup.sh restart-stt cohere-2b reinicia só o sidecar com outro backend
#
# GPU 0: Ollama (LLM + Llama Guard). GPU 1: STT + TTS. Com uma GPU só, tudo na 0.
# O tempo de instalação e de download NUNCA entra nas medições: o bench só roda
# depois que os três serviços responderam e os modelos foram baixados.
set -euo pipefail

REPO_DIR="${REPO_DIR:-$(cd "$(dirname "$0")/../../.." && pwd)}"
WORK="${WORK:-/tmp/bench}"
STT_BACKEND="${STT_BACKEND:-cohere-nano}"
LOG="$WORK/logs"
STT_DIR="$REPO_DIR/server/sidecars/stt"
KOKORO_DIR="$WORK/Kokoro-FastAPI"
mkdir -p "$LOG"

die() { echo "[setup] ERRO: $*" >&2; exit 1; }
trap 'echo "[setup] ERRO na linha $LINENO (comando: $BASH_COMMAND). Logs em $LOG" >&2' ERR

# ------------------------------------------------------------- pré-condições
check_gpu() {
  command -v nvidia-smi >/dev/null 2>&1 \
    || die "sem GPU. Em Settings > Accelerator escolha 'GPU T4 x2'."
  NGPU=$(nvidia-smi -L | grep -c '^GPU' || true)
  [ "$NGPU" -ge 1 ] || die "nvidia-smi não achou GPU. Escolha o acelerador 'GPU T4 x2'."
  GPU_LLM="${GPU_LLM:-0}"
  if [ "$NGPU" -ge 2 ]; then GPU_AUDIO="${GPU_AUDIO:-1}"; else GPU_AUDIO="${GPU_AUDIO:-0}"; fi
  echo "[setup] $NGPU GPU(s): Ollama na $GPU_LLM, STT e TTS na $GPU_AUDIO"
  nvidia-smi --query-gpu=index,name,memory.total --format=csv,noheader
}

check_internet() {
  curl -fsS -m 15 -o /dev/null https://ollama.com \
    || die "sem internet. Ligue 'Internet' em Settings (exige conta com telefone verificado)."
}

up() { curl -fs -m 5 -o /dev/null "$1"; }

# Espera um GET responder 200 (até $3 segundos). Com $4 (PID) e $5 (log), para
# na hora se o processo morrer, mostrando o fim do log, em vez de esperar à toa.
wait_http() {
  local url="$1" name="$2" limit="${3:-600}" pid="${4:-}" log="${5:-}" t=0
  echo "[setup] esperando $name ($url)..."
  until up "$url"; do
    if [ -n "$pid" ] && ! kill -0 "$pid" 2>/dev/null; then
      [ -n "$log" ] && tail -n 30 "$log" >&2
      die "$name morreu ao subir. Log: $log"
    fi
    t=$((t + 5))
    [ "$t" -le "$limit" ] || die "$name não respondeu em ${limit}s. Veja $LOG/"
    sleep 5
  done
  echo "[setup] $name no ar"
}

# Sobe um serviço em segundo plano, desligado do terminal. O redirecionamento
# vale para o subshell INTEIRO: se ficasse só no último comando de um `a && b &`,
# o subshell seguraria o stdout do script e o `sh()` do notebook nunca veria o
# fim (era o travamento depois do "STT no ar"). Deixa o PID em $BG_PID.
#   bg_start <log> <dir> <comando...>   (variáveis de ambiente via `env`)
bg_start() {
  local log="$1" dir="$2"; shift 2
  (cd "$dir" && exec setsid "$@") >"$log" 2>&1 </dev/null &
  BG_PID=$!
}

# --------------------------------------------------------------------- STT
start_stt() {
  local backend="$1" t=0
  pkill -f "uvicorn app:app --host 127.0.0.1 --port 8001" 2>/dev/null || true
  # Espera o sidecar antigo sair: senão o /health dele responderia pelo novo.
  while curl -fsS -m 2 -o /dev/null http://127.0.0.1:8001/health 2>/dev/null; do
    t=$((t + 1))
    [ "$t" -le 60 ] || die "o sidecar de STT antigo não saiu da porta 8001"
    sleep 1
  done
  echo "[setup] subindo o sidecar de STT com STT_BACKEND=$backend"
  bg_start "$LOG/stt-$backend.log" "$STT_DIR" \
    env CUDA_VISIBLE_DEVICES="$GPU_AUDIO" STT_BACKEND="$backend" \
    "$WORK/venv-stt/bin/python" -m uvicorn app:app --host 127.0.0.1 --port 8001
  # 1ª subida baixa os pesos do Hugging Face: espera longa (mas para se morrer).
  wait_http http://127.0.0.1:8001/health "STT ($backend)" 1800 "$BG_PID" "$LOG/stt-$backend.log"
  # Confere que é o backend pedido (o bench escolhe as combinações por ele).
  # (sem `curl | grep -q`: com pipefail, o SIGPIPE do curl faria falhar à toa)
  local health
  health=$(curl -fsS http://127.0.0.1:8001/health)
  [[ "$health" == *"\"backend\":\"$backend\""* ]] \
    || die "o STT subiu com outro backend: $health"
  echo "$health"
}

if [ "${1:-}" = "restart-stt" ]; then
  [ -n "${2:-}" ] || die "uso: bash setup.sh restart-stt <cohere-nano|cohere-2b>"
  check_gpu
  start_stt "$2"
  exit 0
fi

check_gpu
check_internet

# ---------------------------------------------------------------- pacotes
echo "[setup] apt: espeak-ng (fonemas do Kokoro)"
apt-get update -qq >"$LOG/apt.log" 2>&1
apt-get install -y -qq espeak-ng zstd >>"$LOG/apt.log" 2>&1

echo "[setup] uv (cria os venvs com o Python de cada serviço)"
pip install -q uv >"$LOG/uv.log" 2>&1

# Cria o venv só se ainda não existir: o setup pode rodar de novo na mesma sessão
# (o `uv venv` recusa sobrescrever um venv existente). Os `uv pip install` abaixo
# já são idempotentes.
mkvenv() { [ -x "$2/bin/python" ] || uv venv -q --python "$1" "$2"; }

# Servidor do robô (Python 3.14): só para rodar o bench_local.py.
echo "[setup] venv do servidor (Python 3.14)"
mkvenv 3.14 "$WORK/venv-server"
uv pip install -q --python "$WORK/venv-server/bin/python" -r "$REPO_DIR/server/requirements.txt"

# Sidecar de STT (Python 3.12, torch CUDA).
# torch e torchaudio JUNTOS e do mesmo índice cu126, antes do requirements-gpu:
# senão o transformers[audio] puxa o torchaudio do PyPI (CUDA 13.x), que recusa
# carregar com o torch cu126 e derruba o sidecar no boot.
echo "[setup] venv do STT (Python 3.12 + torch/torchaudio cu126 + transformers)"
mkvenv 3.12 "$WORK/venv-stt"
uv pip install -q --python "$WORK/venv-stt/bin/python" -r "$STT_DIR/requirements.txt"
uv pip install -q --python "$WORK/venv-stt/bin/python" torch torchaudio \
  --index-url https://download.pytorch.org/whl/cu126
uv pip install -q --python "$WORK/venv-stt/bin/python" -r "$STT_DIR/requirements-gpu.txt"
STT_TORCH=$("$WORK/venv-stt/bin/python" -c "import torch, torchaudio; print(torch.__version__, torchaudio.__version__)")
[[ "$STT_TORCH" == *+cu126*+cu126* ]] || die "torch/torchaudio sem o mesmo CUDA: $STT_TORCH"
echo "[setup]   torch/torchaudio: $STT_TORCH"

# Kokoro-FastAPI nativo (o mesmo do PC desde 2026-12-11), Python 3.12.
echo "[setup] Kokoro-FastAPI"
[ -d "$KOKORO_DIR" ] || git clone -q --depth 1 https://github.com/remsky/Kokoro-FastAPI "$KOKORO_DIR"
(cd "$KOKORO_DIR" \
  && mkvenv 3.12 .venv \
  && uv pip install -q --python .venv/bin/python -e ".[gpu]" \
  && .venv/bin/python docker/scripts/download_model.py --output api/src/models/v1_0) \
  >"$LOG/kokoro-install.log" 2>&1

# ----------------------------------------------------------------- Ollama
if ! command -v ollama >/dev/null 2>&1; then
  echo "[setup] instalando o Ollama"
  curl -fsSL https://ollama.com/install.sh | sh >"$LOG/ollama-install.log" 2>&1
fi

# ------------------------------------------------------------ subir tudo
# Ollama e Kokoro: se já respondem (setup rodando de novo), ficam como estão.
if up http://127.0.0.1:11434/api/tags; then
  echo "[setup] Ollama já está no ar"
else
  echo "[setup] subindo o Ollama na GPU $GPU_LLM"
  bg_start "$LOG/ollama.log" "$WORK" \
    env CUDA_VISIBLE_DEVICES="$GPU_LLM" OLLAMA_HOST=127.0.0.1:11434 OLLAMA_KEEP_ALIVE=-1 \
    ollama serve
  wait_http http://127.0.0.1:11434/api/tags Ollama 120 "$BG_PID" "$LOG/ollama.log"
fi

if up http://127.0.0.1:8880/health; then
  echo "[setup] Kokoro já está no ar"
else
  echo "[setup] subindo o Kokoro na GPU $GPU_AUDIO"
  bg_start "$LOG/kokoro.log" "$KOKORO_DIR" \
    env CUDA_VISIBLE_DEVICES="$GPU_AUDIO" USE_GPU=true \
    PYTHONPATH="$KOKORO_DIR:$KOKORO_DIR/api" MODEL_DIR=src/models VOICES_DIR=src/voices/v1_0 \
    WEB_PLAYER_PATH="$KOKORO_DIR/web" \
    .venv/bin/python -m uvicorn api.src.main:app --host 127.0.0.1 --port 8880
  wait_http http://127.0.0.1:8880/health Kokoro 600 "$BG_PID" "$LOG/kokoro.log"
fi

start_stt "$STT_BACKEND"

# ------------------------------------------------- modelos das combinações
echo "[setup] ollama pull dos modelos das combinações do Kaggle"
MODELS=$("$WORK/venv-server/bin/python" - "$REPO_DIR/server/scripts/bench_combos.json" <<'PY'
import json, sys
combos = json.load(open(sys.argv[1], encoding="utf-8"))["combos"]
models = []
for c in combos:
    if "kaggle" in c["machines"]:
        for m in (c["llm_model"], c.get("moderation_model")):
            if m and m not in models:
                models.append(m)
print(" ".join(models))
PY
)
for m in $MODELS; do
  echo "[setup]   ollama pull $m"
  ollama pull "$m" >>"$LOG/ollama-pull.log" 2>&1 || die "ollama pull $m falhou (veja $LOG/ollama-pull.log)"
done

echo "[setup] pronto: Ollama :11434, Kokoro :8880, STT :8001 ($STT_BACKEND)"
