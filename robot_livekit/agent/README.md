# Comparação de vozes com LiveKit (item 2.8)

O mesmo robô tutor com opções de voz diferentes, medido no notebook. Trocar de opção é
trocar uma palavra no comando.

| Opção | Quem ouve | Quem pensa | Quem fala | Chaves |
|---|---|---|---|---|
| `base` | OpenAI, ao vivo | `gpt-4o-mini` | `gpt-4o-mini-tts` | OpenAI |
| `fish` | Fish Audio Duplex | `gpt-4o-mini` | Fish Audio Duplex | OpenAI, Fish |
| `gemini` | `gemini-live-1` | o mesmo | o mesmo | Google |
| `qwen-flash` | `qwen3.8-omni-flash` | o mesmo | `gpt-4o-mini-tts` | OpenAI, DashScope |

`gemini` é só para teste de adultos: os termos do Google proíbem apps para menores de 18.
O Qwen Omni Realtime ganha adaptador se passar em `testar_qwen_realtime.py`.

## Instalar

```powershell
cd robot_livekit\agent
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
copy .env.example .env    # e preencha as chaves
```

## Usar

```powershell
.venv\Scripts\python gravar.py                 # grava as frases com a sua voz
.venv\Scripts\python comparar.py base          # mede uma opção (ou: todas)
.venv\Scripts\python conversar.py base         # conversa pelo microfone, até 10 min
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
