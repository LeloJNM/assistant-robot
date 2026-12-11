# Benchmark do engine local: PC × Kaggle (item 2.7, PARTE 4)

Rodado em 2026-12-10/11 com `server/scripts/bench_local.py` e consolidado com
`server/scripts/bench_report.py`. Design: `docs/superpowers/specs/2026-12-11-benchmark-pc-vs-kaggle-design.md`.

## Máquinas

| Máquina | GPU | Código |
|---|---|---|
| Kaggle | 2× Tesla T4 (16 GB): Ollama na GPU 0, STT + Kokoro na GPU 1 | `main` em `6098063` |
| PC | 1× RTX 2070 (8 GB): tudo na mesma GPU | `feat/2.7-parte-4` em `1326617` |

O commit do PC inclui o `1326617` (não ler markdown em voz alta no TTS), que a `main` do Kaggle
ainda não tinha. Isso muda o texto enviado ao TTS, não o STT nem o LLM.

## Entrada

11 falas gravadas pela ESP (16 kHz, mono, 16-bit), com transcrição de referência para o WER.
O `01` é o aquecimento de cada combinação e fica fora das médias. O `10` é ruído (gravação
disparada sem fala): dá "transcrição vazia" em todas as combinações e conta como 1 erro em cada.
Os WAVs de entrada não estão aqui (são a voz de uma pessoa).

## Resultado

Ver `report.md` (tempos em segundos, medianas e p90 de 9 falas por combinação).

| | LLM | STT | Moderação | WER | 1º áudio (med) | Total (med) | VRAM pico |
|---|---|---|---|---|---|---|---|
| A0 Kaggle | qwen3.5:4b | Nano | llama-guard3:1b | 0,000 | 0,59 s | 2,50 s | 8,2 GB |
| **A0 PC** | qwen3.5:4b | Nano | llama-guard3:1b | 0,000 | **4,29 s** | **16,2 s** | **7,8 de 8 GB** |
| A1 Kaggle | gemma4:e4b | Nano | llama-guard3:1b | 0,000 | 7,71 s | 8,61 s | 9,1 GB |
| A2 Kaggle | qwen3.5:9b | Nano | — | 0,000 | 0,83 s | 3,41 s | 9,2 GB |
| K1 Kaggle | qwen3.5:9b | Cohere 2B | llama-guard3:1b | 0,043 | 1,92 s | 3,55 s | 14,0 GB |

Leitura:

- O Cohere Nano acertou todas as frases nas duas máquinas. O 2B errou mais (trocou "da" por "de"
  e "o que é que é uma sala make" por "o que é uma sala maker") e foi ~5× mais lento no STT.
- O A0 é o mais rápido no Kaggle. No PC ele fica 5–7× mais lento, com a VRAM no limite
  (7,8 de 8 GB com LLM, moderação, STT e Kokoro juntos). Causa ainda não investigada.
- O A1 (Gemma) leva ~7 s até o 1º token.

## O que ficou de fora

- **K2 (`qwen3.5:27b`)**: não cabe numa T4 (o Ollama manda parte para a CPU; 1º token de 123 s no
  aquecimento). Interrompido e descartado: grande demais para o robô.
- **A1 e A2 no PC**: não rodados, para não instalar modelos maiores numa placa de 8 GB.

## Arquivos

- `results-kaggle.csv`: as linhas do Kaggle usadas no relatório.
- `results-kaggle-bruto.csv`: o CSV do Kaggle como saiu. Tem o A0 medido duas vezes; a 1ª
  rodada (STT ~1 s por fala, com a GPU ainda ocupada por outra etapa) foi removida do
  `results-kaggle.csv`. As linhas do K2 já tinham sido tiradas no Kaggle.
- `results-pc.csv`: o CSV do PC.
- `report.md`: o relatório conjunto (`bench_report results-pc.csv results-kaggle.csv`).
- `respostas-pc/A0/`: as respostas faladas pelo robô no PC (o `10` não tem, por ser ruído).
