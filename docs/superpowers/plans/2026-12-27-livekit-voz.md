# Robô tutor com LiveKit: comparar vozes, prova oral e painel (item 2.8)

**Objetivo:** a criança conversa sem apertar o botão a cada pergunta, o robô ensina em vez de só dar a resposta, e o professor vê no painel o que a turma mais pergunta.

**Caminho:** montar cinco opções de voz no mesmo agente, medir preço e qualidade de cada uma no notebook, e levar só a vencedora para a placa. O `server/` ganha acréscimos; o firmware v5 não muda.

## As cinco opções (preço estimado por minuto; hoje são cerca de R$ 0,05)
- **Base:** a voz e a linguagem de hoje, com transcrição ao vivo. R$ 0,05 a 0,13.
- **Qwen Omni Realtime:** ouve e fala direto. R$ 0,01 a 0,04 em conversas de até 10 min. Ele cobra o histórico de novo a cada resposta, então em 20 min pode empatar com hoje.
- **Qwen Omni Flash:** ouve o áudio, mas só responde em texto, então usa a voz de hoje. Cerca de R$ 0,04, quase tudo da voz.
- **Fish Audio Duplex:** cuida de ouvir e falar, com o nosso modelo de texto. R$ 0,09 mais o texto.
- **Gemini Live:** ouve e fala direto. A partir de R$ 0,06. **Só como referência, testado por adultos:** os termos do Google proíbem apps para menores de 18. Só pode vencer se o público mudar.

## Como o robô vai funcionar
- **Conversa:** o botão abre, 60 s de silêncio encerram, e dá para interromper a fala dele.
- **Dicas:** em exercícios, dá até duas dicas antes de explicar. Pergunta simples ele responde direto.
- **Prova oral:** a criança pede "prova oral de frações", ele faz 5 perguntas, comenta cada uma e fecha com um resumo falado. Espera mais antes de achar que ela terminou. Não guarda nota.
- **Olhos:** sinais diferentes para "ainda estou te ouvindo", pensando e falando.
- **Painel:** tela "Resumo da turma", por robô, com perguntas mais feitas, temas e onde travaram, em 7 ou 30 dias. Perguntas parecidas contam como uma.

## Privacidade e segurança
- O painel não recebe áudio nem transcrição: a IA reescreve cada pergunta sem dados pessoais e descarta a que não der para limpar. Tudo some em 90 dias, e há um botão "Apagar tudo".
- A moderação checa a fala antes de o robô responder. Se ela falhar, ele pede para repetir.
- **Só adultos testam por enquanto.** Antes das crianças, faltam as idades, a autorização dos responsáveis (o Qwen exige) e as regras do fornecedor escolhido: a OpenAI pede retenção zero para menores de 13, e a Fish diz não coletar dados de menores de 16.

## Etapas
1. **Preparar:** branch `feat/2.8-livekit`, pasta `robot_livekit/` e cópia deste plano em `docs/superpowers/plans/`.
2. **Comparar no notebook:** primeiro a base, depois Fish e Gemini, que já têm integração com o LiveKit, e por fim os dois Qwen. O Realtime passa por um teste rápido de português antes de eu escrever o adaptador dele.
   - Todas recebem as mesmas 20 frases gravadas e uma conversa de 10 min com você.
   - Medir: custo real, tempo até começar a falar, acerto do fim da fala e interrupção. Você dá nota de 1 a 5 para o português.
   - O custo sai do consumo que cada fornecedor informa, conferido com a cobrança no painel dele.
   - **Paro para você escolher a vencedora.**
3. **Dicas, prova oral e moderação** na vencedora, ainda no notebook, com testes automáticos.
4. **Placa:** instalar o ESP-IDF, adaptar o exemplo do LiveKit aos pinos e testar o eco cedo. Se o robô ouvir a si mesmo, o microfone fecha enquanto ele fala. **Paro para você testar.**
5. **Painel:** guardar os resumos no banco atual e criar a tela no padrão do app.
6. **Medir e fechar:** resultados no `IMPLEMENTATION_CHECKLIST.md` e PR para a `main`. O merge é seu.

