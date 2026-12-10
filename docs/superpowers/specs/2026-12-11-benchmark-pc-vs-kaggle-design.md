# Benchmark PC × Kaggle (PARTE 4 do item 2.7): design curto

**Data:** 2026-12-11 · **Substitui:** a antiga T11 de `docs/superpowers/plans/2026-12-10-offline-voice-pipeline.md` (agora T11–T15)
**Spec de origem:** `docs/superpowers/specs/2026-12-09-offline-voice-pipeline-design.md` (§2.5)

## Por quê

O PC (RTX 2070 8 GB, 16 GB de RAM) rodou o engine `local`, mas no limite da RAM. O usuário quer
saber **quanto do desempenho é limite do hardware** e, já pensando na nuvem, **o que modelos
maiores entregam**. O Kaggle (2× T4 16 GB, ~30 h de GPU por semana) serve como a segunda máquina.

## Objetivos

- Medir as mesmas combinações (A1 e A2 do spec) no PC e no Kaggle e comparar.
- No Kaggle, medir também combinações maiores, que não cabem no PC, como prévia da nuvem.
- Produzir números comparáveis: WER do STT, tempo do STT, tempo até o 1º token, tempo até o 1º
  áudio, tempo total do turno e pico de VRAM. Também guardar os WAVs de resposta para a nota de
  qualidade da voz.

## Não objetivos e anti-objetivos

- **Não** usar o Kaggle como servidor do robô (túnel, ESP falando com o Kaggle). Os termos e a
  equipe do Kaggle desaconselham túneis, e isso iria contra a versão offline.
- **Não** criar um segundo caminho de código só para o Kaggle: o mesmo `bench_local.py` roda nos dois
  lados, mudando só as URLs e a lista de combinações.
- Seria um fracasso se os números dos dois lados não fossem comparáveis (WAVs diferentes, prompts
  diferentes ou serviços configurados de outro jeito).

## Abordagens consideradas

| | O que roda em cada lado | Escolha |
|---|---|---|
| A | As mesmas combinações nos dois lados | Simples, mas não antecipa a nuvem |
| **B** | **A1/A2 nos dois lados + combinações maiores só no Kaggle** | **Escolhida pelo usuário** |
| C | Kaggle só com as combinações maiores | Perde a comparação direta |

## Como funciona

1. **`server/scripts/bench_local.py`** (o mesmo nos dois lados):
   - **Entrada:** uma pasta com `NN.wav` + `NN.txt` (a transcrição de referência), um arquivo de
     combinações (`bench_combos.json`) e as URLs dos três serviços (as `LOCAL_*_BASE_URL` de
     sempre).
   - **Medição:** para cada combinação, roda cada WAV **pelo mesmo caminho do turno**
     (`Providers` + `run_pipeline`, com a persona padrão), e não por chamadas soltas. Assim os
     tempos são os do robô de verdade.
   - **Troca de modelo:** entre combinações, troca o modelo do Ollama e o backend do STT, e
     descarta o 1º WAV de cada combinação como aquecimento.
   - **Saída:** `results.csv` (uma linha por WAV × combinação, com uma coluna `machine` que traz
     o nome da máquina e da GPU) e `replies/<combo>/<NN>.wav`.
2. **Comparação:** `bench_report.py` junta os CSVs do PC e do Kaggle numa tabela por combinação:
   mediana e p90 de cada tempo, WER médio e pico de VRAM.
3. **Kaggle:** o notebook `server/scripts/kaggle/bench_kaggle.ipynb`
   - clona o repo (é público);
   - instala Ollama, Kokoro-FastAPI e o sidecar de STT no Linux do Kaggle;
   - sobe os três em `127.0.0.1`;
   - roda o `bench_local.py`;
   - salva o CSV e os WAVs no output do notebook.

   Os WAVs de entrada sobem como um Dataset privado do Kaggle.

## Combinações (escolha minha, ajustável no JSON)

| Id | STT | LLM | TTS | Moderação | Onde |
|---|---|---|---|---|---|
| A1 | Cohere Nano | `gemma4:e4b` | Kokoro `pf_dora` | Llama Guard 1B | PC e Kaggle |
| A2 | Cohere Nano | `qwen3.5:9b` | Kokoro `pf_dora` | desligada (spec §2.5) | PC e Kaggle |
| A0 | Cohere Nano | `qwen3.5:4b` | Kokoro `pf_dora` | Llama Guard 1B | PC e Kaggle (a combinação de hoje) |
| K1 | Cohere 2B | `qwen3.5:9b` | Kokoro `pf_dora` | Llama Guard 1B | só Kaggle |
| K2 | Cohere 2B | o maior Qwen3.5/Gemma4 que couber em 16 GB | Kokoro `pf_dora` | Llama Guard 1B | só Kaggle |

- **Distribuição nas 2× T4 (escolha minha):** a GPU 0 fica com o LLM e a moderação (Ollama); a
  GPU 1 fica com o STT e o TTS. Isso é feito com `CUDA_VISIBLE_DEVICES` por serviço.
- **`reasoning_effort: "none"`** em todos os Qwen3.5.

## O que depende do usuário

- **~20 WAVs reais gravados pela ESP** (crianças e adultos), com a transcrição de referência de
  cada um. Isso já estava no plano.
- **Conta do Kaggle com telefone verificado:** sem isso, o notebook não tem internet nem GPU.
- **Subir os WAVs como Dataset privado** e rodar o notebook (eu escrevo o passo a passo).

## O que fica com quem constrói

- O formato exato do CSV e da tabela do relatório.
- Como medir o pico de VRAM: amostragem do `nvidia-smi` em background durante cada combinação.
- A normalização do texto para o WER (minúsculas, sem pontuação), com `jiwer`.
