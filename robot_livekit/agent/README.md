# Robô tutor com LiveKit (item 2.8)

O mesmo robô tutor com opções de voz diferentes, medido no notebook. Trocar de opção é
trocar uma palavra no comando.

| Opção | Quem ouve | Quem pensa | Quem fala | Chaves |
|---|---|---|---|---|
| `base` | OpenAI, ao vivo | `gpt-4o-mini` | `gpt-4o-mini-tts` | OpenAI |
| `fish` | Fish Audio Duplex | `gpt-4o-mini` | Fish Audio Duplex | OpenAI, Fish |
| `gemini` | `gemini-live-1` | o mesmo | o mesmo | Google |
| `qwen-flash` | `qwen3.8-omni-flash` | o mesmo | `gpt-4o-mini-tts` | OpenAI, DashScope |
| `local` | Cohere, neste PC | Ollama, neste PC | Kokoro, neste PC | nenhuma |

`gemini` é só para teste de adultos: os termos do Google proíbem apps para menores de 18.
O Qwen Omni Realtime ganha adaptador se passar em `testar_qwen_realtime.py`.

## Instalar

```powershell
cd robot_livekit\agent
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
copy .env.example .env    # e preencha as chaves
```

## Ver o tutor sem chave

```powershell
.venv\Scripts\python terminal.py --roteiro dicas   # dicas, recusa e moderação fora do ar
.venv\Scripts\python terminal.py --roteiro prova   # a prova oral inteira
.venv\Scripts\python terminal.py                   # você escreve; Enter vazio encerra
```

As respostas são simuladas: mostram o fluxo, não se o robô ensina bem. Com `--opcao local`
(ou outra opção), o mesmo terminal usa os modelos de texto do `.env`.

## Como o tutor funciona

- `tutor/professor.py` decide cada turno: dica 1, dica 2, explicação, prova oral ou recusa.
  Ele conta as dicas e as perguntas; o modelo só recebe a orientação e responde.
- `tutor/robo.py` encaixa isso no LiveKit, tanto para texto e voz separados quanto para um
  modelo único que ouve e fala.
- `tutor/servicos.py` diz de onde vem cada etapa. `ONDE_VOZ=local` com a opção `base`, por
  exemplo, mistura texto na nuvem com voz no PC. Tudo está em `.env.example`.
- `tutor/resumo.py` tira os dados pessoais das perguntas e manda para o painel. Se a limpeza
  falhar, nada é enviado.

Com o tutor ligado, `fish`, `gemini` e `qwen-flash` também usam moderação e análise à parte.

## Opção local

Usa os serviços de [`docs/local-models-setup.md`](../../docs/local-models-setup.md). Sem
`ONDE_...` apontando para a nuvem, nada sai do PC; `tests/test_local.py` prova isso.
A transcrição recebe a fala inteira: a pausa de 0,6 s (1,5 s na prova) manda o áudio, e quem
volta a falar antes de o texto ficar pronto tem os dois pedaços transcritos juntos.

## Usar

```powershell
.venv\Scripts\python gravar.py                 # grava as frases com a sua voz
.venv\Scripts\python comparar.py base          # mede uma opção (ou: todas)
.venv\Scripts\python conversar.py base         # conversa pelo microfone, até 10 min
.venv\Scripts\python conversar.py base --tutor # com dicas, prova oral e moderação
.venv\Scripts\python atender.py dev            # atende a placa por uma sala do LiveKit
.venv\Scripts\python comparar.py --tabela      # junta tudo o que já foi medido
.venv\Scripts\python -m pytest                 # testes, sem chaves e sem rede
```

As medições e o áudio de cada conversa ficam em `saidas/`, e as gravações em
`gravacoes/`. As duas pastas estão fora do git.

Para trocar um modelo sem mexer no código, defina `MODELO_TRANSCRICAO`, `MODELO_TEXTO`
ou `MODELO_VOZ` no `.env`.

## O que cada medida quer dizer

- **Espera:** do fim da sua fala até o robô começar a falar.
- **Fim da fala:** acerta quando fica calado até a frase acabar, pausas incluídas, e
  responde em até 8 s.
- **Interrupção:** quanto tempo ele leva para calar quando alguém fala por cima.
- **Custo:** consumo informado pelo fornecedor vezes o preço de tabela (`tutor/custos.py`),
  por minuto de sessão. Ainda precisa ser conferido com a cobrança no painel de cada um.
