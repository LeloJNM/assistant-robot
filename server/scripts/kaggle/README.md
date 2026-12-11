# Benchmark no Kaggle (item 2.7, PARTE 4)

Roda o mesmo `server/scripts/bench_local.py` do PC no Kaggle (2× Tesla T4 de 16 GB). Mede:

- **A0, A1 e A2**, que também rodam no PC;
- **K1** (Cohere 2B + `qwen3.5:9b`), que só cabe no Kaggle.

Depois o `bench_report.py` junta o CSV do Kaggle com o do PC. Design:
`docs/superpowers/specs/2026-12-11-benchmark-pc-vs-kaggle-design.md`.

O Kaggle **não** vira servidor do robô: nada de túnel nem de ESP falando com ele. Serve só para medir.

## Passo a passo

1. **Conta com telefone verificado.** Sem isso, o notebook fica sem internet e sem GPU. Para
   verificar: kaggle.com → *Settings* → *Phone verification*.
2. **Os WAVs como Dataset privado.**
   - No PC, grave as falas pela ESP com `BENCH_RECORD_DIR` no `server/.env` (T11). Assim todos os
     WAVs saem em 16 kHz, mono e 16-bit, iguais aos do PC.
   - Renomeie os arquivos para `01.wav`, `02.wav`... e escreva ao lado de cada um a transcrição
     exata (`01.txt`, `02.txt`...).
   - Em kaggle.com → *Create* → *New Dataset*, suba a pasta e deixe o Dataset como **Private**.
3. **O notebook.**
   - Em *Create* → *New Notebook* → *File* → *Import Notebook*, importe
     `server/scripts/kaggle/bench_kaggle.ipynb`.
   - No painel da direita:
     - *Accelerator* = **GPU T4 x2**;
     - *Internet* = **On**;
     - *Add Input* → o Dataset dos WAVs.
4. **Rodar.** Use *Run All*.
   - A 1ª célula pesada (`setup.sh`) instala tudo e baixa vários GB: o Ollama, os modelos, o torch,
     o Cohere e o Kokoro. Leva de 15 a 30 min. Nada disso entra nas medições.
   - Depois vêm duas rodadas: uma com o STT `cohere-nano` (A0, A1 e A2) e outra com o `cohere-2b`
     (K1).
5. **Baixar.** Em *Output*, baixe `bench/results.csv` (renomeie para `results-kaggle.csv`) e, se
   quiser ouvir as vozes, a pasta `bench/replies/`.
6. **Relatório conjunto** (no PC, da raiz do repo):

   ```
   server\.venv\Scripts\python.exe -m server.scripts.bench_report results-pc.csv results-kaggle.csv > report.md
   ```

O PC gera o `results-pc.csv` com:

```
server\.venv\Scripts\python.exe -m server.scripts.bench_local --wavs <pasta> --machine pc --out <saida>
```

Isso exige o `.bat` da LAN (ou os três serviços) no ar.

## O que o `setup.sh` faz

- **Falha alto**, com uma mensagem clara, se não houver GPU ou internet.
- Instala o `espeak-ng` (apt) e o `uv`. O `uv` cria um venv por serviço, cada um com o seu Python:
  - servidor/bench: Python 3.14;
  - STT e Kokoro: Python 3.12.
- **Ollama** (instalador oficial): fica na **GPU 0**, em `127.0.0.1:11434`.
- **Kokoro-FastAPI** nativo (o mesmo do PC) e o **sidecar de STT**: ficam na **GPU 1**, em `:8880`
  e `:8001`.
- Faz o `ollama pull` dos modelos das combinações marcadas com `kaggle` em `bench_combos.json`.
- `bash setup.sh restart-stt cohere-2b` reinicia só o STT com outro backend.

As variáveis `GPU_LLM`, `GPU_AUDIO`, `STT_BACKEND`, `WORK` e `REPO_DIR` mudam os padrões.

## Cuidados

- **Modelos maiores que 16 GB.** O antigo K2 (`qwen3.5:27b`) saiu: em Q4 ele passa dos 16 GB de
  uma T4, o Ollama manda parte para a CPU e o 1º token levou 123 s. Outros modelos que caibam em
  16 GB ficam para um bench futuro (plano do item 2.7). Para dividir um modelo entre as duas GPUs,
  rode com `GPU_LLM=0,1`: o Ollama só divide quando o modelo não cabe em uma.
- **Rodar de novo.** O `setup.sh` pode rodar outra vez na mesma sessão: reaproveita os venvs e não
  sobe de novo o Ollama e o Kokoro se já estiverem no ar.
- **Se um serviço morrer ao subir,** o `setup.sh` para na hora e mostra o fim do log dele. Os logs
  ficam em `/tmp/bench/logs/`.
- **Progresso dos `ollama pull`.** Dentro do `sh()` do notebook a barra de progresso não aparece e
  a célula parece parada. Para acompanhar, rode `!ollama pull <modelo>` numa célula própria.
- **Hugging Face.** Se o modelo do Cohere pedir login (repo restrito), crie um *Secret* `HF_TOKEN`
  em *Add-ons* → *Secrets*. O notebook o carrega sozinho antes do `setup.sh`.
- **Cota.** O Kaggle dá cerca de 30 h de GPU por semana. Uma sessão fica viva por até 12 h, mas
  desliga depois de um tempo sem uso: deixe a aba aberta.