## Pronto quando
- A comparação tem os números das cinco opções, ou o motivo de alguma ter ficado de fora.
- A vencedora acerta o fim da fala em 18 de 20 frases, metade com pausa no meio, começa a falar em menos de 4 s na mediana (hoje, cerca de 5,4 s) e custa menos de R$ 0,15 por minuto.
- Conversa 10 minutos na placa sem travar.
- Nome, idade e escola ditos em voz alta num teste não aparecem no painel nem no banco.

## Detalhes técnicos já decididos
- Uma configuração troca a opção de voz, sem mexer no resto do agente.
- Versões fixas: `livekit-agents` 1.9.7 e SDK ESP32 0.3.13. Detector local `v1-mini` em português na base e no Omni Flash; as outras três usam o detector próprio.
- Modelos: `qwen3.8-omni-flash-realtime` e `qwen3.8-omni-flash` (Singapura, com o raciocínio desligado para não atrasar) e `gemini-live-1`.
- No Omni Flash, uma transcrição barata roda em paralelo, só para a moderação.
- As gravações da sua voz ficam fora do git.

## Fica para depois
- GPT-Live (umas 5 vezes o preço de hoje), chamar pelo nome, modo local com LiveKit, mostrar o exercício pelo celular, lista de perguntas do professor e reconhecer quem fala.

## Preciso de você
- Chaves em `robot_livekit/agent/.env`, que eu não leio: OpenAI, Alibaba Cloud (região Singapura, com cota grátis por 90 dias), Fish Audio e Google (plano pago, porque no grátis o Google usa os dados para melhorar os produtos dele). Começo com a da OpenAI; as outras podem chegar depois.
- Na etapa 4, dizer em qual PC a placa fica. Gravar esta versão substitui o v5; para voltar, é só regravar.

## Andamento
- **27/12/2026, etapa 1:** feita. Tudo instala no Python 3.15.
- **27/12/2026, etapa 2:** medidor, gravador e conversa por microfone prontos, com a base, Fish, Gemini e Qwen Omni Flash montadas e o teste rápido do Qwen Realtime. Nada foi medido com os fornecedores: faltam as chaves.
- **Achado que afeta a escolha:** a OpenAI vai desligar os modelos de hoje ([aviso oficial](https://developers.openai.com/api/docs/deprecations)).
  - `gpt-4o-mini-tts`, `tts-1` e `tts-1-hd` saem em 06/01/2027. A OpenAI não indica outro modelo para `/v1/audio/speech`; ela sugere o `gpt-realtime-2.1-mini`, que usa outra API. A base e o Omni Flash perdem a voz.
  - `gpt-4o-mini` sai em 14/01/2027. O substituto é o `gpt-6-luna`, mais barato.
  - `gpt-4o-transcribe` sai em 26/02/2027. Os substitutos são `gpt-live-transcribe` e `gpt-transcribe`.
- **Transcrição da base:** a página do `gpt-4o-transcribe` diz que ele não aceita sessão de transcrição ao vivo. Falta confirmar na API; o plano B é o `gpt-live-transcribe`.
- **27/12/2026, mudança de ordem:** a etapa 2 ficou pausada e as etapas 3, 5 e 4 seguem sem escolher modelo. A opção `local` (tudo no PC) entrou no agente.
- **27/12/2026, etapa 3:** dicas, prova oral, moderação, olhos, resumo sem dados pessoais, opção `local` e modo de texto prontos em `robot_livekit/agent`, testados só com simulação.
- **27/12/2026, etapa 5:** resumos no SQLite, tela "Resumo da turma" (aberta no navegador com dados de exemplo) e token da sala do LiveKit prontos em `server/`. O PR #10 ainda não tinha merge.
- **27/12/2026, etapa 4:** firmware em `robot_livekit/firmware` compila na imagem oficial do ESP-IDF 5.5.7. Falta tudo o que depende da placa: roteiro no README de lá.
- **27/12/2026, conferência:** conversa completa em uma sala do LiveKit local, com robô e modelos simulados: token do servidor, olhos, voz, fim por silêncio e pergunta no banco.
